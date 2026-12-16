"""Canvas Agent image routing through real image adapters and a loopback provider."""
import base64
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import agent_runtime as agent
import test_security_audit as fixture

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/2ZkAAAAASUVORK5CYII=")


class AgentImageComparisonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.SecurityAuditTests.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        fixture.SecurityAuditTests.tearDownClass.__func__(cls)

    def setUp(self):
        self.requests = []
        requests = self.requests

        class Provider(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                requests.append((self.path, body))
                pixels = PNG + body['model'].encode()
                raw = json.dumps({'data': [{'b64_json': base64.b64encode(pixels).decode()}]}).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        provider = ThreadingHTTPServer(('127.0.0.1', 0), Provider)
        thread = threading.Thread(target=provider.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(provider.server_close)
        self.addCleanup(provider.shutdown)
        entries = [{'id': key, 'type': kind, 'name': 'Fixture '+key.upper(), 'enabled': True,
                    'model': 'upstream-'+key, 'authMode': 'none', 'baseUrl': f'http://127.0.0.1:{provider.server_port}',
                    'imageTransport': 'json-image-edits'}
                   for key, kind in [('a', 't2i'), ('b','t2i'), ('brain','i2t')]]
        self.app.write_ai_models(entries)
        self.owner = self.app.LOCAL_ID
        self.scope = self.app.default_workspace_id(self.owner)
        handles = [self.app.save_media_blob(PNG + suffix, 'image/png', owner_id=self.owner)['url'] for suffix in (b'first', b'second')]
        self.expected = ['data:image/png;base64,' + base64.b64encode(PNG + suffix).decode() for suffix in (b'first', b'second')]
        nodes = [{'id': 'ref1', 'type': 'image', 'previewMedia': handles[0]},
                 {'id': 'ref2', 'type': 'image', 'previewAsset': 'second-pic'}]
        self.app.write_file(self.app.ASSETS_FILE, [{'id':'second-pic', 'ownerId':self.owner, 'workspaceId':self.scope, 'mediaUrl':handles[1]}])
        self.app.write_file(self.app.PROJECTS_FILE, [{'id':'project','ownerId':self.owner,'workspaceId':self.scope,'nodes':nodes}])
        self.ctx = self.app.build_agent_ctx({'id':self.owner}, {'nodes': [{'id':n['id'], 'type':'image', 'hasImage': True} for n in nodes]},
                                             entries[-1], project_id='project', workspace_id=self.scope, image_model_id='a')
        self.actor = self.app.STORAGE_ACTOR.set(self.owner)
        self.addCleanup(self.app.STORAGE_ACTOR.reset, self.actor)

    def test_two_selected_models_receive_identical_prompt_and_ordered_reference_bytes(self):
        prompt = 'Keep subject and framing; change lighting.'
        refs = ['ref2','ref1']
        outputs = []
        for model in ('a','b'):
            args = {'modelId': model, 'referenceNodeIds':refs, 'prompt':prompt, 'title':'同题比较'}
            if model == 'a':
                result, effects = agent.execute_tool('generate_image', args, self.ctx)
            else:
                tool_call = {'id':'approval', 'name':'generate_image', 'arguments':json.dumps(args)}
                messages = []
                events = list(agent.run_agent_loop(messages=messages, chat=lambda *_:iter([('tool_calls',[tool_call])]), ctx=self.ctx))
                pending = next(e for e in events if e['type'] == 'ask')
                self.assertEqual(len(self.requests), 1)
                events = list(agent.run_agent_loop(messages=messages, chat=lambda *_:iter([('text','done')]),ctx=self.ctx,
                    resume={'toolCallId':'approval','content':'确认生成','generationApproval':pending['generationApproval']}))
                effects = next(e['effects'] for e in events if e['type']=='tool_result')
                result = json.loads(next(m['content'] for m in messages if m['role']=='tool'))
            self.assertTrue(result['ok'], result)
            self.assertEqual(result['modelId'],model)
            self.assertIn('Fixture '+model.upper(), result['title'])
            self.assertEqual(effects[0]['copy'], prompt)
            self.assertEqual([e['source'] for e in effects[1]['edges']], refs)
            handle = effects[0]['image']
            self.assertTrue(handle.startswith('/media/'))
            image = self.app.resolve_media_file(handle[7:]).read_bytes()
            outputs.append(image)
            node_id = result['nodeId']
            data, _ = agent.execute_tool('read_canvas', {'nodeId':node_id}, self.ctx)
            self.assertEqual(data['nodes'][0]['referenceNodeIds'], refs)
            self.assertEqual(data['nodes'][0]['modelId'], model)
            self.assertEqual(self.ctx['resolve_node_image'](node_id), handle)
            with patch.object(self.app,'call_chat_completion',return_value=('seen',None)) as vision:
                self.assertEqual(agent.execute_tool('analyze_image',{'nodeId':node_id},self.ctx)[0]['description'],'seen')
                self.assertEqual(base64.b64decode(vision.call_args.args[1][1]['image_url']['url'].split(',')[1]),image)
        self.assertNotEqual(*outputs)
        self.assertEqual([r[1]['model'] for r in self.requests], ['upstream-a','upstream-b'])
        for path, body in self.requests:
            self.assertTrue(path.endswith('/images/edits'))
            self.assertEqual(body['prompt'], prompt)
            self.assertEqual(body['images'], self.expected[::-1])

    def test_reject_missing_refs_unknown_model_and_invalid_options_before_submission(self):
        for args in ({'modelId':'unavailable'}, {'modelId':'brain'}, {'referenceNodeIds':['unknown']},
                     {'referenceNodeIds':['ref1','ref1']}, {'modelOptions':{'unknown':'value'}}):
            with self.subTest(args=args):
                try:
                    result, effects = agent.execute_tool('generate_image', {'prompt':'p',**args}, self.ctx)
                except agent.ToolError:
                    continue
                self.assertFalse(result['ok'])
                self.assertEqual(effects, [])
        self.assertFalse(self.requests)

    def test_search_and_contract_are_project_provider_metadata_only(self):
        models, _ = agent.execute_tool('list_models',{'type':'image','query':'upstream-b'},self.ctx)
        self.assertEqual([m['id'] for m in models['models']], ['b'])
        model, _ = agent.execute_tool('get_model',{'modelId':'b'},self.ctx)
        self.assertEqual(model['model']['usages'],['image'])
        self.assertIn('image', model['model']['referenceLimits'])
        self.assertNotIn('baseUrl', str(model))
        self.assertNotIn('apiKey', str(model))

    def test_existing_target_inherits_connected_refs(self):
        working = self.ctx['canvas']
        working.nodes.append({'id':'output','type':'image','title':'Existing'})
        working.edges.append({'source':'ref1','target':'output'})
        result, effects = agent.execute_tool('generate_image', {'prompt':'p','nodeId':'output'}, self.ctx)
        self.assertTrue(result['ok'],result)
        self.assertEqual(result['referenceNodeIds'],['ref1'])
        self.assertEqual([e['op'] for e in effects],['update_node'])
        self.assertEqual(self.requests[0][1]['image'],self.expected[0])

    def test_image_spec_options_from_discovery_translate_to_provider_fields(self):
        rows = [
            {'key':key, 'options':[{'value':value}], 'default':value}
            for key,value in [('aspectRatio','16:9'),('resolution','1K'),('quality','low'),('count','1')]]
        with patch.object(self.app,'spec_rows_for_entry',return_value=rows):
            model, _ = agent.execute_tool('get_model', {'modelId':'a'}, self.ctx)
            options = {row['key']:row['default'] for row in model['model']['specs']['image']}
            result, _ = agent.execute_tool('generate_image',{'prompt':'p','modelId':'a','modelOptions':options},self.ctx)
        self.assertTrue(result['ok'],result)
        self.assertEqual(self.requests[0][1]['size'],'1024x576')
        self.assertEqual(self.requests[0][1]['n'],1)

    def test_project_materials_are_scoped_and_usable_on_canvas(self):
        foreign = self.app.save_media_blob(PNG + b'other','image/png',owner_id=self.owner)['url']
        project = self.app.read_projects()[0]
        others = [{**project, 'id':'another', 'nodes':[{'id':'hidden','type':'image','previewMedia':foreign}]}]
        self.app.write_file(self.app.PROJECTS_FILE,[project,*others])
        result,_ = agent.execute_tool('list_canvas_materials',{'kind':'image'},self.ctx)
        self.assertEqual(result['total'],2)
        for m in result['materials']:
            added, effects = agent.execute_tool('add_canvas_material',{'materialId':m['id']},self.ctx)
            self.assertNotEqual(effects[0]['image'],foreign)
            self.assertEqual(self.ctx['resolve_node_image'](added['nodeId']),effects[0]['image'])

    def test_character_slots_load_actual_bundled_file_and_model_voice_id(self):
        role = {'id':'preset-001','name':'测试角色','value':'角色设定','tags':['青年'],
                'images':['role-library/web/001-1.jpg','','role-library/web/001-3.jpg']}
        ctx = self.app.build_agent_ctx({'id':self.owner},{'roleLibrary':[role]}, {}, 'project', workspace_id=self.scope)
        catalog, _ = agent.execute_tool('list_characters',{'query':'测试角'},ctx)
        self.assertEqual(catalog['characters'][0]['slots'],[1,3])
        used,effects = agent.execute_tool('use_character',{'characterId':role['id'],'slot':3},ctx)
        self.assertTrue(used['ok'])
        self.assertEqual(effects[0]['copy'],role['value'])
        expected=(self.app.PUBLIC_DIR/'role-library/web/001-3.jpg').read_bytes()
        self.assertEqual(self.app.resolve_media_file(effects[0]['image'][7:]).read_bytes(),expected)
        with self.assertRaises((ValueError,agent.ToolError)):
            agent.execute_tool('use_character',{'characterId':role['id'],'slot':2},ctx)
        with patch.object(self.app,'visible_ai_models',return_value=[
                {'id':'speech','model':'speech','type':'tts','enabled':True,'authMode':'none','baseUrl':'http://127.0.0.1'}]), \
             patch.object(self.app,'fetch_model_voices',return_value=([{'id':'voice-actual','name':'配音','language':'中文'}],'')):
            result, _ = agent.execute_tool('list_voices',{'modelId':'speech','query':'配音'},ctx)
        self.assertEqual(result['voices'][0]['id'],'voice-actual')

    def test_manual_preparation_uses_selected_model_and_keeps_ordered_references(self):
        self.ctx.update(genMode='prepare', image_model_id='b')
        result, effects = agent.execute_tool('prepare_generation', {
            'kind':'image', 'prompt':'清晨的湖面', 'referenceNodeIds':['ref2','ref1']}, self.ctx)
        self.assertEqual(result['status'], 'requires_manual_run')
        self.assertEqual(effects[0]['modelId'], 'b')
        self.assertEqual(effects[0]['copy'], '清晨的湖面')
        self.assertEqual([edge['source'] for edge in effects[1]['edges']], ['ref2','ref1'])
        self.assertEqual(self.requests, [])

    def test_mixed_text_references_follow_live_draft_and_do_not_consume_image_slots(self):
        working = self.ctx['canvas']
        working.nodes.extend([{'id':'lighting', 'type':'prompt','copy':'逆光'},
                              {'id':'location', 'type':'prompt','copy':'海边'}])
        refs = ['ref2','location','ref1','lighting']
        for kind in ('image','video'):
            result, effects = agent.execute_tool('prepare_generation', {
                'kind':kind, 'prompt':'日出', 'referenceNodeIds':refs}, self.ctx)
            self.assertEqual(effects[0]['preparedGeneration']['boundMediaSlots'], {'image':2})
            self.assertEqual([e['source'] for e in effects[1]['edges']], refs)
            if kind == 'image':
                target = result['nodeId']
        self.assertFalse(self.requests)
        working.node('location')['copy'] = '湖边'
        result, effects = agent.execute_tool('generate_image', {'prompt':'日出','nodeId':target}, self.ctx)
        self.assertTrue(result['ok'], result)
        self.assertEqual(self.requests[0][1]['images'], self.expected[::-1])
        self.assertEqual(self.requests[0][1]['prompt'], '湖边 / 逆光 / 日出')
        self.assertEqual(effects[0]['copy'], '日出')

    def test_prepare_preserves_model_prompt_and_edges_without_upstream_calls(self):
        for kind, requested, refs in [('image','b',['ref2','ref1']),('video','offline',['ref1']),('audio','',[])]:
            with self.subTest(kind=kind):
                result, effects = agent.execute_tool('prepare_generation', {
                    'kind':kind,'prompt':'准备提示词','modelId':requested,'referenceNodeIds':refs}, self.ctx)
                self.assertEqual(result['status'],'requires_manual_run')
                self.assertEqual(result['configured'],kind=='image')
                self.assertEqual(effects[0]['copy'],'准备提示词')
                self.assertEqual(effects[0]['preparedGeneration']['modelId'],requested)
                self.assertEqual(effects[0]['referenceNodeIds'],refs)
                if refs:
                    self.assertEqual([edge['source'] for edge in effects[1]['edges']], refs)
        self.assertEqual(self.requests,[])

    def test_save_media_and_character_reuses_users_catalog_and_is_repeatable(self):
        arguments = {'nodeId':'ref1','name':'保存的图片'}
        result, _ = agent.execute_tool('save_asset_from_node',arguments,self.ctx)
        self.assertTrue(result['ok'],result)
        again, _ = agent.execute_tool('save_asset_from_node',arguments,self.ctx)
        self.assertEqual(again['assetId'],result['assetId'])
        self.assertTrue(again['existing'])
        saved = next(r for r in self.app.read_assets() if r['id']==result['assetId'])
        self.assertEqual(saved['ownerId'],self.owner)
        self.assertEqual(saved['projectId'],'project')
        role = {'nodeIds':['ref2','ref1'],'name':'测试新角色','description':'身着黑色外套','tags':['测试']}
        created, effects = agent.execute_tool('save_character_from_nodes',role,self.ctx)
        self.assertTrue(created['ok'],created)
        self.assertEqual(effects,[{'op':'refresh_character_library'}])
        again, _ = agent.execute_tool('save_character_from_nodes',role,self.ctx)
        self.assertEqual(again['characterId'],created['characterId'])
        listed, _ = agent.execute_tool('list_characters',{'query':role['name']},self.ctx)
        self.assertEqual(listed['characters'][0]['slots'],[1,2])
        used, effects = agent.execute_tool('use_character',{'characterId':created['characterId'],'slot':1},self.ctx)
        self.assertTrue(used['ok'],used)
        self.assertEqual(effects[0]['copy'],role['description'])
        self.assertEqual(self.app.resolve_media_file(effects[0]['image'][7:]).read_bytes(), PNG+b'second')

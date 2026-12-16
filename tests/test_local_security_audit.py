"""Live HTTP regressions for the single-machine edition. No paid upstream calls."""
import concurrent.futures
import http.client
import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import test_security_audit as fixture
from local_access import LocalAccess


class LocalSecurityAuditTests(unittest.TestCase):
    project = fixture.SecurityAuditTests.project
    request = fixture.SecurityAuditTests.request
    @classmethod
    def setUpClass(cls): fixture.SecurityAuditTests.setUpClass.__func__(cls)
    @classmethod
    def tearDownClass(cls): fixture.SecurityAuditTests.tearDownClass.__func__(cls)
    def setUp(self): fixture.SecurityAuditTests.setUp(self)

    def test_open_browser_can_renew_its_cached_credentials_after_restart(self):
        origin = f'http://127.0.0.1:{self.http.server_port}'
        previous = self.http.local_access
        current = LocalAccess(previous.key, 'relaunch-test', self.http.server_port)
        stale = {'X-CanvasFlow-Session': '', 'Authorization': previous.basic}
        active = {'X-CanvasFlow-Session': '', 'Authorization': current.basic}
        with patch.object(self.http, 'local_access', current):
            self.assertEqual(self.request('GET', '/api/health', headers=stale)[0], 403)
            ticket = current.browser_url(origin).split('#')[1]
            self.assertEqual(self.request('POST', '/api/local/pair', {'ticket': ticket}, headers=stale)[0], 200)
            for path in ('/?project=my-project', '/app.js', '/api/health'):
                with self.subTest(path=path):
                    status, _, headers = self.request('GET', path, headers=stale)
                    self.assertEqual(status, 401)
                    self.assertEqual(headers['WWW-Authenticate'], 'Basic realm="CanvasFlow"')
            self.assertEqual(self.request('GET', '/api/health', headers=active)[0], 200)

    test_bad_or_stale_revision_never_overwrites_project = fixture.SecurityAuditTests.test_bad_or_stale_revision_never_overwrites_project
    test_malformed_json_does_not_modify_saved_project = fixture.SecurityAuditTests.test_malformed_json_does_not_modify_saved_project
    test_corrupt_storage_fails_closed_without_overwriting = fixture.SecurityAuditTests.test_corrupt_storage_fails_closed_without_overwriting
    test_cross_origin_write_and_rebinding_host_are_denied = fixture.SecurityAuditTests.test_cross_origin_write_and_rebinding_host_are_denied

    def test_cross_origin_reads_cannot_reach_local_data_or_proxy(self):
        for method in ('GET','HEAD','OPTIONS','POST','PUT','DELETE'):
            for headers in ({'Origin':'https://untrusted.invalid'}, {'Sec-Fetch-Site':'cross-site'},
                            {'Origin':f'https://127.0.0.1:{self.http.server_port}'},
                            {'Origin':f'http://127.0.0.1:{self.http.server_port+1}'}, {'Origin':'null'}):
                with self.subTest(method=method,headers=headers):
                    self.assertEqual(self.request(method,'/api/projects',headers=headers)[0],403)
        status, _, headers = self.request('GET','/api/projects',headers={'Origin':f'http://127.0.0.1:{self.http.server_port}'})
        self.assertEqual(status,200)
        self.assertEqual(headers['Cross-Origin-Resource-Policy'],'same-origin')
        self.assertEqual(headers['X-Frame-Options'],'SAMEORIGIN')

    def test_removed_share_routes_cannot_be_reenabled(self):
        for path in ('/api/assets/a/share','/api/previs/assets/a/share','/api/agent/share','/api/share/a',
                     '/api/community','/api/admin/users','/api/credits','/api/storage/delete'):
            for method in ('GET','POST','PUT','DELETE'):
                with self.subTest(path=path,method=method):self.assertEqual(self.request(method,path,{})[0],404)
        for path in ('/%2fshare.html','/assets/../share.html','/%2fsupport.js',
                     '/assets/../notifications.js','/api/assets/a/../a/share'):
            self.assertEqual(self.request('GET',path)[0],404,path)

    def test_private_source_and_encoded_paths_are_not_served(self):
        for path in ('/server.py','/server-data/auth.db','/.runtime/blender/download-source.json',
                     '/%73erver.py','/vendor/../server.py','/tests/test_local_app.py','/preview/full-audit-20261019/source-inventory.json',
                     '/.local-app-backup/full-audit-20261019/app.js','/tools/release/package-lock.json'):
            with self.subTest(path=path):self.assertEqual(self.request('GET',path)[0],404)
        for path in ('/','/app.js','/assets3d/index.json','/vendor/three/three.module.js'):
            self.assertEqual(self.request('GET',path)[0],200,path)

    def test_head_ranges_and_error_responses_are_framed(self):
        media='media-'+'a'*32+'.mp4'; (self.app.MEDIA_DIR/media).write_bytes(b'0123456789')
        for path in ('/api/health','/','/media/'+media,'/version.json','/missing.json'):
            status,body,headers=self.request('HEAD',path)
            self.assertIn(status,(200,404));self.assertEqual(body,b'',path)
            self.assertGreater(int(headers['Content-Length']),0)
        self.assertEqual(self.request('GET','/media/'+media,headers={'Range':'bytes=2-5'})[:2],(206,b'2345'))
        self.assertEqual(self.request('GET','/media/'+media,headers={'Range':'bytes=-3'})[:2],(206,b'789'))
        for value in ('bytes=-0','bytes=10-','bytes=9-2','bytes=abc-def','bytes='+'9'*100+'-'):
            self.assertEqual(self.request('GET','/media/'+media,headers={'Range':value})[0],416)

    def test_no_balance_gate_on_chat_with_an_empty_local_wallet(self):
        self.app.write_ai_models([{'id':'mock','name':'Mock','type':'i2t','model':'mock','enabled':True,
            'apiKey':'fake-local-test-only','baseUrl':'http://mock.invalid'}])
        with patch.object(self.app,'agent_chat_stream',return_value=iter([('text','Local dialogue works')])) as upstream:
            status,raw,_=self.request('POST','/api/agent/chat',{'message':'hello','modelId':'mock'})
        self.assertEqual(status,200);upstream.assert_called_once()
        events=[json.loads(line[6:]) for line in raw.decode().splitlines() if line.startswith('data: ')]
        self.assertEqual(events[-1]['type'],'done')
        with self.app.auth_db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM generation_settlements').fetchone()[0],0)

    def test_agent_canvas_mark_preview_is_vision_only_and_ephemeral(self):
        import base64
        import io

        png = Path(__file__).resolve().parents[1] / 'assets' / 'film-guidance' / 'style.png'
        preview = 'data:image/png;base64,' + base64.b64encode(png.read_bytes()).decode('ascii')
        mark = {'number': 1, 'kind': 'circle', 'nodeId': 'reference', 'points': [[0.4, 0.2]], 'note': 'Warm this area'}
        message = 'See my mark.\n' + json.dumps(mark)
        self.assertEqual(self.app.canvas_mark_preview(preview), preview)
        for invalid in ('https://mock.invalid/image.png', 'data:image/png;base64,@@', preview[:-24], 'x' * 500_001):
            self.assertEqual(self.app.canvas_mark_preview(invalid), '')

        defaults = {'name': 'Mock', 'model': 'mock', 'enabled': True, 'apiKey': 'fake-local-test-only',
                    'baseUrl': 'https://mock.invalid/v1', 'usages': ['text']}
        self.app.write_ai_models([
            {**defaults, 'id': 'mock-openai', 'type': 'i2t'},
            {**defaults, 'id': 'mock-anthropic', 'type': 'i2t', 'protocol': 'anthropic'},
            {**defaults, 'id': 'mock-responses', 'type': 'i2t', 'textProtocol': 'responses'},
            {**defaults, 'id': 'mock-text', 'type': 'text'},
        ])

        def open_stream(entry, messages, tools, timeout):
            response = b'data: {"choices":[{"delta":{"content":"Marked area received"}}]}\n\ndata: [DONE]\n\n'
            return io.BytesIO(response), 'https://mock.invalid/v1/chat/completions', None

        def post_json(urls, payload, **kwargs):
            if urls[0].endswith('/messages'):
                return {'role': 'assistant', 'content': [{'type': 'text', 'text': 'Marked area received'}]}, urls[0], None
            content = [{'type': 'output_text', 'text': 'Marked area received'}]
            return {'output': [{'type': 'message', 'content': content}]}, urls[0], None

        with patch.object(self.app, 'agent_open_stream', side_effect=open_stream) as streaming, \
             patch.object(self.app, 'request_json_candidates', side_effect=post_json) as json_provider:
            session_ids = {}
            for model in ('openai', 'anthropic', 'responses', 'text'):
                with self.subTest(model=model):
                    status, raw, _ = self.request('POST', '/api/agent/chat', {
                        'modelId': 'mock-' + model, 'message': message, 'canvasMarkPreview': preview})
                    self.assertEqual(status, 200, raw)
                    events = [json.loads(line[6:]) for line in raw.decode().splitlines() if line.startswith('data: ')]
                    self.assertTrue(any(e.get('delta') == 'Marked area received' for e in events), events)
                    self.assertEqual(events[-1]['type'], 'done')
                    session_ids[model] = events[-1]['sessionId']
                    if model in ('anthropic', 'responses'):
                        payload = json_provider.call_args.args[1]
                        rows = payload['messages' if model == 'anthropic' else 'input']
                    else:
                        rows = streaming.call_args.args[1]
                    content = [row['content'] for row in rows if row.get('role') == 'user'][-1]
                    if model == 'text':
                        self.assertEqual(content, message)
                    else:
                        self.assertTrue(content[0]['text'].startswith(message))
                        image_part = content[1]
                        expected = {
                            'openai': {'type': 'image_url', 'image_url': {'url': preview}},
                            'anthropic': {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png',
                                                                        'data': preview.split(',', 1)[1]}},
                            'responses': {'type': 'input_image', 'image_url': preview},
                        }
                        self.assertEqual(image_part, expected[model])

            status, body, _ = self.request('POST', '/api/agent/chat', {
                'sessionId': session_ids['openai'], 'modelId': 'mock-openai', 'message': 'Follow-up'})
            self.assertEqual(status, 200, body)
            latest = streaming.call_args.args[1]
            self.assertEqual([row['content'] for row in latest if row.get('role') == 'user'], [message, 'Follow-up'])
        saved = self.app.AGENT_SESSIONS_FILE.read_text(encoding='utf-8')
        self.assertNotIn('data:image/', saved)
        original = [row['messages'] for row in json.loads(saved) if row['id'] in session_ids.values()]
        self.assertEqual(len(original), 4)
        for rows in original:
            self.assertEqual(next(row for row in rows if row['role'] == 'user')['content'], message)

    def test_invalid_blender_source_is_a_client_error(self):
        for value in (1,True,['wrong'],{'wrong':'id'}):
            status,_,_=self.request('POST','/api/blender/jobs',{'sourceJobId':value,
                'operations':[{'op':'create','id':'cube','shape':'box'}]})
            self.assertEqual(status,400)

    def test_blender_download_head_has_no_body_and_get_is_complete(self):
        file=self.app.DATA_DIR/'test-model.blend';file.write_bytes(b'fixture'*300000)
        workspace=self.app.default_workspace_id(self.app.LOCAL_ID)
        with patch.object(self.app.BLENDER_BRIDGE,'artifact',return_value=file):
            path='/api/blender/jobs/blend-'+'a'*32+'/download?format=blend&workspace='+workspace
            with socket.create_connection(('127.0.0.1',self.http.server_port),timeout=5) as raw:
                raw.sendall(f'HEAD {path} HTTP/1.0\r\nHost: 127.0.0.1:{self.http.server_port}\r\nX-CanvasFlow-Session: {self.http.local_access.desktop_token}\r\n\r\n'.encode())
                chunks=[]
                while chunk:=raw.recv(65536):chunks.append(chunk)
            headers,body=b''.join(chunks).split(b'\r\n\r\n',1)
            self.assertIn(b'200 OK',headers);self.assertEqual(body,b'')
            status,body,_=self.request('GET',path)
            self.assertEqual(status,200);self.assertEqual(body,file.read_bytes())

    def test_provider_origin_changes_require_a_new_credential(self):
        status,result,_=self.request('POST','/api/admin/ai-providers',{
            'provider':'Fixture','baseUrl':'http://127.0.0.1:9999','apiKey':'fake-provider-secret'})
        self.assertEqual(status,201);id=result['provider']['id']
        before=self.app.AI_PROVIDERS_FILE.read_bytes()
        status,result,_=self.request('PUT','/api/admin/ai-providers/'+id,{'baseUrl':'http://127.0.0.1:9998'})
        self.assertEqual(status,400);self.assertEqual(result['error'],'network_access_denied')
        self.assertEqual(before,self.app.AI_PROVIDERS_FILE.read_bytes())
        self.assertEqual(self.request('PUT','/api/admin/ai-providers/'+id,{
            'baseUrl':'http://127.0.0.1:9998','apiKey':'fake-new-provider-secret'})[0],200)

    def test_nested_model_enums_are_client_errors_and_ids_are_stable(self):
        for key in ('id','type','billing','protocol','authMode','textProtocol','providerProfile','imageTaskMode','requestProfile'):
            for value in (['bad'],{'bad':1}):
                with self.subTest(key=key,value=value):
                    status,_,_=self.request('POST','/api/admin/ai-models',{'name':'Fixture','model':'fixture',
                        'baseUrl':'http://127.0.0.1:9999',key:value})
                    self.assertEqual(status,400)
        self.app.write_ai_models([{'id':'original','name':'Fixture','model':'fixture','type':'i2t',
            'baseUrl':'http://127.0.0.1:9999','enabled':False}])
        status,result,_=self.request('PUT','/api/admin/ai-models/original',{'id':'replacement','name':'Renamed'})
        self.assertEqual(status,200);self.assertEqual(result['model']['id'],'original')

    def test_old_history_jobs_remain_addressable_after_two_hundred_new_jobs(self):
        jobs=[{'id':str(i),'userId':self.app.LOCAL_ID,'workspaceId':self.app.default_workspace_id(self.app.LOCAL_ID),
            'kind':'image','status':'completed','createdAt':f'{i:04d}','imageUrl':'https://example.invalid/test.png'} for i in range(210)]
        self.app.JOBS_FILE.write_text('\n'.join(map(json.dumps,jobs))+'\n',encoding='utf-8')
        status,result,_=self.request('GET','/api/jobs/0')
        self.assertEqual(status,200);self.assertEqual(result['job']['id'],'0')

    def test_invalid_spec_shapes_do_not_clear_existing_configuration(self):
        before=self.app.MODEL_SPECS_FILE.read_bytes() if self.app.MODEL_SPECS_FILE.exists() else None
        for kind in ('audio','video','image','camera'):
            for value in (1,[],{'bad':1}):
                status,_,_=self.request('PUT','/api/admin/model-specs',{'kind':kind,'data':value})
                self.assertEqual(status,400)
        after=self.app.MODEL_SPECS_FILE.read_bytes() if self.app.MODEL_SPECS_FILE.exists() else None
        self.assertEqual(before,after)

    def test_nested_project_shapes_are_rejected_without_overwriting(self):
        original=self.app.PROJECTS_FILE.read_bytes()
        for data in ({'nodes':2},{'nodes':{}},{'edges':2},{'edges':{}},
                     {'nodes':[{'id':'x','type':'storyboard','cells':3}]},
                     {'nodes':[{'id':'x','type':'storyboard','cells':{'x':1}}]}):
            with self.subTest(data=data):
                status,_,_=self.request('PUT','/api/projects/p',{'revision':1,**data})
                self.assertEqual(status,400)
                self.assertEqual(original,self.app.PROJECTS_FILE.read_bytes())

    def test_concurrent_edits_have_one_winner_and_preserve_a_valid_file(self):
        def edit(index):
            return self.request('PUT', '/api/projects/p', {'revision': 1, 'projectName': str(index)})[0]

        with tempfile.TemporaryDirectory(dir=self.temp.name) as folder:
            workspaces = Path(folder) / 'workspaces.json'
            with patch.object(self.app, 'WORKSPACES_FILE', workspaces), concurrent.futures.ThreadPoolExecutor(8) as pool:
                self.assertCountEqual(list(pool.map(edit, range(8))), [200] + [409] * 7)
            self.assertEqual(sum(row.get('isDefault', False) for row in json.loads(workspaces.read_bytes())), 1)
            self.assertFalse(workspaces.with_suffix('.json.corrupt').exists())
        self.assertEqual(next(p for p in self.app.read_projects() if p['id'] == 'p')['revision'], 2)

    def test_temporary_file_access_failure_does_not_report_corrupt_json(self):
        with tempfile.TemporaryDirectory(dir=self.temp.name) as folder:
            projects = Path(folder) / 'projects.json'
            saved = b'[{"id": "saved"}]'
            projects.write_bytes(saved)
            with patch.object(Path, 'read_bytes', side_effect=PermissionError('sharing violation')):
                with self.assertRaises(self.app.StorageReadError):
                    self.app.read_file(projects, [])
            self.assertEqual(projects.read_bytes(), saved)
            self.assertFalse(projects.with_suffix('.json.corrupt').exists())

    def test_prompt_translation_uses_the_selected_or_default_language_model(self):
        common = {'enabled': True, 'baseUrl': 'http://127.0.0.1', 'apiKey': 'test-only'}
        self.app.write_ai_models([dict(common, id='plain', model='plain', type='text', usages=['text']),
                                  dict(common, id='vision', model='vision', type='i2t')])
        for requested, expected in [({}, 'plain'), ({'modelId': 'vision'}, 'vision')]:
            with self.subTest(expected=expected), patch.object(self.app, 'call_chat_completion', return_value=('Morning light', None)) as chat:
                status, body, _ = self.request('POST', '/api/ai/translate', {'text': '晨光 {{shot_01}}', **requested})
                self.assertEqual(status, 200, body)
                self.assertEqual(body['text'], 'Morning light {{shot_01}}')
                self.assertEqual(body['model'], expected)
                self.assertEqual(body['direction'], 'zh->en')
                self.assertEqual(chat.call_args.args[0]['model'], expected)

    def test_project_rich_text_strips_executable_markup_and_preserves_editor_format(self):
        payloads=['<script>window.evil=1</script>','<img src=x onerror="alert(1)">',
            '<svg><a href="javascript:alert(1)">bad</a></svg>',
            '<math><mtext><img src=x onerror=alert(1)></mtext></math>',
            '<iframe srcdoc="<script>alert(1)</script>"></iframe>',
            '<object data="data:text/html,test"></object>',
            '<form><input name=innerHTML></form>',
            '<span onclick="alert(1)" style="background:url(javascript:alert(1))">safe</span>',
            '<span style="color:expression(alert(1))">safe</span>']
        for raw in payloads:
            status,result,_=self.request('POST','/api/projects',{'nodes':[{'id':'text','type':'prompt','copyHtml':raw}]})
            self.assertEqual(status,201)
            cleaned=result['project']['nodes'][0].get('copyHtml','')
            for forbidden in ('<script','<img','<svg','<math','<iframe','<object','<form','<input','onclick=','onerror=','javascript:','expression('):
                self.assertNotIn(forbidden,cleaned.lower(),raw)
        safe='<p style="text-align: center"><strong>标题</strong><em>内容</em></p>'
        status,result,_=self.request('POST','/api/projects',{'nodes':[{'id':'text','type':'prompt','copyHtml':safe}]})
        self.assertEqual(status,201);self.assertIn('<strong>标题</strong>',result['project']['nodes'][0]['copyHtml'])

    def test_workspaces_isolate_writes_materials_and_agent_history(self):
        status,result,_=self.request('POST','/api/workspaces',{'name':'Isolated audit space'})
        self.assertEqual(status,201);workspace=result['workspace']['id'];headers={'X-Workspace-Id':workspace}
        status,result,_=self.request('POST','/api/projects',{'projectName':'Other space'},headers=headers)
        self.assertEqual(status,201);id=result['project']['id']
        status,result,_=self.request('GET','/api/projects')
        self.assertNotIn(id,{p['id'] for p in result['projects']})
        self.assertEqual(self.request('PUT','/api/projects/'+id,{'projectName':'Wrong space'})[0],403)
        self.assertEqual(self.request('DELETE','/api/projects/'+id)[0],403)
        self.assertEqual(self.request('PUT','/api/projects/'+id,{'projectName':'Saved'},headers=headers)[0],200)
        self.assertEqual(self.request('POST','/api/agent/chat',{'message':'hello','canvas':{'projectId':id}})[0],404)


if __name__=='__main__':unittest.main()

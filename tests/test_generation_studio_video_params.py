"""Video studio and canvas use the same provider payload builder. No network requests."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class StudioVideoParamsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        with patch.dict(os.environ, CANVASFLOW_DATA_DIR=cls.temp.name):
            spec = importlib.util.spec_from_file_location('studio_video_server', ROOT / 'server.py')
            cls.app = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.app)
        cls.catalog = json.loads((ROOT / 'upstream-model-contracts.json').read_text(encoding='utf-8'))

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_seedance_reference_counts_and_roles_follow_the_selected_mode(self):
        app = self.app
        entry = {'model':'doubao-seedance-2-0-mini-260615', 'baseUrl':'https://ai.zzzapi.xyz',
                 'protocol':'openai', 'authMode':'none'}
        urls = [f'https://example.org/{i}.png' for i in range(10)]
        for mode, count, role in [('全能参考',5,'reference_image'), ('image2video',9,'reference_image'),
                                  ('首尾帧',2,'first_frame'), ('singleImage2video',1,'first_frame')]:
            with self.subTest(mode=mode):
                request = {'generationSettings':{'referenceMode':mode,'duration':5}, 'prompt':'两个文本节点',
                           'referenceImages':urls[:count], 'boundMediaSlots':{'image':count}}
                app.validate_generation_contract(entry, 'video', request, strict=True)
                with patch.object(app,'request_json_candidates', return_value=({'id':'job1'},'',None)) as post:
                    _, error = app.call_video_submit(entry,request)
                self.assertIsNone(error)
                payload = post.call_args.args[1]
                content = payload['metadata']['content']
                self.assertEqual([i['image_url']['url'] for i in content], urls[:count])
                self.assertEqual([i['role'] for i in content], [role,'last_frame'] if mode=='首尾帧' else [role]*count)
        for mode,count in [('全能参考',10), ('图生视频',2), ('首尾帧',3)]:
            job = {'generationSettings':{'referenceMode':mode},'referenceImages':urls[:count], 'prompt':'测试'}
            app.validate_generation_contract(entry,'video',job)
            payload = app.seedance_video_request(entry, job, False, 5, '16:9')
            self.assertEqual([item['image_url']['url'] for item in payload['metadata']['content']], urls[:count])

    def test_native_ark_preserves_all_inputs_and_uses_task_endpoint(self):
        app = self.app
        entry = {'model':'doubao-seedance-2-0-mini-260615','baseUrl':'https://ark.cn-beijing.volces.com/api/v3',
                 'protocol':'openai','authMode':'none'}
        images = [f'https://example.org/{i}.png' for i in range(5)]
        request = {'generationSettings':{'referenceMode':'mixed2video','duration':5}, 'prompt':'日落',
                   'referenceImages':images, 'sourceVideos':['https://example.org/clip.mp4']}
        app.validate_generation_contract(entry,'video',request)
        with patch.object(app,'request_json_candidates',return_value=({'id':'job1'},'',None)) as post:
            _,error = app.call_video_submit(entry,request)
        self.assertIsNone(error)
        endpoints,payload = post.call_args.args[:2]
        self.assertEqual(endpoints,[entry['baseUrl']+'/contents/generations/tasks'])
        self.assertEqual(app.status_endpoint_candidates(entry,{},entry['baseUrl'],'job1'), [endpoints[0]+'/job1'])
        self.assertEqual(payload['content'][0],{'type':'text','text':'日落'})
        self.assertEqual([i['image_url']['url'] for i in payload['content'][1:-1]],images)
        self.assertEqual(payload['content'][-1]['role'],'reference_video')

    def test_gateway_needs_a_configured_delivery_route_for_local_images(self):
        app = self.app
        entry = {'model':'doubao-seedance-2-0-mini-260615','baseUrl':'https://ai.zzzapi.xyz'}
        images = ['https://example.org/first.png','data:image/png;base64,AA==']
        job = {'referenceImages':[images[0],'/media/local.png'],'userId':'owner'}
        with patch.object(app.video_reference_store,'configured',return_value=False), patch.object(app,'upload_video_bytes') as upload:
            with self.assertRaisesRegex(ValueError,'第 2 张.*HTTPS'):
                app.deliver_video_images(entry,job,images)
            upload.assert_not_called()

    def test_custom_video_schema_takes_precedence_over_the_model_name(self):
        app = self.app
        entry = {'model':'doubao-seedance-2-0-mini-260615','baseUrl':'https://custom.invalid','authMode':'none'}
        images = [f'https://example.org/{i}.png' for i in range(5)]
        job = {'referenceImages':images,'prompt':'测试', 'generationSettings':{'referenceMode':'image2video'}}
        app.validate_generation_contract(entry,'video',job)
        with patch.object(app,'request_json_candidates',return_value=({'id':'job1'},'',None)) as post, \
                patch.object(app,'media_model_schema',return_value={'reference_images':{'type':'upload','max_count':5}}) as schema:
            _, error = app.call_video_submit(entry,job)
            self.assertIsNone(error)
            self.assertEqual(post.call_args.args[1]['reference_images'],images)
            for key,count in [('input_reference',1),('images',4)]:
                schema.return_value = {key:{'type':'upload','max_count':count}}
                _, error = app.call_video_submit(entry,job)
                self.assertIsNone(error)
                self.assertEqual(post.call_args.args[1][key], images)
            self.assertEqual(post.call_count,3)

    def test_media_image_passes_ordered_inputs_despite_cached_limits(self):
        app = self.app
        images = [f'https://example.org/{i}.png' for i in range(5)]
        entry = {'model':'custom','baseUrl':'https://custom.invalid','requestProfile':'media-generate','authMode':'none'}
        with patch.object(app,'request_json_candidates',return_value=({'task_id':'job1'},'',None)) as post, \
                patch.object(app,'media_model_schema',return_value={'image_urls':{'type':'upload','max_count':5}}) as schema:
            _,error = app.submit_media_generate(entry,'测试',reference_images=images)
            self.assertIsNone(error)
            self.assertEqual(post.call_args.args[1]['params']['image_urls'],images)
            for fields in ({'images':{'type':'upload','max_count':4}},{'input_image':{'type':'upload'}},{}):
                schema.return_value = fields
                _,error = app.submit_media_generate(entry,'测试',reference_images=images)
                self.assertIsNone(error)
                self.assertEqual(post.call_args.args[1]['params'][next(iter(fields), 'images')],images)
            self.assertEqual(post.call_count,4)

    def test_temporary_delivery_keeps_original_local_reference(self):
        url = '/media/selected.mp4'
        entry = {'requestProfile': 'media-generate', 'model': 'test'}
        job = {'userId': 'alice', 'sourceVideos': [url], 'generationSettings': {}}
        file = self.app.MEDIA_DIR / 'selected.mp4'
        schema = {'video_url': {'name': 'video_url', 'type': 'upload'}}
        with patch.object(self.app, 'media_model_schema', return_value=schema), \
                patch.object(self.app, 'resolve_media_file', return_value=file), \
                patch.object(self.app.video_reference_store, 'publish', return_value='https://store.invalid/file') as upload:
            self.assertEqual(self.app.deliver_video_sources(entry, job), ['https://store.invalid/file'])
            upload.assert_called_once_with(file, 'alice')
            self.assertEqual(job['sourceVideos'], [url])
            schema.clear()
            self.assertEqual(self.app.deliver_video_sources(entry,job), ['https://store.invalid/file'])
            self.assertEqual(upload.call_count, 2)

    def test_generic_optional_video_uses_same_input_after_private_upload(self):
        app = self.app
        file = app.MEDIA_DIR / ('media-' + 'b' * 32 + '.webm')
        file.write_bytes(bytes.fromhex('1a45dfa3') + b'webm V_VP9' + bytes(128))
        local = '/media/' + file.name
        link = 'https://store.invalid/temporary.webm'
        entry = {'protocol': 'openai', 'model': 'custom-video', 'apiKey': 'fixture',
                 'baseUrl': 'https://provider.invalid'}
        job = {'userId': 'owner', 'prompt': '参考视频', 'generationSettings': {'referenceMode': 'mixed2video'}}
        with patch.object(app.video_reference_store, 'configured', return_value=True), \
                patch.object(app, 'validate_new_media') as ownership, \
                patch.object(app.video_reference_store, 'publish', return_value=link) as upload, \
                patch.object(app, 'request_json_candidates', return_value=({'id': 'v'}, 'mock', None)) as submit:
            sources = app.video_job_sources(entry, 'owner', [local])
            self.assertEqual(sources, [local])
            ownership.assert_called_once_with('owner', local)
            delivered = app.deliver_video_sources(entry, {**job, 'sourceVideos': sources})
            upload.assert_called_once_with(file, 'owner')
            app.call_video_submit(entry, {**job, 'sourceVideos': delivered})
            from_local = submit.call_args.args[1].copy()
            app.call_video_submit(entry, {**job, 'sourceVideos': [link]})
            self.assertEqual(from_local, submit.call_args.args[1])
            self.assertEqual(from_local['video_url'], link)

    def test_optional_generic_reference_list_preserves_order_and_checks_before_upload(self):
        app = self.app
        local = '/media/second.mp4'
        remote = 'https://source.invalid/first.mp4'
        signed = 'https://store.invalid/second.mp4'
        entry = {'protocol':'openai', 'model':'custom', 'apiKey':'fixture', 'baseUrl':'https://provider.invalid'}
        job = {'userId':'local', 'sourceVideos':[remote,local], 'prompt':'参考两段视频', 'generationSettings':{}}
        schema = {'reference_videos':{'type':'upload'}}
        with patch.object(app, 'media_model_schema', return_value=schema), \
                patch.object(app, 'resolve_media_file', return_value=Path('second.mp4')), \
                patch.object(app.video_reference_store, 'publish', return_value=signed) as upload, \
                patch.object(app, 'request_json_candidates', return_value=({'id':'ok'}, 'mock', None)) as submit:
            delivered = app.deliver_video_sources(entry, job)
            app.call_video_submit(entry, {**job, 'sourceVideos':delivered})
            self.assertEqual(submit.call_args.args[1]['reference_videos'], [remote,signed])
            schema.clear()
            delivered = app.deliver_video_sources(entry, job)
            app.call_video_submit(entry, {**job, 'sourceVideos':delivered})
            self.assertEqual(submit.call_args.args[1]['video_url'], [remote,signed])
            self.assertEqual(upload.call_count, 2)

    def test_canvas_uses_configured_video_upload_before_generation(self):
        app = self.app
        requests = []
        link = 'https://cdn.invalid/canvas.webm'
        upload_reply = {'data': {'url': link}}

        class Provider(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers['Content-Length']))
                requests.append((self.path, self.headers.get('Content-Type'), body))
                reply = (upload_reply if self.path.endswith('/upload') else
                         {'id': 'v', 'code': 200, 'data': {'task_id': 'v'}})
                encoded = json.dumps(reply).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, *args):
                pass

        provider = ThreadingHTTPServer(('127.0.0.1', 0), Provider)
        Thread(target=provider.serve_forever, daemon=True).start()
        self.addCleanup(provider.server_close)
        self.addCleanup(provider.shutdown)
        file = app.MEDIA_DIR / ('media-' + 'c' * 32 + '.webm')
        raw = bytes.fromhex('1a45dfa3') + b'webm V_VP9' + bytes(range(128))
        file.write_bytes(raw)
        local = '/media/' + file.name
        entry = {'id': 'fixture', 'model': 'custom-video', 'type': 'video', 'enabled': True,
                 'baseUrl': f'http://127.0.0.1:{provider.server_port}/v1', 'apiKey': 'fixture',
                 'protocol': 'openai', 'referenceInputModes': ['file-upload'],
                 'fileUploadPath': '/v1/files/upload', 'fileUploadMediaKinds': ['video']}
        incoming = {'generationSettings': {'modelId': 'fixture', 'referenceMode': 'mixed2video'},
                    'sourceVideos': [local], 'prompt': '使用视频 1'}
        schema = {'video_url': {'name': 'video_url', 'type': 'upload'}}
        with patch.object(app, 'visible_ai_models', return_value=[entry]), \
                patch.object(app, 'read_ai_models', return_value=[entry]), \
                patch.object(app, 'media_model_schema', return_value=schema), \
                patch.object(app, 'validate_new_media'), \
                patch.object(app.video_reference_store, 'configured', return_value=False), \
                patch.object(app.video_reference_store, 'can_use_original', return_value=False), \
                patch.object(app.video_reference_store, 'publish') as private_upload:
            for profile, upload_path in [('', '/custom/upload'), ('media-generate', '')]:
                with self.subTest(profile=profile, upload_path=upload_path):
                    entry.update(requestProfile=profile, fileUploadPath=upload_path)
                    requests.clear()
                    job, error = app.create_video_job(dict(app.LOCAL_CONTEXT), incoming)
                    self.assertIsNone(error, error)
                    self.assertEqual(job['sourceVideos'], [local])
                    self.assertEqual(len(requests), 2)
                    path, content_type, body = requests[0]
                    self.assertEqual(path, '/v1' + upload_path if upload_path else '/v1/files/upload')
                    message = BytesParser(policy=policy.default).parsebytes(
                        b'Content-Type: ' + content_type.encode() + b'\r\n\r\n' + body)
                    files = [part for part in message.iter_parts() if part.get_filename()]
                    self.assertEqual(len(files), 1)
                    self.assertEqual(files[0].get_param('name', header='Content-Disposition'), 'file')
                    self.assertEqual(files[0].get_content_type(), 'video/webm')
                    self.assertEqual(files[0].get_payload(decode=True), raw)
                    generation = json.loads(requests[1][2])
                    self.assertEqual(generation.get('params', generation)['video_url'], link)

            requests.clear()
            upload_reply['data'] = {'id': 'file-id-only'}
            job, error = app.create_video_job(dict(app.LOCAL_CONTEXT), incoming)
            self.assertIsNone(job)
            self.assertRegex(error['message'], '文件标识|文件 ID|访问地址')
            self.assertEqual([path for path, _, _ in requests], ['/v1/files/upload'])

            for modes, kinds in [(['file-upload'], ['image']), (['data-url'], ['video'])]:
                with self.subTest(modes=modes, kinds=kinds):
                    requests.clear()
                    entry.update(fileUploadPath='/custom/upload', referenceInputModes=modes, fileUploadMediaKinds=kinds)
                    job, error = app.create_video_job(dict(app.LOCAL_CONTEXT), incoming)
                    self.assertIsNone(job)
                    self.assertEqual(error['error'], 'invalid_reference')
                    self.assertEqual(requests, [])
            private_upload.assert_not_called()

    def test_depth_original_reuse_requires_matching_owner_and_fresh_link(self):
        url = '/media/depth.mp4'
        job = {'userId': 'alice', 'sourceVideos': [url]}
        entry = {'id': 'test', 'requestProfile': 'async-video-task'}
        original = 'https://upstream.invalid/depth.mp4'
        row = {'userId': 'alice', 'videoUrl': url, 'depthOriginalUrl': original, 'depthExpiresAt': 100000}
        with patch.dict(os.environ, CF_VIDEO_HEVC_MODEL_IDS='test'), \
                patch.object(self.app.time, 'time', return_value=100), \
                patch.object(self.app, 'index_jobs', return_value={'x': row}), \
                patch.object(self.app, 'resolve_media_file', return_value=Path('owned.mp4')), \
                patch.object(self.app.video_reference_store, 'publish', return_value='signed') as upload:
            self.assertEqual(self.app.deliver_video_sources(entry, job), [original])
            upload.assert_not_called()
            row['userId'] = 'bob'
            self.assertEqual(self.app.deliver_video_sources(entry, job), ['signed'])
            row.update(userId='alice', depthExpiresAt=80)
            self.assertEqual(self.app.deliver_video_sources(entry, job), ['signed'])

    def params(self, model, reference, *, options=None, images=(), videos=(), audios=()):
        fields = {field['name']: field for field in self.catalog[model]['params']}
        entry = {'id': 'newapi-lk888-test', 'model': model}
        rows = [{'key': name, 'field': name, 'default': (field.get('options') or [{}])[0].get('value')}
                for name, field in fields.items() if name != 'prompt']
        job = {'prompt': 'Test shot', 'generationSettings': {'referenceMode': reference, 'modelOptions': options or {}},
               'referenceImages': list(images), 'sourceVideos': list(videos), 'sourceAudios': list(audios)}
        with patch.object(self.app, 'spec_rows_for_entry', return_value=rows):
            return self.app.build_media_video_params(entry, job, fields)

    def test_frame_order_and_reference_array_use_the_declared_slots(self):
        photos = ['https://example.org/a.png', 'https://example.org/b.png']
        params = self.params('seedance-2.5-guanfang', 'frames2video', images=photos)
        self.assertEqual(params['mode'], 'shouweizhen')
        self.assertEqual(params['images'], photos)
        self.assertNotIn('image_url', params)
        params = self.params('seedance-2.5-guanfang', 'image2video', images=photos)
        self.assertEqual(params['mode'], 'cankaosheng')
        self.assertEqual(params['image_url'], photos)
        self.assertNotIn('images', params)
        self.assertNotIn('_quan_neng_mode', params)

    def test_explicit_clip_length_passes_to_the_native_field_without_catalog_snapping(self):
        app = self.app
        for field, field_type in [('duration', 'select'), ('audio_duration', 'number')]:
            schema = {field: {'name': field, 'type': field_type, 'options': [{'value': '5'}, {'value': '10'}]}}
            rows = [{'key': 'duration', 'field': field, 'default': '5'}]
            doc = {'params': list(schema.values()), 'channel_constraints': [{'supported_options': {field: ['5', '10']}}]}
            contract = {'durationOptions': [5, 10], 'maxByResolution': {'720p': 10}}
            entry = {'model': 'test'}
            with patch.object(app, 'upstream_contract', return_value=doc), patch.object(app, 'effective_provider_contract', return_value=contract), patch.object(app, 'spec_rows_for_entry', return_value=rows):
                for seconds in range(4, 31):
                    job = {'generationSettings': {'duration': f'{seconds} 秒', 'resolution': '720p'}}
                    app.validate_generation_contract(entry, 'video', job)
                    self.assertEqual(app.build_media_video_params(entry, job, schema)[field],
                                     seconds if field_type == 'number' else str(seconds))
                    for profile in ['zhongheng-video', 'sanyuan-video']:
                        path, body = app.provider_video_payload({**entry, 'requestProfile': profile}, job)
                        self.assertEqual(body['duration'], seconds)
                for invalid in ['3 秒', '31 秒', '5.5', 'invalid']:
                    with self.assertRaisesRegex(ValueError, '4 至 30'):
                        app.validate_generation_contract(entry, 'video', {'generationSettings': {'duration': invalid}})

    def test_source_driven_model_keeps_its_native_duration(self):
        app = self.app
        definition = {'name': 'video_url', 'type': 'upload'}
        job = {'generationSettings': {'duration': '21 秒'}}
        with patch.object(app, 'upstream_contract', return_value={'params': [definition]}), patch.object(app, 'spec_rows_for_entry', return_value=[]):
            app.validate_generation_contract({'model': 'enhance'}, 'video', job)
            self.assertNotIn('duration', job['generationSettings'])
            self.assertNotIn('duration', app.build_media_video_params({'model':'enhance'}, job, {'video_url':definition}))

    def test_wan_mixed_references_preserve_every_item_in_order(self):
        photos, videos, sounds = [[f'https://example.org/{kind}/{i}' for i in range(n)]
                                 for kind, n in [('image', 10), ('video', 5), ('audio', 5)]]
        params = self.params('wan3.0', 'mixed2video', images=photos, videos=videos, audios=sounds)
        self.assertEqual([params['image_url'], params['video_url'], params['audio_url']], [photos, videos, sounds])
        self.assertNotIn('images', params)

    def test_video_enhance_accepts_empty_prompt_with_source(self):
        app = self.app
        entry = {'id':'newapi-lk888-test', 'model':'video-enhance', 'type':'video',
                 'baseUrl':'https://example.org', 'apiKey':'test', 'enabled':True}
        submit_result = ({'providerJobId':'offline','submittedAt':app.now()}, None)
        with patch.object(app, 'visible_ai_models', return_value=[entry]), patch.object(app, 'call_video_submit', return_value=submit_result) as submit:
            job, failure = app.create_video_job(dict(app.LOCAL_CONTEXT), {'modelId':entry['id'],
                'prompt':'', 'sourceVideos':['https://example.org/input.mp4']})
            self.assertIsNone(failure, failure)
            self.assertEqual(job['prompt'], '')
            self.assertEqual(submit.call_args.args[1]['sourceVideos'], ['https://example.org/input.mp4'])

    def test_mixed_media_and_edit_subtype_reach_upstream(self):
        images = [f'https://example.org/{i}.png' for i in range(30)]
        params = self.params('seedance-2.5-guanfang', 'videoEdit2video', options={'web_search': 'true'},
                             videos=['https://example.org/v.mp4'], audios=['https://example.org/a.mp3'], images=images)
        self.assertEqual(params['image_url'], images)
        self.assertEqual(params['mode'], 'cankaosheng')
        self.assertEqual(params['_quan_neng_mode'], 'edit')
        self.assertEqual(params['video_url'], 'https://example.org/v.mp4')
        self.assertEqual(params['audio_url'], 'https://example.org/a.mp3')
        self.assertEqual(params['web_search'], 'true')

    def test_reversed_mentions_keep_attachment_order_at_media_endpoint(self):
        app = self.app
        received = []

        class Receiver(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                received.append((self.path, body))
                reply = b'{"code":200,"data":{"task_id":"fixture-video"}}'
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

            def log_message(self, *args):
                pass

        provider = ThreadingHTTPServer(('127.0.0.1', 0), Receiver)
        Thread(target=provider.serve_forever, daemon=True).start()
        self.addCleanup(provider.server_close)
        self.addCleanup(provider.shutdown)
        model = 'seedance-2.5-guanfang'
        entry = {'id':'selected', 'model':model, 'type':'video', 'enabled':True, 'requestProfile':'media-generate',
                 'apiKey':'fixture', 'baseUrl':f'http://127.0.0.1:{provider.server_port}'}
        photos = ['https://media.invalid/alpha.png', 'https://media.invalid/beta.png']
        text = '使用图片 2的人物和图片 1的服装'
        request = {'generationSettings':{'modelId':'selected', 'referenceMode':'image2video', 'duration':5,
                                         'resolution':'720p', 'modelOptions':{'resolution':'720p'}},
                   'referenceImages':photos, 'boundMediaSlots':{'image':2}, 'prompt':text}
        schema = {p['name']:p for p in self.catalog[model]['params']}
        with patch.object(app, 'visible_ai_models', return_value=[entry]), patch.object(app, 'read_ai_models', return_value=[entry]), \
                patch.object(app, 'media_model_schema', return_value=schema):
            job, error = app.create_video_job(dict(app.LOCAL_CONTEXT), request)
            self.assertIsNone(error, error)
            self.assertEqual(job['boundMediaSlots'], {'image':2})
            self.assertEqual(len(received), 1)
            path, body = received[0]
            self.assertEqual(path, '/v1/media/generate')
            self.assertEqual(body['prompt'], text)
            self.assertEqual(body['params']['image_url'], photos)
            # A singular field must carry the full list when multiple images were mentioned.
            schema.clear()
            schema['input_image'] = {'name':'input_image', 'type':'upload'}
            job, error = app.create_video_job(dict(app.LOCAL_CONTEXT), request)
            self.assertIsNone(error)
            self.assertEqual(received[1][1]['params']['input_image'], photos)

    def test_manual_edit_uses_exact_model_and_all_declared_inputs(self):
        app = self.app
        entry = {'id':'selected', 'model':'custom-upstream', 'type':'video', 'enabled':True,
                 'protocol':'openai', 'apiKey':'fixture', 'baseUrl':'https://provider.invalid'}
        video = 'https://media.invalid/shot.mp4'
        photos = [f'https://media.invalid/{i}.png' for i in range(3)]
        request = {'generationSettings':{'modelId':entry['id'], 'referenceMode':'mixed2video', 'elementEditMode':'motion'},
                   'referenceImages':photos, 'sourceVideos':[video], 'prompt':'transfer'}
        schema = {k:{'name':k, 'type':'upload'} for k in ('reference_images','reference_videos')}
        with patch.object(app, 'visible_ai_models', return_value=[entry]), \
                patch.object(app, 'media_model_schema', return_value=schema), \
                patch.object(app, 'request_json_candidates', return_value=({'id':'upstream-test'},'https://provider.invalid/v1/videos',None)) as http:
            job, error = app.create_video_job(dict(app.LOCAL_CONTEXT),request)
            self.assertIsNone(error, error)
            self.assertEqual(job['generationSettings']['elementEditMode'], 'motion')
            body = http.call_args.args[1]
            self.assertEqual([body['model'],body['reference_images'],body['reference_videos']], [entry['model'],photos,[video]])
            self.assertNotIn('input_reference',body)
            http.reset_mock()
            schema.clear()
            job, error = app.create_video_job(dict(app.LOCAL_CONTEXT),request)
            self.assertIsNone(error)
            self.assertEqual(http.call_args.args[1]['images'], photos)
            request['referenceImages'] = photos[:1]
            job, error = app.create_video_job(dict(app.LOCAL_CONTEXT),request)
            self.assertIsNone(error, error)
            body = http.call_args.args[1]
            self.assertEqual([body['model'],body['input_reference'],body['video_url']], [entry['model'],photos[0],video])

    def test_missing_specs_forward_ordered_mixed_references_on_both_video_routes(self):
        app = self.app
        entry = {'model':'custom-video', 'protocol':'openai', 'authMode':'none', 'baseUrl':'https://provider.invalid'}
        job = {'generationSettings':{'referenceMode':'mixed2video'}, 'prompt':'两段文本参考',
               'referenceImages':[f'https://example.org/{i}.png' for i in range(12)],
               'sourceVideos':[f'https://example.org/{i}.mp4' for i in range(4)],
               'sourceAudios':[f'https://example.org/{i}.wav' for i in range(6)],
               'boundMediaSlots':{'image':12,'video':4,'audio':6}}
        for profile in ('async-video-task','media-generate'):
            model = {**entry, 'requestProfile':profile}
            self.assertEqual(app.video_reference_limits(model), {})
            result = {'code':200,'data':{'task_id':'ok'}} if profile == 'media-generate' else {'id':'ok'}
            with self.subTest(profile=profile), patch.object(app, 'media_model_schema', return_value={}), \
                    patch.object(app, 'request_json_candidates', return_value=(result,'mock',None)) as post:
                app.validate_generation_contract(model,'video',job,strict=True)
                _, error = app.call_video_submit(model,job)
                self.assertIsNone(error)
                post.assert_called_once()
                body = post.call_args.args[1]
                params = body['params'] if profile == 'media-generate' else body
                for key, field in [('images','referenceImages'),('video_url','sourceVideos'),('audio_url','sourceAudios')]:
                    self.assertEqual(params[key], job[field])

    def test_reference_limits_are_decided_by_service_and_error_is_preserved(self):
        app = self.app
        entry = {'id':'selected', 'model':'enhance', 'requestProfile':'media-generate'}
        job = {'generationSettings':{'elementEditMode':'replace'}, 'referenceImages':['https://media.invalid/a.png'],
               'sourceVideos':['https://media.invalid/v.mp4']}
        schema = {'video_url':{'name':'video_url','type':'upload'}}
        job.update(prompt='场景', referenceImages=[f'https://example.org/{n}.png' for n in range(32)],
                   sourceVideos=[f'https://example.org/{n}.mp4' for n in range(5)],
                   sourceAudios=[f'https://example.org/{n}.mp3' for n in range(7)])
        schema['video_url']['max_count'] = 1
        rejection = {'code':400, 'msg':'上游仅接受四段视频，本次提交五段'}
        with patch.object(app, 'media_model_schema', return_value=schema), patch.object(
                app, 'request_json_candidates', return_value=(rejection, 'mock', None)) as http:
            result, error = app.submit_video_media_generate(entry,job)
            self.assertIsNone(result)
            self.assertIn(rejection['msg'],error)
            http.assert_called_once()
            params = http.call_args.args[1]['params']
            for field, name in [('images','referenceImages'),('video_url','sourceVideos'),('audio_url','sourceAudios')]:
                self.assertEqual(params[field],job[name])

    def test_manual_edit_validates_input_lists_and_local_delivery(self):
        app = self.app
        entry = {'id':'selected', 'model':'custom', 'type':'video', 'protocol':'openai', 'enabled':True,
                 'apiKey':'fixture', 'baseUrl':'https://provider.invalid'}
        video = 'https://media.invalid/v.mp4'
        image = 'https://media.invalid/i.png'
        base = {'generationSettings':{'modelId':'selected','elementEditMode':'replace'}, 'prompt':'edit'}
        with patch.object(app, 'visible_ai_models', return_value=[entry]), \
                patch.object(app.video_reference_store, 'configured', return_value=False), \
                patch.object(app.video_reference_store, 'can_use_original', return_value=False), \
                patch.object(app, 'call_video_submit') as submit:
            for videos, images in [(42,[image]), ([video],image)]:
                job, error = app.create_video_job(dict(app.LOCAL_CONTEXT), {**base,'sourceVideos':videos,'referenceImages':images})
                self.assertEqual(error['status'],400)
                self.assertEqual(error['error'],'invalid_reference')
            job, error = app.create_video_job(dict(app.LOCAL_CONTEXT), {**base,'sourceVideos':['/media/local.mp4'],'referenceImages':[image]})
            self.assertIn('HTTPS', error['message'])
            self.assertIn('视频上传接口', error['message'])
            submit.assert_not_called()

    def test_quality_mode_is_distinct_from_reference_mode(self):
        params = self.params('kling-avatar-image2video', 'mixed2video', options={'mode': 'pro'},
                             images=['https://example.org/i.png'], audios=['https://example.org/a.wav'])
        self.assertEqual(params['mode'], 'pro')
        self.assertEqual(params['image'], 'https://example.org/i.png')
        self.assertEqual(params['sound_file'], 'https://example.org/a.wav')

    def test_inactive_ratio_from_registry_is_not_sent_for_first_frame(self):
        params = self.params('viduq4-preview', 'singleImage2video', images=['https://example.org/open.png'])
        self.assertEqual(params['mode'], 'shouweizhen')
        self.assertNotIn('aspect_ratio', params)
        self.assertNotIn('image_url', params)

    def test_zhongheng_uploads_authorized_local_video_before_generation(self):
        media_id = 'media-' + 'a' * 32 + '.webm'
        file = self.app.MEDIA_DIR / media_id
        raw = b'\x1aE\xdf\xa3' + b'webm' + b'V_VP9' + bytes(128)
        file.write_bytes(raw)
        url = '/media/' + media_id
        entry = {'requestProfile': 'zhongheng-video', 'model': 'studio-test',
                 'providerContract': {'max_video': 1}, 'baseUrl': 'https://supplier.invalid'}
        with patch.object(self.app, 'validate_new_media') as check:
            sources = self.app.video_job_sources(entry, 'owner', [url])
            check.assert_called_once_with('owner', url)
            response = (200, {'success': True, 'data': [{'url': 'https://cdn.invalid/shot.webm'}]}, None)
            with patch.object(self.app, 'http_body_request', return_value=response) as upload:
                _, outgoing = self.app.provider_video_payload(entry, {'sourceVideos': sources})
            self.assertTrue(upload.call_args.args[0].endswith('/v1/media'))
            self.assertIn(raw, upload.call_args.args[1])
            self.assertEqual(outgoing['reference_videos'], ['https://cdn.invalid/shot.webm'])
            with self.assertRaisesRegex(ValueError, 'HTTP'):
                self.app.video_job_sources({'requestProfile': 'media-generate'}, 'owner', [url])
            file.write_bytes(b'not a video')
            with self.assertRaises(ValueError):
                self.app.video_job_sources(entry, 'owner', [url])
            with file.open('wb') as out:
                out.truncate(25 * 1024 * 1024 + 1)
            with self.assertRaisesRegex(ValueError, '25 MB'):
                self.app.video_job_sources(entry, 'owner', [url])
        with patch.object(self.app, 'validate_new_media', side_effect=self.app.StorageError('没有访问权限', 403)):
            with self.assertRaises(self.app.StorageError):
                self.app.video_job_sources(entry, 'other', [url])


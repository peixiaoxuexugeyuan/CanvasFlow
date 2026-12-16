import io
import importlib.util
import math
import os
import struct
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import uuid
import wave

import video_dubbing as dub
from shot_breakdown import media_command, probe
from video_prompt import _media_binary

ROOT = Path(__file__).resolve().parents[1]


class DubbingTests(unittest.TestCase):
    def test_per_user_preferences_resolve_dedicated_and_existing_credentials(self):
        import seed_video_dubbing as seed
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, CANVASFLOW_DATA_DIR=temp):
            spec = importlib.util.spec_from_file_location('dubbing_settings_server', ROOT / 'server.py')
            app = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(app)
            legacy = dict(model=seed.MODEL, type='tts', baseUrl=seed.BASE_URL, apiKey='legacy-fixture', enabled=True)
            handler = Mock()
            handler.authenticated_user.return_value = {'id':'owner'}
            handler.send_json.side_effect = lambda data, status=200: (status, data)
            def settings(body=None):
                handler.read_json.return_value = body
                return app.Handler.video_dubbing_settings_api(handler, 'GET' if body is None else 'POST')

            with patch.object(app, 'visible_ai_models', return_value=[legacy]):
                status, before = settings()
                self.assertEqual((status, before['provider'], before['activeProvider']), (200, 'auto', 'seed-audio'))
                self.assertEqual(before['providers']['seed-audio'], dict(configured=True, inherited=True, hasKey=False))
                self.assertEqual(app.video_dubbing_model('owner'), legacy)
                self.assertEqual(settings(dict(provider='elevenlabs'))[1]['activeProvider'], '')
                self.assertIsNone(app.video_dubbing_model('owner'))
                status, saved = settings(dict(credentials={'elevenlabs':{'apiKey':'private-fixture'},
                                                          'seed-audio':{'apiKey':'seed-fixture'}}))
                self.assertEqual((status, saved['activeProvider']), (200, 'elevenlabs'))
                self.assertEqual(saved['providers']['elevenlabs'], dict(configured=True, inherited=False, hasKey=True))
                self.assertEqual(saved['providers']['seed-audio'], dict(configured=True, inherited=True, hasKey=True))
                self.assertNotIn('fixture', repr(saved))
                self.assertEqual(settings()[1], saved)
                entry = app.video_dubbing_model('owner')
                self.assertEqual(app.video_dubbing_provider(entry), 'elevenlabs')
                self.assertEqual(app.eleven_headers(entry)['xi-api-key'], 'private-fixture')
                self.assertEqual(app.video_dubbing_model('other'), legacy)
                self.assertEqual(settings(dict(provider='auto'))[1]['activeProvider'], 'seed-audio')
                self.assertEqual(app.auth_headers(app.video_dubbing_model('owner'))['Authorization'], 'Bearer seed-fixture')
                settings(dict(credentials={'seed-audio':{'apiKey':'replacement-fixture'}}))
                for invalid in ({'apiKey':'', 'clear':True}, {'apiKey':'spaces invalid'}, {'clear':False}):
                    status, _ = settings(dict(provider='elevenlabs', credentials={'seed-audio':{'clear':True}, 'elevenlabs':invalid}))
                    self.assertEqual(status, 400)
                    self.assertEqual(app.video_dubbing_model('owner')['apiKey'], 'replacement-fixture')
                self.assertEqual(settings(dict(provider='other'))[0], 400)
                self.assertEqual(settings(dict(credentials={'unknown':{'apiKey':'fixture'}}))[0], 400)
                path = Path(temp, 'dubbing-credentials.json')
                if os.name == 'nt':
                    self.assertNotIn('fixture', path.read_text(encoding='utf-8'))
                else:
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                cleared = settings(dict(credentials={'seed-audio':{'clear':True}, 'elevenlabs':{'clear':True}}))[1]
                self.assertEqual(cleared, before)
                self.assertEqual(app.video_dubbing_model('owner'), legacy)
                self.assertEqual(app.read_file(path, []), [])
                handler.authenticated_user.return_value = None
                self.assertEqual(settings()[0], 401)

    def test_configured_model_job_binding_validation_and_update_gate(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, CANVASFLOW_DATA_DIR=temp):
            spec = importlib.util.spec_from_file_location('dubbing_test_server',ROOT/'server.py')
            app = importlib.util.module_from_spec(spec)
            with patch.dict(sys.modules,{app.__name__:app}):
                spec.loader.exec_module(app)
                job = str(uuid.uuid4())
                marked = dict(id='out',type='output',dubbingJobId=job,dubbingLanguage='pt-BR')
                for kind, code, req_id, accepted in [('output','pt-BR',job,True),('model','pt-BR',job,False),
                                                      ('output','XX',job,False),('output','en','bad',False)]:
                    clean = app.clean_graph({'nodes':[dict(marked,type=kind,dubbingLanguage=code,dubbingJobId=req_id)]})[0][0]
                    self.assertEqual('dubbingJobId' in clean,accepted)
                    self.assertEqual('dubbingLanguage' in clean,accepted)
                model = app.normalize_ai_model(dict(name='翻配',model=dub.MODEL,type='tts',provider='Test',
                                               baseUrl='https://api.elevenlabs.io/v1',apiKey='fixture',enabled=True))
                app.write_ai_models([model])
                self.assertTrue(app.video_dubbing_model('user'))
                self.assertFalse(app.model_has_usage(model,'tts'))
                self.assertFalse(app.audio_workflow_capabilities(model)['modes'])
                with patch.object(app,'http_json_request',return_value=(200,{'projects':[]},None)) as query:
                    self.assertTrue(app.probe_models_endpoint(model)[0])
                    self.assertEqual(query.call_args.args,(dub.API+'?page_size=1',))
                    self.assertEqual(query.call_args.kwargs['headers'].get('xi-api-key'),'fixture')
                import seed_video_dubbing as seed
                ark = dict(model, model=seed.MODEL, baseUrl='https://ark.cn-beijing.volces.com/api/v3')
                with patch.object(app,'visible_ai_models',return_value=[model,ark]):
                    self.assertEqual(app.video_dubbing_model('user'),ark)
                    self.assertFalse(app.model_has_usage(ark,'audio'))
                    self.assertFalse(app.audio_workflow_capabilities(ark)['modes'])
                with patch.object(app,'visible_ai_models',return_value=[dict(ark,apiKey=''),model]):
                    self.assertEqual(app.video_dubbing_model('user'),model)
                with patch.object(app,'http_json_request',return_value=(200,{'data':[{'id':seed.MODEL}]},None)) as query:
                    self.assertTrue(app.probe_models_endpoint(ark)[0])
                    self.assertEqual(query.call_args.args, ('https://ark.cn-beijing.volces.com/api/v3/models',))
                    self.assertEqual(query.call_args.kwargs['headers']['Authorization'],'Bearer fixture')
                with patch.object(app,'http_json_request',return_value=(200,{'data':[{'id':'other'}]},None)):
                    self.assertFalse(app.probe_models_endpoint(ark)[0])
                handler = Mock()
                handler.workspace_scope.return_value = ('work',{'work'})
                handler.request_workspace_id.return_value = 'work'
                handler.send_json.side_effect = lambda data,status=200: (status,data)
                source = dict(id='v',type='model',videoUrl='/media/test.mp4')
                handler.find_project.return_value = dict(id='proj',ownerId='user',workspaceId='work',nodes=[source])
                payload = dict(projectId='proj',requestId=job,videoUrl=source['videoUrl'],sourceId='v',languages=['en'])
                def route(path='',body=payload,user='user'):
                    return app.Handler.video_dubbing_request(handler,'/api/ai/video-dubbing'+path,{'id':user},body)
                capability = route('/capabilities',{})[1]
                self.assertTrue(capability['available'])
                self.assertEqual(capability['provider'],'elevenlabs')
                self.assertFalse(capability['supportsGlossaries'])
                self.assertEqual(route(body=dict(payload, glossaries={'en':[{'source':'方舟','target':'Ark'}]}))[0],400)
                self.assertSetEqual(set(capability['languages']),dub.LANGUAGES)
                app.video_dubbing_configuration('user', dict(provider='seed-audio'))
                self.assertFalse(route('/capabilities',{})[1]['available'])
                self.assertEqual(route()[1]['message'], dub.CONFIG_HINT)
                app.video_dubbing_configuration('user', dict(credentials={'seed-audio':{'apiKey':'dispatch-fixture'}}))
                self.assertEqual(route('/capabilities',{})[1]['provider'], 'seed-audio')
                self.assertTrue(route('/capabilities',{})[1]['supportsGlossaries'])
                self.assertEqual(route(user='other')[0],404)
                self.assertEqual(route(body=dict(payload,videoUrl='/media/other.mp4'))[0],409)
                app.desktop_image_update_gate('reserve')
                self.assertEqual(route()[0],409)
                app.desktop_image_update_gate('release')
                started, release = threading.Event(),threading.Event()
                def wait_for_result(api, owner, spec, entry, ledger, key, record):
                    started.set()
                    release.wait(3)
                    ledger.save(key,dict(record,status='succeeded'))
                with patch.object(dub,'worker',side_effect=wait_for_result) as worker:
                    try:
                        self.assertEqual(route()[0],202)
                        self.assertTrue(started.wait(1))
                        self.assertEqual(route()[0],200)
                        self.assertEqual(route('/status',dict(projectId='proj',jobId=job))[1]['status'],'running')
                        self.assertTrue(app.desktop_image_update_gate('reserve')['busy'])
                        worker.assert_called_once()
                        submitted = worker.call_args.args[3]
                        self.assertEqual((app.video_dubbing_provider(submitted), submitted['apiKey']), ('seed-audio','dispatch-fixture'))
                    finally:
                        release.set()
                        for thread in threading.enumerate():
                            if thread.name=='canvasflow-video-dubbing':
                                thread.join(3)
                    self.assertFalse(app.desktop_image_update_gate('status')['busy'])
                    self.assertEqual(route()[1]['status'],'succeeded')

    def test_languages_and_local_url_identity(self):
        spec = dict(sourceId='v', videoUrl='/media/clip.mp4?signature=old', languages=['zh','en'])
        self.assertEqual(dub.parameters(spec)['languages'],['zh','en'])
        for lang in 'zh en ja ko es-MX es-ES de fr pt-BR pt-PT th id vi ms ar fil it ru nl pl tr sv fi da no cs hu el ro hi'.split():
            self.assertEqual(dub.parameters(dict(spec,languages=[lang]))['languages'], [lang])
        self.assertEqual(dub.fingerprint(spec),dub.fingerprint(dict(spec,videoUrl='/media/clip.mp4?signature=new')))
        for invalid in ([], ['zh']*2, ['zh']*9, ['en-US/other'], [True]):
            with self.assertRaises(ValueError):
                dub.parameters(dict(spec,languages=invalid))

    def test_glossaries_are_language_scoped_and_part_of_the_claim(self):
        spec = dict(sourceId='v', videoUrl='/media/v.mp4', languages=['en','ja'])
        pair = {'source':'方舟', 'target':' Ark '}
        saved = dub.parameters(dict(spec, glossaries={'en':[pair], 'ja':[]}))
        self.assertEqual(saved['glossaries'], {'en':[{'source':'方舟','target':'Ark'}]})
        self.assertNotEqual(dub.fingerprint(saved), dub.fingerprint(spec))
        self.assertEqual(dub.parameters(dict(spec, glossaries={'en':[]})), spec)
        for value in (None, [], {'de':[pair]}, {'en':[pair]*21}, {'en':['word']},
                      {'en':[dict(pair, target='  ')]}, {'en':[dict(pair, source='甲'*51)]},
                      {'en':[dict(pair, target='one two three four five six')]}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                dub.parameters(dict(spec, glossaries=value))

    def test_durable_claim_rejects_changed_input_and_preserves_partial_outputs(self):
        key = ('user','work','project',str(uuid.uuid4()))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'jobs.sqlite3'
            ledger = dub.Jobs(path,'first')
            job = ledger.claim(key,'same')
            self.assertIsNone(ledger.claim(key,'same'))
            with self.assertRaises(ValueError):
                ledger.get(key,'changed')
            job['results'].append({'language':'en','url':'/media/one.mp4'})
            ledger.save(key,job)
            restarted = dub.Jobs(path,'second')
            self.assertEqual(restarted.get(key)['status'],'partial')
            self.assertEqual(restarted.get(key)['results'],job['results'])
            self.assertIsNone(restarted.get(('other',*key[1:])))
            ledger.save(key,dict(job,status='succeeded'))
            self.assertEqual(restarted.get(key)['status'],'partial')

    def test_slow_target_does_not_block_other_languages(self):
        replies = [(429,{},'busy'), (200,{'status':'completed','outputs':{'lossless_audio':'https://cdn.example/fr'}},None),
                   (200,{'status':'failed'},None)]
        api = SimpleNamespace(http_json_request=Mock(side_effect=replies))
        with patch.object(dub.time,'sleep'):
            results = list(dub.language_outputs(api,{'en':'test/en','fr':'test/fr'},{}))
        self.assertEqual(results[0],('fr','https://cdn.example/fr',None))
        self.assertEqual(results[1][0],'en')
        self.assertIsNotNone(results[1][2])

    def test_worker_rejects_missing_audio_before_contacting_provider(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'silent.mp4'
            media_command([_media_binary(ROOT,'ffmpeg'),'-nostdin','-v','error','-f','lavfi','-i',
                           'color=c=black:s=48x32:r=4','-t','1','-c:v','libx264',str(path)])
            api = SimpleNamespace(ROOT=ROOT,MEDIA_FETCH_MAX_BYTES=200000,StorageError=RuntimeError,
                                  validate_new_media=Mock(), resolve_media_file=lambda _:path,open_media_url=Mock())
            ledger = Mock()
            record = dict(results=[],errors=[],status='running')
            with patch.object(dub,'run') as submit:
                dub.worker(api,'me',{'videoUrl':'/media/silent.mp4'}, {}, ledger, ('key',),record)
                submit.assert_not_called()
            self.assertEqual(record['status'],'failed')
            self.assertIn('没有音轨',record['message'])
            ledger.save.assert_called_once()

    def test_native_transport_and_local_mux(self):
        try:
            ffmpeg = _media_binary(ROOT,'ffmpeg')
        except ValueError:
            self.skipTest('FFmpeg unavailable')
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            source = folder/'source.mp4'
            media_command([ffmpeg,'-nostdin','-v','error','-f','lavfi','-i','color=c=red:s=96x64:r=10',
                           '-f','lavfi','-i','sine=frequency=180:duration=1','-t','1','-c:v','libx264','-c:a','aac',str(source)])
            outputs, targets, uploads = {}, [], []

            def submit(url, body, headers, timeout):
                body = b''.join(body)
                self.assertEqual(len(body),int(headers['Content-Length']))
                self.assertEqual(url,dub.API)
                self.assertIn(b'name="file"; filename="source.mp3"',body)
                self.assertIn(b'dubbing_v2',body)
                self.assertNotIn(b'ftyp',body[:180])
                uploads.append(1)
                return 201,{'project_id':'proj_test'},None

            def query(url, payload=None, headers=None, timeout=None):
                if payload:
                    lang = payload['target_language']
                    targets.append(lang)
                    return (400,{},'该目标语言失败') if lang == 'ko' else (201,{'language_id':'lang_'+lang},None)
                lang = url.split('_')[-1]
                return 200,{'status':'completed','outputs':{'lossless_audio':'https://cdn.example/'+lang}},None

            def get_audio(req,timeout):
                self.assertNotIn('Xi-api-key',req.headers)
                tone_hz = 400 if req.full_url.endswith('/en') else 800
                buf = io.BytesIO()
                with wave.open(buf,'wb') as track:
                    track.setparams((1,2,16000,0,'NONE','NONE'))
                    track.writeframes(b''.join(struct.pack('<h',int(13000*math.sin(tone_hz*2*math.pi*i/16000))) for i in range(16000)))
                raw = buf.getvalue()
                response = io.BytesIO(raw)
                response.headers = {'Content-Length': str(len(raw))}
                return response

            def save(raw,mime,name,owner_id):
                self.assertEqual(owner_id,'me')
                self.assertEqual(mime, 'video/mp4' if name.endswith('.mp4') else 'audio/mp4')
                if name == '翻配-ja.mp4':
                    raise ValueError('保存视频失败')
                out = folder/name
                out.write_bytes(raw)
                outputs[name] = out
                return {'url':'/media/'+name}

            api = SimpleNamespace(ROOT=ROOT, MEDIA_MAX_BYTES=20_000_000, MEDIA_FETCH_MAX_BYTES=20_000_000,
                                  eleven_headers=lambda _: {'xi-api-key':'test'}, http_body_request=submit,http_json_request=query,
                                  open_media_url=get_audio,save_media_blob=save, StorageError=RuntimeError)
            record = {'results':[],'errors':[]}
            dub.run(api,{},'me',{'languages':['en','ko','fr','ja']},source,folder,1.0,record,lambda _:None)
            self.assertEqual(uploads,[1])
            self.assertEqual(targets,['en','ko','fr','ja'])
            self.assertEqual(record['status'],'partial')
            self.assertEqual([r['language'] for r in record['results']],['en','fr','ja'])
            self.assertEqual([e['language'] for e in record['errors']],['ko','ja'])
            self.assertNotIn('url',record['results'][-1])
            self.assertTrue(outputs[record['results'][-1]['audioUrl'].split('/')[-1]].exists())
            for r, tone in zip(record['results'],[400,800]):
                video = outputs[r['url'].split('/')[-1]]
                audio = outputs[r['audioUrl'].split('/')[-1]]
                dub.validate_asset_media('audio', path=audio)
                self.assertAlmostEqual(probe(video,ROOT)[0],1,delta=.1)
                for path in (audio,video):
                    samples = media_command([ffmpeg,'-v','error','-i',str(path),'-map','0:a:0','-ac','1','-ar','16000','-f','s16le','pipe:1'])
                    frames = [item[0] for item in struct.iter_unpack('<h',samples)]
                    crossings = sum(a<=0<b for a,b in zip(frames,frames[1:]))
                    self.assertAlmostEqual(crossings,tone,delta=20)


if __name__ == '__main__':
    unittest.main()


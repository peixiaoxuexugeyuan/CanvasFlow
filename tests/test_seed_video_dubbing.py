from io import BytesIO
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import wave

import seed_video_dubbing as seed
import video_dubbing
from shot_breakdown import media_command, probe
from video_prompt import _media_binary


class SeedDubbingTests(unittest.TestCase):
    entry = {'baseUrl':'https://ark.cn-beijing.volces.com/api/v3', 'model':seed.MODEL, 'type':'tts'}

    def test_only_official_configured_audio_model_matches(self):
        self.assertTrue(seed.matches(self.entry))
        self.assertTrue(seed.matches(dict(self.entry, model='seed-audio-1.5')))
        for extra in ({'type':'i2t'}, {'model':'other'}, {'baseUrl':'https://example.org/api/v3'},
                      {'baseUrl':'https://ark.cn-beijing.volces.com:9999'}, {'baseUrl':'https://unconfigured@ark.cn-beijing.volces.com'}):
            self.assertFalse(seed.matches(dict(self.entry, **extra)))

    def test_two_independent_requests_partial_result_and_durable_audio(self):
        calls = []
        def reply(endpoint, body, headers, timeout):
            self.assertEqual(endpoint, seed.API)
            self.assertEqual(body['model'], seed.MODEL)
            self.assertEqual(body['content'], [{'role':'dubbing_video','type':'video_url','video_url':{'url':'https://cdn.example/clip.mp4'}}])
            self.assertEqual(body['include'], ['video_url'])
            language = body['dubbing_config']['target_language']
            if language == 'fr':
                self.assertEqual(body['dubbing_config']['glossaries'], [{'source':'方舟','target':'Arche'}])
            else:
                self.assertNotIn('glossaries', body['dubbing_config'])
            calls.append(language)
            if language == 'pt-BR':
                return 403, {}, 'unavailable'
            return 200, {'content':{'audios':[{'url':'https://results.example/sound'}]}}, None

        sound = BytesIO()
        with wave.open(sound, 'wb') as wav:
            wav.setparams((1, 2, 8000, 0, 'NONE', ''))
            wav.writeframes(b'\x00\x00' * 8000)
        raw = sound.getvalue()
        stream = BytesIO(raw)
        stream.headers = {'Content-Length':str(len(raw))}
        api = SimpleNamespace(http_json_request=reply, auth_headers=Mock(return_value={}), open_media_url=Mock(return_value=stream),
                              MEDIA_MAX_BYTES=50000, MEDIA_FETCH_MAX_BYTES=50000, StorageError=RuntimeError,
                              save_media_blob=Mock(return_value={'url':'/media/fr.wav'}))
        record = {'jobId':'job', 'results':[], 'errors':[]}
        with tempfile.TemporaryDirectory() as directory, patch.object(seed, 'source_url', return_value='https://cdn.example/clip.mp4'):
            folder = Path(directory)
            spec = {'languages':['fr','pt-BR'], 'glossaries':{'fr':[{'source':'方舟','target':'Arche'}]}}
            seed.run(api, self.entry, 'user1', spec, folder/'clip.mp4', folder, 8, record, Mock())
            self.assertEqual(list(folder.iterdir()), [])
        self.assertCountEqual(calls, ['fr','pt-BR'])
        self.assertEqual(record['status'], 'partial')
        self.assertEqual(record['results'], [{'language':'fr','audioUrl':'/media/fr.wav','duration':8}])
        self.assertEqual(record['errors'][0]['language'], 'pt-BR')
        api.save_media_blob.assert_called_once_with(raw, 'audio/wav', '翻配-fr.wav', owner_id='user1')
        self.assertFalse(api.open_media_url.call_args.args[0].has_header('Authorization'))

    def test_signed_local_and_trimmed_sources_published_once_and_before_billing(self):
        info = b'{"streams":[{"width":1280,"height":720,"avg_frame_rate":"30000/1001"}]}'
        with tempfile.TemporaryDirectory() as directory, patch.object(seed, 'media_command', return_value=info), \
                patch.object(seed, '_media_binary', return_value='ffprobe'), patch.object(seed, 'private_url', return_value=False), \
                patch.object(seed.video_reference_store, 'configured', return_value=True) as configured, \
                patch.object(seed.video_reference_store, 'publish', return_value='https://store.example/temp') as publish:
            api = SimpleNamespace(ROOT=Path(directory))
            file = Path(directory) / 'clip.mp4'
            file.write_bytes(b'fixture')
            url = 'https://origin.example/full.mp4'
            self.assertEqual(seed.source_url(api, 'owner', {'videoUrl':url}, file, 8), url)
            publish.assert_not_called()
            for spec in ({'videoUrl':url,'trimEnd':8}, {'videoUrl':'/media/clip.mp4?signature=local'}):
                self.assertEqual(seed.source_url(api, 'owner', spec, file, 8), 'https://store.example/temp')
            self.assertEqual(publish.call_count, 2)
            self.assertTrue(publish.call_args_list[0].kwargs.get('object_name'))
            self.assertEqual(publish.call_args_list[1].kwargs, {})
            configured.return_value = False
            with self.assertRaisesRegex(ValueError, '中转'):
                seed.source_url(api, 'owner', {'videoUrl':url, 'trimStart':1}, file, 8)
            with self.assertRaisesRegex(ValueError, '4–360'):
                seed.source_url(api, 'owner', {'videoUrl':url}, file, 1)

    def test_incomplete_or_wrong_media_is_not_saved(self):
        with tempfile.TemporaryDirectory() as directory:
            for header, content in [('101', b'short'), ('5', b'wrong')]:
                stream = BytesIO(content)
                stream.headers = {'Content-Length':header}
                api = SimpleNamespace(open_media_url=Mock(return_value=stream), MEDIA_MAX_BYTES=500,
                                      MEDIA_FETCH_MAX_BYTES=500, save_media_blob=Mock())
                with self.assertRaises(ValueError):
                    seed.store_output(api, 'https://cdn.example/output', 'video', Path(directory)/'out.mp4', 'user')
                api.save_media_blob.assert_not_called()

    def test_worker_publishes_selected_clip_and_saves_both_media_for_its_owner(self):
        root = Path(__file__).resolve().parents[1]
        ffmpeg = _media_binary(root, 'ffmpeg')
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            original = folder/'original.mp4'
            media_command([ffmpeg, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=black:s=640x360:r=24',
                           '-f', 'lavfi', '-i', 'sine=frequency=330', '-t', '7', '-c:v', 'libx264', '-c:a', 'aac', str(original)])
            audio = folder/'dub.wav'
            media_command([ffmpeg, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'sine=frequency=440', '-t', '5', str(audio)])
            contents = {'audio': audio.read_bytes()}
            def stage(clip, owner, **kwargs):
                seconds, has_audio = probe(clip, root)
                self.assertAlmostEqual(seconds, 5.0, delta=.05)
                self.assertTrue(has_audio)
                self.assertNotEqual(clip, original)
                self.assertEqual(owner, 'owner')
                contents['video'] = clip.read_bytes()
                return 'https://storage.example/trimmed'
            def open_media(req, timeout):
                raw = contents[req.full_url.rsplit('/', 1)[-1]]
                response = BytesIO(raw)
                response.headers = {'Content-Length':str(len(raw))}
                return response
            saved = {}
            def save(raw, mime, name, owner_id):
                self.assertEqual(owner_id, 'owner')
                saved[mime] = raw
                return {'url':'/media/'+name}
            api = SimpleNamespace(ROOT=root, MEDIA_MAX_BYTES=2000000, MEDIA_FETCH_MAX_BYTES=2000000,
                                  StorageError=RuntimeError, validate_new_media=Mock(), resolve_media_file=lambda _:original,
                                  auth_headers=Mock(return_value={}), open_media_url=open_media, save_media_blob=save,
                                  http_json_request=Mock(return_value=(200, {'content': {'video_url':'https://results.example/video',
                                      'audios':[{'url':'https://results.example/audio'}]}}, None)))
            record = {'jobId':'job', 'status':'running', 'results':[], 'errors':[]}
            with patch.object(seed.video_reference_store, 'configured', return_value=True), patch.object(seed.video_reference_store, 'publish', side_effect=stage):
                video_dubbing.worker(api, 'owner', {'videoUrl':'/media/source.mp4','trimStart':1,'trimEnd':6,'languages':['ja']},
                                     self.entry, Mock(), ('key',), record)
            self.assertEqual(record['status'], 'succeeded', record)
            self.assertEqual(record['results'][0]['url'], '/media/翻配-ja.mp4')
            self.assertEqual(record['results'][0]['audioUrl'], '/media/翻配-ja.wav')
            self.assertEqual(saved, {'video/mp4':contents['video'], 'audio/wav':contents['audio']})
            self.assertEqual(api.http_json_request.call_args.args[1]['content'][0]['video_url']['url'], 'https://storage.example/trimmed')

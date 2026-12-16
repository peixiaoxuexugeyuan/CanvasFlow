import base64
import importlib.util
import io
import os
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


class AudioCloneControlsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        with patch.dict(os.environ, CANVASFLOW_DATA_DIR=cls.temp.name):
            spec = importlib.util.spec_from_file_location('audio_clone_server', ROOT / 'server.py')
            cls.app = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.app)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def caps(self, model, *, native=False, profile='', fields=()):
        entry = {'model':model, 'baseUrl':'https://api.minimax.io' if native else 'https://fixture.example',
                 'requestProfile':profile}
        with patch.object(self.app, 'upstream_contract', return_value={'params':[{'name':name} for name in fields]}), \
                patch.object(self.app, 'spec_rows_for_entry', return_value=[]):
            return self.app.audio_workflow_capabilities(entry)

    def test_obsolete_editor_only_id_cannot_generate(self):
        with patch.object(self.app, 'visible_ai_models', return_value=[]):
            _, error = self.app.create_audio_job({'id':'test-user'}, {'modelId':'editor:seed-audio-1.0','text':'test'})
        self.assertEqual(error['error'], 'tts_model_not_found')

    def test_bundled_reference_voices_have_stable_remote_audio_without_storage(self):
        import hashlib
        files = sorted((self.app.PUBLIC_DIR / 'assets/role-studio/voices').glob('*.mp3'))
        self.assertEqual(len(files), len(self.app._ROLE_SAMPLE_HASHES))
        for file in files:
            digest = hashlib.sha256(file.read_bytes()).hexdigest()
            url = self.app.speaker_sample_url('assets/role-studio/voices/' + file.name, 'test-user')
            self.assertEqual(url, f'{self.app._ROLE_SAMPLE_ORIGIN}/{digest}.mp3')
        with self.assertRaises(ValueError):
            self.app.speaker_sample_url('assets/role-studio/voices/../../settings.json', 'test-user')

    def test_speech_resolves_all_local_speakers_as_current_user_in_mention_order(self):
        entry = {'model':'fixture-speech','baseUrl':'https://fixture.example'}
        speakers = [{'id':str(i),'slot':i,'voiceUrl':f'/media/sample-{i}.wav'} for i in range(1, 8)]
        composer = {'mode':'speech', 'speakers':speakers}
        with patch.object(self.app, 'speaker_sample_url', side_effect=lambda path, owner: owner + path):
            prepared = self.app.prepare_audio_composition('workspace-user', entry, {
                'text':'{{Voice 7}} 开场 {{Voice 3}} 接话', 'mode':'speech', 'audioComposer':composer})
        self.assertEqual(prepared['text'], '{{Voice 1}} 开场 {{Voice 2}} 接话')
        self.assertEqual([s['voiceUrl'] for s in prepared['audioComposer']['speakerInputs']],
                         [f'workspace-user/media/sample-{i}.wav' for i in (7,3,1,2,4,5,6)])

    def test_model_and_route_select_design_method(self):
        for model in ('speech-2.8-hd', 'speech-2.8-turbo'):
            self.assertEqual(self.caps(model, native=True)['designModes'], ['clone'])
        self.assertEqual(self.caps('minimax-voice-design', native=True)['designModes'], ['text'])
        self.assertNotIn('sound-effect', self.caps('seed-audio-1.5')['modes'])
        seed = self.caps('seed-audio-1.5', profile='openai-audio-generation')
        self.assertIn('sound-effect', seed['modes'])
        self.assertEqual(seed['designModes'], ['text'])
        self.assertEqual(self.caps('mureka-9.5', profile='openai-audio-generation')['designModes'], [])
        self.assertEqual(self.caps('mureka-9.5', profile='openai-audio-generation',
                                   fields=['reference_audio'])['designModes'], ['clone'])

    def test_mureka_music_adapter_sends_distinct_tags_and_lyrics_voice(self):
        entry = {'model':'mureka-8', 'requestProfile':'openai-audio-generation', 'baseUrl':'https://fixture.example/v1'}
        for form, voice in [('lyrics','169551675260929'), ('lyrics',''), ('instrumental','169551675260929')]:
            composer = {'mode':'music','inputType':form,'voice':voice,'styleTags':['Gospel','House','Gospel']}
            incoming = {'mode':'music','audioComposer':composer,'text':'一段旋律',
                        'spec':{'voice_id':'stale','musicStyle':'stale style'}}
            prepared = self.app.prepare_audio_composition('user',entry,incoming)
            with patch.object(self.app,'request_bytes_candidates',return_value=(b'audio',None,None)) as submit:
                self.app.call_audio_composer(entry,prepared['text'],mode='music',composer=prepared['audioComposer'],
                                             job={},refs=[],spec=prepared['spec'])
            body = submit.call_args.args[1]
            self.assertEqual(body['musicStyleTags'],['Gospel','House'])
            self.assertNotIn('Gospel',body['input'])
            self.assertNotIn('musicStyle',body)
            self.assertNotIn('voice',body)
            self.assertEqual(body.get('voice_id'),voice if form == 'lyrics' and voice else None)
            self.assertEqual(body.get('lyrics'), '一段旋律' if form == 'lyrics' else None)
            self.assertEqual(body['is_instrumental'],form == 'instrumental')

    def test_media_music_adapter_uses_declared_style_field_or_single_prompt_fallback(self):
        entry = {'model':'mureka-8','requestProfile':'media-generate','baseUrl':'https://fixture.example/v1','authMode':'none'}
        for field, definition, wanted in [('musicStyleTags',{},['Gospel','House']),('style',{},'Gospel, House'),('',{},None)]:
            schema = {'lyrics':{},'voice_id':{},'force_instrumental':{}}
            if field:
                schema[field] = definition
            for form in ['lyrics','instrumental']:
                composer = {'mode':'music','inputType':form,'voice':'169551675260929','styleTags':['Gospel','House']}
                with patch.object(self.app,'upstream_contract',return_value={'params':[{'name':k} for k in schema]}), \
                     patch.object(self.app,'media_model_schema',return_value=schema), \
                     patch.object(self.app,'request_json_candidates',return_value=({'data':{'task_id':'fixture'}},'',None)) as submit:
                    prepared = self.app.prepare_audio_composition('user',entry,{'mode':'music','audioComposer':composer,'text':'一段歌词'})
                    _, error = self.app.submit_audio_media_generate(entry,prepared['text'],voice=prepared['voice'],
                        spec=prepared['spec'],composer=prepared['audioComposer'])
                self.assertIsNone(error)
                body = submit.call_args.args[1]
                self.assertEqual(body['params'].get(field),wanted)
                self.assertEqual(body['prompt'].count('Gospel'),int(not field))
                self.assertEqual(body['params'].get('lyrics'),'一段歌词' if form == 'lyrics' else None)
                self.assertEqual(body['params'].get('voice_id'),'169551675260929' if form == 'lyrics' else None)

    def test_existing_music_spec_style_survives_until_picker_explicitly_clears(self):
        entry = {'model':'mureka-8','requestProfile':'openai-audio-generation','baseUrl':'https://fixture.example/v1'}
        for explicit in [False,True]:
            composer = {'mode':'music','inputType':'lyrics','styleTags':[],'styleSelectionExplicit':explicit}
            with patch.object(self.app,'request_bytes_candidates',return_value=(b'audio',None,None)) as submit:
                self.app.call_audio_composer(entry,'一段音乐',job={},composer=composer,refs=[],mode='music',spec={'style':'旧项目风格'})
            self.assertEqual(submit.call_args.args[1].get('style'),None if explicit else '旧项目风格')

    def test_native_design_uses_model_preview_text(self):
        entry = {'id':'fixture','model':'minimax-voice-design','baseUrl':'https://api.minimax.io'}
        with patch.object(self.app, 'minimax_voice_request', return_value={'trial_audio':'6161','voice_id':'fixture-voice'}) as post, \
                patch.object(self.app, 'minimax_audio_hex', return_value='audio'):
            self.app.call_audio_composer(entry, '音色描述', job={}, composer={'voiceDesignMode':'text'}, refs=[], mode='voice-design')
        self.assertEqual(post.call_args.args[2], {
            'prompt':'音色描述', 'preview_text':self.app.official_audio_schema(entry)['properties']['previewText']['default'],
        })

    @staticmethod
    def recording(seconds):
        buffer = io.BytesIO()
        with wave.open(buffer,'wb') as output:
            output.setparams((1,2,24000,0,'NONE','not compressed'))
            output.writeframes(bytes(seconds * 24000 * 2))
        return 'data:audio/wav;base64,' + base64.b64encode(buffer.getvalue()).decode()

    def test_mureka_microphone_limit_and_encoded_upload(self):
        entry = {'model':'mureka-9.5'}
        try:
            self.app.media_executable(ROOT,'ffprobe')
            self.app.media_executable(ROOT,'ffmpeg')
        except self.app.DepthError:
            self.skipTest('FFmpeg runtime unavailable')
        with self.assertRaisesRegex(ValueError, '至少 15 秒'):
            self.app.checked_clone_sample(entry, self.recording(10), True)
        with self.assertRaisesRegex(ValueError, 'MP3 或 M4A'):
            self.app.checked_clone_sample(entry, self.recording(15), False)
        encoded = self.app.checked_clone_sample(entry, self.recording(15), True)
        self.assertTrue(encoded.startswith('data:audio/mpeg;base64,'))
        self.assertGreater(len(encoded), 10000)
        self.assertEqual(self.app.checked_clone_sample(entry, encoded, False), encoded)


if __name__ == '__main__':
    unittest.main()

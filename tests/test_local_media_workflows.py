import base64
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest
from urllib.parse import parse_qs, urlsplit
import wave

import comfyui_video_edit as comfy
import local_video_dubbing as dubbing
from local_media_http import loopback_base
from shot_breakdown import probe
from video_prompt import _media_binary


ROOT = Path(__file__).resolve().parents[1]


class LocalMediaWorkflows(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='canvasflow-local-media-test-')
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        try:
            ffmpeg = _media_binary(ROOT,'ffmpeg')
        except ValueError as error:
            self.skipTest(str(error))
        self.video = self.folder/'fixture.mp4'
        subprocess.run([ffmpeg,'-v','error','-f','lavfi','-i','color=blue:s=64x64:r=25:d=1.6',
                        '-f','lavfi','-i','sine=frequency=400:duration=1.6','-c:v','libx264','-c:a','aac',
                        '-shortest',str(self.video)], check=True)
        self.image = subprocess.check_output([ffmpeg,'-v','error','-f','lavfi','-i','color=red:s=32x32',
                                              '-frames:v','1','-c:v','png','-f','image2pipe','pipe:1'])
        self.wave = io.BytesIO()
        with wave.open(self.wave,'wb') as wav:
            wav.setparams((1,2,24000,0,'NONE','not compressed'))
            wav.writeframes(b'\0' * 24000)
        self.requests = []
        self.media = {}
        self.api = SimpleNamespace(ROOT=ROOT, DATA_DIR=self.folder, MEDIA_MAX_BYTES=10_000_000,
                                   StorageError=RuntimeError, save_media_blob=self.save, now=lambda:'now',
                                   resolve_media_file=lambda _:self.video,
                                   decode_data_uri=lambda data:('image/png',base64.b64decode(data.split(',',1)[1])))
        testcase = self

        class Worker(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def respond(self, payload):
                raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(200)
                self.send_header('Content-Length',str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers['Content-Length']))
                if self.headers.get_content_type() == 'multipart/form-data':
                    message = BytesParser(policy=policy.default).parsebytes(
                        f'Content-Type: {self.headers["Content-Type"]}\r\n\r\n'.encode() + raw)
                    files = {part.get_param('name', header='content-disposition'):part for part in message.iter_parts()}
                    testcase.requests.append((self.path, files))
                    if self.path == '/v1/audio/transcriptions':
                        return self.respond({'segments':[{'start':.2,'end':.85,'text':'Hello'},
                                                         {'start':1.0,'end':1.55,'text':'World'}]})
                    if self.path == '/upload/image':
                        return self.respond({'type':'input','subfolder':'','name':files['image'].get_filename()})
                else:
                    data = json.loads(raw)
                    testcase.requests.append((self.path,data))
                    if self.path == '/v1/chat/completions':
                        request = json.loads(data['messages'][-1]['content'])
                        texts = {'ja':['こんにちは','世界'], 'fr':['Bonjour','le monde']}
                        return self.respond({'choices':[{'message':{'content':json.dumps({
                            'translations':[{'id':row['id'],'text':texts[request['targetLanguage']][row['id']]}
                                            for row in request['segments']]})}}]})
                    if self.path == '/v1/audio/speech':
                        return self.respond(testcase.wave.getvalue())
                    if self.path == '/prompt':
                        return self.respond({'prompt_id':'local-test'})
                self.send_error(404)

            def do_GET(self):
                if self.path == '/history/local-test':
                    return self.respond({'local-test':{'status':{'completed':True,'status_str':'success'},
                        'outputs':{'9':{'gifs':[{'filename':'result.mp4','subfolder':'','type':'output'}]}}}})
                if urlsplit(self.path).path == '/view':
                    testcase.requests.append(('/view',parse_qs(urlsplit(self.path).query)))
                    return self.respond(testcase.video.read_bytes())
                self.send_error(404)

        worker = ThreadingHTTPServer(('127.0.0.1',0), Worker)
        self.addCleanup(worker.server_close)
        self.addCleanup(worker.shutdown)
        threading.Thread(target=worker.serve_forever,daemon=True).start()
        self.origin = 'http://127.0.0.1:' + str(worker.server_port)

    def save(self, raw, mime, name, owner_id):
        self.assertEqual(owner_id,'owner')
        path = self.folder/('saved-' + name)
        path.write_bytes(raw)
        self.media[name]=(mime,path)
        return {'url':'/media/' + path.name}

    def test_local_dubbing_builds_audio_and_video_for_each_language(self):
        base = self.origin+'/v1'
        config = dubbing.profile(dict(asrBase=base,asrModel='whisper',chatBase=base,chatModel='local-llm',
                                      ttsBase=base,ttsModel='local-tts',voice='multi'))
        record = {'results':[], 'errors':[]}
        glossary = {'ja':[{'source':'World','target':'世界'}]}
        updates = []
        dubbing.run(self.api,{'localDubbing':config},'owner',{'languages':['ja','fr'],'glossaries':glossary},
                    self.video,self.folder,1.6,record,lambda data:updates.append(len(data['results'])))
        self.assertEqual(record['status'],'succeeded',record)
        self.assertEqual(updates,[1,2])
        self.assertEqual([row['language'] for row in record['results']],['ja','fr'])
        self.assertEqual([name for name,_ in self.requests].count('/v1/audio/transcriptions'),1)
        self.assertEqual([name for name,_ in self.requests].count('/v1/audio/speech'),4)
        for language in ('ja','fr'):
            duration, has_audio = probe(self.media[f'翻配-{language}.mp4'][1],ROOT)
            self.assertTrue(has_audio)
            self.assertAlmostEqual(duration,1.6,places=1)
            self.assertEqual(self.media[f'翻配-{language}.m4a'][0],'audio/mp4')

    def test_comfyui_graph_binding_outputs_local_video(self):
        folder = self.folder/'comfyui-workflows'
        folder.mkdir()
        graph = {str(i):{'class_type':kind,'inputs':{key:value}} for i,(kind,key,value) in enumerate((
            ('LoadVideo','file','{{VIDEO}}'), ('LoadImage','file','{{IMAGE}}'), ('Prompt','text','{{PROMPT}}')
        ),1)}
        (folder/'fixture-motion.json').write_text(json.dumps(graph),encoding='utf-8')
        entry = {'baseUrl':self.origin,'model':'fixture'}
        self.assertEqual(comfy.available_modes(self.folder,entry),['motion'])
        job = {'id':'job-test','sourceVideos':['/media/source.mp4'],
               'referenceImages':['data:image/png;base64,'+base64.b64encode(self.image).decode()],
               'generationSettings':{'elementEditMode':'motion'},'prompt':'跟随动作','userId':'owner'}
        submitted = comfy.submit(self.api,entry,job)
        result = comfy.status(self.api,{**job,**submitted})
        request = next(payload for path,payload in self.requests if path == '/prompt')['prompt']
        uploads = [data['image'].get_filename() for path,data in self.requests if path == '/upload/image']
        self.assertEqual(list(request['1']['inputs'].values()),[uploads[0]])
        self.assertEqual(list(request['2']['inputs'].values()),[uploads[1]])
        self.assertEqual(request['3']['inputs']['text'],'跟随动作')
        self.assertEqual(result,{'status':'completed','canvasflow_local_video':'/media/saved-result.mp4'})
        self.assertEqual(self.media['result.mp4'][1].read_bytes(),self.video.read_bytes())
        self.requests.clear()
        comfy.submit(self.api,entry,{**job, 'referenceImages':job['referenceImages'] * 5,
                                     'sourceVideos':job['sourceVideos'] * 2})
        graph = next(payload for path,payload in self.requests if path == '/prompt')['prompt']
        filenames = [data['image'].get_filename() for path,data in self.requests if path == '/upload/image']
        self.assertEqual(len(filenames),7)
        self.assertEqual(graph['1']['inputs']['file'],filenames[:2])
        self.assertEqual(graph['2']['inputs']['file'],filenames[2:])

    def test_adapters_reject_non_loopback_before_sending_media(self):
        for address in ('https://example.com:443/v1','http://localhost.example:80','http://localhost@192.168.1.3:80'):
            with self.assertRaises(ValueError):
                loopback_base(address,allow_path=True)
        self.assertEqual(loopback_base('http://localhost:8188/'),'http://127.0.0.1:8188')
        self.assertEqual(self.requests,[])


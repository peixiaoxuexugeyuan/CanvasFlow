import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor

import shot_breakdown as shots
from video_prompt import VideoServiceError, _media_binary


class ShotBreakdownTests(unittest.TestCase):
    def test_durable_once_per_scope(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'ledger.sqlite3'
            ledger = shots.RequestLedger(path, process='first')
            key = ('owner','workspace','project','node',str(uuid.uuid4()))
            with ThreadPoolExecutor(6) as pool:
                claims = list(pool.map(ledger.claim,[key]*12))
            self.assertEqual(claims.count(True),1)
            self.assertEqual(ledger.status(key),{'status':'running'})
            for i in range(4):
                other_scope = list(key)
                other_scope[i] += '-other'
                self.assertEqual(ledger.status(other_scope),{'status':'missing'})
            success = {'status':'completed','groups':[{'title':'分镜','items':[{'text':'镜头一'}]}],'warnings':[]}
            failed_key = (*key[:-1],str(uuid.uuid4()))
            interrupted = (*key[:-1],str(uuid.uuid4()))
            ledger.finish(key,success)
            ledger.claim(failed_key)
            ledger.finish(failed_key,{'status':'failed','message':'mock provider failed'})
            ledger.claim(interrupted)
            restarted = shots.RequestLedger(path,process='second')
            self.assertEqual(restarted.status(key),success)
            self.assertEqual(restarted.status(failed_key),{'status':'failed','message':'mock provider failed'})
            self.assertEqual(restarted.status(interrupted)['status'],'failed')
            for settled in [key,failed_key,interrupted]:
                self.assertFalse(restarted.claim(settled))
            ledger.finish(interrupted,success)
            self.assertEqual(restarted.status(interrupted)['status'],'failed')

    def test_request_must_match_persisted_tool_and_connected_source(self):
        marker = {'id':str(uuid.uuid4()),'sourceId':'clip','videoUrl':'/media/test.mp4','modelId':'model',
                  'dimensions':['storyboard'],'trimStart':0,'trimEnd':2.5}
        node = {'id':'tool','type':'shot-breakdown','breakdownModel':'model','breakdownDimensions':['storyboard'],
                'breakdownRequest':marker}
        source = {'id':'clip','type':'model','videoUrl':'/media/test.mp4','trimStart':0,'trimEnd':2.5}
        project = {'nodes':[node,source],'edges':[{'source':'clip','target':'tool'}]}
        payload = {**marker,'requestId':marker['id']}
        self.assertEqual(shots.validate_saved_request(project,node,payload),marker)
        for invalid in ({'modelId':'other'}, {'requestId':str(uuid.uuid4())}, {'trimEnd':2},
                        {'videoUrl':'file:///tmp/test.mp4'}, {'dimensions':['musicRef']}):
            with self.assertRaises(ValueError):
                shots.validate_saved_request(project,node,{**payload,**invalid})
        for changed in ({**project,'edges':[]}, {**project,'nodes':[node,{**source,'videoUrl':'/media/new.mp4'}]},
                        {**project,'nodes':[node,{**source,'trimEnd':1}]}):
            with self.assertRaises(ValueError):
                shots.validate_saved_request(changed,node,payload)
        with self.assertRaises(ValueError):
            shots.validate_saved_request(project,{**node,'breakdownRequest':None},payload)

    def test_dimensions_and_provider_segments(self):
        self.assertEqual(shots.chosen_dimensions(['musicRef', 'storyboard', 'musicRef']), ['storyboard', 'musicRef'])
        for value in (None, [], {}, ['x'], ['storyboard', {}]):
            with self.assertRaises(ValueError):
                shots.chosen_dimensions(value)
        row = {'start': 0, 'end': 0.4, 'text': '第一个镜头'}
        with self.assertRaises(VideoServiceError):
            shots.parse_result(json.dumps({'storyboard': [row] * 5}), ['storyboard'], 1, True)
        with self.assertRaises(VideoServiceError):
            shots.parse_result(json.dumps({'storyboard': [row] * 121}), ['storyboard'], 3600, True)
        for bad in ({**row, 'start': False}, {**row, 'end': float('nan')}, {**row, 'end': -1}):
            with self.assertRaises(VideoServiceError):
                shots.parse_result(json.dumps({'storyboard': [bad]}), ['storyboard'], 1, True)
        result = shots.parse_result('{"musicRef": []}', ['musicRef'], 1, False)
        self.assertEqual(result[0]['items'][0]['text'], '视频没有音轨。')

    def test_actual_colors_with_single_gop_and_subframe_samples(self):
        root = Path(__file__).resolve().parents[1]
        ffmpeg = str(_media_binary(root, 'ffmpeg'))
        ffprobe = str(_media_binary(root, 'ffprobe'))
        with tempfile.TemporaryDirectory() as folder:
            clip = Path(folder) / 'scene.mp4'
            subprocess.run([ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'color=red:s=48x32:r=2:d=1',
                            '-f', 'lavfi', '-i', 'color=blue:s=48x32:r=2:d=1', '-filter_complex',
                            '[0:v][1:v]concat=n=2:v=1:a=0', '-c:v', 'libx264', '-g', '250',
                            '-keyint_min', '250', '-sc_threshold', '0', '-y', str(clip)], check=True)
            flags = subprocess.check_output([ffprobe, '-v', 'error', '-select_streams', 'v:0',
                                             '-show_entries', 'frame=key_frame', '-of', 'json', str(clip)])
            self.assertEqual(sum(frame['key_frame'] for frame in json.loads(flags)['frames']), 1)
            duration, has_audio = shots.probe(clip, root)
            self.assertEqual((duration, has_audio), (2, False))
            cuts = shots.detect_scene_cuts(clip, root, duration)
            self.assertEqual(cuts, [1.0])
            self.assertEqual(shots.detect_scene_cuts(clip, root, 1.5, start=.25), [.75])
            visual = [{'key': 'storyboard', 'items': [
                {'start': 0, 'end': 1.2, 'text': '红'},
                {'start': 1.2, 'end': 2, 'text': '蓝'},
            ]}]
            shots.align_visual_boundaries(visual, cuts)
            self.assertEqual([(row['start'], row['end']) for row in visual[0]['items']], [(0, 1), (1, 2)])
            text = shots.instruction(['storyboard'], duration, True, frame_times=[.7, 1.2], scene_cuts=cuts)
            self.assertIn('1.000', text)
            self.assertNotIn('文件没有音轨', text)
            times = (.25, .99, 1.01, 1.99)
            rows = [{'start': t - .005, 'end': t + .005, 'text': str(t)} for t in times]
            groups = [{'key': 'storyboard', 'items': rows}, {'key': 'musicRef', 'items': []}]
            colors = []

            def save(jpeg, mime, name):
                self.assertEqual(mime, 'image/jpeg')
                rgb = subprocess.check_output([ffmpeg, '-v', 'error', '-i', 'pipe:0', '-frames:v', '1',
                                               '-vf', 'scale=1:1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', 'pipe:1'], input=jpeg)
                colors.append('red' if rgb[0] > rgb[2] else 'blue')
                return {'url': '/media/fixture.jpg'}

            warnings = shots.attach_media(groups, clip, root, '/media/source', 3, False, save, 1024 * 1024)
            self.assertEqual(warnings, [])
            self.assertEqual(colors, ['red', 'red', 'blue', 'blue'])
            self.assertAlmostEqual(rows[-1]['start'], 4.985)
            self.assertNotIn('audioUrl', groups[1])


if __name__ == '__main__':
    unittest.main()

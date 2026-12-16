"""Exercise real server preset injection without storage writes or paid requests."""
import ast
import base64
import json
import re
import subprocess
import sys
import pathlib
import threading
import time
import types
import unittest
from contextvars import ContextVar
from functools import wraps
import uuid

ROOT = pathlib.Path(__file__).resolve().parents[1]
TREE = ast.parse((ROOT / 'server.py').read_text(encoding='utf-8-sig'))
NAMES = {'read_preset_prompts', 'preset_prompt_text', 'create_image_job', 'attach_studio_draft',
         'track_image_call', 'run_image_job_in_background', 'finish_background_image', 'role_styling_prompt',
         'preset_image_input_error', 'attach_generation_guidance', 'prepare_panorama_image'}
MODULE = ast.Module(body=[n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name in NAMES], type_ignores=[])
def server_constant(name):
    return ast.literal_eval(next(n.value for n in TREE.body if isinstance(n, ast.Assign)
                                 and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)))


DEFAULTS = server_constant('PRESET_PROMPT_DEFAULTS')
sys.path.insert(0, str(ROOT))
from video_prompt import _media_binary


class PanoramaPromptTest(unittest.TestCase):
    def scope(self, asynchronous, override=None):
        calls, jobs = [], []
        entry = {'id': 'image-model', 'enabled': True, 'imageTaskMode': 'sync'}
        class Thread:
            def __init__(self, target, args, **kwargs): self.target, self.args = target, args
            def start(self): self.target(*self.args)
        def generate(model, prompt, **kwargs):
            calls.append({'model': model, 'prompt': prompt, **kwargs})
            return (None, 'mock response')
        def submit(model, prompt, **kwargs):
            calls.append({'model': model, 'prompt': prompt, **kwargs})
            return {'task_id': 'upstream-task'}, None
        scope = dict(
            STORAGE_ACTOR=ContextVar('isolated_panorama_actor',default=''),
            uuid=uuid, threading=types.SimpleNamespace(Thread=Thread), now=lambda: 'test-time',
            PRESET_PROMPT_DEFAULTS=DEFAULTS, PRESET_PROMPTS_FILE=None,
            PRESET_IMAGE_INPUTS=server_constant('PRESET_IMAGE_INPUTS'),
            ROOT=ROOT, re=re, subprocess=subprocess, base64=base64, json=json, MEDIA_MAX_BYTES=10_000_000,
            _PRESET_PROMPTS_CACHE={'value': None},
            read_file=lambda *_: {'prompts': {'720_panoramic': override}} if override else {},
            visible_ai_models=lambda _: [entry], model_has_usage=lambda m, usage: usage == 't2i',
            media_generate_entry=lambda _: asynchronous, MEDIA_STATUS_PATH='/task-status',
            submit_image_generation=submit, extract_provider_job_id=lambda data: data['task_id'],
            IMAGE_JOB_PAYLOADS={}, IMAGE_JOB_LOCK=threading.Lock(), IMAGE_CALLS_ACTIVE=0,
            IMAGE_UPDATE_LEASE_UNTIL=0.0, time=time, wraps=wraps,
            image_quality_value=lambda _model, value, _name=None: value,
            image_entry_options=lambda entry,incoming:entry, open_generation_charge=lambda *a,**k:{'enabled':False}, call_image_generation=generate, append_job=lambda job: jobs.append(dict(job)),
        )
        exec(compile(ast.fix_missing_locations(MODULE), 'panorama-prompt', 'exec'), scope)
        return scope, calls, jobs

    def test_default_and_admin_prompt_reach_both_upstream_paths_in_full(self):
        for asynchronous in (False, True):
            for override in (None, '管理后台720预设：' + '完整全景接缝约束。' * 100):
                with self.subTest(asynchronous=asynchronous, override=bool(override)):
                    scope, calls, jobs = self.scope(asynchronous, override)
                    job, error = scope['create_image_job']({'id': 'user'}, {
                        'modelId': 'image-model', 'presetScene': '720_panoramic',
                        'prompt': '用户补充：保留参考图的光线', 'size': '2048x1024',
                        'referenceImage': 'data:image/png;base64,reference',
                        'projectId': 'original-canvas', 'outputId': 'result',
                    }, 'workspace')
                    self.assertIsNone(error)
                    expected = (override or DEFAULTS['720_panoramic']['prompt']) + '\n用户补充：保留参考图的光线'
                    self.assertEqual(len(calls), 1)
                    self.assertEqual(calls[0]['prompt'], expected)
                    self.assertEqual(calls[0]['size'], '2048x1024')
                    self.assertEqual(calls[0]['reference_image'], 'data:image/png;base64,reference')
                    self.assertEqual(job['prompt'], expected)
                    self.assertEqual(job['workspaceId'], 'workspace')

    def test_normalizes_smaller_panorama_without_warping_other_aspects(self):
        scope, _, _ = self.scope(True)
        ffmpeg = _media_binary(ROOT, 'ffmpeg')
        ffprobe = _media_binary(ROOT, 'ffprobe')

        def sample(size):
            raw = subprocess.check_output([ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', f'color=blue:s={size}',
                                           '-frames:v', '1', '-threads', '1', '-c:v', 'png', '-f', 'image2pipe', 'pipe:1'])
            return 'data:image/png;base64,' + base64.b64encode(raw).decode('ascii')

        result = scope['prepare_panorama_image'](sample('200x100'), '400x200')
        info = subprocess.check_output([ffprobe, '-v', 'error', '-show_entries', 'stream=width,height',
                                        '-of', 'json', 'pipe:0'], input=base64.b64decode(result.split(',')[1]))
        self.assertEqual(json.loads(info)['streams'], [{'width': 400, 'height': 200}])
        with self.assertRaisesRegex(ValueError, '2:1'):
            scope['prepare_panorama_image'](sample('200x200'), '400x200')

    def test_reference_only_generation_still_injects_managed_720_prompt(self):
        scope, calls, _ = self.scope(True)
        scope['create_image_job']({'id': 'user'}, {'modelId': 'image-model', 'presetScene': '720_panoramic', 'referenceImage': 'reference'})
        self.assertEqual(calls[0]['prompt'], DEFAULTS['720_panoramic']['prompt'])
        self.assertIn('无缝', calls[0]['prompt'])


if __name__ == '__main__': unittest.main()

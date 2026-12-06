"""Local-adapter regressions with real CLI subprocesses and FFmpeg, no downloaded weights."""
from fractions import Fraction
import json
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Event, Thread
import time
import unittest
from unittest.mock import patch
import venv

import depth_local as local
from mediakit_depth import DepthError, DepthPaused, executable

ROOT = Path(__file__).resolve().parents[1]

# These small local CLI fixtures check the upstream argument and output contracts.
# Copying the source forwards real timestamps and frames for the encoding assertions.
CLI = """
import json, os, shutil, sys
from pathlib import Path
args = sys.argv[1:]
assert os.environ['HF_HUB_OFFLINE'] == '1'
assert os.environ['TRANSFORMERS_OFFLINE'] == '1'
def value(name): return args[args.index(name) + 1]
if '--input_video' in args:
    assert '--grayscale' in args and value('--encoder') == 'vits'
    assert value('--input_size') == '350'
    src, out = Path(value('--input_video')), Path(value('--output_dir'))
    name = src.stem + '_vis.mp4'
elif '--pred-only' in args:
    assert '--grayscale' in args and value('--encoder') == 'vits'
    assert value('--input-size') == '350'
    src, out = Path(value('--video-path')), Path(value('--outdir'))
    name = src.name
else:
    assert value('--max-res') == '512' and value('--cpu-offload') == 'sequential'
    assert Path(value('--unet-path'), 'config.json').is_file()
    assert '--target-fps=-1' in args
    src, out = Path(value('--video-path')), Path(value('--save-folder'))
    assert ',' not in str(src)
    name = src.stem + '_depth.mp4'
out.mkdir()
shutil.copy2(src, out / name)
"""


class LocalDepthTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='本地, depth ')
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.installs = self.base / 'models'
        env = patch.dict(os.environ, CANVASFLOW_DEPTH_MODELS_DIR=str(self.installs))
        env.start()
        self.addCleanup(env.stop)

    def install(self, provider, cli=CLI):
        name, script, required = local.INSTALLATIONS[provider]
        directory = self.installs / name
        directory.mkdir(parents=True)
        (directory / script).write_text(cli, encoding='utf8')
        venv.EnvBuilder(with_pip=False).create(directory / '.venv')
        for item in required:
            path = directory / item
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(b'{}')
        return directory

    def test_status_checks_each_install_and_never_takes_executable_paths_from_requests(self):
        status = local.local_status(ROOT, 'video-depth-anything')
        self.assertFalse(status['configured'])
        self.assertIn('video_depth_anything_vits.pth', status['message'])
        self.install('video-depth-anything')
        self.assertTrue(local.local_status(ROOT, 'video-depth-anything')['configured'])
        self.assertFalse(local.local_status(ROOT, 'depth-anything-v2')['configured'])
        with self.assertRaises(DepthError):
            local.local_status(ROOT, '../run.py')

    def test_all_three_cli_adapters_emit_playable_grayscale_with_source_timing(self):
        try:
            ffmpeg = executable(ROOT, 'ffmpeg')
        except DepthError:
            self.skipTest('Local FFmpeg is not installed')
        source = self.base / 'source, with spaces.mp4'
        subprocess.run([ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'smptebars=size=96x64:rate=24000/1001',
                        '-frames:v', '12', '-c:v', 'libx264', str(source)], check=True, timeout=30)
        for provider in local.INSTALLATIONS:
            with self.subTest(provider=provider):
                self.install(provider)
                dest = self.base / (provider + '.mp4')
                local.run_local(ROOT, provider, source, dest, Event(), 'low')
                raw = subprocess.check_output([executable(ROOT, 'ffprobe'), '-v', 'error', '-of', 'json',
                                               '-select_streams', 'v:0', '-show_streams', str(dest)])
                stream = json.loads(raw)['streams'][0]
                self.assertEqual(stream['codec_name'], 'h264')
                self.assertEqual(Fraction(stream['avg_frame_rate']), Fraction(24000, 1001))
                self.assertEqual(int(stream['nb_frames']), 12)
                pixels = subprocess.check_output([ffmpeg, '-v', 'error', '-i', str(dest), '-frames:v', '1',
                                                  '-f', 'rawvideo', '-pix_fmt', 'rgb24', 'pipe:1'])
                self.assertEqual(pixels[0::3], pixels[1::3])
                self.assertEqual(pixels[0::3], pixels[2::3])

    def test_stopping_active_worker_terminates_python_process(self):
        stop = Event()
        marker = self.base / 'running'
        finished = self.base / 'finished'
        cli = "import sys,time\nfrom pathlib import Path\nPath(sys.argv[1]).touch()\ntime.sleep(8)\nPath(sys.argv[2]).touch()"
        directory = self.install('video-depth-anything', cli)
        errors = []
        def work():
            try:
                local._infer([str(local._interpreter(directory)), 'run.py', str(marker), str(finished)],
                             directory, os.environ.copy(), stop)
            except DepthPaused as exc:
                errors.append(exc)
        worker = Thread(target=work)
        worker.start()
        try:
            deadline = time.monotonic() + 6
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(marker.exists())
        finally:
            stop.set()
            worker.join(10)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertFalse(finished.exists())


if __name__ == '__main__':
    unittest.main()

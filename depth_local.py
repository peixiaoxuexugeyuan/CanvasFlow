"""Run locally installed video depth estimators using their official CLI entry points."""
from fractions import Fraction
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile


# Executables, scripts and weights are installed by the OS user. No executable
# path, arbitrary flags or Python source are accepted from the canvas client.
INSTALLATIONS = {
    'video-depth-anything': ('Video-Depth-Anything', 'run.py',
                             ('checkpoints/video_depth_anything_vits.pth',)),
    'depth-anything-v2': ('Depth-Anything-V2', 'run_video.py',
                          ('checkpoints/depth_anything_v2_vits.pth',)),
    'depthcrafter': ('DepthCrafter', 'run.py',
                     ('checkpoints/DepthCrafter/config.json',
                      'checkpoints/DepthCrafter/diffusion_pytorch_model.safetensors',
                      'checkpoints/stable-video-diffusion-img2vid-xt/model_index.json')),
}


def _interpreter(directory):
    return directory / '.venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')


def local_status(root, provider):
    from mediakit_depth import DepthError
    if provider not in INSTALLATIONS:
        raise DepthError('未知的本地深度模型')
    folder, script, weights = INSTALLATIONS[provider]
    base = Path(os.environ.get('CANVASFLOW_DEPTH_MODELS_DIR') or Path.home() / '.canvasflow' / 'depth-models')
    directory = base.expanduser().absolute() / folder
    required = (directory / script, _interpreter(directory), *(directory / name for name in weights))
    missing = [str(path.relative_to(directory)) for path in required if not path.is_file()]
    message = '请安装到此目录，缺少 ' + '、'.join(missing) if missing else '已找到本地模型文件和 Python 环境'
    return {'configured': not missing, 'message': message, 'directory': str(directory)}


def _model_command(directory, provider, source, dest, low):
    script = INSTALLATIONS[provider][1]
    command = [str(_interpreter(directory)), str(directory / script)]
    if provider == 'video-depth-anything':
        return (command + ['--input_video', str(source), '--output_dir', str(dest), '--encoder', 'vits',
                           '--input_size', '350' if low else '518', '--max_res', '720' if low else '1280',
                           '--grayscale'], dest / (source.stem + '_vis.mp4'))
    if provider == 'depth-anything-v2':
        return (command + ['--video-path', str(source), '--outdir', str(dest), '--encoder', 'vits',
                           '--input-size', '350' if low else '518', '--pred-only', '--grayscale'],
                dest / (source.stem + '.mp4'))
    # DepthCrafter treats commas in video_path as a list separator. Invoke it
    # from the work directory with a relative input name even on comma-named PCs.
    return (command + ['--video-path', source.name, '--save-folder', str(dest), '--target-fps=-1',
                       '--unet-path', str(directory / 'checkpoints/DepthCrafter'),
                       '--pre-train-path', str(directory / 'checkpoints/stable-video-diffusion-img2vid-xt'),
                       '--max-res', '512' if low else '1024', '--cpu-offload', 'sequential' if low else 'model'],
            dest / (source.stem + '_depth.mp4'))


def _stop_model(process):
    # Windows virtualenv launchers and some encoders spawn child processes.
    if os.name == 'nt':
        taskkill = Path(os.environ['SystemRoot']) / 'System32/taskkill.exe'
        try:
            subprocess.run([str(taskkill), '/PID', str(process.pid), '/T', '/F'], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if process.poll() is None:
        process.kill()
    process.wait()


def _infer(command, directory, env, stop):
    from mediakit_depth import DepthError, DepthPaused
    if stop is not None and stop.is_set():
        raise DepthPaused
    with tempfile.TemporaryFile() as log:
        try:
            with subprocess.Popen(command, cwd=directory, env=env, stdin=subprocess.DEVNULL,
                                  stdout=log, stderr=subprocess.STDOUT, start_new_session=os.name != 'nt',
                                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
                try:
                    while True:
                        if stop is not None and stop.is_set():
                            raise DepthPaused
                        try:
                            result = process.wait(timeout=0.35)
                            break
                        except subprocess.TimeoutExpired:
                            continue
                finally:
                    if process.poll() is None:
                        _stop_model(process)
        except OSError as exc:
            raise DepthError('无法启动本地深度模型，请检查模型的 Python 虚拟环境') from exc
        if result == 0:
            return
        log.seek(max(0, log.tell() - 8192))
        detail = log.read().decode('utf-8', 'replace').lower()
        if 'out of memory' in detail or 'cannot allocate memory' in detail:
            raise DepthError('本地深度提取内存不足，请选低显存档或缩短视频片段')
        if 'modulenotfounderror' in detail or 'importerror' in detail:
            raise DepthError('模型虚拟环境缺少依赖，请按对应项目的安装说明检查后重试')
        if 'cuda' in detail and ('driver' in detail or 'not compiled' in detail):
            raise DepthError('本地 CUDA 运行环境不可用，请检查显卡驱动和 PyTorch 版本')
        raise DepthError(f'本地深度模型运行失败（退出码 {result}），请核对官方环境和模型权重')


def _stream(root, path, stop):
    from mediakit_depth import DepthError, executable, run_media
    fields = 'stream=avg_frame_rate,r_frame_rate,width,height,nb_frames'
    data = run_media([executable(root, 'ffprobe'), '-v', 'error', '-protocol_whitelist', 'file,pipe',
                      '-select_streams', 'v:0', '-show_entries', fields, '-of', 'json', str(path)], 60, stop)
    try:
        return json.loads(data)['streams'][0]
    except (ValueError, IndexError, KeyError, TypeError) as exc:
        raise DepthError('无法读取本地深度视频的媒体信息') from exc


def run_local(root, provider, source, output, stop, preset='default'):
    """Read a selected local file and atomically write a grayscale, playable H.264 MP4."""
    from mediakit_depth import DepthError, DepthPaused, executable, run_media
    if stop is not None and stop.is_set():
        raise DepthPaused
    status = local_status(root, provider)
    if not status['configured']:
        raise DepthError(status['message'])
    if preset not in ('default', 'low'):
        raise DepthError('未知的本地深度模型档位')
    source, output = Path(source).resolve(), Path(output).absolute()
    directory = Path(status['directory'])
    ffmpeg = executable(root, 'ffmpeg')
    source_info = _stream(root, source, stop)
    rate = None
    for field in ('avg_frame_rate', 'r_frame_rate'):
        try:
            candidate = Fraction(source_info[field])
            if candidate > 0:
                rate = str(candidate)
                break
        except (ValueError, KeyError, TypeError, ZeroDivisionError):
            continue
    if rate is None:
        raise DepthError('无法读取源视频帧率')

    with tempfile.TemporaryDirectory(prefix='canvasflow-depth-model-', dir=output.parent) as temp:
        work = Path(temp)
        clip = work / 'clip.mp4'
        flags = [ffmpeg, '-nostdin', '-v', 'error', '-protocol_whitelist', 'file,pipe']
        encode = ['-an', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '18', '-preset', 'veryfast']
        # Model loaders ignore per-frame timestamps. Resample VFR on the source
        # timeline first; the V2 writer also rounds fractional fps to an integer.
        timing_filter, timing_args = f'fps={rate}', []
        if provider == 'depth-anything-v2' and Fraction(rate) < 1:
            timing_filter += ',settb=1/1,setpts=N'
            timing_args = ['-r', '1']
        run_media(flags + ['-i', str(source), '-map', '0:v:0', '-vf',
                           timing_filter + ',pad=ceil(iw/2)*2:ceil(ih/2)*2', *timing_args, *encode, str(clip)], 900, stop)
        timing = _stream(root, clip, stop)
        command, result = _model_command(directory, provider, clip, work / 'model', preset == 'low')
        env = dict(os.environ, HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', PYTHONUTF8='1',
                   IMAGEIO_FFMPEG_EXE=ffmpeg)
        env['PATH'] = str(Path(ffmpeg).parent) + os.pathsep + env.get('PATH', '')
        _infer(command, work if provider == 'depthcrafter' else directory, env, stop)
        if not result.is_file() or not result.stat().st_size:
            raise DepthError('本地模型未输出有效的深度视频')
        if _stream(root, result, stop).get('nb_frames') != timing.get('nb_frames'):
            raise DepthError('深度结果帧数与所选视频不一致，请检查素材和模型运行环境')
        aligned = work / 'depth.mp4'
        size = f"{int(timing['width'])}:{int(timing['height'])}"
        run_media(flags + ['-r', rate, '-i', str(result), '-map', '0:v:0',
                           '-vf', f'scale={size},hue=s=0', *encode, '-movflags', '+faststart',
                           str(aligned)], 900, stop)
        os.replace(aligned, output)
    return output

"""Durable local and cloud depth-video jobs submitted from the canvas."""
from collections import deque
import hashlib
import json
import math
import mimetypes
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
from urllib import error, request
from urllib.parse import quote, urlsplit

from network_security import http_origin, network_access, open_http_url
from video_prompt import selected_video_file, source_video_file
import depth_cloud
import depth_local


API = 'https://mediakit.cn-beijing.volces.com'
PROTOCOL = 'mediakit-depth'
SUBMIT = '/api/v1/tools/video-depth'
UPLOAD = '/api/v1/tools-sync/request-media-upload-url'
TOKEN = re.compile(r'^[\w-]{1,100}$', re.ASCII)
ACTIVE = ('queued', 'running')
DEFAULT_PROVIDER = 'volcengine'
PROVIDERS = {
    'volcengine': '火山引擎 AI MediaKit', 'wavespeed': 'WaveSpeedAI · Depth Anything V3',
    'fal': 'fal · Depth Anything Video', 'video-depth-anything': 'Video Depth Anything Small',
    'depth-anything-v2': 'Depth Anything V2 Small', 'depthcrafter': '腾讯 DepthCrafter',
}
LOCAL_PROVIDERS = {'video-depth-anything', 'depth-anything-v2', 'depthcrafter'}
FAL_MODELS = depth_cloud.FAL_MODELS


class DepthPaused(Exception):
    """The current durable stage will be resumed by the next server instance."""


class DepthError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def https_url(url):
    if isinstance(url, str) and len(url) <= 8192:
        try:
            if http_origin(url)[0] == 'https':
                return url
        except (ValueError, error.URLError):
            pass
    raise DepthError('需要有效的 HTTPS 视频地址')


def transport(key, path, payload=None):
    req = request.Request(API + path, data=json.dumps(payload).encode() if payload is not None else None,
                          headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
    req.same_origin_only = True
    try:
        with network_access('media'), open_http_url(req, timeout=60) as response:
            raw = response.read(512001)
        if len(raw) > 512000:
            raise ValueError
        result = json.loads(raw)
    except error.HTTPError as exc:
        raise DepthError(f'MediaKit 返回 HTTP {exc.code}，请检查服务凭证和任务状态', 502) from exc
    except (ValueError, OSError, error.URLError) as exc:
        raise DepthError('无法读取 MediaKit 响应，请检查连接', 502) from exc
    if (isinstance(result, dict) and path.startswith('/api/v1/tasks/')
            and result.get('status') in ('failed', 'cancelled', 'canceled', 'expired')):
        return result
    if not isinstance(result, dict) or result.get('success') is not True:
        raise DepthError('MediaKit 未接受该请求，请检查服务权限、余额和素材规格', 502)
    return result


def upload_media(key, path):
    ticket = transport(key, UPLOAD, {}).get('result') or {}
    uri = ticket.get('file_id')
    url = https_url(ticket.get('upload_url'))
    if not isinstance(uri, str) or not uri.startswith('mediakit://') or ticket.get('method', 'PUT') != 'PUT':
        raise DepthError('MediaKit 返回无效的上传凭据', 502)
    headers = {'Content-Type': mimetypes.guess_type(path.name)[0] or 'application/octet-stream',
               'Content-Length': str(path.stat().st_size)}
    extra = ticket.get('upload_headers') or []
    if isinstance(extra, dict):
        extra = [{'key': k, 'value': v} for k, v in extra.items()]
    for row in extra:
        if isinstance(row, dict):
            name, value = row.get('key') or row.get('name'), row.get('value')
            if isinstance(name, str) and isinstance(value, str) and name.lower() not in (
                    'authorization', 'proxy-authorization', 'host', 'content-length', 'cookie'):
                headers[name] = value
    try:
        with path.open('rb') as stream, network_access('media'):
            req = request.Request(url, data=stream, method='PUT', headers=headers)
            req.same_origin_only = True
            with open_http_url(req, timeout=240):
                pass
    except (ValueError, OSError, error.URLError) as exc:
        raise DepthError('源视频上传至 MediaKit 失败，请检查网络和文件大小', 502) from exc
    return uri


def executable(root, name):
    binary = name + ('.exe' if os.name == 'nt' else '')
    path = next((root / '.runtime/openfilm-ffmpeg').glob('*/bin/' + binary), None) or shutil.which(binary)
    if not path:
        raise DepthError('深度视频需要 FFmpeg 和 FFprobe，请安装完整运行组件')
    return str(path)


def run_media(command, timeout, stop=None):
    tool = Path(command[0]).stem
    try:
        with tempfile.TemporaryFile() as diagnostics:
            with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=diagnostics,
                                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
                deadline = time.monotonic() + timeout
                try:
                    while True:
                        if stop and stop.is_set():
                            raise DepthPaused
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise DepthError(f'本机 {tool} 处理超时，请缩短视频片段后重试')
                        try:
                            stdout, _ = process.communicate(timeout=min(remaining, 0.5) if stop else remaining)
                            break
                        except subprocess.TimeoutExpired:
                            continue
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.communicate()
                if process.returncode == 0:
                    return stdout
                diagnostics.seek(0, os.SEEK_END)
                diagnostics.seek(max(0, diagnostics.tell() - 4096))
                detail = diagnostics.read().decode('utf8', 'replace').lower()
        # FFmpeg output can include local paths and signed URLs. Report actionable categories.
        if 'no space left' in detail:
            hint = '本地磁盘空间不足'
        elif 'unknown encoder' in detail or 'encoder not found' in detail:
            hint = '本地运行组件缺少 H.264 编码器'
        elif 'permission denied' in detail:
            hint = '本地视频或临时目录没有读写权限'
        else:
            hint = '请检查视频文件是否完整以及编解码器是否可用'
        raise DepthError(f'本机 {tool} 处理失败（退出码 {process.returncode}），{hint}')
    except OSError as exc:
        raise DepthError(f'无法启动或读写本机 {tool}，请检查本地运行组件与临时目录权限') from exc


def validate_video(root, path, stop=None, start=0, end=None, provider=DEFAULT_PROVIDER):
    info = run_media([executable(root, 'ffprobe'), '-v', 'error', '-protocol_whitelist', 'file,pipe',
                      '-select_streams', 'v:0', '-show_entries', 'stream=width,height:format=duration',
                      '-of', 'json', str(path)], 40, stop)
    try:
        parsed = json.loads(info)
        stream = parsed['streams'][0]
        width, height = int(stream['width']), int(stream['height'])
        duration = float(parsed['format']['duration'])
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise DepthError('没有可识别的视频轨或时长') from exc
    if not math.isfinite(duration) or duration <= 0:
        raise DepthError('没有可识别的视频时长')
    interval = (min(end, duration) if end is not None else duration) - (start or 0)
    if interval <= 0:
        raise DepthError('所选时间段没有可截取的画面')
    if provider in ('volcengine', 'wavespeed') and interval > 600:
        raise DepthError(PROVIDERS[provider] + ' 视频最长 10 分钟，请先截取片段')
    if min(width, height) <= 0:
        raise DepthError('无法读取源视频尺寸')
    # MediaKit documents 2K without specifying aspect ratios for this tool.
    if provider == 'volcengine' and width * height > 2560 * 1440:
        raise DepthError(f'源视频 {width}×{height} 超过火山深度动作捕捉的 2K 限制，请先降低分辨率')


def playable_version(host, master, user_id, stop=None):
    with tempfile.TemporaryDirectory(prefix='canvasflow-depth-') as work:
        output = Path(work) / 'depth.mp4'
        run_media([executable(host.ROOT, 'ffmpeg'), '-nostdin', '-v', 'error',
                   '-protocol_whitelist', 'file,pipe', '-i', str(master), '-map', '0:v:0', '-an',
                   '-vf', 'pad=ceil(iw/2)*2:ceil(ih/2)*2', '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
                   '-crf', '18', '-preset', 'veryfast', '-movflags', '+faststart', str(output)], 900, stop)
        if output.stat().st_size > host.MEDIA_MAX_BYTES:
            raise DepthError('深度视频超过本地媒体大小限制')
        return host.save_media_blob(output.read_bytes(), 'video/mp4', '深度动作捕捉.mp4', owner_id=user_id)['url']


def local_file(host, url, user_id):
    parsed = urlsplit(url)
    filename = parsed.path.removeprefix('/media/')
    if parsed.netloc or not parsed.path.startswith('/media/') or not host.MEDIA_SAFE_NAME.fullmatch(filename):
        raise DepthError('无效的本地视频地址')
    host.validate_new_media(user_id, url)
    file = host.resolve_media_file(filename)
    if not file:
        raise DepthError('源视频文件不存在')
    with file.open('rb') as stream:
        if not host.sniff_media_mime(stream.read(65536)).startswith('video/'):
            raise DepthError('所选文件没有可识别的视频内容')
    return file


class DepthService:
    """Persistent job stages distinguish a new submission from polling or local recovery."""
    def __init__(self, host):
        self.host = host
        self.lock = threading.RLock()
        self.queue = deque()
        self.scheduled = set()
        self.workers = set()
        self.stop = threading.Event()
        self.local_runner = threading.Lock()

    def resume(self):
        with self.host.LOCK:
            pending = [dict(job) for job in self.host.index_jobs().values()
                       if job.get('providerProtocol') == PROTOCOL and job.get('status') in ACTIVE]
        for job in pending:
            self.schedule(job)

    def close(self):
        with self.host.LOCK:
            self.stop.set()
        with self.lock:
            self.queue.clear()
            self.scheduled.clear()
            workers = tuple(self.workers)
        for worker in workers:
            worker.join()

    def check_active(self):
        if self.stop.is_set():
            raise DepthPaused

    def check_accepting(self):
        if self.stop.is_set():
            raise DepthError('本地服务正在关闭，请在重新打开画布后重试', 503)

    def _rows(self):
        return self.host.read_file(self.host.DATA_DIR / 'mediakit-credentials.json', [])

    def _write_rows(self, rows):
        path = self.host.DATA_DIR / 'mediakit-credentials.json'
        self.host.write_file(path, rows)
        if os.name != 'nt':
            path.chmod(0o600)

    def _account_config(self, user_id):
        return {row.get('provider', DEFAULT_PROVIDER): row for row in self._rows() if row.get('userId') == user_id}

    def _selection(self, config):
        return next((p for p in PROVIDERS if config.get(p, {}).get('selected')), DEFAULT_PROVIDER)

    def settings(self, user_id):
        with self.host.LOCK:
            config = self._account_config(user_id)
        provider = self._selection(config)
        options = {}
        for p, label in PROVIDERS.items():
            row = config.get(p, {})
            if p in LOCAL_PROVIDERS:
                public = {**depth_local.local_status(self.host.ROOT, p), 'preset': row.get('preset', 'default')}
            else:
                public = {'configured': bool(row.get('apiKey'))}
            if p == 'fal':
                public['model'] = row.get('model', FAL_MODELS[0])
            options[p] = {**public, 'label': label, 'local': p in LOCAL_PROVIDERS}
        return {'provider': provider, 'configured': options[provider]['configured'], 'providers': options}

    def configure(self, user_id, data):
        provider = data.get('provider')
        if not isinstance(provider, str) or provider not in PROVIDERS:
            raise DepthError('请选择有效的深度提取方案')
        changes = {}
        if 'apiKey' in data:
            key = data['apiKey']
            if provider in LOCAL_PROVIDERS or not isinstance(key, str) or len(key) > 4096 or any(
                    not 32 < ord(c) < 127 for c in key.strip()):
                raise DepthError('服务凭据无效')
            changes['apiKey'] = key.strip()
        if 'model' in data:
            if provider != 'fal' or data['model'] not in FAL_MODELS:
                raise DepthError('不支持的 fal 模型')
            changes['model'] = data['model']
        if 'preset' in data:
            if provider not in LOCAL_PROVIDERS or data['preset'] not in ('default', 'low'):
                raise DepthError('不支持的本地推理设置')
            changes['preset'] = data['preset']
        with self.host.LOCK:
            self.check_accepting()
            rows = self._rows()
            record = {'userId': user_id, 'provider': provider}
            retained = []
            for row in rows:
                if row.get('userId') == user_id:
                    if row.get('provider', DEFAULT_PROVIDER) == provider:
                        record.update(row)
                        continue
                    row = {**row, 'selected': False}
                retained.append(row)
            if 'apiKey' in changes:
                record.pop('protectedApiKey', None)
            self._write_rows([*retained, {**record, **changes, 'selected': True}])

    def credential(self, user_id, replacement=None, provider=DEFAULT_PROVIDER):
        if replacement is not None:
            self.configure(user_id, {'provider': provider, 'apiKey': replacement})
        with self.host.LOCK:
            return self._account_config(user_id).get(provider, {}).get('apiKey', '')

    def submit(self, data, user_id, workspace_id):
        source = data.get('sourceUrl')
        project, node, token = (data.get(key) for key in ('projectId', 'nodeId', 'requestId'))
        if not all(isinstance(v, str) and TOKEN.fullmatch(v) for v in (project, node, token)):
            raise DepthError('缺少项目、输出节点或请求标识')
        if not isinstance(source, str) or len(source) > 8192:
            raise DepthError('请选择源视频')
        if source.startswith('/media/'):
            local_file(self.host, source, user_id)
        else:
            https_url(source)
        job = {'kind': 'video', 'providerProtocol': PROTOCOL, 'simulated': False,
               'modelName': '深度动作捕捉', 'title': '深度动作捕捉', 'userId': user_id,
               'workspaceId': workspace_id, 'projectId': project, 'outputId': node,
               'sourceVideos': [source], 'status': 'queued', 'stage': 'uploading',
               'createdAt': self.host.now(), 'progress': 0}
        for key in ('start', 'end'):
            value = data.get(key)
            if value is not None:
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                    raise DepthError('无效的视频截取区间')
                job[key] = value
        if 'end' in job and job['end'] <= job.get('start', 0):
            raise DepthError('截取结束时间应晚于开始时间')
        seed = json.dumps([user_id, workspace_id, project, token]).encode()
        job['id'] = 'job-depth-' + hashlib.sha256(seed).hexdigest()[:32]
        with self.host.LOCK:
            self.check_accepting()
            existing = self.host.index_jobs().get(job['id'])
            if existing:
                for key in ('sourceVideos', 'outputId', 'start', 'end'):
                    if existing.get(key) != job.get(key):
                        raise DepthError('同一请求标识已用于其他视频或区间', 409)
                if data.get('provider', DEFAULT_PROVIDER) != existing.get('depthProvider', DEFAULT_PROVIDER):
                    raise DepthError('该请求已使用其他深度提取方案', 409)
                job = dict(existing)
            else:
                if self.host.update_reserved():
                    raise DepthError('CanvasFlow 正在安装更新，请在重新打开应用后提交动作捕捉任务', 503)
                config = self._account_config(user_id)
                provider = self._selection(config)
                if data.get('provider', DEFAULT_PROVIDER) != provider:
                    raise DepthError('深度动作捕捉方案已更改，请重新打开后确认', 409)
                row = config.get(provider, {})
                job['depthProvider'] = provider
                if provider in LOCAL_PROVIDERS:
                    local = depth_local.local_status(self.host.ROOT, provider)
                    if not local['configured']:
                        raise DepthError(local['message'])
                    job['depthPreset'] = row.get('preset', 'default')
                elif not row.get('apiKey'):
                    raise DepthError('请先配置' + PROVIDERS[provider] + ' API Key')
                if provider == 'fal':
                    job['depthModel'] = row.get('model', FAL_MODELS[0])
                    if data.get('model', job['depthModel']) != job['depthModel']:
                        raise DepthError('fal 模型已更改，请重新打开后确认', 409)
                self.host.append_job(job)
        self.schedule(job)
        return job

    def recover(self, job):
        with self.host.LOCK:
            self.check_accepting()
            job = dict(self.host.index_jobs().get(job['id']) or job)
            if job['status'] == 'failed':
                if not job.get('recoverable') or not job.get('providerJobId'):
                    raise DepthError('该任务没有可继续取回的结果', 409)
                job.update(status='running', stage='recovering', error='', recoverable=False)
                self.host.append_job(job, depth_recovery=True)
        self.schedule(job)
        return job

    def schedule(self, job):
        if job['status'] not in ACTIVE:
            return
        key = job['id']
        with self.lock:
            if self.stop.is_set() or key in self.scheduled:
                return
            self.scheduled.add(key)
            self.queue.append(key)
            if len(self.workers) < 2:
                worker = threading.Thread(target=self._drain, daemon=True, name='CanvasFlow-MediaKit')
                self.workers.add(worker)
                worker.start()

    def _drain(self):
        while True:
            with self.lock:
                if self.stop.is_set() or not self.queue:
                    self.workers.discard(threading.current_thread())
                    return
                key = self.queue.popleft()
            try:
                with self.host.LOCK:
                    job = dict(self.host.index_jobs().get(key) or {})
                if job.get('status') in ACTIVE:
                    actor = self.host.STORAGE_ACTOR.set(job['userId'])
                    try:
                        self.process(job)
                    finally:
                        self.host.STORAGE_ACTOR.reset(actor)
            except Exception:
                # A failure writing storage must not consume a worker slot permanently.
                pass
            finally:
                with self.lock:
                    self.scheduled.discard(key)
            if not self.stop.is_set():
                try:
                    with self.host.LOCK:
                        latest = dict(self.host.index_jobs().get(key) or {})
                    if latest.get('stage') == 'recovering' and latest.get('status') == 'running':
                        self.schedule(latest)
                except (OSError, ValueError):
                    continue

    def _save(self, job, **fields):
        job.update(fields)
        self.host.append_job(job)

    def process(self, job):
        try:
            self.check_active()
            if job.get('depthProvider') in LOCAL_PROVIDERS:
                self.process_local(job)
                return
            if not job.get('providerJobId'):
                if job['stage'] == 'submitting':
                    raise DepthError('上次提交结果未知。请先核对服务商任务记录，避免重复提交')
                self.submit_upstream(job)
            self.check_active()
            self.fetch_result(job)
        except DepthPaused:
            return
        except Exception as exc:
            if self.stop.is_set():
                return
            message = str(exc) if isinstance(exc, (DepthError, ValueError)) else '深度视频处理失败，请检查网络、存储空间及媒体文件'
            self._save(job, status='failed', stage='failed', error=message,
                       recoverable=bool(job.get('providerJobId')) and not job.get('upstreamFailed'))

    def source_file(self, job):
        return source_video_file(job['sourceVideos'][0], job['userId'], check_media=self.host.validate_new_media,
                                 resolve_media=self.host.resolve_media_file, media_opener=self.host.open_media_url,
                                 size_limit=self.host.MEDIA_MAX_BYTES)

    def process_local(self, job):
        provider = job['depthProvider']
        with self.local_runner, self.source_file(job) as source:
            self.check_active()
            self._save(job, status='running', stage='local-inference')
            validate_video(self.host.ROOT, source, self.stop, job.get('start'), job.get('end'), provider)
            with selected_video_file(source, self.host.ROOT, job.get('start'), job.get('end')) as selected, \
                    tempfile.TemporaryDirectory(prefix='canvasflow-local-depth-') as work:
                output = Path(work) / 'depth.mp4'
                depth_local.run_local(self.host.ROOT, provider, selected, output, self.stop, job.get('depthPreset', 'default'))
                self.check_active()
                if not output.is_file() or not 0 < output.stat().st_size <= self.host.MEDIA_MAX_BYTES:
                    raise DepthError('本地提取没有生成有效大小的深度视频')
                video = self.host.save_media_blob(output.read_bytes(), 'video/mp4', '深度动作捕捉.mp4', owner_id=job['userId'])
                self._save(job, status='completed', stage='completed', progress=100, recoverable=False,
                           videoUrl=video['url'], finishedAt=self.host.now())

    def submit_upstream(self, job):
        provider = job.get('depthProvider', DEFAULT_PROVIDER)
        key = self.credential(job['userId'], provider=provider)
        if not key:
            raise DepthError('请先配置' + PROVIDERS[provider] + ' API Key')
        executable(self.host.ROOT, 'ffmpeg')
        with self.source_file(job) as source:
            self.check_active()
            validate_video(self.host.ROOT, source, self.stop, job.get('start'), job.get('end'), provider)
            with selected_video_file(source, self.host.ROOT, job.get('start'), job.get('end')) as selected:
                self.check_active()
                if selected != source:
                    validate_video(self.host.ROOT, selected, self.stop, provider=provider)
                if provider == 'fal':
                    count = run_media([executable(self.host.ROOT, 'ffprobe'), '-v', 'error', '-protocol_whitelist', 'file,pipe',
                                       '-select_streams', 'v:0', '-count_packets', '-show_entries', 'stream=nb_read_packets',
                                       '-of', 'csv=p=0', str(selected)], 90, self.stop).strip()
                    if not count.isdigit() or not 1 <= int(count) <= 2400:
                        raise DepthError('fal 每次最多处理 2400 帧，请截取较短的片段')
                file_id = upload_media(key, selected) if provider == DEFAULT_PROVIDER else depth_cloud.upload(provider, key, selected)
        self.check_active()
        self._save(job, status='running', stage='submitting')
        try:
            if provider == DEFAULT_PROVIDER:
                task_id = transport(key, SUBMIT, {'video_url': file_id, 'model': 'standard'}).get('task_id')
            else:
                task_id = depth_cloud.submit(provider, key, file_id, job.get('depthModel', FAL_MODELS[0]))
            if not isinstance(task_id, str) or not TOKEN.fullmatch(task_id):
                raise DepthError('服务商未返回有效任务标识', 502)
        except ValueError as exc:
            raise DepthError(str(exc) + '。请先核对服务商的任务记录', 502) from exc
        self._save(job, stage='processing', providerJobId=task_id, submittedAt=self.host.now(),
                   depthSubmittedTime=time.time())

    def fetch_result(self, job):
        master_url = job.get('depthMasterUrl', '')
        master = self.host.resolve_media_file(master_url.removeprefix('/media/')) if master_url else None
        if not master:
            url = job.get('depthOriginalUrl')
            if not url or job.get('depthExpiresAt', 0) <= time.time():
                provider = job.get('depthProvider', DEFAULT_PROVIDER)
                key = self.credential(job['userId'], provider=provider)
                if not key:
                    raise DepthError('请恢复当前账号的' + PROVIDERS[provider] + ' API Key 后继续取回')
                result = self.wait_for_result(key, job)
                url = https_url((result.get('result') or {}).get('video_url'))
                expires = result.get('expires_at')
                if isinstance(expires, (int, float)) and expires > 0 and expires <= time.time():
                    job['upstreamFailed'] = True
                    raise DepthError('深度视频的下载链接已过期，当前项目没有本地副本')
                if not isinstance(expires, (int, float)):
                    expires = job.get('depthSubmittedTime', time.time()) + 86400
                self._save(job, stage='downloading', depthOriginalUrl=url, depthExpiresAt=expires)
            self.check_active()
            try:
                saved = self.host.persist_media_url(url, name='depth-original.mp4')
            except ValueError as exc:
                if job.get('depthProvider', DEFAULT_PROVIDER) != DEFAULT_PROVIDER:
                    job['depthExpiresAt'] = 0
                raise DepthError('深度视频下载失败，可继续取回已有任务') from exc
            master = local_file(self.host, saved['url'], job['userId'])
            self._save(job, stage='transcoding', depthMasterUrl=saved['url'])
        self.check_active()
        video = playable_version(self.host, master, job['userId'], self.stop)
        self._save(job, status='completed', stage='completed', progress=100,
                   videoUrl=video, recoverable=False, finishedAt=self.host.now())

    def wait_for_result(self, key, job):
        for delay in range(360):
            self.check_active()
            provider = job.get('depthProvider', DEFAULT_PROVIDER)
            if provider == DEFAULT_PROVIDER:
                result = transport(key, '/api/v1/tasks/' + quote(job['providerJobId'], safe=''))
            else:
                result = depth_cloud.poll(provider, key, job['providerJobId'])
            state = result.get('status')
            if state == 'completed':
                return result
            if state in ('failed', 'cancelled', 'canceled', 'expired'):
                job['upstreamFailed'] = True
                raise DepthError(PROVIDERS[provider] + ' 任务失败或已过期，请查看服务商的任务记录')
            if self.stop.wait(min(12, 2 + delay)):
                raise DepthPaused
        raise DepthError('任务仍在处理，可稍后继续取回')


"""Cloud depth estimation for WaveSpeedAI and fal; persist only the provider's task ID."""

import json
import mimetypes
import re
from http.client import HTTPException
from pathlib import Path
from urllib import error, request

from network_security import check_network_url, http_origin, network_access, open_http_url


WAVE_API = 'https://api.wavespeed.ai/api/v3'
FAL_QUEUE = 'https://queue.fal.run/fal-ai/depth-anything-video'
FAL_UPLOAD = 'https://rest.fal.ai/storage/upload/initiate?storage_type=fal-cdn-v3'
FAL_MODELS = ('VDA-Small', 'VDA-Base', 'VDA-Large')
_PROVIDER_HOSTS = {'wavespeed': ('api.wavespeed.ai',), 'fal': ('queue.fal.run', 'rest.fal.ai')}
_TASK_ID = re.compile(r'[A-Za-z0-9_-]{1,100}')
_MAX_JSON = 512_000


class CloudDepthError(ValueError):
    def __init__(self, message, http_status=None):
        super().__init__(message)
        self.http_status = http_status


def _media_url(value):
    """Accept only HTTPS media, including signed public storage URLs with query parameters."""
    if isinstance(value, str) and 0 < len(value) <= 8192:
        try:
            if http_origin(value)[0] == 'https' and not any(ord(c) < 33 for c in value):
                with network_access('media'):
                    check_network_url(value)
                return value
        except (ValueError, error.URLError):
            pass
    raise CloudDepthError('深度服务返回了无效的公网 HTTPS 媒体地址')


def _json_request(provider, key, url, payload=None):
    origin = http_origin(url)
    if origin[0] != 'https' or origin[2] != 443 or origin[1] not in _PROVIDER_HOSTS.get(provider, ()):
        raise CloudDepthError('深度服务地址无效')
    if not key or not isinstance(key, str) or not all(32 < ord(c) < 127 for c in key):
        raise CloudDepthError('请配置所选深度服务的有效 API Key')
    auth = 'Key ' if provider == 'fal' else 'Bearer '
    req = request.Request(url, data=json.dumps(payload).encode() if payload is not None else None,
                          headers={'Authorization': auth + key, 'Content-Type': 'application/json'})
    req.same_origin_only = True
    try:
        with network_access('media'), open_http_url(req, timeout=60) as response:
            raw = response.read(_MAX_JSON + 1)
        if len(raw) > _MAX_JSON:
            raise ValueError
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError
        return result
    except error.HTTPError as exc:
        status = exc.code
        exc.close()
        raise CloudDepthError(f'{provider} 返回 HTTP {status}，请检查凭据、余额及任务状态', status) from None
    except (ValueError, OSError, HTTPException, error.URLError):
        raise CloudDepthError(f'无法读取 {provider} 的任务响应，请检查网络连接') from None


def _wave_data(key, path, payload=None):
    response = _json_request('wavespeed', key, WAVE_API + path, payload)
    data = response.get('data', response)
    if response.get('code', 200) != 200 or not isinstance(data, dict):
        raise CloudDepthError('WaveSpeedAI 未接受该请求，请检查凭据、余额及素材规格')
    return data


def upload(provider, key, path):
    """Upload selected file bytes once, without sending the provider key to cloud storage."""
    path = Path(path)
    size = path.stat().st_size
    mime = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
    name = 'video' + path.suffix.lower()
    headers = {'Content-Type': mime, 'Content-Length': str(size)}
    if provider == 'fal':
        ticket = _json_request(provider, key, FAL_UPLOAD, {'file_name': name, 'content_type': mime})
        upload_url = _media_url(ticket.get('upload_url'))
        download_url = _media_url(ticket.get('file_url'))
    elif provider == 'wavespeed':
        if size > 200 * 1024 * 1024:
            raise CloudDepthError('WaveSpeedAI 单文件上传上限为 200 MB，请先截取片段')
        ticket = _wave_data(key, '/media/uploads', {'filename': name, 'content_type': mime, 'size': size})
        target = ticket.get('upload')
        if not isinstance(target, dict) or target.get('method') != 'PUT':
            raise CloudDepthError('WaveSpeedAI 返回了无效的上传凭据')
        upload_url = _media_url(target.get('url'))
        download_url = _media_url(ticket.get('download_url'))
        supplied = target.get('headers') or {}
        if not isinstance(supplied, dict):
            raise CloudDepthError('WaveSpeedAI 返回了无效的上传请求头')
        for header, value in supplied.items():
            # The direct-upload API signs Content-Type and If-None-Match. Fail closed if
            # the contract changes, rather than passing credential or hop-by-hop headers.
            if header.lower() not in ('content-type', 'if-none-match') or not isinstance(value, str) or not value.isascii() or not value.isprintable():
                raise CloudDepthError('WaveSpeedAI 返回了不支持的上传请求头')
            headers[header.title()] = value
    else:
        raise CloudDepthError('所选深度服务不支持上传')
    try:
        with path.open('rb') as stream:
            req = request.Request(upload_url, method='PUT', data=stream, headers=headers)
            req.same_origin_only = True
            with network_access('media'), open_http_url(req, timeout=240):
                pass
    except (ValueError, OSError, HTTPException, error.URLError):
        raise CloudDepthError(f'向 {provider} 上传视频失败，请检查网络及文件大小') from None
    return download_url


def _task_id(value):
    if not isinstance(value, str) or not _TASK_ID.fullmatch(value):
        raise CloudDepthError('深度服务未返回有效任务编号')
    return value


def submit(provider, key, video_url, fal_model='VDA-Small'):
    video_url = _media_url(video_url)
    if provider == 'wavespeed':
        response = _wave_data(key, '/wavespeed-ai/depth-anything-v3/video',
                              {'video': video_url, 'colormap': 'grayscale'})
        return _task_id(response.get('id'))
    if provider == 'fal':
        if fal_model not in FAL_MODELS:
            raise CloudDepthError('请选择有效的 fal 深度模型')
        response = _json_request(provider, key, FAL_QUEUE, {
            'video_url': video_url, 'model': fal_model, 'colormap': 'grayscale', 'side_by_side': False})
        return _task_id(response.get('request_id'))
    raise CloudDepthError('所选深度服务不支持提交任务')


def poll(provider, key, task_id):
    """Read a durable job without replaying a submission. Keep transport failures recoverable."""
    task_id = _task_id(task_id)
    if provider == 'wavespeed':
        response = _wave_data(key, f'/predictions/{task_id}/result')
        state = response.get('status')
        if state in ('created', 'pending', 'queued', 'processing', 'running', 'in_progress'):
            return {'status': 'processing'}
        if state in ('failed', 'cancelled', 'canceled', 'timeout', 'deleted'):
            return {'status': 'failed'}
        if state != 'completed':
            raise CloudDepthError('WaveSpeedAI 返回了未知任务状态')
        outputs = response.get('outputs')
        url = outputs[0] if isinstance(outputs, list) and outputs else None
    elif provider == 'fal':
        path = FAL_QUEUE + '/requests/' + task_id
        status = _json_request(provider, key, path + '/status')
        state = status.get('status')
        if state in ('IN_QUEUE', 'IN_PROGRESS'):
            return {'status': 'processing'}
        if status.get('error') or state in ('FAILED', 'CANCELLED', 'CANCELED'):
            return {'status': 'failed'}
        if state != 'COMPLETED':
            raise CloudDepthError('fal 返回了未知任务状态')
        try:
            video = _json_request(provider, key, path).get('video')
        except CloudDepthError as exc:
            if exc.http_status in (400, 422):
                return {'status': 'failed'}
            raise
        url = video.get('url') if isinstance(video, dict) else None
    else:
        raise CloudDepthError('所选深度服务不支持查询任务')
    return {'status': 'completed', 'result': {'video_url': _media_url(url)}}


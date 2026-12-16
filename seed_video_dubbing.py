"""Translate a video's dialogue through the official Ark content generation API."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from fractions import Fraction
from http.client import HTTPException
import hashlib
import json
from pathlib import Path
from urllib import request
from urllib.parse import urlsplit

from file_formats import validate_asset_media
from network_security import private_url
from shot_breakdown import media_command
from video_prompt import _media_binary
import video_reference_store

MODEL = 'doubao-seed-audio-1-5-261128'
HOST = 'ark.cn-beijing.volces.com'
BASE_URL = f'https://{HOST}/api/v3'
API = BASE_URL + '/contents/generations'


def matches(entry):
    if not entry or entry.get('model') not in (MODEL, 'seed-audio-1.5') or entry.get('type') != 'tts':
        return False
    try:
        base = urlsplit(entry.get('baseUrl') or '')
        return (base.scheme == 'https' and base.hostname == HOST and base.port in (None, 443)
                and not (base.username or base.password or base.query or base.fragment)
                and base.path.rstrip('/') in ('', '/api/v3'))
    except ValueError:
        return False


def source_url(api, owner, spec, source, duration):
    if source.suffix.lower() not in ('.mp4', '.mov') or not 4 <= duration <= 360:
        raise ValueError('方舟翻配需要 4–360 秒、带有对白的 MP4 或 MOV 视频。')
    if source.stat().st_size > 200_000_000:
        raise ValueError('方舟翻配的 HTTPS 视频不能超过 200 MB。')
    info = media_command([_media_binary(api.ROOT, 'ffprobe'), '-v', 'error', '-protocol_whitelist', 'file,pipe',
                          '-select_streams', 'v:0', '-show_entries', 'stream=width,height,avg_frame_rate',
                          '-of', 'json', str(source)])
    try:
        stream = json.loads(info)['streams'][0]
        w, h = stream['width'], stream['height']
        fps = Fraction(stream['avg_frame_rate'])
        valid = (300 <= min(w, h) <= max(w, h) <= 6000 and 172800 <= w*h <= 2086876
                 and 0.4 <= w/h <= 2.5 and 12 <= fps <= 60)
    except (IndexError, KeyError, TypeError, ValueError, ZeroDivisionError):
        valid = False
    if not valid:
        raise ValueError('视频尺寸或帧率不符合方舟翻配要求，请使用 360p 至 1080p、12 至 60 fps 的视频。')
    url = spec['videoUrl']
    trimmed = spec.get('trimStart', 0) != 0 or spec.get('trimEnd') is not None
    if not trimmed and urlsplit(url).scheme in ('http', 'https') and not private_url(url):
        return url
    if not video_reference_store.configured():
        raise ValueError('方舟需要可访问的视频链接。本机视频或截取片段需配置私有视频中转存储，也可以使用未截取的公网视频。')
    if not trimmed and url.startswith('/media/'):
        return video_reference_store.publish(source, owner)
    # Temporary filenames repeat. Identical clips can share storage, different edits must not.
    with source.open('rb') as stream:
        object_name = hashlib.file_digest(stream, 'sha256').hexdigest()
    return video_reference_store.publish(source, owner, object_name=object_name)


def generate(api, entry, video_url, language, glossaries=None):
    payload = {'model': MODEL, 'content': [{'type':'video_url', 'role':'dubbing_video', 'video_url':{'url':video_url}}],
               'dubbing_config': {'target_language': language}, 'output_format':'wav', 'include':['video_url']}
    if glossaries:
        payload['dubbing_config']['glossaries'] = glossaries
    status, data, error = api.http_json_request(API, payload, api.auth_headers(entry), timeout=1800)
    if error or not 200 <= status < 300 or not isinstance(data, dict) or data.get('error'):
        if not status:
            raise ValueError('与方舟的连接中断，请先在方舟核对调用记录，再决定是否重新生成。')
        raise ValueError(f'方舟翻配请求失败（HTTP {status}），请检查模型权限、视频格式及地址有效期。')
    returned = data.get('content') or {}
    audios = returned.get('audios') if isinstance(returned, dict) else None
    audio = next((item.get('url') for item in audios if isinstance(item, dict) and item.get('url')), None) if isinstance(audios, list) else None
    video = returned.get('video_url') if isinstance(returned, dict) else None
    if not audio and not video:
        raise ValueError('方舟没有返回翻配视频或音轨。')
    return video, audio


def store_output(api, url, kind, path, owner):
    if not isinstance(url, str) or urlsplit(url).scheme != 'https':
        raise ValueError('方舟返回的媒体下载地址无效。')
    limit = min(api.MEDIA_MAX_BYTES, api.MEDIA_FETCH_MAX_BYTES)
    with api.open_media_url(request.Request(url), timeout=180) as response, path.open('wb') as output:
        size = response.headers.get('Content-Length', '')
        expected = int(size) if size.isdecimal() else None
        if expected is not None and not 0 < expected <= limit:
            raise ValueError('翻配文件为空或超过本地素材上限。')
        total = 0
        while chunk := response.read(1024 * 1024):
            total += len(chunk)
            if total > limit:
                raise ValueError('翻配文件超过本地素材上限。')
            output.write(chunk)
    if expected is not None and total != expected:
        raise ValueError('翻配文件下载不完整。')
    validate_asset_media(kind, path=path)
    mime = {'.mp4':'video/mp4', '.mov':'video/quicktime', '.wav':'audio/wav'}[path.suffix]
    return api.save_media_blob(path.read_bytes(), mime, path.name, owner_id=owner)['url']


def run(api, entry, owner, spec, source, folder, duration, record, publish):
    url = source_url(api, owner, spec, source, duration)
    with ThreadPoolExecutor(max_workers=2) as pool:
        glossaries = spec.get('glossaries', {})
        tasks = {pool.submit(generate, api, entry, url, lang, glossaries.get(lang)):lang for lang in spec['languages']}
        for task in as_completed(tasks):
            lang = tasks[task]
            result = {'language':lang, 'duration':duration}
            failures = []
            try:
                video, audio = task.result()
                for link, key, kind, ext in ((video, 'url', 'video', source.suffix.lower()), (audio, 'audioUrl', 'audio', '.wav')):
                    if not link:
                        continue
                    path = Path(folder) / f'翻配-{lang}{ext}'
                    try:
                        result[key] = store_output(api, link, kind, path, owner)
                    except (ValueError, api.StorageError, OSError, HTTPException):
                        failures.append('无法下载或保存翻配' + ('视频' if kind == 'video' else '音轨'))
                    finally:
                        path.unlink(missing_ok=True)
            except (ValueError, OSError, HTTPException) as error:
                failures.append(str(error) if isinstance(error, ValueError) else '无法连接方舟翻配服务。')
            if result.get('url') or result.get('audioUrl'):
                record['results'].append(result)
            if failures:
                record['errors'].append({'language':lang, 'message':'；'.join(failures)})
            publish(record)
    record['status'] = ('partial' if record['errors'] else 'succeeded') if record['results'] else 'failed'
    if not record['results'] and record['errors']:
        record['message'] = record['errors'][0]['message']

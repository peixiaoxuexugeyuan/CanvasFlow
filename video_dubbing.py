"""Manage multilingual dubbing jobs and the native ElevenLabs transport."""
import hashlib
from http.client import HTTPException
import json
import math
from contextlib import closing
from functools import lru_cache
from itertools import chain
from pathlib import Path
import re
import sqlite3
import tempfile
import time
from urllib import request
from urllib.parse import urlsplit
import uuid

from file_formats import validate_asset_media
from shot_breakdown import media_command, probe
from video_prompt import _media_binary

BASE_URL = 'https://api.elevenlabs.io/v1'
API = BASE_URL + '/dubbing/project'
MODEL = 'dubbing_v2'
REMOTE_PROVIDERS = ('seed-audio', 'elevenlabs')
PROVIDERS = ('local', *REMOTE_PROVIDERS)
CONFIG_HINT = '请在「偏好设置 → 多语种翻配」中配置可用的翻配服务。'
_PROCESS = uuid.uuid4().hex
LANGUAGES = frozenset('zh en ja ko es-MX es-ES de fr pt-BR pt-PT th id vi ms ar fil it ru nl pl tr sv fi da no cs hu el ro hi'.split())
JOB_ID = re.compile('[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}')


def apply_preferences(account, owner, changes):
    from local_video_dubbing import profile
    if changes.keys() - {'provider', 'credentials', 'localProfile'}:
        raise ValueError('翻配设置包含不支持的字段。')
    if 'provider' in changes and changes['provider'] not in ('auto', *PROVIDERS):
        raise ValueError('请选择有效的翻配服务。')
    credentials = changes.get('credentials', {})
    if not isinstance(credentials, dict) or credentials.keys() - set(REMOTE_PROVIDERS):
        raise ValueError('请选择有效的凭据所属服务。')

    result = {}
    for provider in PROVIDERS:
        row = dict(account.get(provider, {}), userId=owner, provider=provider)
        if 'provider' in changes:
            row['selected'] = changes['provider'] == provider
        if provider in credentials:
            update = credentials[provider]
            if not isinstance(update, dict):
                raise ValueError('翻配服务凭据无效。')
            if update.keys() == {'apiKey'}:
                key = update['apiKey']
                if not isinstance(key, str) or not re.fullmatch(r'[!-~]{1,4096}', key.strip()):
                    raise ValueError('请输入有效的翻配服务 API Key。')
                row['apiKey'] = key.strip()
            elif update.keys() == {'clear'} and update['clear'] is True:
                row.pop('apiKey', None)
            else:
                raise ValueError('请填写新凭据或明确选择清除凭据。')
            row.pop('protectedApiKey', None)
        if provider == 'local' and 'localProfile' in changes:
            if changes['localProfile'] is None:
                row.pop('localProfile', None)
            else:
                row['localProfile'] = profile(changes['localProfile'])
        if row.get('selected') or row.get('apiKey') or row.get('protectedApiKey') or row.get('localProfile'):
            result[provider] = row
    return result


def dubbing_glossaries(value, languages):
    if not isinstance(value, dict) or any(lang not in languages for lang in value):
        raise ValueError('术语表只能用于已选择的目标语言。')
    result = {}
    for language, pairs in value.items():
        if not isinstance(pairs, list) or len(pairs) > 20:
            raise ValueError('每种语言最多可添加 20 组术语。')
        for pair in pairs:
            if not isinstance(pair, dict) or pair.keys() != {'source', 'target'}:
                raise ValueError('请填写术语的原文和译文。')
            terms = {}
            for field in ('source', 'target'):
                term = pair[field]
                if not isinstance(term, str) or not term.strip():
                    raise ValueError('请填写术语的原文和译文。')
                term = term.strip()
                if len(term) > 50 or len(term.split()) > 5:
                    raise ValueError('每个术语最多 50 个字符、5 个单词。')
                terms[field] = term
            result.setdefault(language, []).append(terms)
    return result


def parameters(incoming):
    langs = incoming.get('languages')
    if (not isinstance(langs, list) or not 1 <= len(langs) <= 8
            or any(not isinstance(code, str) or code not in LANGUAGES for code in langs)
            or len(set(langs)) != len(langs)):
        raise ValueError('请选择 1–8 个不同的目标语言。')
    source = incoming.get('videoUrl')
    if not isinstance(source, str) or not source or len(source) > 8192:
        raise ValueError('来源视频地址无效。')
    source_id = incoming.get('sourceId')
    if not isinstance(source_id, str) or not 1 <= len(source_id) <= 128:
        raise ValueError('请选择来源视频节点。')
    spec = dict(languages=langs[:], videoUrl=source, sourceId=source_id)
    style = incoming.get('translationPrompt', '')
    if not isinstance(style, str) or len(style) > 4000:
        raise ValueError('翻配提示词应为不超过 4000 字的文本。')
    if style.strip():
        spec['translationPrompt'] = style.strip()
    glossaries = dubbing_glossaries(incoming.get('glossaries', {}), langs)
    if glossaries:
        spec['glossaries'] = glossaries
    for key in ('trimStart','trimEnd'):
        val = incoming.get(key)
        if val is not None:
            if type(val) not in (int,float) or not math.isfinite(val) or val < 0:
                raise ValueError('截取时间无效。')
            spec[key] = val
    return spec


def identifier(value):
    if not isinstance(value, str) or not JOB_ID.fullmatch(value):
        raise ValueError('翻配任务编号无效。')
    return value


def media_identity(url):
    return str(url).split('?', 1)[0] if str(url).startswith('/media/') else url


def fingerprint(spec):
    data = dict(spec, videoUrl=media_identity(spec['videoUrl']))
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


class Jobs:
    """One durable claim per submission. Polling and reconnecting never create a paid dub."""
    def __init__(self, path, process=_PROCESS):
        self.path, self.process = path, process
        with closing(sqlite3.connect(path, timeout=15)) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS dubs (
                owner TEXT, workspace TEXT, project TEXT, id TEXT, fingerprint TEXT,
                process TEXT, payload TEXT, PRIMARY KEY(owner, workspace, project, id))''')
            for row, raw in db.execute('SELECT rowid,payload FROM dubs WHERE process<>? AND json_extract(payload,\'$.status\')=\'running\'', (process,)).fetchall():
                data = json.loads(raw)
                data.update(status='partial' if data['results'] else 'failed', message='本地服务在翻配期间重启。已保存的结果可以继续使用，请核查供应商任务后再重试。')
                db.execute('UPDATE dubs SET payload=? WHERE rowid=?', (json.dumps(data), row))

    where = 'owner=? AND workspace=? AND project=? AND id=?'

    def get(self, key, signature=None):
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            row = db.execute('SELECT fingerprint,payload FROM dubs WHERE '+self.where,key).fetchone()
        if row and signature is not None and row[0] != signature:
            raise ValueError('该任务编号已经用于另一组翻配参数。')
        return json.loads(row[1]) if row else None

    def claim(self, key, signature):
        data = {'jobId':key[-1], 'status':'running', 'results':[], 'errors':[]}
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            inserted = db.execute('INSERT INTO dubs VALUES (?,?,?,?,?,?,?) ON CONFLICT DO NOTHING',
                                  (*key, signature, self.process, json.dumps(data))).rowcount
        return data if inserted else None

    def save(self, key, data):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute('UPDATE dubs SET payload=? WHERE '+self.where+" AND process=? AND json_extract(payload,'$.status')='running'",
                       (json.dumps(data),*key,self.process))


@lru_cache(maxsize=1)
def jobs(directory):
    return Jobs(directory/'video-dubbing.sqlite3')


def provider_id(data, key):
    value = data.get(key) if isinstance(data, dict) else None
    if not isinstance(value, str) or not re.fullmatch('[a-zA-Z0-9_-]{1,180}', value):
        raise ValueError('翻配服务没有返回有效的任务编号，请在供应商后台确认任务。')
    return value


def reply(result):
    status, data, error = result
    if error or not (200 <= status < 300) or not isinstance(data,dict):
        raise ValueError(str(error or '翻配服务返回异常响应')[:500])
    return data


def language_outputs(api, targets, headers):
    pending = targets.copy()
    deadline = time.monotonic() + 7200
    while pending and time.monotonic() < deadline:
        for lang, endpoint in list(pending.items()):
            status, data, error = api.http_json_request(endpoint, headers=headers, timeout=45)
            if status in (0,429,500,502,503,504):
                continue
            try:
                item = reply((status,data,error))
                if item.get('status') in ('queued','processing'):
                    continue
                if item.get('status') != 'completed':
                    raise ValueError('供应商未能完成该语言的翻配。')
                url = (item.get('outputs') or {}).get('lossless_audio')
                if not isinstance(url,str) or urlsplit(url).scheme != 'https':
                    raise ValueError('供应商没有返回可下载的翻配音轨。')
            except ValueError as error:
                yield lang, None, str(error)
            else:
                yield lang, url, None
            del pending[lang]
        if pending:
            time.sleep(5)
    for lang in pending:
        yield lang, None, '等待翻配结果超时，请在供应商后台查看任务。'


def download_audio(opener, url, dest, limit):
    # The signed CDN URL gets no provider credentials and goes through the media outbound policy.
    with opener(request.Request(url, headers={'User-Agent':'CanvasFlow/1.0'}), timeout=180) as response, dest.open('wb') as out:
        declared = response.headers.get('Content-Length')
        expected = int(declared) if declared and declared.isdecimal() else None
        if expected is not None and expected > limit:
            raise ValueError('翻配音轨超过本地素材大小上限。')
        total = 0
        while chunk := response.read(1024 * 1024):
            total += len(chunk)
            if total > limit:
                raise ValueError('翻配音轨超过本地素材大小上限。')
            out.write(chunk)
        if not total or (expected is not None and total != expected):
            raise ValueError('下载到的翻配音轨不完整。')
    with dest.open('rb') as stream:
        header = stream.read(12)
    if header[:4] == b'fLaC':
        return 'flac'
    if header[:4] in (b'RIFF',b'RF64') and header[8:12] == b'WAVE':
        return 'wav'
    raise ValueError('供应商返回的文件不是有效的无损翻配音轨。')


def run(api, entry, owner, spec, source, folder, duration, record, publish):
    ffmpeg = _media_binary(api.ROOT,'ffmpeg')
    input_args = ['-nostdin','-v','error','-protocol_whitelist','file,pipe']
    # Send only the soundtrack; the original video pixels stay in the local workspace.
    soundtrack = folder/'input.mp3'
    media_command([ffmpeg,*input_args,'-i',str(source),'-map','0:a:0','-vn','-c:a','libmp3lame','-b:a','128k',
                   '-fs',str(api.MEDIA_MAX_BYTES + 1),str(soundtrack)], timeout=600)
    if not 0 < soundtrack.stat().st_size <= api.MEDIA_MAX_BYTES:
        raise ValueError('提取的音轨为空或超过本地素材大小上限。')
    boundary = uuid.uuid4().hex
    prefix = (f'--{boundary}\r\nContent-Disposition: form-data; name="model_id"\r\n\r\n{MODEL}\r\n'
              f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="source.mp3"\r\nContent-Type: audio/mpeg\r\n\r\n').encode()
    headers = api.eleven_headers(entry)
    upload_headers = api.eleven_headers(entry)
    upload_headers['Content-Type'] = 'multipart/form-data; boundary='+boundary
    suffix = f'\r\n--{boundary}--\r\n'.encode()
    upload_headers['Content-Length'] = str(len(prefix) + soundtrack.stat().st_size + len(suffix))
    with soundtrack.open('rb') as track:
        body = chain((prefix,), iter(lambda: track.read(1024*1024), b''), (suffix,))
        data = reply(api.http_body_request(API,body,upload_headers,timeout=180))
    upstream = API+'/'+provider_id(data,'project_id')+'/language'
    targets = {}
    for lang in spec['languages']:
        try:
            result = reply(api.http_json_request(upstream, {'target_language':lang}, headers, timeout=90))
            targets[lang] = upstream+'/'+provider_id(result,'language_id')
        except ValueError as error:
            record['errors'].append({'language':lang,'message':str(error)})
            publish(record)
    for lang, audio_url, error in language_outputs(api, targets, headers):
        try:
            if error:
                raise ValueError(error)
            with tempfile.TemporaryDirectory(dir=folder) as temp:
                temp = Path(temp)
                raw_audio, audio, out = temp/'download', temp/'dub.m4a', temp/'dub.mp4'
                audio_format = download_audio(api.open_media_url, audio_url, raw_audio, api.MEDIA_FETCH_MAX_BYTES)
                media_command([ffmpeg,*input_args,'-xerror','-f',audio_format,'-i',str(raw_audio),'-map','0:a:0',
                               '-c:a','aac','-af','apad','-t',str(duration),'-fs',str(api.MEDIA_MAX_BYTES+1),
                               '-movflags','+faststart',str(audio)],timeout=600)
                if audio.stat().st_size > api.MEDIA_MAX_BYTES:
                    raise ValueError('翻配音轨超过本地素材大小上限。')
                validate_asset_media('audio', path=audio)
                audio_media = api.save_media_blob(audio.read_bytes(),'audio/mp4',f'翻配-{lang}.m4a',owner_id=owner)
                result = {'language':lang,'audioUrl':audio_media['url'],'duration':duration}
                record['results'].append(result)
                args = [ffmpeg,*input_args,'-xerror','-i',str(source),'-protocol_whitelist','file,pipe','-i',str(audio),
                        '-map','0:v:0','-map','1:a:0','-c:a','copy','-t',str(duration),
                        '-fs',str(api.MEDIA_MAX_BYTES+1),'-movflags','+faststart','-y']
                try:
                    media_command([*args,'-c:v','copy',str(out)],timeout=600)
                except ValueError:
                    media_command([*args,'-c:v','libx264','-preset','veryfast',str(out)],timeout=600)
                actual, has_audio = probe(out,api.ROOT)
                if not has_audio or abs(actual-duration)>max(.25, duration*.001) or out.stat().st_size > api.MEDIA_MAX_BYTES:
                    raise ValueError('翻配视频不完整或超过本地素材大小上限。')
                media = api.save_media_blob(out.read_bytes(),'video/mp4',f'翻配-{lang}.mp4',owner_id=owner)
                result.update(url=media['url'],duration=actual)
        except (ValueError, OSError, HTTPException, api.StorageError) as error:
            detail = str(error) if not isinstance(error,(OSError,HTTPException)) else '无法下载或保存翻配音轨。'
            record['errors'].append({'language':lang,'message':detail})
        publish(record)
    record['status'] = ('partial' if record['errors'] else 'succeeded') if record['results'] else 'failed'
    if not record['results']:
        record['message'] = record['errors'][0]['message']


def worker(api, owner, spec, entry, ledger, key, record):
    from video_prompt import selected_video_file, source_video_file
    try:
        with source_video_file(spec['videoUrl'], owner, check_media=api.validate_new_media, resolve_media=api.resolve_media_file,
                               media_opener=api.open_media_url, size_limit=api.MEDIA_FETCH_MAX_BYTES) as source:
            validate_asset_media('video', path=source)
            full_duration, has_audio = probe(source,api.ROOT)
            start, end = spec.get('trimStart',0), spec.get('trimEnd',full_duration)
            if not has_audio:
                raise ValueError('来源视频没有音轨，无法翻配。')
            if not 0 <= start < end <= full_duration+.05:
                raise ValueError('截取范围必须在来源视频时长以内。')
            with selected_video_file(source, api.ROOT, spec.get('trimStart'), spec.get('trimEnd')) as clip, tempfile.TemporaryDirectory(prefix='canvasflow-dub-') as tmp:
                duration = probe(clip, api.ROOT)[0] if clip != source else full_duration
                import local_video_dubbing
                import seed_video_dubbing
                generate = run
                if entry.get('localDubbing'):
                    generate = local_video_dubbing.run
                elif seed_video_dubbing.matches(entry):
                    generate = seed_video_dubbing.run
                generate(api, entry, owner, spec, clip, Path(tmp), duration, record, lambda data: ledger.save(key,data))
    except Exception as error:
        message = str(error) if isinstance(error,(ValueError,api.StorageError)) else '视频翻配失败，请检查本地媒体服务或供应商任务。'
        record.update(status='partial' if record['results'] else 'failed',message=message)
    finally:
        ledger.save(key,record)


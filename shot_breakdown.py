"""Create editable shot, camera and sound reference materials from a video analysis."""
import json
import math
import re
import subprocess
import sqlite3
import tempfile
import time
import uuid
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from video_prompt import VideoServiceError, _media_binary


DIMENSIONS = {'storyboard': '叙事分镜', 'cameraMoves': '运镜动作', 'musicRef': '音乐参考'}
_PROCESS = uuid.uuid4().hex


class RequestLedger:
    """A request owns one provider call, including across disconnects or process restarts."""
    where = 'owner=? AND workspace=? AND project=? AND node=? AND request=?'

    def __init__(self, path, process=_PROCESS):
        self.path, self.process = path, process
        with closing(sqlite3.connect(path, timeout=15)) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS requests (
                owner TEXT, workspace TEXT, project TEXT, node TEXT, request TEXT,
                process TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(owner,workspace,project,node,request))''')
            # CanvasFlow exclusively locks its data directory for each server's lifetime.
            db.execute("UPDATE requests SET status='failed',payload=? WHERE status='running' AND process<>?",
                       (json.dumps({'message':'拉片期间本地服务已重启，无法确认上次分析结果。'}), process))

    def status(self, key):
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            row = db.execute('SELECT status,payload FROM requests WHERE '+self.where,key).fetchone()
        return {'status':row[0], **json.loads(row[1])} if row else {'status':'missing'}

    def claim(self, key):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            return db.execute("INSERT INTO requests VALUES (?,?,?,?,?,?,'running','{}') ON CONFLICT DO NOTHING",
                              (*key,self.process)).rowcount == 1

    def finish(self, key, result):
        status = result['status']
        if status not in ('completed','failed'):
            raise ValueError('无效拉片状态')
        payload = {k:v for k,v in result.items() if k != 'status'}
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute('UPDATE requests SET status=?,payload=? WHERE '+self.where+" AND process=? AND status='running'",
                       (status,json.dumps(payload,ensure_ascii=False),*key,self.process))


@lru_cache(maxsize=1)
def request_ledger(directory):
    return RequestLedger(directory / 'shot-breakdown.sqlite3')


def request_id(value):
    if not isinstance(value, str) or len(value) != 36:
        raise ValueError('无效的拉片请求编号')
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        raise ValueError('无效的拉片请求编号') from None
    if str(parsed) != value or parsed.version != 4:
        raise ValueError('无效的拉片请求编号')
    return value


def request_marker(value):
    if not isinstance(value, dict):
        raise ValueError('拉片请求参数无效')
    marker = {'id':request_id(value.get('id')), 'dimensions':chosen_dimensions(value.get('dimensions'))}
    for key, limit in (('modelId',200),('sourceId',100),('videoUrl',8192)):
        item = value.get(key)
        if not isinstance(item,str) or not item.strip() or len(item)>limit:
            raise ValueError('拉片请求参数无效')
        marker[key] = item
    prompt = value.get('analysisPrompt', '')
    if not isinstance(prompt, str) or len(prompt) > 4000:
        raise ValueError('拉片分析提示词应为不超过 4000 字的文本')
    if prompt.strip():
        marker['analysisPrompt'] = prompt.strip()
    url = marker['videoUrl']
    if not re.fullmatch(r'/media/[\w-][\w.-]*', url):
        parts = urlsplit(url)
        if parts.scheme not in ('https','http') or not parts.hostname or parts.username is not None or '\\' in url:
            raise ValueError('视频来源地址无效')
    if value.get('trimStart') is not None or value.get('trimEnd') is not None:
        start, end = value.get('trimStart',0), value.get('trimEnd')
        if any(type(v) not in (int,float) or not math.isfinite(v) for v in (start,end)) or not 0 <= start < end:
            raise ValueError('视频截取范围无效')
        marker.update(trimStart=start, trimEnd=end)
    return marker


def validate_saved_request(project, node, payload):
    marker = request_marker({**payload, 'id':payload.get('requestId')})
    if marker != node.get('breakdownRequest'):
        raise ValueError('请先保存拉片节点的请求参数，再开始分析。')
    nodes = {item['id']:item for item in project.get('nodes',[])}
    source = next((nodes[e['source']] for e in reversed(project.get('edges',[]))
                   if e.get('target')==node['id'] and nodes.get(e.get('source'),{}).get('type') in ('model','output')
                   and nodes[e['source']].get('videoUrl')), None)
    if not source or source['id']!=marker['sourceId'] or source.get('videoUrl')!=marker['videoUrl']:
        raise ValueError('来源视频已更换或断开，请重新选择。')
    if source.get('trimEnd') != marker.get('trimEnd') or source.get('trimStart',0)!=marker.get('trimStart',0):
        raise ValueError('来源视频的截取范围已更改。')
    if chosen_dimensions(node.get('breakdownDimensions',list(DIMENSIONS))) != marker['dimensions']:
        raise ValueError('拉片维度已更改。')
    if node.get('breakdownModel') and node['breakdownModel']!=marker['modelId']:
        raise ValueError('拉片模型已更改。')
    return marker


def segment_limit(duration):
    return min(120, max(1, math.ceil(duration * 4)))


def chosen_dimensions(values):
    if not isinstance(values, list) or not values or any(not isinstance(v, str) or v not in DIMENSIONS for v in values):
        raise ValueError('请选择有效的拉片维度')
    return [key for key in DIMENSIONS if key in values]


def media_command(command, timeout=60):
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                check=True, timeout=timeout, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError('本地媒体工具无法读取该视频或音轨') from error
    return result.stdout


def probe(path, root):
    raw = media_command([_media_binary(root, 'ffprobe'), '-v', 'error', '-protocol_whitelist', 'file,pipe',
                        '-show_entries', 'stream=codec_type:format=duration', '-of', 'json', str(path)])
    try:
        metadata = json.loads(raw)
        duration = float(metadata['format']['duration'])
        kinds = {stream['codec_type'] for stream in metadata['streams']}
        if not math.isfinite(duration) or duration <= 0 or 'video' not in kinds:
            raise ValueError
    except (KeyError, ValueError, TypeError) as error:
        raise ValueError('素材缺少可识别的视频画面或时长') from error
    return duration, 'audio' in kinds


def detect_scene_cuts(path, root, duration, *, start=0):
    """Read hard-cut timestamps from decoded frames, independently of sample spacing."""
    limit = segment_limit(duration) - 1
    if not limit:
        return []
    try:
        report = media_command([
            _media_binary(root, 'ffmpeg'), '-v', 'error', '-nostdin', '-protocol_whitelist', 'file,pipe',
            '-ss', f'{start:.9f}', '-t', f'{duration:.9f}', '-i', str(path), '-map', '0:v:0', '-an', '-vf',
            "scale=320:180:force_original_aspect_ratio=decrease,select='gt(scene,0.30)',metadata=print:file=-",
            '-frames:v', str(limit), '-f', 'null', '-',
        ])
    except ValueError:
        return []
    times = (float(value) for value in re.findall(rb'pts_time:(\d+(?:\.\d+)?(?:e[+-]?\d+)?)\s', report))
    return sorted({value for value in times if 0 < value < duration})


def align_visual_boundaries(groups, cuts):
    """Correct nearby segment joins while keeping meaningful motion changes within a shot."""
    if not cuts:
        return
    for group in groups:
        if group['key'] not in ('storyboard', 'cameraMoves'):
            continue
        for left, right in zip(group['items'], group['items'][1:]):
            join = (left['end'] + right['start']) / 2
            cut = min(cuts, key=lambda time: abs(time - join))
            if (left['start'] < cut < right['end']
                    and max(abs(left['end'] - cut), abs(right['start'] - cut)) <= .35):
                left['end'] = right['start'] = cut


def instruction(dimensions, duration, has_audio, *, frame_times=None, scene_cuts=(), analysis_prompt=""):
    fields = '、'.join(f'{key}（{DIMENSIONS[key]}）' for key in dimensions)
    if frame_times is None:
        source = '所附片段'
        sound = ('音乐参考仅记录实际听到的音乐、节奏和与画面的关系，区分音乐、对白及环境音，缺乏音乐时说明。'
                 + ('' if has_audio else '文件没有音轨，请如实注明。'))
        timing = ''
    else:
        source = '参考画面所属片段'
        sound = '仅提供静帧。视觉分组无需提及音轨、音乐、对白或环境音，也不要判断原文件是否有音轨。'
        timing = ('图片依次对应片段内的时间点（秒）：' + '、'.join(f'{value:.3f}' for value in frame_times)
                  + '。时间只写入 start 和 end；文字描述避免复述具体秒数。')
        if scene_cuts:
            timing += ('本机已在解码画面上测得硬切点（秒）：'
                       + '、'.join(f'{value:.3f}' for value in scene_cuts)
                       + '。叙事分镜在这些硬切点分段，前一段结束时间与后一段开始时间用测得的切点。')
    return (f'拉片一下这个视频。拆解维度：{"、".join(DIMENSIONS[k] for k in dimensions)}。'
            f'{source}时长 {duration:.3f} 秒，以片段开头为 0 秒。'
            + (analysis_prompt.strip() + '\n' if analysis_prompt.strip() else
                '按实际切镜和动作变化划分有意义的时间段。叙事分镜描述构图、人物、动作、景别、光色和剪辑；'
                '运镜动作区分人物和摄影机的移动，注明方向、速度和时机；')
            + sound + timing
            + f'仅返回 JSON 对象，键为本次选择的 {fields}。每个键为非空数组，数组元素是'
              '{"start":开始秒数,"end":结束秒数,"text":"这段的中文拆解"}。时间使用数字并按时间排序。'
            + f'每个维度最多 {segment_limit(duration)} 段，超过时合并相邻镜头。')


def parse_result(text, dimensions, duration, has_audio):
    # Both supported providers may wrap JSON in a Markdown fence.
    plain = text.strip()
    fence = re.fullmatch(r'```(?:json)?\s*(.*?)\s*```', plain, flags=re.S | re.I)
    try:
        data = json.loads(fence.group(1) if fence else plain)
        if not isinstance(data, dict):
            raise ValueError
        groups = []
        for key in dimensions:
            entries = data.get(key)
            if key == 'musicRef' and not has_audio:
                entries = [{'start': 0, 'end': duration, 'text': '视频没有音轨。'}]
            if not isinstance(entries, list) or not 1 <= len(entries) <= segment_limit(duration):
                raise ValueError
            items = []
            for row in entries:
                if not isinstance(row, dict) or not isinstance(row.get('text'), str) or not row['text'].strip():
                    raise ValueError
                start, end = row.get('start'), row.get('end')
                if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in (start, end)):
                    raise ValueError
                start, end = max(0.0, start), min(duration, end)
                if end <= start:
                    raise ValueError
                items.append({'start': start, 'end': end, 'text': row['text'].strip()})
            groups.append({'key': key, 'title': DIMENSIONS[key], 'items': sorted(items, key=lambda item: item['start'])})
    except (ValueError, TypeError) as error:
        raise VideoServiceError('模型未返回有效的分段拉片结果。请检查所选模型的视频理解能力。') from error
    return groups


def attach_media(groups, path, root, source_url, offset, has_audio, save_blob, size_limit):
    ffmpeg = _media_binary(root, 'ffmpeg')
    command = [ffmpeg, '-v', 'error', '-nostdin', '-protocol_whitelist', 'file,pipe']
    warnings = []
    frame_deadline = None
    for group in groups:
        if group['key'] == 'musicRef' and has_audio:
            try:
                with tempfile.TemporaryDirectory(prefix='canvasflow-soundtrack-') as folder:
                    audio = Path(folder) / 'soundtrack.mp3'
                    media_command([*command, '-i', str(path), '-vn', '-map', '0:a:0', '-c:a', 'libmp3lame',
                                   '-b:a', '128k', '-fs', str(size_limit + 1), str(audio)], timeout=180)
                    if not 0 < audio.stat().st_size <= size_limit:
                        raise ValueError
                    group['audioUrl'] = save_blob(audio.read_bytes(), 'audio/mpeg', '拉片音轨.mp3')['url']
            except (ValueError, OSError):
                warnings.append('音轨未能导出，音乐参考文字已保留。')
        for item in group['items']:
            if group['key'] == 'storyboard':
                try:
                    if frame_deadline is None:
                        frame_deadline = time.monotonic() + 120
                    remaining = frame_deadline - time.monotonic()
                    if remaining <= 0:
                        raise ValueError
                    timestamp = (item['start'] + item['end']) / 2
                    jpeg = media_command([*command, '-ss', f'{timestamp:.6f}', '-noaccurate_seek', '-i', str(path),
                                          '-map', '0:v:0', '-an', '-frames:v', '1', '-vf',
                                          "tpad=stop_mode=clone:stop_duration=1,fps=10:start_time=0:round=up,"
                                          "scale='min(768,iw)':'min(768,ih)':force_original_aspect_ratio=decrease",
                                          '-c:v', 'mjpeg', '-f', 'image2pipe', 'pipe:1'], timeout=min(30, remaining))
                    if not jpeg.startswith(b'\xff\xd8') or not jpeg.endswith(b'\xff\xd9'):
                        raise ValueError
                    item['imageUrl'] = save_blob(jpeg, 'image/jpeg', '拉片分镜.jpg')['url']
                except (ValueError, OSError):
                    if not warnings or warnings[-1] != '部分分镜画面未能导出，分镜文字已保留。':
                        warnings.append('部分分镜画面未能导出，分镜文字已保留。')
            elif group['key'] == 'cameraMoves':
                item['videoUrl'] = source_url
            item['start'] += offset
            item['end'] += offset
    return warnings


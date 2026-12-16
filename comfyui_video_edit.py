"""Run user-configured video-edit workflows on a loopback ComfyUI server."""
import json
import re
import tempfile
from pathlib import Path
import uuid
from urllib.parse import urlencode, urlsplit

from file_formats import validate_asset_media
from local_media_http import loopback_base, read, read_json, upload
from shot_breakdown import probe


PROFILE = 'comfyui-video-edit'
MODES = ('replace', 'motion')
TAGS = {'{{VIDEO}}', '{{IMAGE}}', '{{PROMPT}}'}
VIDEO_FORMATS = {'.mp4':'video/mp4', '.webm':'video/webm', '.mov':'video/quicktime'}
JOB_ID = re.compile(r'[a-zA-Z0-9_-]{1,180}')


def replace_inputs(value, inputs):
    if isinstance(value, dict):
        return {key:replace_inputs(child, inputs) for key,child in value.items()}
    if isinstance(value, list):
        return [replace_inputs(child, inputs) for child in value]
    return inputs.get(value,value) if isinstance(value,str) else value


def workflow(root, model, mode):
    if not isinstance(model, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', model) or mode not in MODES:
        raise ValueError('ComfyUI 模型标识只能使用字母、数字、下划线和连字符。')
    path = root/'comfyui-workflows'/f'{model}-{mode}.json'
    try:
        if not 0 < path.stat().st_size <= 2_000_000:
            raise ValueError
        graph = json.loads(path.read_text(encoding='utf-8-sig'))
        if not graph or not isinstance(graph, dict) or any(
                not isinstance(node, dict) or not isinstance(node.get('class_type'),str)
                or not isinstance(node.get('inputs'),dict) for node in graph.values()):
            raise ValueError
        # Each tag must be the entire input value so filenames or prompts never modify the graph.
        used = {value for node in graph.values() for value in node['inputs'].values()
                if isinstance(value,str) and value in TAGS}
        if used != TAGS:
            raise ValueError
    except (OSError, ValueError):
        raise ValueError(f'请在本机数据目录的 comfyui-workflows 中放置 {path.name}，使用 API 导出格式并填写三个输入占位符。') from None
    return graph


def available_modes(root, entry):
    found = []
    for mode in MODES:
        try:
            loopback_base(entry.get('baseUrl'))
            workflow(root,entry.get('model'),mode)
        except ValueError:
            continue
        found.append(mode)
    return found


def _send_file(base, suffix, mime, raw):
    filename = 'canvasflow-' + uuid.uuid4().hex + suffix
    data = upload(base, '/upload/image', {'type':'input','overwrite':'false'},file_key='image',
                  filename=filename,mime=mime,data=raw,timeout=180)
    if data.get('name') != filename or data.get('type') != 'input' or data.get('subfolder') not in (None,''):
        raise ValueError('ComfyUI 未返回有效的上传素材。')
    return filename


def submit(api, entry, job):
    base = loopback_base(entry.get('baseUrl'))
    mode = job['generationSettings'].get('elementEditMode')
    graph = workflow(api.DATA_DIR,entry.get('model'),mode)
    videos, images = job.get('sourceVideos',[]), job.get('referenceImages',[])
    if any(not v.startswith('/media/') for v in videos) or any(not img.startswith('data:image/') for img in images):
        raise ValueError('本机 ComfyUI 需要先将视频和参考图导入画布。')
    video_paths = [api.resolve_media_file(urlsplit(v).path.removeprefix('/media/')) for v in videos]
    for video in video_paths:
        if not video or video.suffix.lower() not in VIDEO_FORMATS or video.stat().st_size > min(api.MEDIA_MAX_BYTES,128*1024*1024):
            raise ValueError('ComfyUI 参考视频应为 MP4、MOV 或 WebM，且不超过 128 MB。')
        validate_asset_media('video',path=video)
    extensions = {'image/png':'.png','image/jpeg':'.jpg','image/webp':'.webp','image/gif':'.gif'}
    for image in images:
        validate_asset_media('image',data=image)
    video_names = [_send_file(base, path.suffix.lower(), VIDEO_FORMATS[path.suffix.lower()], path.read_bytes())
                   for path in video_paths]
    image_names = []
    for image in images:
        mime, raw_image = api.decode_data_uri(image)
        if mime not in extensions or not raw_image:
            raise ValueError('ComfyUI 无法解码参考图片。')
        image_names.append(_send_file(base,extensions[mime],mime,raw_image))
    # Preserve scalar inputs for existing graphs. The workflow decides whether it accepts a list.
    inputs = {'{{VIDEO}}':video_names[0] if len(video_names) == 1 else video_names,
              '{{IMAGE}}':image_names[0] if len(image_names) == 1 else image_names,
              '{{PROMPT}}':job['prompt']}
    result = read_json(base,'/prompt', {'prompt':replace_inputs(graph,inputs), 'client_id':job['id']})
    job_id = result.get('prompt_id')
    if not isinstance(job_id,str) or not JOB_ID.fullmatch(job_id):
        raise ValueError('ComfyUI 未返回有效的任务编号。')
    return {'providerProtocol':PROFILE,'providerJobId':job_id,'localEditOrigin':base,'submittedAt':api.now()}


def status(api, job):
    base = loopback_base(job.get('localEditOrigin'))
    task_id = job.get('providerJobId')
    if not isinstance(task_id,str) or not JOB_ID.fullmatch(task_id):
        return {'status':'failed','error':'ComfyUI 任务编号无效。'}
    task = read_json(base,'/history/' + task_id).get(task_id)
    if not task:
        return {'status':'running'}
    status = task.get('status') or {}
    if status.get('status_str') == 'error':
        return {'status':'failed','error':'ComfyUI 工作流执行失败，请查看 ComfyUI 的任务日志。'}
    if not status.get('completed'):
        return {'status':'running'}
    for outputs in (task.get('outputs') or {}).values():
        for key in ('videos','gifs','images'):
            for item in outputs.get(key,[]):
                if not isinstance(item,dict) or item.get('type') != 'output':
                    continue
                name, folder = item.get('filename'), item.get('subfolder','')
                if (not isinstance(name,str) or not name or len(name)>255 or any(c in name for c in '/\\')
                        or not isinstance(folder,str) or len(folder)>512 or folder.startswith(('/','\\'))
                        or any(part in ('.','..') for part in re.split(r'[/\\]',folder))):
                    continue
                mime = VIDEO_FORMATS.get('.' + name.rsplit('.',1)[-1].lower())
                if not mime:
                    continue
                raw = read(base,'/view?' + urlencode({'filename':name,'subfolder':folder,'type':'output'}),
                           timeout=180,limit=api.MEDIA_MAX_BYTES)
                try:
                    with tempfile.TemporaryDirectory(prefix='canvasflow-comfy-output-') as directory:
                        path = Path(directory)/('output.' + name.rsplit('.',1)[-1].lower())
                        path.write_bytes(raw)
                        validate_asset_media('video',path=path)
                        probe(path,api.ROOT)
                    saved = api.save_media_blob(raw,mime,name,owner_id=job['userId'])
                except ValueError:
                    return {'status':'failed','error':'ComfyUI 产物不是可用的 MP4、MOV 或 WebM 视频。'}
                return {'status':'completed','canvasflow_local_video':saved['url']}
    return {'status':'failed','error':'ComfyUI 工作流没有导出 MP4、MOV 或 WebM 文件。'}


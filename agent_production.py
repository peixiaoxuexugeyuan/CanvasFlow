"""Adapters for the native director scene protocol and workspace-owned Blender jobs."""
import json
import os
import subprocess
import zlib
from urllib.parse import urlencode


def scene_revision(raw):
    return str(zlib.adler32(raw.encode('utf-8')))


def edit_previs(root, raw, args):
    action = args.get('action', 'read')
    if action not in ('schema', 'read', 'apply'):
        raise ValueError('预演操作必须是 schema、read 或 apply')
    operations = args.get('operations') or []
    if action == 'apply' and (not isinstance(operations, list) or not 1 <= len(operations) <= 180):
        raise ValueError('请提供 1–180 条预演操作，调用 schema 查看格式')
    node = root / '.runtime/node/node.exe'
    runner = root / 'agent-previs.cjs'
    if not node.is_file() or not runner.is_file():
        raise ValueError('缺少预演台运行组件')
    packet = json.dumps({'project': json.loads(raw or '{}'), 'action':action, 'operations':operations})
    env = {key:value for key,value in os.environ.items() if key.lower() in ('systemroot', 'windir', 'temp', 'tmp')}
    try:
        result = subprocess.run([str(node), str(runner)], input=packet, capture_output=True,
                                encoding='utf-8', timeout=12, env=env,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except subprocess.TimeoutExpired as exc:
        raise ValueError('预演操作超时，请分段编辑') from exc
    if result.returncode:
        raise ValueError(result.stderr.strip()[:500] or '预演台无法应用这些操作')
    return json.loads(result.stdout)


def blender_action(bridge, workspace, args, submit=False):
    if not workspace:
        raise ValueError('请先打开工作区')
    if submit:
        row = bridge.submit({key:args[key] for key in ('name', 'operations', 'sourceJobId') if key in args}, workspace)
    elif args.get('jobId'):
        row = bridge.job(args['jobId'], workspace)
    else:
        status = bridge.status()
        return {'ok':True, 'available':status['available'], 'version':status.get('version'), 'tools':status['tools'],
                'shapes':['box','cylinder','sphere','torus','extrude'],
                'jobs':[{k:row.get(k) for k in ('id','name','status')} for row in bridge.jobs(workspace)[:20]]}
    result = {key:row.get(key) for key in ('id','name','status','error','asset') if row.get(key)}
    if row.get('status') == 'succeeded':
        prefix = '/api/blender/jobs/' + row['id'] + '/download?'
        result['downloads'] = {kind:prefix + urlencode({'workspace':workspace, 'format':kind}) for kind in ('blend','glb')}
    return {'ok':True, **result}

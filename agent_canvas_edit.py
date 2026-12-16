"""Native script rows and canvas groups manipulated by the ordinary canvas Agent."""
import re
from uuid import uuid4


ROW_FIELDS = ('duration', 'description', 'shotSize', 'lighting', 'emotion', 'cameraMove', 'sfx',
              'props', 'dialogue', 'tone', 'prompt', 'videoPrompt')

# LibTV's script V2 uses a different transport naming convention. Accept its
# descriptive-field names at the Agent boundary, then persist only CanvasFlow's
# native script-row shape, including the two independent prompt tracks.
ROW_FIELD_ALIASES = {
    'plotDescription': 'description', 'plot_description': 'description',
    'durationSeconds': 'duration', 'duration_seconds': 'duration',
    'shot_size': 'shotSize',
    'lightingAndAtmosphere': 'lighting', 'lighting_and_atmosphere': 'lighting',
    'audioEffects': 'sfx', 'audio_effects': 'sfx',
    'propTags': 'props', 'prop_tags': 'props',
    'camera_move': 'cameraMove', 'cameraMovement': 'cameraMove', 'camera_movement': 'cameraMove',
    'imageGenerationPrompt': 'prompt', 'image_generation_prompt': 'prompt',
    'videoMotionPrompt': 'videoPrompt', 'video_motion_prompt': 'videoPrompt',
}


def script_workflow(node):
    """Mirror the script node's three readiness states without exposing media handles."""
    rows = node.get('shots') or []
    assets = node.get('scriptAssets') or []
    valid_rows = [row for row in rows if isinstance(row, dict)]
    ready_shots = bool(valid_rows) and all(str(row.get('description') or '').strip() for row in valid_rows)
    with_image = sum(bool(asset.get('hasImage') or asset.get('imageAsset') or asset.get('imageMedia'))
                     for asset in assets if isinstance(asset, dict))
    ready_assets = bool(assets) and with_image == len(assets)
    synthesized = sum(bool(
        str(row.get('prompt') or '').strip() and str(row.get('videoPrompt') or '').strip()
    ) for row in valid_rows)
    return {
        'shots': {'ready': ready_shots, 'text': f"{len(valid_rows)} 个镜头{'已就绪' if ready_shots else '待核对'}" if valid_rows else '暂无镜头'},
        'assets': {'ready': ready_assets, 'passable': not assets or ready_assets,
                   'text': f'{with_image}/{len(assets)} 已生成' if assets else '暂无资产'},
        'prompts': {'ready': bool(valid_rows) and synthesized == len(valid_rows),
                    'text': f"{synthesized}/{len(valid_rows)} 已合成" if valid_rows else '暂无提示词'},
    }


def storyboard_properties(*, creating=False):
    text = {'type':'string'}
    lines = {'type':'array','maxItems':100,'items':{'type':'object','additionalProperties':False,
             'required':['type','text'],'properties':{'type':{'type':'string','enum':['line','narration']},
             'text':text,'roleId':text,'roleName':text}}}
    props = {key:text for key in ROW_FIELDS}
    props.update(description={'type':'string','description':'画面动作与构图，用 @资产名 引用角色、场景和道具'},
                 duration={'type':'string','description':'5–15 秒，例如 7s'},
                 dialogueLines=lines, prompt={'type':'string','description':'静帧分镜提示词，可留空待合成'},
                 videoPrompt={'type':'string','description':'动作和运镜提示词，可留空待合成'})
    if not creating:
        props['id'] = {'type':'string','description':'仅 update/remove 使用 read 返回的镜头 ID'}
    return {
        'shots' if creating else 'rows': {'type':'array','minItems':1,'maxItems':40,'items':{
            'type':'object','additionalProperties':False,'properties':props,
            **({'required':['description']} if creating else {})}},
        'assets': {'type':'array','maxItems':100,'items':{'type':'object','additionalProperties':False,
            'required':['kind','name'],'properties':{'kind':{'type':'string','enum':['character','scene','prop']},
                                                  'name':text,'desc':text}}},
        'style': {'type':'string','maxLength':120,'description':'脚本全局风格，仅补空白'},
    }


def canvas_edit_tools(fn):
    text = {'type':'string'}
    ids = {'type':'array','items':text,'uniqueItems':True}
    return [
        fn('list_canvas_projects', '在当前工作区按名称或 ID 查找可访问项目。结果包含精确项目 ID，重名时先让用户选定。', {
            'query':text, 'offset':{'type':'integer','minimum':0}}, ()),
        fn('get_project_context', '核实当前绑定的画布、真实可用模型数、成片工具连接情况与交付入口。', {}, ()),
        fn('open_canvas_project', '根据精确的项目 ID 展示打开该画布的按钮。选择其他项目时结束当前轮；用户点击进入目标画布后再继续创作。', {
            'projectId':text}, ('projectId',)),
        fn('edit_storyboard', '读写已有脚本节点。新建分镜用 create_node(type=script, shots=完整镜头数组)。read 按 offset 分页，返回三阶段状态和镜头 ID。空表用 append，每行必须有 description，系统生成 ID。已有空白行或修改用 update，删除用 remove，均传 read 返回的真实镜头 ID。至少保留一镜。改动镜头内容会作废该镜旧提示词，可同时给出新提示词。assets 按类型和名称补充资产，台词用 dialogueLines 绑定角色。', {
            'action':{'type':'string','enum':['read','append','update','remove']}, 'nodeId':text,
            'offset':{'type':'integer','minimum':0}, **storyboard_properties()}, ('action','nodeId')),
        fn('manage_groups', '管理真实画布分组。list 返回组 ID 与成员；create 需要名称和至少两个节点；update 可改名或以 nodeIds 替换成员；disband 解组并保留节点。移动成员会从原分组移出。', {
            'action':{'type':'string','enum':['list','create','update','disband']},
            'groupId':text,'name':text,'nodeIds':ids}, ('action',)),
    ]


def _new_assets(node, items):
    if not isinstance(items, list) or len(items) > 100:
        raise ValueError('每次最多补充 100 项脚本资产')
    known = {(a.get('kind'), a.get('name')) for a in node.get('scriptAssets', [])}
    additions = []
    for item in items:
        if not isinstance(item, dict) or set(item) - {'kind', 'name', 'desc'}:
            raise ValueError('资产仅填写 kind、name 和 desc')
        kind, name, desc = item.get('kind'), item.get('name'), item.get('desc', '')
        if (kind not in ('character', 'scene', 'prop') or not isinstance(name, str)
                or not 1 <= len(name.strip()) <= 120 or not isinstance(desc, str) or len(desc) > 12000):
            raise ValueError('请提供有效的角色、场景或道具资产名称与描述')
        name = name.strip()
        if (kind, name) not in known:
            known.add((kind, name))
            additions.append({'id':'asset-'+str(uuid4()), 'kind':kind, 'name':name, 'desc':desc.strip(),
                              'imageAsset':'', 'imageMedia':''})
    return additions


def edit_storyboard(args, canvas, effects):
    node = canvas.node(args.get('nodeId'))
    if not node or node.get('type') != 'script':
        raise ValueError('需要有效的脚本节点 ID，请先 read_canvas')
    rows = node.get('shots') or []
    action = args.get('action')
    if action == 'read':
        start = args.get('offset',0)
        if type(start) is not int or start < 0:
            raise ValueError('offset 必须是非负整数')
        return {'ok':True, 'nodeId':node['id'], 'total':len(rows), 'rows':rows[start:start+3],
                'assets':node.get('scriptAssets',[]), 'style':node.get('scriptStyle',''), 'workflow':script_workflow(node),
                'nextOffset':start+3 if start+3<len(rows) else None}
    effect = storyboard_edit(node, args)
    effects.append(effect)
    updated = dict(node)
    apply_storyboard(updated, effect)
    return {'ok':True, 'nodeId':node['id'], 'shotIds':[c['id'] for c in effect['changes']],
            'total':len(updated['shots']), 'workflow':script_workflow(updated)}


def storyboard_edit(node, args):
    """Validate the entire batch before emitting a create or update effect."""
    rows = node.get('shots') or []
    by_id = {r['id']:r for r in rows if isinstance(r,dict) and r.get('id')}
    action = args.get('action')
    edits = args.get('rows')
    if action not in ('append','update','remove') or not isinstance(edits,list) or not 1 <= len(edits) <= 40:
        raise ValueError('需要 1 至 40 行分镜修改')
    additions = _new_assets(node, args.get('assets', []))
    style = args.get('style', '')
    if not isinstance(style, str) or len(style.strip()) > 120:
        raise ValueError('全局风格最多 120 字')
    if action == 'remove' and (additions or style):
        raise ValueError('删除镜头时只传镜头 ID')
    roles = {a['id']:a['name'] for a in [*node.get('scriptAssets', []), *additions] if a.get('kind')=='character'}
    changes = []
    seen = set()
    for raw_edit in edits:
        if not isinstance(raw_edit,dict):
            raise ValueError('无效的分镜字段')
        edit = {}
        for field, value in raw_edit.items():
            target = ROW_FIELD_ALIASES.get(field, field)
            if target in edit:
                raise ValueError(f'字段 {target} 重复，请只传原生字段或一个兼容别名')
            if target == 'duration':
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    value = f'{value:g}s'
                elif isinstance(value, str):
                    value = value.strip()
            edit[target] = value
        if set(edit)-{'id','dialogueLines',*ROW_FIELDS}:
            raise ValueError('无效的分镜字段：' + '、'.join(sorted(set(edit)-{'id','dialogueLines',*ROW_FIELDS})) + '。画面描述用 description')
        shot_id = edit.get('id')
        if action == 'append':
            if not str(edit.get('description') or '').strip():
                raise ValueError('新增镜头必须提供非空画面描述；镜头 ID 由系统自动生成')
            # Some models assign placeholders such as "shot-01" even though IDs
            # are server-owned. Ignore them so one mistaken ID cannot reject an
            # otherwise complete storyboard batch.
            shot_id = 'shot-'+str(uuid4())
            before = None
        else:
            if not isinstance(shot_id,str) or shot_id not in by_id or shot_id in seen:
                raise ValueError('镜头不存在或重复，请重新读取分镜')
            before = by_id[shot_id]
        seen.add(shot_id)
        if action == 'remove':
            if set(edit) != {'id'}: raise ValueError('删除镜头只需要 id')
            after = None
        else:
            fields = {k:v for k,v in edit.items() if k!='id'}
            if not fields or any(not isinstance(v,str) or len(v)>12000 for k,v in fields.items() if k!='dialogueLines'):
                raise ValueError('请提供有效的分镜文本字段，每项最多 12000 字')
            if 'dialogueLines' in fields:
                if 'dialogue' in fields: raise ValueError('台词使用 dialogue 或 dialogueLines 其中一种')
                lines = fields['dialogueLines']
                if not isinstance(lines,list) or len(lines)>100: raise ValueError('每镜最多 100 条对白和旁白')
                normalized = []
                labels = []
                previous = (before or {}).get('dialogueLines') or []
                for index,line in enumerate(lines):
                    if (not isinstance(line,dict) or set(line)-{'type','roleName','roleId','text'} or
                            line.get('type') not in ('line','narration') or not isinstance(line.get('text'),str) or
                            not line['text'].strip() or len(line['text'])>12000):
                        raise ValueError('台词需要类型 line 或 narration 和台词正文')
                    role_id,role_name = line.get('roleId',''),line.get('roleName','')
                    if not isinstance(role_id,str) or not isinstance(role_name,str) or len(role_name)>120:
                        raise ValueError('角色 ID 或名称无效')
                    if role_id and role_id not in roles: raise ValueError('角色 ID 不在当前脚本资产中')
                    if line['type'] == 'line' and not role_id and role_name.strip():
                        role_id = next((key for key,name in roles.items() if name == role_name.strip()), '')
                    name = roles.get(role_id,role_name.strip())
                    spoken = line['text'].strip()
                    old = previous[index] if index<len(previous) and isinstance(previous[index],dict) else {}
                    normalized.append({'id':old.get('id') or 'dl-'+str(uuid4()),'type':line['type'],'roleId':role_id,
                                       'roleName':name,'text':spoken})
                    label = '旁白' if line['type']=='narration' else '台词（'+(name or '未绑定')+'）'
                    labels.append(label+'：'+spoken)
                fields['dialogueLines'] = normalized
                fields['dialogue'] = '\n'.join(labels)
            if 'duration' in fields:
                duration = re.fullmatch(r'(\d{1,2})(?:s|秒)?', fields['duration'].strip())
                if not duration or not 5 <= int(duration[1]) <= 15: raise ValueError('镜头时长应为 5–15 秒')
                fields['duration'] = duration[1]+'s'
            after = dict(before) if before else {
                'id':shot_id, 'duration':'5s', 'description':'', 'shotSize':'', 'emotion':'',
                'lighting':'', 'dialogue':'', 'dialogueLines':[], 'sfx':'', 'props':'',
                'cameraMove':'', 'prompt':'', 'videoPrompt':'', 'promptStatus':'idle', 'tone':'',
            }
            content_changed = any(k not in ('prompt','videoPrompt','tone') and after.get(k,'')!=v for k,v in fields.items())
            if content_changed:
                after.update(prompt='',videoPrompt='',promptStatus='idle')
            if 'dialogue' in fields and fields['dialogue'] != after.get('dialogue',''):
                after.pop('dialogueLines',None)
            after.update(fields)
            if 'prompt' in fields or 'videoPrompt' in fields:
                after['promptStatus'] = 'done' if any(str(after.get(k) or '').strip() for k in ('prompt','videoPrompt')) else 'idle'
        changes.append({'id':shot_id,'before':before,'after':after})
    if action == 'remove' and len(changes)>=len(rows):
        raise ValueError('脚本至少保留一个镜头')
    effect = {'op':'edit_storyboard','nodeId':node['id'],'changes':changes}
    if additions:
        effect['addAssets'] = additions
    if style.strip() and not node.get('scriptStyle'):
        effect['scriptStyle'] = style.strip()
    return effect


def manage_groups(args, canvas, effects):
    action = args.get('action')
    groups = {g['id']:g for g in canvas.groups}
    if action == 'list':
        return {'ok':True,'groups':[{**g,'nodeIds':[n['id'] for n in canvas.nodes if n.get('groupId')==g['id']]} for g in canvas.groups]}
    if action not in ('create','update','disband'): raise ValueError('无效的分组操作')
    group_id = args.get('groupId')
    if action == 'create':
        if group_id is not None: raise ValueError('创建分组时由系统分配 ID')
        group_id = 'group-'+str(uuid4())
    elif not isinstance(group_id,str) or group_id not in groups:
        raise ValueError('分组不存在，请先列出分组')
    before = groups.get(group_id)
    members = [n['id'] for n in canvas.nodes if n.get('groupId')==group_id]
    if action == 'disband':
        if 'nodeIds' in args or 'name' in args: raise ValueError('解组只需要 groupId')
        name, targets = None, []
    else:
        if action == 'update' and not ('nodeIds' in args or 'name' in args): raise ValueError('请提供分组名称或成员')
        name = args.get('name', (before or {}).get('name'))
        targets = args.get('nodeIds',members)
        if not isinstance(name,str) or not name.strip() or len(name)>80: raise ValueError('组名需要 1 至 80 个字')
        if not isinstance(targets,list) or not all(isinstance(i,str) and canvas.node(i) for i in targets) or len(set(targets))!=len(targets):
            raise ValueError('需要有效且不重复的节点 ID')
        if len(targets)<(2 if action=='create' else 1): raise ValueError('新分组至少需要两个节点，已有分组至少保留一个成员')
    changed = {i:{'before':canvas.node(i).get('groupId') or '', 'after':group_id if i in targets else ''}
               for i in dict.fromkeys(members+targets)}
    after = {'id':group_id, 'name':name.strip()} if name is not None else None
    effects.append({'op':'manage_groups','groupId':group_id,'before':before,'after':after,'members':changed})
    return {'ok':True,'groupId':group_id,'nodeIds':targets}


def apply_storyboard(node, effect):
    changes = {c['id']:c['after'] for c in effect['changes']}
    rows = node.get('shots') or []
    existing = {r['id'] for r in rows}
    updated = [changes.get(row['id'],row) for row in rows]
    node['shots'] = [row for row in updated if row is not None]
    node['shots'].extend(after for key,after in changes.items() if key not in existing and after is not None)
    if effect.get('addAssets'):
        assets = {a['id']:a for a in node.get('scriptAssets', [])}
        for asset in effect['addAssets']:
            assets.setdefault(asset['id'], asset)
        node['scriptAssets'] = list(assets.values())
    if effect.get('scriptStyle') and not node.get('scriptStyle'):
        node['scriptStyle'] = effect['scriptStyle']


def apply_canvas_edit(canvas, effect):
    if effect['op'] == 'edit_storyboard':
        node = canvas.node(effect.get('nodeId'))
        if not node: return
        apply_storyboard(node, effect)
    else:
        group_id = effect['groupId']
        for node_id, change in effect['members'].items():
            node = canvas.node(node_id)
            if node: node['groupId'] = change['after']
        groups = {g['id']:g for g in canvas.groups}
        if effect['after']: groups[group_id] = effect['after']
        else: groups.pop(group_id,None)
        present = {n.get('groupId') for n in canvas.nodes}
        canvas.groups = [g for key,g in groups.items() if key in present]


"""Native script rows and canvas groups manipulated by the ordinary canvas Agent."""
import re
from uuid import uuid4


ROW_FIELDS = ('duration', 'description', 'shotSize', 'lighting', 'emotion', 'cameraMove', 'sfx',
              'props', 'dialogue', 'videoPrompt', 'prompt', 'tone')


def canvas_edit_tools(fn):
    text = {'type':'string'}
    ids = {'type':'array','items':text,'uniqueItems':True}
    lines = {'type':'array','maxItems':100,'items':{'type':'object','additionalProperties':False,
             'required':['type','text'],'properties':{'type':{'type':'string','enum':['line','narration']},
             'text':text,'roleId':text,'roleName':text}}}
    rows = {'type':'array','minItems':1,'maxItems':40,'items':{
        'type':'object','additionalProperties':False,
        'properties':{**{key:text for key in ('id', *ROW_FIELDS)},'dialogueLines':lines}}}
    return [
        fn('list_canvas_projects', '在当前工作区按名称或 ID 查找可访问项目。结果包含精确项目 ID，重名时先让用户选定。', {
            'query':text, 'offset':{'type':'integer','minimum':0}}, ()),
        fn('get_project_context', '核实当前绑定的画布、真实可用模型数、成片工具连接情况与交付入口。', {}, ()),
        fn('open_canvas_project', '根据精确的项目 ID 展示打开该画布的按钮。选择其他项目时结束当前轮；用户点击进入目标画布后再继续创作。', {
            'projectId':text}, ('projectId',)),
        fn('edit_storyboard', '读取或编辑脚本节点的真实分镜表。新脚本先 create_node(type=script)。read 按 offset 分页；append 追加新行；update 根据镜头 id 只修改指定字段；remove 按 id 删除（至少保留一镜）。时长 5–15 秒，如 6s。保留资产准备与合成阶段，最终提示词用 prompt / videoPrompt。', {
            'action':{'type':'string','enum':['read','append','update','remove']}, 'nodeId':text,
            'offset':{'type':'integer','minimum':0},'rows':rows}, ('action','nodeId')),
        fn('manage_groups', '管理真实画布分组。list 返回组 ID 与成员；create 需要名称和至少两个节点；update 可改名或以 nodeIds 替换成员；disband 解组并保留节点。移动成员会从原分组移出。', {
            'action':{'type':'string','enum':['list','create','update','disband']},
            'groupId':text,'name':text,'nodeIds':ids}, ('action',)),
    ]


def edit_storyboard(args, canvas, effects):
    node = canvas.node(args.get('nodeId'))
    if not node or node.get('type') != 'script':
        raise ValueError('需要有效的脚本节点 ID，请先 read_canvas')
    rows = node.get('shots') or []
    by_id = {r['id']:r for r in rows if isinstance(r,dict) and r.get('id')}
    action = args.get('action')
    if action == 'read':
        start = args.get('offset',0)
        if type(start) is not int or start < 0:
            raise ValueError('offset 必须是非负整数')
        return {'ok':True, 'nodeId':node['id'], 'total':len(rows), 'rows':rows[start:start+3],
                'assets':node.get('scriptAssets',[]),
                'nextOffset':start+3 if start+3<len(rows) else None}
    edits = args.get('rows')
    if action not in ('append','update','remove') or not isinstance(edits,list) or not 1 <= len(edits) <= 40:
        raise ValueError('需要 1 至 40 行分镜修改')
    changes = []
    seen = set()
    for edit in edits:
        if not isinstance(edit,dict) or set(edit)-{'id','dialogueLines',*ROW_FIELDS}:
            raise ValueError('无效的分镜字段')
        shot_id = edit.get('id')
        if action == 'append':
            if shot_id is not None or not str(edit.get('description') or '').strip():
                raise ValueError('新增行需要画面描述，镜头 ID 自动生成')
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
                roles = {a['id']:a['name'] for a in node.get('scriptAssets',[]) if a.get('kind')=='character'}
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
                    name = roles.get(role_id,role_name)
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
            after = dict(before) if before else {'id':shot_id,'duration':'5s','promptStatus':'idle'}
            content_changed = any(k not in ('prompt','videoPrompt') and after.get(k,'')!=v for k,v in fields.items())
            if content_changed:
                after.update(prompt='',videoPrompt='',promptStatus='idle')
            if 'dialogue' in fields and fields['dialogue'] != after.get('dialogue',''):
                after.pop('dialogueLines',None)
            after.update(fields)
            if 'prompt' in fields or 'videoPrompt' in fields:
                after['promptStatus'] = 'done' if after.get('prompt') or after.get('videoPrompt') else 'idle'
        changes.append({'id':shot_id,'before':before,'after':after})
    if action == 'remove' and len(changes)>=len(rows):
        raise ValueError('脚本至少保留一个镜头')
    effects.append({'op':'edit_storyboard','nodeId':node['id'],'changes':changes})
    return {'ok':True,'nodeId':node['id'],'shotIds':[change['id'] for change in changes]}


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


def apply_canvas_edit(canvas, effect):
    if effect['op'] == 'edit_storyboard':
        node = canvas.node(effect.get('nodeId'))
        if not node: return
        rows = list(node.get('shots') or [])
        changes = {c['id']:c['after'] for c in effect['changes']}
        existing = {r.get('id') for r in rows}
        next_rows = [changes.get(row.get('id'),row) for row in rows]
        node['shots'] = [row for row in next_rows if row is not None]
        node['shots'].extend(after for key,after in changes.items() if key not in existing and after is not None)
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


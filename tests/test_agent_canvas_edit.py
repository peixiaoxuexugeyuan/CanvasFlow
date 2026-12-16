import unittest

import agent_runtime as agent


class AgentScriptGroupTests(unittest.TestCase):
    def setUp(self):
        self.canvas = agent.WorkingCanvas({'nodes':[{'id':'ref','type':'image'},{'id':'text','type':'prompt'}]})
        self.ctx = {'canvas':self.canvas}

    def tool(self,tool_name,**args):
        return agent.execute_tool(tool_name,args,self.ctx)

    def script(self, **args):
        return self.tool('edit_storyboard',nodeId=self.node_id,**args)

    def test_edits_native_rows_and_reopens_from_snapshot(self):
        created,_ = self.tool('create_node',type='script',title='车站脚本')
        self.node_id = created['nodeId']
        self.canvas.node(self.node_id)['scriptAssets'] = [{'id':'hero','kind':'character','name':'小岚'}]
        result,_ = self.script(action='append',rows=[{'description':'两人相遇','duration':'7s',
            'dialogueLines':[{'type':'line','roleId':'hero','text':'你好'}]},
            {'description':'电车驶过'}])
        first,second = result['shotIds']
        self.canvas.node(self.node_id)['shots'][0].update(prompt='旧分镜提示词',videoPrompt='旧运动提示词',promptStatus='done')
        self.ctx['canvas'] = self.canvas = agent.WorkingCanvas(self.canvas.digest())
        page,_ = self.script(action='read')
        self.assertEqual(page['total'],2)
        self.assertEqual(page['rows'][0]['dialogueLines'][0]['roleName'],'小岚')
        self.assertEqual(page['rows'][0]['duration'],'7s')
        self.script(action='update', rows=[{'id':first,'description':'下雪了'}])
        page,_ = self.script(action='read')
        self.assertEqual(page['rows'][0]['promptStatus'],'idle')
        self.assertEqual(page['rows'][0]['prompt'],'')
        self.assertEqual(page['rows'][0]['videoPrompt'],'')
        self.assertEqual(page['assets'],[{'id':'hero','kind':'character','name':'小岚'}])
        self.assertEqual(page['rows'][1]['id'],second)
        with self.assertRaises(agent.ToolError):
            self.script(action='update',rows=[{'id':first,'description':'部分修改'},{'id':'missing','description':'丢失的镜头'}])
        self.assertEqual(self.canvas.node(self.node_id)['shots'][0]['description'],'下雪了')
        self.script(action='remove',rows=[{'id':second}])
        with self.assertRaisesRegex(agent.ToolError,'至少保留'):
            self.script(action='remove',rows=[{'id':first}])
        self.assertEqual(self.script(action='read')[0]['total'],1)

    def test_append_generates_ids_and_keeps_full_batch_when_model_sends_placeholders(self):
        created,_ = self.tool('create_node',type='script',title='怪诞分镜')
        self.node_id = created['nodeId']
        rows = [
            {'id':'shot-01','plot_description':'午夜停尸房，值班员替尸体盖上白布。','duration_seconds':8,
             'shot_size':'全景','lighting_and_atmosphere':'冷白灯'},
            {'id':'shot-02','plotDescription':'白布下的尸体突然睁眼。','durationSeconds':7,
             'shotSize':'中近景','dialogue':'尸体：我没死。','audio_effects':'远处钟声'},
        ]

        result,_ = self.script(action='append',rows=rows)

        self.assertEqual(len(result['shotIds']),2)
        self.assertTrue(all(shot_id.startswith('shot-') for shot_id in result['shotIds']))
        self.assertNotEqual(result['shotIds'],['shot-01','shot-02'])
        page,_ = self.script(action='read')
        self.assertEqual(page['total'],2)
        self.assertEqual([row['description'] for row in page['rows']],
                         [rows[0]['plot_description'],rows[1]['plotDescription']])
        self.assertEqual(page['rows'][0]['description'],rows[0]['plot_description'])
        self.assertEqual(page['rows'][0]['duration'],'8s')
        self.assertEqual(page['rows'][0]['shotSize'],'全景')
        self.assertEqual(page['rows'][0]['lighting'],'冷白灯')
        self.assertEqual(page['rows'][0]['prompt'],'')
        self.assertEqual(page['rows'][0]['videoPrompt'],'')
        self.assertEqual(page['rows'][0]['promptStatus'],'idle')
        self.assertEqual(page['rows'][1]['dialogue'],'尸体：我没死。')
        self.assertEqual(page['rows'][1]['sfx'],'远处钟声')
        self.assertTrue(page['workflow']['shots']['ready'])
        self.assertTrue(page['workflow']['assets']['passable'])
        self.assertFalse(page['workflow']['assets']['ready'])
        self.assertFalse(page['workflow']['prompts']['ready'])

    def test_create_storyboard_with_native_assets_link_and_independent_prompts(self):
        result, effects = self.tool('create_node', type='script', title='车站分镜', sourceNodeId='text',
            style='冷色调', assets=[{'kind':'character','name':'小岚','desc':'黄色大衣'}], shots=[
                {'description':'@小岚 走向列车','duration':7, 'dialogueLines':[{'type':'line','roleName':'小岚','text':'等等'}],
                 'image_generation_prompt':'站台全景','video_motion_prompt':'跟随脚步'},
                {'description':'车门关闭','prompt':'车门特写'}])
        self.node_id = result['nodeId']
        self.assertEqual(result['shotCount'], 2)
        self.assertEqual(self.canvas.edges, [{'source':'text','target':self.node_id}])
        page,_ = self.script(action='read')
        self.assertEqual(effects[0]['shots'], page['rows'])
        self.assertEqual(page['style'],'冷色调')
        self.assertEqual(page['rows'][0]['dialogueLines'][0]['roleId'], page['assets'][0]['id'])
        self.assertEqual(page['workflow']['prompts']['text'],'1/2 已合成')
        self.assertFalse(page['workflow']['assets']['ready'])
        first, second = page['rows']
        self.script(action='update', rows=[{'id':first['id'],'tone':'blue'}, {'id':second['id'],'videoPrompt':'拉远'}])
        self.assertTrue(self.script(action='read')[0]['workflow']['prompts']['ready'])
        self.script(action='update',rows=[{'id':first['id'],'description':'@小岚 停住脚步'}])
        changed,_ = self.script(action='read')
        self.assertEqual(changed['rows'][0]['prompt'],'')
        self.assertEqual(changed['rows'][0]['videoPrompt'],'')
        self.assertEqual(changed['rows'][1]['videoPrompt'],'拉远')

    def test_story_source_can_be_read_past_preview_and_across_pages(self):
        story = '开场。' + '镜头里的故事。' * 700 + '结局。'
        self.canvas.node('text')['copy'] = story
        first,_ = self.tool('read_canvas',nodeId='text')
        second,_ = self.tool('read_canvas',nodeId='text',textOffset=first['nextTextOffset'])
        self.assertEqual(first['nodes'][0]['copy']+second['nodes'][0]['copy'],story)
        self.assertIsNone(second['nextTextOffset'])

    def test_bad_batch_does_not_create_empty_script_or_link(self):
        for bad in ({'description':' '}, {'description':'镜头二','duration':19},
                    {'description':'镜头二','dialogueLines':[{'roleId':'bad','type':'line','text':'你好'}]}):
            with self.assertRaises(agent.ToolError):
                self.tool('create_node',type='script',sourceNodeId='text',shots=[{'description':'镜头一'}, bad])
        self.assertEqual(len(self.canvas.nodes),2)
        self.assertEqual(self.canvas.edges,[])

    def test_repair_existing_template_and_block_invisible_copy(self):
        created,_ = self.tool('create_node',type='script',title='手写分镜')
        self.node_id = created['nodeId']
        node = self.canvas.node(self.node_id)
        node['shots'] = [{'id':'blank','duration':'5s','description':''}]
        node['scriptAssets'] = [{'kind':'character','id':'one','name':'小岚','hasImage':True}]
        self.script(action='update',assets=[{'kind':'character','name':'小岚'},{'kind':'scene','name':'站台'}],
                    rows=[{'id':'blank','description':'@小岚 站在 @站台','dialogueLines':[{'type':'line','roleName':'小岚','text':'出发'}]}])
        self.assertEqual(len(node['scriptAssets']),2)
        self.assertEqual(node['shots'][0]['dialogueLines'][0]['roleId'],'one')
        self.assertEqual(len(node['shots']),1)
        with self.assertRaisesRegex(agent.ToolError,'edit_storyboard'):
            self.tool('update_node',nodeId=self.node_id,copy='不可见的正文')
        with self.assertRaisesRegex(agent.ToolError,'edit_storyboard'):
            self.tool('generate_text',nodeId=self.node_id,prompt='写成分镜')

    def test_native_and_lib_tv_aliases_cannot_be_supplied_twice(self):
        created,_ = self.tool('create_node',type='script',title='分镜')
        self.node_id = created['nodeId']
        with self.assertRaisesRegex(agent.ToolError,'字段 description 重复'):
            self.script(action='append',rows=[{'description':'走进房间','plot_description':'进入室内'}])
        self.assertEqual(self.canvas.node(self.node_id).get('shots',[]),[])

    def test_groups_move_members_rename_disband_and_preserve_nodes(self):
        def groups(action,**args):
            return self.tool('manage_groups',action=action,**args)[0]
        for name in ('a','b'):
            self.tool('create_node',type='image',title=name)
        images = [n['id'] for n in self.canvas.nodes if n['id'] not in ('ref','text')]
        first = groups('create',name='参考',nodeIds=['ref','text'])['groupId']
        second = groups('create',name='画面',nodeIds=images)['groupId']
        groups('update',groupId=second,name='镜头',nodeIds=[*images,'ref'])
        rows = {g['id']:g for g in groups('list')['groups']}
        self.assertEqual(set(rows[second]['nodeIds']),{*images,'ref'})
        self.assertEqual(rows[first]['nodeIds'],['text'])
        self.assertEqual(rows[second]['name'],'镜头')
        with self.assertRaises(agent.ToolError): groups('update',groupId=second,nodeIds=['bad'])
        self.ctx['canvas'] = self.canvas = agent.WorkingCanvas(self.canvas.digest())
        groups('disband',groupId=first)
        self.assertEqual(len(self.canvas.nodes),4)
        self.assertEqual(self.canvas.node('text')['groupId'],'')
        self.assertEqual([r['id'] for r in groups('list')['groups']],[second])

    def test_switch_batch_cannot_edit_old_canvas_even_if_edit_was_requested_first(self):
        target = {'id':'dest','name':'目标画布','workspaceId':'w','canEdit':True}
        self.ctx['project_directory'] = lambda:[target]
        self.canvas.project_id = 'here'
        def chat(messages,tools):
            yield 'tool_calls',[{'id':'make','name':'create_node','arguments':{'type':'image'}},
                                {'id':'go','name':'open_canvas_project','arguments':{'projectId':'dest'}}]
        messages = []
        events = list(agent.run_agent_loop(messages=messages,chat=chat,ctx=self.ctx))
        self.assertEqual(len(self.canvas.nodes),2)
        results = [e for e in events if e['type']=='tool_result']
        self.assertFalse(results[0]['ok'])
        self.assertEqual(results[1]['openProject'],target)
        self.assertFalse(any(e.get('effects') for e in events))
        self.assertEqual(events[-1]['type'],'finished')
        with self.assertRaises(agent.ToolError):
            self.tool('open_canvas_project',projectId='目标画布')


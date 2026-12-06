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
            'dialogueLines':[{'type':'line','roleId':'hero','text':'你好'}],'prompt':'静态镜头','videoPrompt':'摇摄'},
            {'description':'电车驶过'}])
        first,second = result['shotIds']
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


import unittest

import agent_runtime as agent


class AgentNodeIntentTests(unittest.TestCase):
    def setUp(self):
        self.canvas = agent.WorkingCanvas({'nodes': []})
        self.ctx = {'canvas': self.canvas}

    def create_node(self, **args):
        return agent.execute_tool('create_node', args, self.ctx)

    def test_prose_copy_cannot_be_hidden_in_a_script_node(self):
        story = '小林把冰箱当成智能助手，冰箱却只会提醒他别再塞过期外卖。'

        result, effects = self.create_node(type='script', title='搞笑短剧本', copy=story)

        self.assertEqual(result['type'], 'prompt')
        self.assertEqual(result['requestedType'], 'script')
        self.assertIn('已将完整正文保存为文本节点', result['note'])
        self.assertEqual(effects[0]['type'], 'prompt')
        self.assertEqual(effects[0]['copy'], story)

    def test_empty_script_node_remains_available_for_structured_storyboards(self):
        result, effects = self.create_node(type='script', title='分镜脚本')

        self.assertEqual(result['type'], 'script')
        self.assertNotIn('requestedType', result)
        self.assertEqual(effects[0]['type'], 'script')
        self.assertEqual(effects[0]['copy'], '')

    def test_system_prompt_explains_short_script_vs_storyboard(self):
        prompt = agent.build_system_prompt()

        self.assertIn('“写一个搞笑剧本，100字左右”是纯文本', prompt)
        self.assertIn('分镜脚本', prompt)
        self.assertIn('不能只创建空节点', prompt)


if __name__ == '__main__':
    unittest.main()

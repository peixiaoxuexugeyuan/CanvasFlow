"""Generation modes and transient personal preferences; no services or real models."""
import json
import unittest
from unittest.mock import Mock

import agent_runtime as agent


class AgentPreferencesTests(unittest.TestCase):
    def run_turn(self, generation_mode, request, *batches, **opts):
        self.generate = Mock(return_value=('data:image/png;base64,fixture', None))
        self.ctx = {'canvas':agent.WorkingCanvas(), 'generate_image':self.generate,
                    'genMode':generation_mode, 'generation_request':request, **opts}
        self.tools = []
        pending = iter(batches)

        def chat(messages, tools):
            self.tools.append({t['function']['name'] for t in tools})
            batch = next(pending, None)
            if batch:
                yield 'tool_calls', [{'id':str(i), 'name':name, 'arguments':json.dumps(args)}
                                     for i,(name,args) in enumerate(batch)]
            else:
                yield 'text', '完成'

        return list(agent.run_agent_loop(messages=[], chat=chat, ctx=self.ctx))

    def test_prepare_creates_a_prompt_node_without_exposing_or_running_generation(self):
        events = self.run_turn('prepare', '生成一张森林图',
            [('generate_image', {'prompt':'forest'})],
            [('create_node', {'type':'image', 'copy':'forest'})], film_call=True)
        self.generate.assert_not_called()
        self.assertFalse(any(names & agent.COSTLY_TOOLS for names in self.tools))
        self.assertFalse(any(e['type']=='ask' for e in events))
        effects = [effect for event in events for effect in event.get('effects', [])]
        self.assertEqual([(e['op'],e['type'],e['copy']) for e in effects], [('create_node','image','forest')])
        with self.assertRaises(agent.ToolError):
            agent.execute_tool('generate_image', {'prompt':'forest'}, self.ctx)
        self.generate.assert_not_called()

    def test_smart_stops_before_a_second_submission(self):
        call = [('generate_image', {'prompt':'forest'})]
        events = self.run_turn('smart','请帮我生成一张森林图',call,call)
        self.generate.assert_called_once()
        self.assertEqual(events[-1]['type'],'ask')

    def test_smart_confirms_unclear_requests_and_multiple_or_expensive_outputs(self):
        image = ('generate_image', {'prompt':'forest'})
        for text, batch in [('怎么生成一张森林图？',[image]),('生成一张森林图的提示词',[image]),
                            ('生成一张森林图',[image,image]),('生成一张森林图',[('submit_video_job',{})]),
                            ('生成一张森林图',[('generate_image',{'prompt':'forest','modelOptions':{'n':3}})]),
                            ('',[image])]:
            with self.subTest(text=text, batch=batch):
                events = self.run_turn('smart', text, batch)
                self.generate.assert_not_called()
                self.assertEqual(events[-1]['type'],'ask')

    def test_auto_runs_directly_but_respects_script_mode(self):
        batch = [('generate_image', {'prompt':'forest'})]
        self.assertEqual(self.run_turn('auto', '出图', batch)[-1]['type'],'finished')
        self.generate.assert_called_once()
        self.run_turn('auto', '出图', batch, mode='script-original')
        self.generate.assert_not_called()

    def test_style_only_reaches_latest_user_turn_and_is_not_saved(self):
        history = [{'role':'user','content':'上次'}, {'role':'assistant','content':'好的'},
                   {'role':'user','content':[{'type':'text','text':'本轮'}, {'type':'image_url','image_url':{'url':'image'}}]},
                   {'role':'assistant','content':'工具结果'}]
        stored = json.dumps(history)
        outgoing = agent.preference_context(history, {'practice':'先写镜头', 'memories':['我习惯冷色调']})
        self.assertEqual(json.dumps(history), stored)
        self.assertEqual(history[:2], outgoing[:2])
        self.assertEqual(outgoing[2]['content'][1:], history[2]['content'])
        self.assertIn('先写镜头', outgoing[2]['content'][0]['text'])
        self.assertIn('冷色调', outgoing[2]['content'][0]['text'])
        self.assertIs(agent.preference_context(history, {}), history)

    def test_independent_text_generation_receives_preferences_with_the_current_prompt(self):
        prompt = agent.preference_prompt('改写这段画面描述', {
            'practice':'先写镜头，再写光线', 'memories':['默认使用冷色调']})
        self.assertIn('先写镜头，再写光线', prompt)
        self.assertIn('默认使用冷色调', prompt)
        self.assertIn('本轮要求：\n改写这段画面描述', prompt)
        self.assertIn('以项目和本轮为准', prompt)
        self.assertEqual(agent.preference_prompt('保持原样', {}), '保持原样')

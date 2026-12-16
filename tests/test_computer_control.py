import base64
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

import agent_runtime as agent
from computer_control import ComputerAccess, website
from agent_local_file import TEXT_LIMIT, TOOL_NAME, direct_path


class ComputerControlTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.control = ComputerAccess(Path(self.tmp.name))

    def connect(self):
        c = self.control
        c.settings({'action':'set', 'key':'browserEnabled', 'value':True})
        c.settings({'action':'allowSite', 'site':'https://example.com'})
        code = c.settings({'action':'pairChrome'})['code']
        token = c.bridge('pair', {'code':code})['token']
        with self.assertRaises(PermissionError):
            c.bridge('pair', {'code':code})
        c.bridge('bind', {'tab':17, 'url':'https://example.com/shots'}, token)
        return token

    def run_job(self, request, result, token, session='chat1'):
        control = self.control
        output = []
        thread = threading.Thread(target=lambda: output.append(control.execute(request,session,True)),daemon=True)
        thread.start()
        job = None
        for _ in range(50):
            job = control.bridge('poll', {}, token)['job']
            if job: break
            time.sleep(.01)
        self.assertIsNotNone(job)
        self.assertEqual(job['tab'], 17)
        self.assertEqual(job['origin'], 'https://example.com')
        self.assertIsNone(control.bridge('poll', {}, token)['job'])
        control.bridge('result', {'id':job['id'], 'result':result}, token)
        thread.join(1)
        self.assertEqual(output,[result])

    def test_local_file_consent_is_single_use_and_bound_to_session_and_file(self):
        path = Path(self.tmp.name) / '场景 剧本.txt'
        path.write_text('测试对白', encoding='utf-8')
        control = self.control
        for message in ('请读我本地的文件', f'读 "{path} 的备份"', f'读 {path}.bak'):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, '完整文件路径'):
                control.propose_file(str(path), message, 'chat1', False)
        approval = control.propose_file(str(path), f'请读“{path}”', 'chat1', False)
        self.assertIn(str(path.resolve()), approval['summary'])
        with self.assertRaisesRegex(ValueError, '确认已失效'):
            control.execute(approval, 'chat2', True)
        self.assertEqual(control.execute(approval, 'chat1', True)['_file_text'], '测试对白')
        with self.assertRaisesRegex(ValueError, '确认已失效'):
            control.execute(approval, 'chat1', True)

        approval = control.propose_file(str(path), str(path), 'chat1', False)
        path.write_text('替换文本，不能读取', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '文件已变化'):
            control.execute(approval, 'chat1', True)
        path.write_bytes(b'x' * (TEXT_LIMIT + 1))
        with self.assertRaisesRegex(ValueError, '读取上限'):
            control.propose_file(str(path), str(path), 'chat1', False)

    def test_direct_windows_explorer_copy_and_simple_quoted_request(self):
        path = str(Path(self.tmp.name) / '片场 剧本.txt')
        for message in (path, f'"{path}"', f'请概括 "{path}"', f'读取： “{path}”'):
            with self.subTest(message=message):
                self.assertEqual(direct_path(message), path)
        self.assertEqual(direct_path(f'读 "{path}"，并根据它新建画布'), '')
        self.assertEqual(direct_path(f'将 "{path}" 与另一份剧本比较'), '')

    def test_bare_local_path_pauses_before_model_and_keeps_text_out_of_saved_history(self):
        path = Path(self.tmp.name) / '验收.txt'
        sample = '这是待确认的测试文本。'
        path.write_bytes(sample.encode('utf-16'))
        message = f'"{path}"'
        ctx = {'computer_control': self.control, 'computer_session': 'chat1', 'local_file_request': message}
        self.assertFalse(self.control.ready())
        messages = [{'role': 'user', 'content': message}]

        def before_approval(_messages, _tools):
            self.fail('a bare path should be confirmed before the first model request')

        events = list(agent.run_agent_loop(messages=messages, chat=before_approval, ctx=ctx))
        ask = next(event for event in events if event['type'] == 'ask')
        self.assertEqual(ask['options'][0]['label'], '允许读取')
        self.assertNotIn(sample, json.dumps(events + messages, ensure_ascii=False))
        resume = {'toolCallId': ask['toolCallId'], 'content': '允许读取', 'computerApproval': ask['computerApproval']}
        ctx.pop('local_file_request')

        def after_approval(context, _tools):
            result = json.loads(context[-1]['content'])
            self.assertEqual(result['content'], sample)
            yield 'text', '测试读取成功'

        events = list(agent.run_agent_loop(messages=messages, chat=after_approval, ctx=ctx, resume=resume))
        self.assertEqual(events[0]['name'], TOOL_NAME)
        self.assertTrue(events[0]['ok'])
        self.assertNotIn(sample, json.dumps(events + messages, ensure_ascii=False))

    def test_approved_image_reaches_only_vision_context(self):
        path = Path(self.tmp.name) / '画面.png'
        pixels = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a8ZsAAAAASUVORK5CYII='
        path.write_bytes(base64.b64decode(pixels))
        with self.assertRaisesRegex(ValueError, '支持图片理解'):
            self.control.propose_file(str(path), str(path), 'chat1', False)
        approval = self.control.propose_file(str(path), str(path), 'chat1', True)
        messages = [{'role': 'user', 'content': str(path)}, {'role': 'assistant', 'tool_calls': [{
            'id': 'image1', 'type': 'function', 'function': {
                'name': TOOL_NAME, 'arguments': json.dumps({'path': str(path)})},
        }]}]

        def respond(context, _tools):
            self.assertEqual(context[-1]['content'][1]['image_url']['url'], 'data:image/png;base64,' + pixels)
            yield 'text', '图片读取成功'

        events = list(agent.run_agent_loop(
            messages=messages, chat=respond,
            ctx={'computer_control': self.control, 'computer_session': 'chat1', 'computer_vision': True},
            resume={'toolCallId': 'image1', 'content': '允许读取', 'computerApproval': approval},
        ))
        self.assertTrue(events[0]['ok'])
        self.assertNotIn(pixels, json.dumps(messages + events))

    def test_bound_actions_use_fresh_observation_and_single_approval(self):
        token = self.connect()
        c = self.control
        read = c.propose({'surface':'chrome','action':'observe'}, 'chat1')
        with self.assertRaises(PermissionError):
            c.bridge('poll', {}, 'no token')
        self.run_job(read, {'ok':True,'controls':[{'ref':'a','label':'Preview'}]}, token)
        with self.assertRaisesRegex(ValueError,'最近一次'):
            c.propose({'surface':'chrome','action':'click','ref':'fake'}, 'chat1')
        action = c.propose({'surface':'chrome','action':'click','ref':'a'}, 'chat1')
        self.assertIn('Preview',action['summary'])
        self.run_job(action, {'ok':True}, token)
        with self.assertRaisesRegex(ValueError,'确认已失效'):
            c.execute(action,'chat1',True)
        with self.assertRaisesRegex(ValueError,'重新读取'):
            c.propose({'surface':'chrome','action':'click','ref':'a'}, 'chat1')

    def test_revocation_and_rebinding_stop_approved_requests(self):
        token = self.connect()
        c = self.control
        approval = c.propose({'surface':'chrome','action':'observe'}, 'chat1')
        c.settings({'action':'revokeSite','site':'https://example.com'})
        self.assertFalse(c.ready())
        with self.assertRaises(ValueError):
            c.execute(approval,'chat1',True)
        with self.assertRaises(ValueError):
            c.bridge('bind',{'tab':17,'url':'https://example.com'},token)
        for url in ['http://127.0.0.1','http://localhost','http://192.168.1.1','http://router.local','chrome://settings']:
            with self.assertRaises(ValueError):
                website(url)
        saved = ComputerAccess(Path(self.tmp.name))
        self.assertTrue(saved.state()['browserEnabled'])
        self.assertFalse(saved.state()['chromeConnected'])

    def test_tab_closure_releases_only_the_current_binding(self):
        token = self.connect()
        c = self.control
        previous = c.bridge('bind', {'tab':17,'url':'https://example.com'}, token)
        current = c.bridge('bind', {'tab':18,'url':'https://example.com'}, token)
        c.bridge('unbind', {'binding':previous['binding']}, token)
        self.assertTrue(c.ready())
        c.bridge('unbind', {'binding':current['binding']}, token)
        self.assertFalse(c.ready())
        self.assertTrue(c.state()['chromeConnected'])

    def test_agent_stops_for_confirmation_and_decline_does_not_execute(self):
        token = self.connect()
        c = self.control
        def request(_messages, tools):
            self.assertIn('operate_computer',[tool['function']['name'] for tool in tools])
            yield 'tool_calls', [{'id':'pc1','name':'operate_computer','arguments':'{"surface":"chrome","action":"observe"}'}]
        ctx = {'computer_control':c,'computer_session':'chat1','canvas':{}}
        messages = []
        events = list(agent.run_agent_loop(messages=messages, chat=request, ctx=ctx))
        ask = next(event for event in events if event['type']=='ask')
        self.assertIsNone(c.bridge('poll', {}, token)['job'])
        resume = {'toolCallId':'pc1','content':'取消','computerApproval':ask['computerApproval']}
        def respond(messages,_tools):
            self.assertIn('用户取消',messages[-1]['content'])
            yield 'text','已取消'
        events=list(agent.run_agent_loop(messages=messages,chat=respond,ctx=ctx,resume=resume))
        self.assertFalse(events[0]['ok'])
        self.assertIsNone(c.bridge('poll', {}, token)['job'])


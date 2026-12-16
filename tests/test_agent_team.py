import json
import threading
import unittest

import agent_runtime as agent
import server


def task(task_id, title, depends_on=(), role='general'):
    return {
        'id': task_id,
        'title': title,
        'role': role,
        'task': f'交付 {title}',
        'dependsOn': list(depends_on),
    }


class AgentTeamTests(unittest.TestCase):
    def run_team(self, tasks, chat, events=None):
        events = events if events is not None else []
        return agent.execute_tool('delegate_agent_tasks', {'tasks': tasks}, {
            'canvas': {'nodes': [], 'edges': []},
            'team_chat': chat,
            'emit_agent_event': events.append,
            'active_tool_call_id': 'parent-call-1',
            'team_request': '为短片制作完整方案',
            'team_history': [{'role': 'user', 'content': '上一轮的约束'}],
            'team_preferences': '先确保角色造型一致',
        }), events

    def test_ready_work_runs_in_parallel_and_unblocked_task_starts_immediately(self):
        unrelated_started = threading.Event()
        release_unrelated = threading.Event()
        unrelated_done = threading.Event()
        observations = {}

        def chat(messages):
            instruction = json.loads(messages[-1]['content'])
            title = instruction['当前分工']['标题']
            self.assertEqual([item['role'] for item in messages], ['system', 'user'])
            self.assertIn('为短片制作完整方案', instruction['本轮用户原始请求'])
            if title == '先导分析':
                self.assertTrue(unrelated_started.wait(2), 'independent work should start in parallel')
                yield 'text', '上游报告'
            elif title == '独立检查':
                unrelated_started.set()
                self.assertTrue(release_unrelated.wait(3), 'dependent work should release the unrelated worker')
                unrelated_done.set()
                yield 'text', '独立报告'
            else:
                observations['dependency_report'] = instruction['已完成的上游报告'][0]['report']
                observations['started_before_unrelated_finished'] = not unrelated_done.is_set()
                release_unrelated.set()
                yield 'text', '下游报告'

        (result, effects), events = self.run_team([
            task('source', '先导分析'),
            task('parallel', '独立检查', role='look'),
            task('dependent', '汇总方案', ['source'], role='storyboard'),
        ], chat)

        self.assertTrue(result['ok'])
        self.assertEqual(effects, [])
        self.assertEqual([row['status'] for row in result['taskGraph']], ['completed'] * 3)
        self.assertEqual(observations['dependency_report'], '上游报告')
        self.assertTrue(observations['started_before_unrelated_finished'])
        snapshots = [event for event in events if event['type'] == 'task_snapshot']
        self.assertTrue(snapshots)
        self.assertTrue(all(event['parent_tool_call_id'] == 'parent-call-1'
                            for event in events if event['type'] == 'subagent_event'))
        self.assertTrue(any(row['role'] == 'storyboard' for row in snapshots[-1]['tasks']))

    def test_failure_blocks_only_dependents_and_marks_whole_plan_failed(self):
        def chat(messages):
            instruction = json.loads(messages[-1]['content'])
            title = instruction['当前分工']['标题']
            if title == '失败的检查':
                yield 'error', '模拟上游失败'
            else:
                yield 'text', f'{title} 已完成'

        (result, _), events = self.run_team([
            task('bad', '失败的检查'),
            task('blocked', '依赖失败项', ['bad']),
            task('good', '独立可完成项'),
        ], chat)

        states = {row['id']: row['status'] for row in result['taskGraph']}
        self.assertFalse(result['ok'])
        self.assertEqual(states, {'bad': 'failed', 'blocked': 'blocked', 'good': 'completed'})
        self.assertIn('模拟上游失败', result['taskGraph'][0]['error'])
        self.assertTrue(any(event.get('phase') == 'stopped' and event.get('task_id') == 'blocked'
                            for event in events))

    def test_cycle_is_rejected_before_any_child_call(self):
        called = []

        def chat(messages):
            called.append(messages)
            yield 'text', 'should not run'

        with self.assertRaises(agent.ToolError):
            self.run_team([
                task('a', '任务 A', ['b']),
                task('b', '任务 B', ['a']),
            ], chat)
        self.assertEqual(called, [])

    def test_inflight_task_snapshot_is_included_only_in_private_session_detail(self):
        snapshot = {
            'type': 'task_snapshot',
            'schema_version': 'agent_task_snapshot.v1',
            'toolCallId': 'parent-call-1',
            'tasks': [{'task_id': 'next', 'subject': '下游任务', 'status': 'in_progress'}],
        }
        row = {
            'id': 'session-1', 'userId': 'alice', 'messages': [],
            'agentTaskSnapshots': {'parent-call-1': snapshot},
        }

        detail = server.agent_session_view(row, with_messages=True)
        listing = server.agent_session_view(row, with_messages=False)

        self.assertEqual(detail['agentTaskSnapshots']['parent-call-1'], snapshot)
        self.assertNotIn('agentTaskSnapshots', listing)


if __name__ == '__main__':
    unittest.main()

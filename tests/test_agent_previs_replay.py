import json
from pathlib import Path
import unittest

from agent_production import edit_previs
from agent_runtime import WorkingCanvas, run_agent_loop


class PrevisReplayTests(unittest.TestCase):
    def test_relay_replay_and_revision_conflict_through_native_scene_runner(self):
        root = Path(__file__).resolve().parents[1]
        canvas = WorkingCanvas({'nodes': [{'id': 'stage', 'type': 'director', 'directorProject': '{}'}]})
        context = {'canvas': canvas, 'previs_scene': lambda raw, args: edit_previs(root, raw, args)}
        batch = [
            {'op': 'create', 'id': 'hero', 'kind': 'empty', 'position': [1, 0, 0]},
            {'op': 'create', 'id': 'prop', 'kind': 'geometry'},
            {'op': 'create', 'id': 'pair', 'kind': 'sceneGroup', 'members': ['hero', 'prop']},
        ]
        edit = [{'op': 'update', 'id': 'pair', 'name': '新分组'}]
        turns = iter([('first', batch), ('first', batch), ('first', edit), ('rename', edit), ('first', batch)])

        def chat(_messages, _tools):
            item = next(turns, None)
            if item:
                key, ops = item
                yield 'tool_calls', [{'id': key, 'name': 'previs_scene', 'arguments': json.dumps({
                    'nodeId': 'stage', 'action': 'apply', 'operations': ops})}]
            else:
                yield 'text', '完成'

        events = list(run_agent_loop(messages=[], chat=chat, ctx=context))
        results = [event for event in events if event['type'] == 'tool_result']
        self.assertEqual([r['ok'] for r in results], [True, True, False, True, False])
        self.assertEqual([len(r['effects']) for r in results], [1, 0, 0, 1, 0])
        stored = canvas.node('stage')['directorProject']
        summary = edit_previs(root, stored, {'action': 'read'})['scene']
        self.assertEqual([o['id'] for o in summary['objects']], ['hero', 'prop'])
        self.assertEqual(summary['groups'], [{'id': 'pair', 'name': '新分组', 'members': ['hero', 'prop']}])

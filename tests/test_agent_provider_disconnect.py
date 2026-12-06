import json
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import agent_runtime as agent
import test_security_audit as fixture


class AgentProviderDisconnectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.SecurityAuditTests.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        fixture.SecurityAuditTests.tearDownClass.__func__(cls)

    def test_lookup_and_replay_after_missing_or_rejected_response(self):
        received = []

        class Provider(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                received.append(request['prompt'])
                if request['prompt'] == 'disconnect':
                    self.connection.shutdown(socket.SHUT_RDWR)
                elif request['prompt'] in ('truncated', 'empty', 'unframed'):
                    self.send_response(200)
                    if request['prompt'] == 'truncated':
                        self.send_header('Content-Length', '400')
                    self.end_headers()
                    if request['prompt'] != 'empty':
                        self.wfile.write(b'{"data":')
                    self.close_connection = True
                else:
                    self.send_error(422, 'invalid parameter')

        with ThreadingHTTPServer(('127.0.0.1', 0), Provider) as provider:
            thread = threading.Thread(target=provider.serve_forever, daemon=True)
            thread.start()
            try:
                model = {'id':'test-picture','type':'t2i','name':'Local image provider','enabled':True,
                         'model':'test-picture','authMode':'none','imageTransport':'json-image-edits',
                         'baseUrl':f'http://127.0.0.1:{provider.server_port}'}
                self.app.write_ai_models([model])
                owner = self.app.LOCAL_ID
                workspace = self.app.default_workspace_id(owner)
                ctx = self.app.build_agent_ctx({'id':owner}, {'nodes':[]}, model, workspace_id=workspace)
                scope = [owner, workspace, 'test-project', 'test-session']
                for outcome, expected in [('disconnect','unconfirmed'), ('truncated','unconfirmed'),
                                          ('empty','unconfirmed'), ('unframed','unconfirmed'), ('reject','failed')]:
                    with self.subTest(outcome=outcome):
                        ctx['generation_receipt'], ctx['generation_status'] = self.app.agent_generation_receipts(scope)
                        args = {'taskId':outcome, 'modelId':model['id'], 'prompt':outcome}
                        first, effects = agent.execute_tool('generate_image', args, ctx)
                        self.assertEqual(first['status'], expected, first)
                        self.assertFalse(first['ok'])
                        self.assertEqual(effects, [])
                        if expected == 'unconfirmed':
                            self.assertIn('重复提交', first['reason'])
                        else:
                            self.assertIn('422', first['reason'])
                        ctx['generation_receipt'], ctx['generation_status'] = self.app.agent_generation_receipts(scope)
                        status, effects = agent.execute_tool('get_generation_status', {'taskId':outcome}, ctx)
                        self.assertEqual(status['status'], expected)
                        replay, effects = agent.execute_tool('generate_image', args, ctx)
                        self.assertTrue(replay['replayed'])
                        self.assertEqual(replay['status'], expected)
                        self.assertEqual(received.count(outcome), 1)
                # Other clients accept empty 2xx replies; the generation contract is stricter.
                http_status, body, error = self.app.http_json_request(model['baseUrl'], {'prompt':'empty'})
                self.assertEqual((http_status, body, error), (200, {}, None))
                model['imageTaskMode'] = 'async'
                self.app.write_ai_models([model])
                for outcome in ('empty','unframed'):
                    with self.subTest(mode='async', outcome=outcome):
                        args = {'taskId':'async-' + outcome, 'modelId':model['id'], 'prompt':outcome}
                        result, _ = agent.execute_tool('generate_image', args, ctx)
                        self.assertEqual(result['status'], 'unconfirmed', result)
            finally:
                provider.shutdown()
                thread.join()

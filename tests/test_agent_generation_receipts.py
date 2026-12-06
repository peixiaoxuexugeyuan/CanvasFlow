"""Ordinary Agent task recovery and media routing; no paid provider calls."""
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
import agent_runtime as agent
import test_security_audit as fixture


class GenerationReceiptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.SecurityAuditTests.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        fixture.SecurityAuditTests.tearDownClass.__func__(cls)

    def test_concurrent_claim_restart_recovery_and_scope(self):
        scope = ['alice','workspace','project','session']
        dispatch, lookup = self.app.agent_generation_receipts(scope)
        started, finish = threading.Event(), threading.Event()
        effects = [{'op':'create_node','nodeId':'output-1','type':'image'}]
        def generate():
            started.set()
            self.assertTrue(finish.wait(5))
            return {'ok':True,'nodeId':'output-1','modelId':'a'},effects
        with ThreadPoolExecutor(1) as pool:
            first = pool.submit(dispatch,'variant-a','fingerprint-a',generate)
            self.assertTrue(started.wait(5))
            duplicate = Mock(side_effect=AssertionError('duplicate provider invocation'))
            try:
                waiting, _ = dispatch('variant-a','fingerprint-a',duplicate)
                self.assertEqual(waiting['status'],'unconfirmed')
            finally:
                finish.set()
            self.assertTrue(first.result()[0]['ok'])
        # A new context must read the original SQLite record.
        dispatch, lookup = self.app.agent_generation_receipts(scope)
        self.assertEqual(lookup('variant-a')[1], effects)
        result, replayed = dispatch('variant-a','fingerprint-a',duplicate)
        self.assertTrue(result['replayed'])
        self.assertEqual(replayed, effects)
        self.assertFalse(dispatch('variant-a','different',duplicate)[0]['ok'])
        self.assertFalse(self.app.agent_generation_receipts(scope[:-1]+['other'])[1]('variant-a')[0]['ok'])
        duplicate.assert_not_called()

    def test_refresh_recovers_async_status_without_another_call(self):
        dispatch, lookup = self.app.agent_generation_receipts(['alice','w','p','async'],
            lambda job_id: {'status':'completed','progress':100,'apiKey':'not-for-receipts'})
        effects = [{'op':'bind_audio_job','nodeId':'out','jobId':'job'}]
        dispatch('audio-1','fingerprint',lambda: ({'ok':True,'status':'queued','jobId':'job'},effects))
        ctx={'canvas':agent.WorkingCanvas(),'generation_status':lookup}
        result, nothing = agent.execute_tool('get_generation_status',{'taskId':'audio-1'},ctx)
        self.assertEqual((result['status'],nothing),('completed',[]))
        self.assertNotIn('apiKey',result)
        self.assertEqual(agent.execute_tool('get_generation_status',{'taskId':'audio-1','restore':True},ctx)[1],effects)


class MediaRoutingTests(unittest.TestCase):
    def test_video_uses_ordered_frames_validates_modes_and_binds_output(self):
        canvas = agent.WorkingCanvas({'nodes':[{'id':key,'type':'image','hasImage':True} for key in ('first','last')]})
        submit = Mock(return_value=({'id':'job-1','modelId':'exact','modelName':'Chosen'},None))
        ctx={'canvas':canvas,'resolve_node_image':lambda k:'/media/'+k+'.png','submit_video':submit}
        args={'modelId':'exact','prompt':'dawn','referenceMode':'frames2video','referenceImageNodeIds':['last','first']}
        result, effects = agent.execute_tool('submit_video_job',args,ctx)
        self.assertEqual(submit.call_args.args[2]['referenceImages'], ['/media/last.png','/media/first.png'])
        self.assertEqual(submit.call_args.args[2]['outputId'],result['nodeId'])
        self.assertEqual(result['referenceNodeIds'],['last','first'])
        self.assertEqual(effects[-1]['jobId'],'job-1')
        with self.assertRaises(agent.ToolError):
            agent.execute_tool('submit_video_job',{**args,'referenceMode':'text2video'},ctx)
        submit.assert_called_once()

    def test_audio_mode_reference_and_script_restriction(self):
        submit=Mock(return_value=({'id':'j','modelId':'actual','modelName':'Actual'},None))
        ctx={'submit_audio':submit,'canvas':agent.WorkingCanvas({'nodes':[{'id':'sample','type':'audio','audioUrl':'/media/sample.wav'}]})}
        args={'mode':'sound-effect','modelId':'actual','referenceNodeIds':['sample'],'prompt':'海浪'}
        result, effects=agent.execute_tool('generate_audio',args,ctx)
        self.assertEqual(result['modelId'],'actual')
        self.assertEqual(effects[-1]['mode'],'sound-effect')
        self.assertIn({'source':'sample','target':result['nodeId']},ctx['canvas'].edges)
        with self.assertRaises(agent.ToolError):
            agent.execute_tool('generate_audio',args,{**ctx,'mode':'script-original'})
        submit.assert_called_once()

import io
import unittest
import zipfile
import test_security_audit as fixture


class TreatmentDownloadTests(unittest.TestCase):
    request = fixture.SecurityAuditTests.request
    project = fixture.SecurityAuditTests.project
    @classmethod
    def setUpClass(cls):
        fixture.SecurityAuditTests.setUpClass.__func__(cls)
    @classmethod
    def tearDownClass(cls):
        fixture.SecurityAuditTests.tearDownClass.__func__(cls)
    def setUp(self):
        fixture.SecurityAuditTests.setUp(self)

    def test_export_embeds_owned_bytes_and_checks_download_scope(self):
        import base64
        png = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+hYasAAAAASUVORK5CYII=')
        app = self.app
        uri = app.save_media_blob(png,'image/png',owner_id=app.LOCAL_ID)['url']
        node = {'id':'n','type':'image','hasImage':True,'previewMedia':uri}
        project = self.project('project-treatment',app.LOCAL_ID)
        project['nodes'] = [node]
        app.write_file(app.PROJECTS_FILE,[project])
        canvas = {'projectId':project['id'],'nodes':[node],'images':{'n':uri}}
        ctx = app.build_agent_ctx({'id':app.LOCAL_ID},canvas,None,project_id=project['id'],workspace_id=project['workspaceId'])
        args = {'title':'提案','slides':[{'title':'<素材>','text':'灯光','mediaNodeIds':['n']},{'title':'结束'}]}
        result, _ = app.agent.execute_tool('export_treatment',args,ctx)
        self.assertTrue(result['ok'])
        self.assertEqual((result['slideCount'],result['mediaCount']),(2,1))
        status, raw, _ = self.request('GET',result['downloadUrl'])
        self.assertEqual(status,200)
        with zipfile.ZipFile(io.BytesIO(raw)) as package:
            self.assertIsNone(package.testzip())
            self.assertEqual(package.read('assets/01.png'),png)
            self.assertIn('&lt;素材&gt;', package.read('index.html').decode())
            self.assertIn('ArrowRight',package.read('slides.js').decode())
        other='workspace-other-test'
        app.write_file(app.WORKSPACES_FILE, [*app.read_workspaces(),{'id':other,'ownerId':app.LOCAL_ID,'name':'其他工作区'}])
        self.assertEqual(self.request('GET',result['downloadUrl'],headers={'X-Workspace-Id':other})[0],404)
        self.assertEqual(app.agent.execute_tool('export_treatment',args,ctx)[0]['downloadUrl'],result['downloadUrl'])

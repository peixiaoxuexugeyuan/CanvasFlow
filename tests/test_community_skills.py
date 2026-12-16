import copy
import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import community_skills as module


ITEM = {'id': 'community-example', 'name': '完整技能', 'contentHash': 'a'*64,
        'fileCount': 2, 'primarySkillFilePath': 'SKILL.md'}
CATALOG = {'schemaVersion': 1, 'skills': [ITEM]}
PACKAGE = {'skill': dict(ITEM, files=[{'path': 'SKILL.md', 'content': '[参考](references/camera.md)'},
                                      {'path': 'references/camera.md', 'content': '完整参考正文'}])}


class CommunitySkillsTest(unittest.TestCase):
    def setUp(self):
        self.rows = []
        self.calls = []
        self.catalog = copy.deepcopy(CATALOG)
        self.package = copy.deepcopy(PACKAGE)
        self.error = None
        def fetch(path, session=None, payload=None):
            self.calls.append(path)
            if self.error:
                raise self.error
            if path == '/api/auth/login':
                account = payload['email'].split('@')[0]
                return {'user':{'id':account,'name':account.title()}, 'csrf':'c'*43}, 's'*43
            if path == '/api/auth/logout':
                return {}, ''
            self.assertEqual(session['token'], 's'*43)
            data = self.catalog if path == module.LIBRARY else self.package
            return {'accountId':session['account']['id'], **data}, ''
        self.client = module.CommunitySkills(lambda:self.rows, lambda rows:setattr(self,'rows',rows), fetch)

    def login(self, account='one', expected=''):
        return self.client.login({'email':account+'@example.test','password':'dummy','sessionId':expected})['sessionId']

    def test_guest_and_logout_never_fetch_a_catalog(self):
        self.assertEqual(self.client.catalog()['skills'], [])
        self.assertEqual(self.calls, [])
        session_id = self.login()
        self.assertEqual(self.client.catalog()['skills'], [ITEM])
        self.error = module.CommunityError('offline')
        self.client.logout(session_id)
        self.assertEqual(self.client.status(), {'account':None,'sessionId':''})
        self.assertEqual(self.client.catalog(force=True)['skills'], [])
        self.assertEqual(self.calls, ['/api/auth/login',module.LIBRARY,'/api/auth/logout'])

    def test_snapshot_is_replaced_and_authority_is_checked_on_every_read(self):
        sid = self.login()
        self.assertEqual(self.client.catalog()['count'],1)
        self.package['skill'].pop('primarySkillFilePath')  # Community-authored packages default to SKILL.md.
        skill = self.client.detail(ITEM['id'], sid)['skill']
        self.assertEqual(skill['files'],PACKAGE['skill']['files'])
        self.assertEqual(skill['primarySkillFilePath'],'SKILL.md')
        self.catalog['skills'] = []
        self.assertEqual(self.client.catalog()['count'],0)
        self.error = module.CommunityError('无权读取',403)
        with self.assertRaises(module.CommunityError) as error:
            self.client.detail(ITEM['id'],sid)
        self.assertEqual(error.exception.status,403)
        self.assertEqual(self.calls[-1],module.LIBRARY+'/'+ITEM['id'])
        self.assertNotIn('/api/library',self.calls)

    def test_network_failure_never_serves_stale_packages_or_catalog(self):
        sid = self.login()
        self.client.catalog()
        self.error = module.CommunityError('offline')
        with self.assertRaisesRegex(module.CommunityError,'offline'):
            self.client.catalog()
        with self.assertRaisesRegex(module.CommunityError,'offline'):
            self.client.detail(ITEM['id'],sid)
        self.assertEqual(self.client.status()['sessionId'],sid)

    def test_expiry_clears_credentials_and_entries(self):
        self.login()
        self.error = module.CommunityError('expired',401)
        result = self.client.catalog()
        self.assertEqual(result['scope'],'favorites')
        self.assertIsNone(result['account'])
        self.assertEqual(result['skills'],[])
        self.assertEqual(self.rows,[])

    def test_switching_accounts_rejects_stale_requests(self):
        first = self.login()
        second = self.login('two', first)
        count = len(self.calls)
        for operation in (lambda:self.client.logout(first),lambda:self.login('three',first),
                          lambda:self.client.detail(ITEM['id'],first)):
            with self.assertRaises(module.CommunityError) as exc:
                operation()
            self.assertEqual(exc.exception.status,409)
        self.assertEqual(len(self.calls),count)
        self.assertEqual(self.client.catalog()['sessionId'],second)
        self.assertEqual(self.client.detail(ITEM['id'],second)['account']['id'],'two')
        self.catalog['accountId'] = 'one'
        with self.assertRaisesRegex(module.CommunityError,'账号不一致'):
            self.client.catalog()
        self.package['accountId'] = 'one'
        with self.assertRaisesRegex(module.CommunityError,'账号不一致'):
            self.client.detail(ITEM['id'],second)

    def test_invalid_catalog_or_package_and_traversal(self):
        sid = self.login()
        for ident in ('../private', 'https://example.com', 'id?key=private', 'a/b'):
            with self.assertRaises(module.CommunityError):
                self.client.detail(ident,sid)
        self.assertEqual(self.calls, ['/api/auth/login'])
        for item in [dict(ITEM, id='../bad'), dict(ITEM, contentHash='bad'), dict(ITEM, fileCount=0), dict(ITEM, demo=True)]:
            self.catalog['skills'] = [item]
            with self.assertRaises(module.CommunityError):
                self.client.catalog()
        for path in ('../escape.md', '/root.md', 'C:/file.md', 'a\\b.md', 'references//camera.md', 'skill.md'):
            self.package['skill']['files'][1]['path'] = path
            with self.assertRaises(module.CommunityError):
                self.client.detail(ITEM['id'],sid)

    def test_fixed_origin_cookie_and_bounded_reads(self):
        from email.message import Message
        headers = Message()
        headers['Set-Cookie'] = module.SESSION_COOKIE+'='+'t'*43+'; Secure; HttpOnly; Path=/'
        class Response(io.BytesIO):
            pass
        def response(raw):
            stream = Response(raw)
            stream.headers = headers
            return stream
        with patch.object(module.request, 'build_opener') as builder:
            opened = builder.return_value.open
            opened.return_value = response(b'{}')
            data, token = module.community_request('/api/auth/login', payload={'email':'test','password':'test'})
            req = opened.call_args.args[0]
            self.assertEqual(token,'t'*43)
            self.assertEqual(req.full_url, module.ORIGIN+'/api/auth/login')
            self.assertNotIn('Cookie',req.headers)
            self.assertEqual(req.get_header('Origin'),module.ORIGIN)
            opened.return_value = response(b'{}')
            module.community_request('/api/auth/logout', {'token':token,'csrf':'c'*43}, {})
            self.assertEqual(opened.call_args.args[0].get_header('Cookie'),module.SESSION_COOKIE+'='+token)
            self.assertEqual(opened.call_args.args[0].get_header('X-csrf-token'),'c'*43)
            with patch.object(module,'MAX_BYTES',8), self.assertRaises(module.CommunityError):
                opened.return_value = response(b'x'*9)
                module.community_request(module.LIBRARY)
        with self.assertRaises(module.CommunityError):
            module.NoRedirect().redirect_request(None,None,302,'',{},'https://other.invalid')


if __name__ == '__main__':
    unittest.main()

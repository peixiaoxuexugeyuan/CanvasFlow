"""Sync the signed-in community account's entitled favorites from the official origin."""
import json
import re
import secrets
import threading
import time
from http.client import HTTPException
from http.cookies import CookieError, SimpleCookie
from urllib import request, error

ORIGIN = 'https://skill.zzzapi.xyz'
MAX_BYTES = 12 * 1024 * 1024
ID = re.compile(r'[A-Za-z0-9_-]{1,100}\Z')
SESSION_COOKIE = '__Host-cf_community'
LIBRARY = '/api/me/favorites/library'
TOKEN = re.compile(r'[A-Za-z0-9_-]{32,128}\Z')


class CommunityError(ValueError):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise CommunityError('社区接口地址发生变化，请稍后重试')


def community_request(path, session=None, payload=None):
    headers = {'Accept': 'application/json', 'User-Agent': 'CanvasFlow/1.0 FavoriteSync'}
    if session:
        headers['Cookie'] = SESSION_COOKIE + '=' + session['token']
        if payload is not None:
            headers['X-CSRF-Token'] = session['csrf']
    data = None
    if payload is not None:
        headers.update({'Content-Type': 'application/json', 'Origin': ORIGIN, 'X-CanvasFlow': '1'})
        data = json.dumps(payload).encode('utf-8')
    req = request.Request(ORIGIN + path, data=data, headers=headers)
    try:
        with request.build_opener(NoRedirect()).open(req, timeout=15) as response:
            raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise CommunityError('社区技能数据超出大小限制')
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise CommunityError('社区响应格式不正确')
            token = ''
            if path == '/api/auth/login':
                cookies = SimpleCookie()
                for header in response.headers.get_all('Set-Cookie', []):
                    cookies.load(header)
                if SESSION_COOKIE in cookies:
                    token = cookies[SESSION_COOKIE].value
            return body, token
    except error.HTTPError as exc:
        with exc:
            status = exc.code
        messages = {401:'社区登录已失效，请重新登录', 403:'当前账号没有读取此 Skill 的权限',
                    404:'该 Skill 已取消收藏、已下架或无权访问', 429:'社区请求过于频繁，请稍后重试'}
        if path == '/api/auth/login' and status in (400, 401, 403):
            raise CommunityError('社区登录失败，请检查账号和密码', 401) from None
        if path == LIBRARY and status == 404:
            raise CommunityError('社区服务尚未提供账号收藏同步接口') from None
        raise CommunityError(messages.get(status, '技能社区服务暂时不可用'), status if status in messages else 502) from None
    except CommunityError:
        raise
    except (OSError, HTTPException, CookieError, ValueError):
        raise CommunityError('暂时无法连接技能社区，本地技能仍可使用') from None


def validate_item(item):
    if not isinstance(item, dict) or not ID.fullmatch(str(item.get('id', ''))):
        raise CommunityError('社区技能标识无效')
    if not isinstance(item.get('name'), str) or not item['name'].strip():
        raise CommunityError('社区技能名称无效')
    if not re.fullmatch(r'[a-f0-9]{64}', str(item.get('contentHash', ''))):
        raise CommunityError('社区技能版本无效')
    if not isinstance(item.get('fileCount'), int) or not 1 <= item['fileCount'] <= 500:
        raise CommunityError('社区技能包不完整')
    if item.get('demo') or item.get('missingReferences'):
        raise CommunityError('社区技能包不完整')
    return item


def validate_catalog(data):
    if not isinstance(data, dict) or data.get('schemaVersion') != 1 or not isinstance(data.get('skills'), list) or len(data['skills']) > 10000:
        raise CommunityError('社区技能目录格式不正确')
    ids = set()
    for item in data['skills']:
        validate_item(item)
        if item['id'] in ids:
            raise CommunityError('社区技能目录存在重复条目')
        ids.add(item['id'])
    return {'schemaVersion': 1, 'skills': data['skills'], 'count': len(ids)}


def validate_package(data, ident):
    skill = data.get('skill') if isinstance(data, dict) else None
    if not isinstance(skill, dict) or skill.get('id') != ident:
        raise CommunityError('社区技能文件与目录不匹配')
    files = skill.get('files')
    if not isinstance(files, list) or not 1 <= len(files) <= 500 or skill.get('missingReferences'):
        raise CommunityError('社区技能包不完整')
    paths = set()
    for file in files:
        if not isinstance(file, dict):
            raise CommunityError('社区技能文件无效')
        path, content = file.get('path'), file.get('content')
        if not isinstance(path, str) or len(path) > 500 or re.search(r'[\\:\x00-\x1f]', path) or any(p in ('', '.', '..') for p in path.split('/')):
            raise CommunityError('社区技能文件路径无效')
        if path.lower() in paths or not isinstance(content, str) or not content.strip():
            raise CommunityError('社区技能文件重复或内容为空')
        paths.add(path.lower())
    primary = skill.get('primarySkillFilePath') or 'SKILL.md'
    if not any(f['path'] == primary for f in files):
        raise CommunityError('社区技能缺少主文件')
    validate_item(dict(skill, fileCount=len(files)))
    return dict(data, skill=dict(skill, primarySkillFilePath=primary))


class CommunitySkills:
    def __init__(self, read_credentials, write_credentials, fetch=community_request):
        self.read_credentials = read_credentials
        self.write_credentials = write_credentials
        self.fetch = fetch
        self.lock = threading.RLock()

    def _session(self):
        rows = self.read_credentials()
        if not rows:
            return None
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            raise CommunityError('社区登录信息损坏，请重新登录')
        row = rows[0]
        if not row.get('apiKey'):  # Windows may have been restored to another user.
            return None
        try:
            token, csrf = json.loads(row['apiKey'])
            account = row['account']
            if not (TOKEN.fullmatch(token) and TOKEN.fullmatch(csrf) and ID.fullmatch(row['sessionId'])
                    and ID.fullmatch(account['id']) and isinstance(account['name'], str)):
                raise ValueError()
            return dict(account=account, sessionId=row['sessionId'], token=token, csrf=csrf)
        except (KeyError, TypeError, ValueError):
            return None

    @staticmethod
    def _public(session):
        return dict(account=session['account'], sessionId=session['sessionId']) if session else dict(account=None, sessionId='')

    def status(self):
        with self.lock:
            return self._public(self._session())

    def _check_generation(self, session, expected):
        if expected != (session['sessionId'] if session else ''):
            raise CommunityError('社区登录账号已变更，请刷新后重试', 409)

    def login(self, payload):
        email, password = payload.get('email'), payload.get('password')
        if not (isinstance(email, str) and 0 < len(email.strip()) <= 254 and isinstance(password, str) and 0 < len(password) <= 128):
            raise CommunityError('请输入社区账号的邮箱和密码', 400)
        with self.lock:
            old = self._session()
            self._check_generation(old, payload.get('sessionId'))
            data, token = self.fetch('/api/auth/login', old, {'email':email.strip(), 'password':password})
            user, csrf = data.get('user'), data.get('csrf')
            if (not isinstance(user, dict) or not isinstance(user.get('id'), str) or not ID.fullmatch(user['id'])
                    or not isinstance(user.get('name'), str) or not isinstance(csrf, str) or not TOKEN.fullmatch(csrf)
                    or not TOKEN.fullmatch(token)):
                raise CommunityError('社区登录响应无效，请重试')
            state = dict(account=dict(id=user['id'], name=user['name']), sessionId=secrets.token_hex(16))
            self.write_credentials([{**state, 'apiKey':json.dumps([token, csrf])}])
            return state

    def logout(self, expected):
        with self.lock:
            session = self._session()
            self._check_generation(session, expected)
            self.write_credentials([])
        if session:
            try:
                self.fetch('/api/auth/logout', session, {})
            except CommunityError:
                pass  # Local sign-out also works offline. Remote sessions expire independently.
        return self._public(None)

    def _favorites(self, path, session):
        try:
            data, _ = self.fetch(path, session)
        except CommunityError as exc:
            if exc.status == 401:
                self.write_credentials([])
            raise
        if data.get('accountId') != session['account']['id']:
            raise CommunityError('社区返回的收藏账号不一致，请重新登录')
        return data

    def catalog(self, force=False):
        # Never load the old anonymous catalog or serve stale membership after an entitlement change.
        with self.lock:
            session = self._session()
            data = dict(schemaVersion=1, skills=[], count=0)
            if session:
                try:
                    data = validate_catalog(self._favorites(LIBRARY, session))
                except CommunityError as exc:
                    if exc.status != 401:
                        raise
                    session = None
            return dict(data, **self._public(session), scope='favorites', syncedAt=time.time() if session else 0)

    def detail(self, ident, expected):
        if not ID.fullmatch(ident):
            raise CommunityError('技能标识无效', 400)
        with self.lock:
            session = self._session()
            if not session:
                raise CommunityError('请登录技能社区后查看收藏', 401)
            self._check_generation(session, expected)
            data = self._favorites(LIBRARY + '/' + ident, session)
            package = validate_package(data, ident)
            return dict(skill=package['skill'], **self._public(session), scope='favorites')

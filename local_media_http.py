"""Bounded requests to locally configured media workers."""
import json
import re
from urllib import error, request
from urllib.parse import urlsplit
import uuid


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = request.build_opener(request.ProxyHandler({}), NoRedirect())


def loopback_base(value, *, allow_path=False):
    if not isinstance(value, str) or len(value) > 256:
        raise ValueError('请输入有效的本机服务地址。')
    try:
        parts = urlsplit(value.strip())
        port = parts.port
    except ValueError:
        raise ValueError('本机服务地址的端口无效。') from None
    host = {'localhost':'127.0.0.1', '127.0.0.1':'127.0.0.1', '::1':'[::1]'}.get(parts.hostname)
    path = parts.path.rstrip('/')
    if (parts.scheme not in ('http','https') or not host or not port or parts.query or parts.fragment
            or parts.username is not None or not re.fullmatch(r'(?:/[a-zA-Z0-9_-]+)*', path)
            or path and not allow_path):
        raise ValueError('本机服务仅接受带端口的 localhost、127.0.0.1 或 [::1] 地址。')
    return f'{parts.scheme}://{host}:{port}{path}'


def read(base, path, *, body=None, headers=None, timeout=120, limit=2_000_000):
    base = loopback_base(base, allow_path=True)
    if not path.startswith('/') or path.startswith('//'):
        raise ValueError('本机服务接口无效。')
    req = request.Request(base + path, data=body, headers=headers or {})
    try:
        with OPENER.open(req, timeout=timeout) as response:
            payload = response.read(limit + 1)
    except error.HTTPError as exc:
        exc.close()
        raise ValueError(f'本机服务 {path.split("?")[0]} 返回 HTTP {exc.code}。') from None
    except (OSError, error.URLError):
        raise ValueError('无法连接本机服务，请检查地址和服务状态。') from None
    if len(payload) > limit:
        raise ValueError('本机服务的响应超过允许大小。')
    return payload


def read_json(base, path, payload=None, **kwargs):
    if payload is not None:
        kwargs.update(body=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                      headers={'Content-Type':'application/json'})
    try:
        data = json.loads(read(base, path, **kwargs))
    except (UnicodeError, json.JSONDecodeError):
        raise ValueError('本机服务返回的 JSON 无法解析。') from None
    if not isinstance(data, dict):
        raise ValueError('本机服务响应格式无效。')
    return data


def upload(base, path, fields, *, file_key, filename, mime, data, timeout=180):
    if not re.fullmatch(r'[\w.-]+', filename) or not re.fullmatch(r'[\w.+/-]+', mime):
        raise ValueError('上传素材格式无效。')
    boundary = 'canvasflow-' + uuid.uuid4().hex
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
             for key, value in fields.items()]
    parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{file_key}"; filename="{filename}"\r\n'
                  f'Content-Type: {mime}\r\n\r\n').encode())
    parts.extend((data, f'\r\n--{boundary}--\r\n'.encode()))
    return read_json(base, path, body=b''.join(parts),
                     headers={'Content-Type':f'multipart/form-data; boundary={boundary}'}, timeout=timeout)


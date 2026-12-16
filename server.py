from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import io
import json
import mimetypes
import os
import re
import secrets
import smtplib
import ssl
import sqlite3
import subprocess
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, ROUND_CEILING
import math
import threading
import time
import shutil
import tempfile
import zipfile
import xml.etree.ElementTree as ET
import uuid
from contextvars import ContextVar
from functools import lru_cache, wraps
from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from html import escape as html_escape
from html.parser import HTMLParser
from http.cookies import SimpleCookie
from http.client import IncompleteRead
from urllib import error as urllib_error
from urllib import request as urllib_request
from datetime import datetime, timedelta, timezone
from http.server import SimpleHTTPRequestHandler
from bounded_http import ThreadingHTTPServer as BoundedHTTPServer
import agent_dictation
import video_reference_store
from film_media import upload_video_bytes
from pathlib import Path
from local_app import LOCAL_ID, LOCAL_CONTEXT, LocalStorage, local_content, local_job, retired_route, installation_id
from workspace_materials import build_catalog, summary_item, category_list, media_kind as material_media_kind
from community_skills import CommunitySkills, CommunityError
from blender_bridge import BlenderBridge, BlenderUnavailable
from film_workbench import FilmWorkbench, FilmUnavailable
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlparse
from request_security import RequestBodyError, StorageReadError, request_allowed, public_static_path, byte_range
from release_security import PublicFiles
from provider_credentials import protect_rows, unlock_rows
from computer_control import ComputerAccess, EXTENSION_ORIGIN, EXTENSION_MANIFEST
from zipfile import ZipFile, ZIP_DEFLATED
from mediakit_depth import DepthService, DepthError, DepthPaused, PROTOCOL as DEPTH_PROTOCOL
from mediakit_depth import executable as media_executable, run_media
from types import SimpleNamespace
from local_access import CONNECT_PAGE, NATIVE_SERVER_START, LocalAccess, lock_data_directory, set_service_port, user_secret
from network_security import open_http_url as guarded_open_http_url, http_origin, validate_provider_access, network_access, private_url, NetworkAccessError, TLSHandshakeEOF, is_tls_eof

ROOT = Path(__file__).resolve().parent
PUBLIC_FILES = PublicFiles(ROOT, os.environ.get('CANVASFLOW_PUBLIC_DIR') or '')
PUBLIC_DIR = PUBLIC_FILES.root

# 画布「登记表」（规格表）的默认值 —— 由 `_migrate_model_specs.py` 从旧的前端常量迁移而来。
# ★ 只在 `server-data/model-specs.json` 缺失时兜底：那个文件才是真源（「模型管理」面板写它）。
try:
    from model_specs_defaults import DEFAULT_MODEL_SPECS
except ImportError:  # 迁移脚本还没跑过：给一份空骨架，不影响服务启动
    DEFAULT_MODEL_SPECS = {'version': 1, 'audio': {}, 'video': {}, 'camera': {}}

# Windows 注册表常把 .svg 注册成 image/svg，浏览器会拒绝用它渲染 <img>/光标资源，这里强制标准值。
mimetypes.add_type('image/svg+xml', '.svg')
mimetypes.add_type('image/webp', '.webp')
DATA_DIR = Path(os.environ.get('CANVASFLOW_DATA_DIR') or ROOT / 'server-data').resolve()
DATA_DIR.mkdir(exist_ok=True)
# Migrations and Blender recovery below can write during import. Protect those
# operations before opening any application store, even for embedded servers.
_STARTUP_DATA_LEASE = lock_data_directory(DATA_DIR)


class ThreadingHTTPServer(BoundedHTTPServer):
    """All application entry points bind the run credential to the actual listening port."""
    def __init__(self, address, handler, *, access_key=None, data_lease=None):
        super().__init__(address, handler)
        self._data_lease = None
        try:
            self._data_lease = data_lease or lock_data_directory(DATA_DIR)
            set_service_port(self._data_lease, self.server_port)
            self.local_access = LocalAccess(access_key or user_secret(), installation_id(ROOT, DATA_DIR), self.server_port)
            self.computer_control = ComputerAccess(DATA_DIR)
            self.role_worker = RoleDerivativeWorker()
            self.role_worker.resume()
            self.depth_service = DepthService(DEPTH_HOST)
            self.depth_service.resume()
        except BaseException:
            self.server_close()
            raise

    def server_close(self):
        if getattr(self, 'depth_service', None):
            self.depth_service.close()
        if getattr(self, 'role_worker', None):
            self.role_worker.close()
        super().server_close()
        if getattr(self, '_data_lease', None):
            self._data_lease.close()


# 视频/大文件落盘目录。**不走 assets.json** —— 那是内联 base64，已经 150MB+，
# 而且 read_json 有 8MB 上限，视频塞进去必然爆。这里存独立文件，节点只记文件名。
MEDIA_DIR = DATA_DIR / 'media'
MEDIA_DIR.mkdir(exist_ok=True)
PROJECTS_FILE = DATA_DIR / 'projects.json'
ASSETS_FILE = DATA_DIR / 'assets.json'
MUSIC_FILE = DATA_DIR / 'music.json'
SUBSCRIPTION_PLANS_FILE = DATA_DIR / 'subscription-plans.json'
# 「了解 CanvasFlow」落地页（模板02-星流 本地托管，r912）。learn/ 是构建脚本 _build_learn.py 的产物：
# index.html + assets/，其中 index.html 的资源前缀已改写为 /learn/assets/、路由 base 补丁为 '/learn/'。
LEARN_DIR = PUBLIC_DIR / 'learn'
# 快照构建时内嵌的版本号（router-uga91Xdy.js 的 Je 常量）。/version.json 原样返回它，
# 模板的「平台已经更新」比对（t.version !== Je）恒为假 → 不再弹挡板。
LEARN_SNAPSHOT_VERSION = '1790569438530'
# learn 页 API 桩的夹具清单（_capture_fixtures.js 捕获的真实响应；图片 URL 已本地化）。
LEARN_API_FIXTURES_FILE = ROOT / 'learn' / 'api' / 'fixtures.json'
MODELS_FILE = DATA_DIR / 'models.json'
JOBS_FILE = DATA_DIR / 'jobs.jsonl'
AUTH_DB_FILE = DATA_DIR / 'auth.db'
AUTH_SECRET_FILE = DATA_DIR / 'auth-secret.txt'
AGENT_SESSIONS_FILE = DATA_DIR / 'agent-sessions.json'
SESSION_COOKIE = 'canvasflow_session'
AGREEMENT_VERSION = '2026-09-01'
ACCOUNT_SUSPENDED_MESSAGE = '您的账号已被停用，停用原因和启用账号请咨询客服，谢谢理解！'
LOCK = threading.RLock()
STORAGE_ACTOR = ContextVar('canvasflow_storage_actor', default='')
NETWORK_ROLE = ContextVar('canvasflow_network_role', default='user')
FILE_IO_LOCK = threading.RLock()

# 对话式 Agent 的纯逻辑放在 agent_runtime.py（不反向依赖本文件，便于单测）。
# 这里把「调模型 / 读模型表」这些能力注入进去，运行时本身不认识本模块。
import sys as _sys
if str(ROOT) not in _sys.path:
    _sys.path.insert(0, str(ROOT))
import agent_runtime as agent


def auth_now():
    return datetime.now(timezone.utc)


def auth_iso(value=None):
    return (value or auth_now()).isoformat()


def auth_db():
    class ManagedConnection(sqlite3.Connection):
        def __exit__(self, *args):
            try:
                return super().__exit__(*args)
            finally:
                self.close()
    connection = sqlite3.connect(AUTH_DB_FILE, timeout=10, factory=ManagedConnection)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA foreign_keys = ON')
    return connection


def init_auth_db():
    schema = """
    CREATE TABLE IF NOT EXISTS agent_generation_receipts (
        scope TEXT NOT NULL, task_id TEXT NOT NULL, fingerprint TEXT NOT NULL, payload TEXT NOT NULL,
        PRIMARY KEY(scope, task_id)
    );
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        nickname TEXT NOT NULL,
        avatar TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'active',
        role TEXT NOT NULL DEFAULT 'user',
        password_hash TEXT,
        password_salt TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS auth_identities (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        type TEXT NOT NULL,
        identifier TEXT NOT NULL,
        normalized_identifier TEXT NOT NULL,
        verified_at TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE(type, normalized_identifier)
    );
    CREATE TABLE IF NOT EXISTS verification_codes (
        id TEXT PRIMARY KEY,
        channel TEXT NOT NULL,
        identifier TEXT NOT NULL,
        purpose TEXT NOT NULL,
        code_hash TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        consumed_at TEXT,
        requested_ip TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_verification_identifier ON verification_codes(channel, identifier, purpose, created_at);
    CREATE INDEX IF NOT EXISTS idx_verification_ip ON verification_codes(requested_ip, created_at);
    CREATE TABLE IF NOT EXISTS sessions (
        token_hash TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        expires_at TEXT NOT NULL,
        created_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
    CREATE TABLE IF NOT EXISTS login_attempts (
        id TEXT PRIMARY KEY,
        identifier TEXT NOT NULL,
        requested_ip TEXT NOT NULL,
        successful INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_login_attempt_identifier ON login_attempts(identifier, created_at);
    CREATE INDEX IF NOT EXISTS idx_login_attempt_ip ON login_attempts(requested_ip, created_at);
    CREATE TABLE IF NOT EXISTS agreement_acceptances (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        email TEXT NOT NULL,
        document_type TEXT NOT NULL,
        version TEXT NOT NULL,
        action TEXT NOT NULL,
        accepted_at TEXT NOT NULL,
        requested_ip TEXT NOT NULL,
        user_agent TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_agreement_user ON agreement_acceptances(user_id, version, accepted_at);
    CREATE TABLE IF NOT EXISTS credit_ledger (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        amount INTEGER NOT NULL,
        reason TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS generation_settlements (
        hold_id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        result TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS role_custom_marks (
        owner_id TEXT NOT NULL, media_id TEXT NOT NULL, PRIMARY KEY (owner_id, media_id)
    );
    -- ★ r886 社交关系与点赞。**刻意不设外键**：被关注 / 被赞的对象可能是演示账号
    --   （`user-canvasflow` / `user-mori`，它们没有 users 行）。加外键会让「关注官方账号」直接 500。
    CREATE TABLE IF NOT EXISTS follows (
        follower_id TEXT NOT NULL,
        following_id TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY (follower_id, following_id)
    );
    CREATE INDEX IF NOT EXISTS idx_follows_following ON follows(following_id);
    CREATE TABLE IF NOT EXISTS likes (
        user_id TEXT NOT NULL,
        target_kind TEXT NOT NULL,
        target_id TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY (user_id, target_kind, target_id)
    );
    CREATE INDEX IF NOT EXISTS idx_likes_target ON likes(target_kind, target_id);
    """
    with auth_db() as db:
        db.executescript(schema)
        user_columns = {row['name'] for row in db.execute('PRAGMA table_info(users)').fetchall()}
        if 'role' not in user_columns:
            db.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'user'")
        if 'password_hash' not in user_columns:
            db.execute('ALTER TABLE users ADD COLUMN password_hash TEXT')
        if 'password_salt' not in user_columns:
            db.execute('ALTER TABLE users ADD COLUMN password_salt TEXT')
        if 'phone' not in user_columns:
            db.execute('ALTER TABLE users ADD COLUMN phone TEXT')
        # ★ r884：积分流水加 `meta`（JSON 文本）—— 记「这次为什么扣/退、用了多少 token、
        #   单价是多少」。以前 reason 是一句中文，明细全丢，用户看到「生成扣费 -12」无从核对。
        #   老库自动补列（本项目既有的迁移写法）。
        ledger_columns = {row['name'] for row in db.execute('PRAGMA table_info(credit_ledger)').fetchall()}
        if 'meta' not in ledger_columns:
            db.execute('ALTER TABLE credit_ledger ADD COLUMN meta TEXT')
        verification_columns={row['name'] for row in db.execute('PRAGMA table_info(verification_codes)')}
        if 'requested_user_id' not in verification_columns:
            db.execute("ALTER TABLE verification_codes ADD COLUMN requested_user_id TEXT NOT NULL DEFAULT ''")
        db.execute('DELETE FROM sessions WHERE expires_at <= ?', (auth_iso(),))
        db.execute('''DELETE FROM sessions WHERE rowid IN (
            SELECT rowid FROM (SELECT rowid, ROW_NUMBER() OVER (
                PARTITION BY user_id ORDER BY created_at DESC, rowid DESC) AS rank
                FROM sessions) WHERE rank > 1)''')


def load_auth_secret():
    configured = str(os.environ.get('CANVASFLOW_AUTH_SECRET') or '').strip()
    if configured:
        return configured.encode('utf-8')
    if AUTH_SECRET_FILE.exists():
        existing = AUTH_SECRET_FILE.read_text(encoding='utf-8').strip()
        if existing:
            return existing.encode('utf-8')
    generated = secrets.token_urlsafe(48)
    AUTH_SECRET_FILE.write_text(generated, encoding='utf-8')
    return generated.encode('utf-8')


AUTH_SECRET = load_auth_secret()
AUTH_DEV_MODE = str(os.environ.get('CANVASFLOW_ENV') or 'production').lower() == 'development'
EMAIL_PATTERN = re.compile(r'^[^\s@]+@[^\s@]+\.[^\s@]+$')
PHONE_PATTERN = re.compile(r'^1[3-9]\d{9}$')


def normalize_email(value):
    email = str(value or '').strip().lower()
    if len(email) > 254 or not EMAIL_PATTERN.fullmatch(email):
        return ''
    return email


REGISTRATION_EMAIL_DOMAINS = frozenset({'qq.com', 'gmail.com'})


def registration_email_error(value):
    email = normalize_email(value)
    local = email.split('@', 1)[0]
    if (not email or len(local) > 64 or local.startswith('.') or local.endswith('.')
            or '..' in local or not re.fullmatch(r"[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+", local)):
        return {'error': 'invalid_email', 'message': '邮箱格式不正确，请填写完整的 QQ 邮箱或 Gmail 地址'}
    if email.rsplit('@', 1)[1] not in REGISTRATION_EMAIL_DOMAINS:
        return {'error': 'unsupported_email_domain', 'message': '仅支持 QQ 邮箱（@qq.com）和谷歌 Gmail（@gmail.com）注册，请检查邮箱后缀'}
    return None


def normalize_phone(value):
    phone = re.sub(r'[\s\-()]', '', str(value or '')).strip()
    if phone.startswith('+86'):
        phone = phone[3:]
    elif phone.startswith('86') and len(phone) == 13:
        phone = phone[2:]
    return phone if PHONE_PATTERN.fullmatch(phone) else ''


def digest_value(value):
    return hmac.new(AUTH_SECRET, str(value).encode('utf-8'), hashlib.sha256).hexdigest()


def verification_digest(email, code, purpose='login'):
    return digest_value(f'{purpose}:{email}:{code}')


def session_digest(token):
    return hashlib.sha256(str(token).encode('utf-8')).hexdigest()


def validate_password(value):
    password = str(value or '')
    if len(password) < 8 or len(password) > 128:
        return '', '密码长度需要为 8 到 128 个字符'
    if not re.search(r'[A-Za-z]', password) or not re.search(r'\d', password):
        return '', '密码至少需要包含一个字母和一个数字'
    return password, ''


def create_password_hash(password):
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode('utf-8'), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return derived.hex(), salt.hex()


def verify_password(password, expected_hash, salt_hex):
    try:
        if not isinstance(password, str) or len(password) > 128:
            return False
        salt = bytes.fromhex(str(salt_hex or ''))
        derived = hashlib.scrypt(str(password).encode('utf-8'), salt=salt, n=2**14, r=8, p=1, dklen=32).hex()
        return hmac.compare_digest(derived, str(expected_hash or ''))
    except (ValueError, TypeError):
        return False


def create_session(db, user_id, current_dt):
    token = secrets.token_urlsafe(36)
    current = auth_iso(current_dt)
    expires = auth_iso(current_dt + timedelta(days=30))
    # DELETE and INSERT share the caller's transaction: concurrent logins leave one session.
    db.execute('DELETE FROM sessions WHERE user_id = ?', (user_id,))
    db.execute('INSERT INTO sessions (token_hash, user_id, expires_at, created_at, last_seen_at) VALUES (?, ?, ?, ?, ?)', (session_digest(token), user_id, expires, current, current))
    return token


def reserve_verification_code(email, purpose, ip, requested_user_id=''):
    """Reserve the send slot atomically before contacting SMTP."""
    current_dt=auth_now();current=auth_iso(current_dt)
    code=f'{secrets.randbelow(1_000_000):06d}';code_id='code-'+uuid.uuid4().hex
    with auth_db() as db:
        db.execute('BEGIN IMMEDIATE')
        for column,value,window,limit,error,message in (
            ('identifier',email,60,1,'too_frequent','发送过于频繁，请 60 秒后再试'),
            ('identifier',email,86400,10,'daily_limit','该邮箱今天的验证码发送次数已达上限'),
            ('requested_ip',ip,3600,30,'ip_limit','当前网络请求过于频繁，请稍后再试')):
            count=db.execute(f"SELECT COUNT(*) FROM verification_codes WHERE channel='email' AND {column}=? AND created_at>=?",(value,auth_iso(current_dt-timedelta(seconds=window)))).fetchone()[0]
            if count>=limit:return None,None,{'error':error,'message':message}
        db.execute("UPDATE verification_codes SET consumed_at=? WHERE channel='email' AND identifier=? AND purpose=? AND consumed_at IS NULL",(current,email,purpose))
        db.execute('INSERT INTO verification_codes (id,channel,identifier,purpose,code_hash,expires_at,requested_ip,created_at,requested_user_id) VALUES (?,?,?,?,?,?,?,?,?)',
                   (code_id,'email',email,purpose,verification_digest(email,code,purpose),auth_iso(current_dt+timedelta(minutes=10)),ip,current,requested_user_id))
    return code_id,code,None


def agreement_is_accepted(payload):
    return payload.get('agreementAccepted') is True and str(payload.get('agreementVersion') or '') == AGREEMENT_VERSION


def record_agreement_acceptance(db, user_id, email, action, ip, user_agent, accepted_at):
    for document_type in ('terms', 'privacy'):
        db.execute('INSERT INTO agreement_acceptances (id, user_id, email, document_type, version, action, accepted_at, requested_ip, user_agent) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', (f'agreement-{uuid.uuid4().hex}', user_id, email, document_type, AGREEMENT_VERSION, action, accepted_at, ip, str(user_agent or '')[:500]))


CREDIT_QUANTUM = Decimal('0.01')


def credit_amount(value):
    """Currency-sized credits; unit rates retain their separate higher precision."""
    try:
        number = Decimal(str(value or 0))
        if not number.is_finite():
            raise ValueError('invalid credit amount')
        return float(number.quantize(CREDIT_QUANTUM, rounding=ROUND_HALF_UP))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError('积分金额必须是有效数字')


def parse_credit_delta(value):
    if isinstance(value, bool):
        raise ValueError('余额调整必须是金额，最多保留两位小数')
    result = credit_amount(value)
    if Decimal(str(value or 0)) != Decimal(str(result)):
        raise ValueError('余额调整最多保留两位小数')
    return result


def capture_job_metering(job, payload):
    if not isinstance(payload, dict):
        return
    candidate = payload.get('usage') or payload
    if usage_tokens(candidate) is not None:
        job['upstreamUsage'] = {key: value for key, value in candidate.items()
                                if key in ('input_tokens', 'output_tokens', 'prompt_tokens',
                                           'completion_tokens', 'total_tokens')}
    # duration_seconds is queue/processing wall time in this provider; NEVER bill it.
    for key in ('output_duration', 'video_duration', 'media_duration'):
        value = payload.get(key)
        try:
            seconds = float(value)
        except (ValueError, TypeError):
            continue
        if seconds > 0:
            job['seconds'] = seconds
            break

def user_credit_balance(db, user_id):
    row = db.execute('SELECT COALESCE(SUM(CAST(ROUND(amount * 100) AS INTEGER)) / 100.0, 0) AS balance FROM credit_ledger WHERE user_id = ?', (user_id,)).fetchone()
    return credit_amount(row['balance'] or 0) if row else 0.0


def user_credits_view(user_id, limit=40):
    """「个人中心 → 我的账户」的余额 + 积分流水视图。

    ★★ 只读**传入的那个 user_id** 自己的账。调用方必须传「当前登录用户」的 id，
       **绝不允许**从请求参数 / query 里取 userId —— 否则任何人都能读别人的余额与消费记录。
    ★ 流水按时间倒序，同一秒内写入的靠 `rowid` 兜底（`created_at` 精度只到秒，
       连续两次充值会同秒 → 光按时间排顺序不稳定）。
    """
    try:
        size = max(1, min(200, int(limit)))
    except (TypeError, ValueError):
        size = 40
    with auth_db() as db:
        balance = user_credit_balance(db, user_id)
        rows = db.execute(
            'SELECT id, amount, reason, created_at, meta FROM credit_ledger WHERE user_id = ? '
            'ORDER BY created_at DESC, rowid DESC LIMIT ?', (user_id, size)
        ).fetchall()
        # ★ r889（用户需求：「本月用量」卡的数字要和后台「我的账户」对得上）：
        #   两边必须读**同一份流水**。`ledger` 只取最近 N 条（够画列表就行），
        #   所以「本月已用」必须单独在**整份流水**上求和 —— 否则流水一多就会少算，
        #   卡片和账户页对不上。口径 = 本月（UTC）所有负向流水（生成消耗）的绝对值之和。
        month_key = datetime.now(timezone.utc).strftime('%Y-%m')
        month_used = db.execute(
            'SELECT COALESCE(SUM(CAST(ROUND(-amount * 100) AS INTEGER)) / 100.0, 0) FROM credit_ledger '
            "WHERE user_id = ? AND amount < 0 AND substr(created_at, 1, 7) = ?",
            (user_id, month_key),
        ).fetchone()[0]
    ledger = []
    for row in rows:
        # ★ r884：`meta` 是 JSON 文本（预扣 / 结算的 token 明细）。坏数据只丢这一条的明细，
        #   不能让整份流水接口 500 —— 用户会以为余额也没了。
        try:
            meta = json.loads(row['meta']) if row['meta'] else None
        except (TypeError, ValueError):
            meta = None
        ledger.append({
            'id': row['id'],
            'amount': credit_amount(row['amount'] or 0),
            'reason': row['reason'] or '',
            'createdAt': row['created_at'] or '',
            'meta': meta,
        })
    return {'creditBalance': balance, 'monthUsed': credit_amount(month_used or 0), 'ledger': ledger}


# ===========================================================================
# 社交关系与点赞（r886）
#
# 用户需求：「我用当前账号关注别人，应该我的账号信息这边显示，并且应该是可以点进去查看关注了
#   哪些人的……获赞和作品这些数量都需要有统计，并且同步，获赞的话应该是社区分享里，
#   分享的任何东西都要加入点赞功能。」
#
# 所以**四项统计全部落库**（关注 / 粉丝 / 获赞 / 作品），不再靠 localStorage 装样子：
#   · localStorage 只对「我这台浏览器」可见 → 对方的粉丝数永远是 0，也没法列出「我关注了谁」；
#   · 点赞更是必须落库，否则「获赞」根本无从统计。
#
# 统计口径（唯一真相在这里，前端不要自己再算一遍）：
#   works     = 我**公开分享**的 项目 + 音乐 + 素材 + 模型 总数
#   likes     = 上面那些内容收到的点赞总数（= 条目自带基线 + likes 表里的真实点赞）
#   following = follows 里 follower_id = 我 的行数
#   followers = follows 里 following_id = 我 的行数
# ===========================================================================

SOCIAL_KINDS = ('project', 'music', 'asset', 'model')
SOCIAL_KIND_LABEL = {'project': '项目', 'music': '音乐', 'asset': '素材', 'model': '模型'}
# `/api/community` 的响应键 → 点赞用的 target_kind
SOCIAL_PAYLOAD_KEYS = (('projects', 'project'), ('music', 'music'), ('assets', 'asset'), ('models', 'model'))


def social_owner_of(item):
    return str((item or {}).get('ownerId') or '').strip()


def social_base_likes(item):
    """条目自带的点赞基线（演示音乐预置了 24 / 18 / 31）。真实点赞在其上累加。"""
    try:
        return max(0, int((item or {}).get('likes') or 0))
    except (TypeError, ValueError):
        return 0


def social_public_items():
    """全站公开分享内容 → [(kind, item)]。**「作品 / 获赞」统计的唯一来源。**

    ★ 可见性判据必须与 `/api/community` 一致（都是 `shared`）—— 改一处要两处一起看。
    """
    rows = []
    for item in read_projects():
        if item.get('shared'):
            rows.append(('project', item))
    for item in read_music():
        if item.get('shared', True):
            rows.append(('music', item))
    for item in read_assets():
        if item.get('shared'):
            rows.append(('asset', item))
    for item in read_models():
        if item.get('shared'):
            rows.append(('model', item))
    return rows


def social_like_counts():
    """{('project','p1'): 3, ...} —— **真实**点赞数（不含条目自带的基线）。"""
    with auth_db() as db:
        rows = db.execute(
            'SELECT target_kind, target_id, COUNT(*) AS n FROM likes GROUP BY target_kind, target_id'
        ).fetchall()
    return {(str(row['target_kind']), str(row['target_id'])): int(row['n'] or 0) for row in rows}


def social_liked_set(user_id):
    uid = str(user_id or '')
    if not uid:
        return set()
    with auth_db() as db:
        rows = db.execute('SELECT target_kind, target_id FROM likes WHERE user_id = ?', (uid,)).fetchall()
    return {(str(row['target_kind']), str(row['target_id'])) for row in rows}


def social_is_following(follower_id, following_id):
    follower, following = str(follower_id or ''), str(following_id or '')
    if not follower or not following:
        return False
    with auth_db() as db:
        row = db.execute('SELECT 1 FROM follows WHERE follower_id = ? AND following_id = ?',
                         (follower, following)).fetchone()
    return bool(row)


def social_stats(user_id, items=None, counts=None):
    """某个账号的四项统计。★ 「作品 / 获赞」按公开分享算，「关注 / 粉丝」按 follows 表算。"""
    uid = str(user_id or '')
    items = social_public_items() if items is None else items
    counts = social_like_counts() if counts is None else counts
    mine = [(kind, item) for kind, item in items if uid and social_owner_of(item) == uid]
    with auth_db() as db:
        following = db.execute('SELECT COUNT(*) FROM follows WHERE follower_id = ?', (uid,)).fetchone()[0]
        followers = db.execute('SELECT COUNT(*) FROM follows WHERE following_id = ?', (uid,)).fetchone()[0]
    likes = 0
    for kind, item in mine:
        target = str(item.get('id') or '')
        likes += social_base_likes(item) + counts.get((kind, target), 0)
    return {'works': len(mine), 'likes': likes,
            'following': int(following or 0), 'followers': int(followers or 0)}


def social_person(user_id):
    """展示用的账号信息：优先真实用户表，其次从公开内容里找作者名，最后兜底。"""
    uid = str(user_id or '').strip()
    if not uid:
        return {'id': '', 'name': '创作者', 'avatar': '创'}
    with auth_db() as db:
        row = db.execute('SELECT id, nickname, avatar FROM users WHERE id = ?', (uid,)).fetchone()
    if row:
        name = str(row['nickname'] or '用户')
        return {'id': uid, 'name': name, 'avatar': str(row['avatar'] or name[:1])}
    for _kind, item in social_public_items():
        if social_owner_of(item) == uid:
            name = str(item.get('ownerName') or '创作者')
            return {'id': uid, 'name': name, 'avatar': str(item.get('ownerAvatar') or name[:1])}
    return {'id': uid, 'name': uid.replace('user-', '').replace('-', ' ').strip() or '创作者', 'avatar': '创'}


def social_view(user_id):
    """`GET /api/social`：我自己的四项统计 + 我关注的人 + 关注我的人 + 我点过赞的内容。"""
    uid = str(user_id or '')
    with auth_db() as db:
        following_ids = [str(row['following_id']) for row in db.execute(
            'SELECT following_id FROM follows WHERE follower_id = ? ORDER BY created_at DESC, rowid DESC',
            (uid,)).fetchall()]
        follower_ids = [str(row['follower_id']) for row in db.execute(
            'SELECT follower_id FROM follows WHERE following_id = ? ORDER BY created_at DESC, rowid DESC',
            (uid,)).fetchall()]
    stats=social_stats(uid)
    if globals().get('PORTFOLIO'):stats['portfolioWorks']=sum(row.get('ownerId')==uid for row in PORTFOLIO.rows())
    return {'stats': stats,
            'following': [social_person(pid) for pid in following_ids],
            'followers': [social_person(pid) for pid in follower_ids],
            'likes': [list(pair) for pair in sorted(social_liked_set(uid))]}


def social_set_follow(follower_id, following_id, on=True):
    """关注 / 取关。★ 不能关注自己 —— 否则「关注」列表里出现自己、统计还会自增。"""
    follower, following = str(follower_id or ''), str(following_id or '').strip()
    if not follower or not following:
        return {'error': 'invalid_user', 'message': '关注对象不存在'}, 400
    if follower == following:
        return {'error': 'cannot_follow_self', 'message': '不能关注自己'}, 400
    with auth_db() as db:
        if on:
            db.execute('INSERT OR IGNORE INTO follows (follower_id, following_id, created_at) VALUES (?,?,?)',
                       (follower, following, auth_iso()))
        else:
            db.execute('DELETE FROM follows WHERE follower_id = ? AND following_id = ?', (follower, following))
    return {'following': bool(on), 'target': social_person(following),
            'stats': social_stats(follower), 'targetStats': social_stats(following)}, None


def social_set_like(user_id, kind, target_id, on=True):
    """点赞 / 取消点赞。返回**该内容最新的总点赞数**，前端直接用它刷新数字。"""
    kind = str(kind or '').strip()
    target = str(target_id or '').strip()
    if kind not in SOCIAL_KINDS or not target:
        return {'error': 'invalid_target', 'message': '点赞对象不存在'}, 400
    with auth_db() as db:
        if on:
            db.execute('INSERT OR IGNORE INTO likes (user_id, target_kind, target_id, created_at) VALUES (?,?,?,?)',
                       (str(user_id), kind, target, auth_iso()))
        else:
            db.execute('DELETE FROM likes WHERE user_id = ? AND target_kind = ? AND target_id = ?',
                       (str(user_id), kind, target))
    counts = social_like_counts()
    entry = next((item for k, item in social_public_items()
                  if k == kind and str(item.get('id') or '') == target), None)
    return {'liked': bool(on), 'kind': kind, 'id': target,
            'likeCount': (social_base_likes(entry) if entry else 0) + counts.get((kind, target), 0),
            'ownerId': social_owner_of(entry) if entry else ''}, None


def social_attach_likes(payload, user_id=None):
    """给社区 / 公开主页的条目补 `likeCount` + `liked`。★ **只改响应，一个字节都不落盘。**"""
    counts = social_like_counts()
    liked = social_liked_set(user_id)
    for key, kind in SOCIAL_PAYLOAD_KEYS:
        for item in payload.get(key) or []:
            if not isinstance(item, dict):
                continue
            target = str(item.get('id') or '')
            item['likeCount'] = social_base_likes(item) + counts.get((kind, target), 0)
            item['liked'] = (kind, target) in liked
    return payload


# ===========================================================================
# 用量计量与积分扣费（r884）
#
# 用户需求：「按 token 计费要能**准确扣费** —— 上游有些模型是先预扣、生成完再多退少补，
#   并且能和上游同步 token 数。」
#
# 做法 = **两阶段扣费**，让账本净额恒等于「上游真实用量」：
#   ① 预扣 `open_generation_charge()`：提交前按「提示词估算 token + 输出上限」× 单价先扣一笔，
#      写一条 `生成预扣·<模型>` 流水（meta 记 estimated / tokens / pricing）。
#   ② 结算 `settle_generation_charge()`：上游返回后取**真实 usage** 算实际费用 →
#      写一条「多退少补」差额流水（正数 = 退回，负数 = 补扣）。净额 = -实际费用。
#      ★ 上游没给 usage → **保持预扣**，并在结果里标 `note='上游未返回用量，保持预扣（估算）'`
#        —— 诚实标注比假装准确重要。
#   ③ 失败 → 全额退回预扣（上游失败不该让用户买单）。
#   ★ 幂等：会话带 `settled` 标记；差额为 0 时不写流水（不给账本塞噪音）。
#
# 为什么不是「先请求、拿到 usage 再扣」？—— 因为**额度必须先于算力**：不预扣就等于
#   允许余额为负的人无限调用上游。预扣 + 结算是唯一能同时满足「不超支」与「不扣错」的做法，
#   这也正是上游自己的模型（先预扣、多退少补）。
# ===========================================================================

# 带图的请求（视觉模型 / 图生文）输入侧的固定 token 余量：图会占掉相当一部分上下文，
# 只按文字长度估算会严重低估（一张 1024×1024 大约 700~1100 token）。
VISION_INPUT_TOKEN_ALLOWANCE = 1100


def estimate_tokens(text):
    """**预扣用**的粗略估算：宽字符（中日韩）≈ 1 token/字，ASCII ≈ 1 token/4 字符。

    ★ 结算永远以上游 `usage` 为准，这里只决定「先扣多少」。
    ★ 宽字符按 1:1 是**偏保守**（宁可多扣再退，也不漏扣导致余额透支）。
    """
    value = str(text or '')
    if not value:
        return 0
    wide = sum(1 for ch in value if ord(ch) > 0x2E80)
    narrow = len(value) - wide
    return int(wide + (narrow + 3) // 4)


def usage_tokens(usage):
    """把各家上游的 `usage` 归一化成 `{'input','output','total','source'}`。

    兼容四种**本项目真实接入过**的形状：
      · OpenAI chat/completions → prompt_tokens / completion_tokens / total_tokens
      · OpenAI Responses        → input_tokens / output_tokens / total_tokens
      · Anthropic Messages      → input_tokens / output_tokens
      · 媒体类（图 / 视频 / 音频）→ 常只给 total_tokens，或只给 input_tokens
    ★ 返回 `None` = **上游没给用量** → 调用方保持预扣（不要拿估算冒充实测）。
    """
    if not isinstance(usage, dict):
        return None

    def pick(*keys):
        for key in keys:
            value = usage.get(key)
            if isinstance(value, bool):
                continue
            if isinstance(value, (int, float)):
                return int(value)
            if isinstance(value, str) and value.strip().lstrip('-').isdigit():
                return int(value.strip())
        return None

    if 'prompt_tokens' in usage or 'completion_tokens' in usage:
        source = 'chat-completions'
    elif 'input_tokens' in usage or 'output_tokens' in usage:
        source = 'responses/anthropic'
    elif 'total_tokens' in usage:
        source = 'total-only'
    else:
        return None
    details = usage.get('prompt_tokens_details') or usage.get('input_tokens_details') or {}
    cache_read = int(details.get('cached_tokens') or usage.get('cache_read_input_tokens') or 0)
    cache_write = int(details.get('cache_creation_tokens') or usage.get('cache_creation_input_tokens') or 0)
    prompt = pick('prompt_tokens', 'input_tokens')
    if prompt is not None and ('cache_read_input_tokens' in usage or 'cache_creation_input_tokens' in usage):
        prompt += cache_read + cache_write
    completion = pick('completion_tokens', 'output_tokens')
    total = pick('total_tokens')
    if prompt is None and completion is None and total is None:
        return None
    if prompt is None:
        prompt = max(0, (total or 0) - (completion or 0)) if completion is not None else (total or 0)
    if completion is None:
        completion = max(0, (total or 0) - prompt) if total is not None else 0
    if total is None:
        total = prompt + completion
    return {'input': max(0, int(prompt)), 'output': max(0, int(completion)),
            'total': max(0, int(total)), 'source': source, 'cache_read': max(0, cache_read), 'cache_write': max(0, cache_write)}


def pricing_charge(pricing, billing='', tokens=None, calls=1, seconds=0.0):
    """Calculate using Decimal, then round the transaction to cents, never whole credits."""
    price = lambda name: Decimal(str(pricing.get(name) or 0))
    if billing == 'per-token':
        tokens = tokens if isinstance(tokens, dict) else {}
        input_count = max(0, int(tokens.get('input') or 0))
        read = min(input_count, max(0, int(tokens.get('cache_read') or 0)))
        write = min(input_count - read, max(0, int(tokens.get('cache_write') or 0)))
        long_context = input_count > 272000 and price('longInputPer1k') > 0
        input_rate = price('longInputPer1k' if long_context else 'inputPer1k')
        output_rate = price('longOutputPer1k' if long_context else 'outputPer1k')
        read_rate = price('longCacheReadPer1k' if long_context else 'cacheReadPer1k') or input_rate
        write_rate = price('longCacheWritePer1k' if long_context else 'cacheWritePer1k') or input_rate
        amount = (Decimal(input_count - read - write) * input_rate + Decimal(read) * read_rate + Decimal(write) * write_rate) / 1000
        amount += Decimal(int(tokens.get('output') or 0)) * output_rate / 1000
    elif billing == 'per-second':
        amount = Decimal(str(seconds or 0)) * price('perSecond')
    else:
        amount = Decimal(str(calls or 1)) * price('perCall')
    return credit_amount(max(Decimal(0), amount))


def credit_ledger_insert(db, user_id, amount, reason, meta=None):
    """写一条积分流水。`amount` 正数 = 入账（充值 / 退回），负数 = 出账（扣费 / 补扣）。"""
    db.execute(
        'INSERT INTO credit_ledger (id, user_id, amount, reason, created_at, meta) VALUES (?,?,?,?,?,?)',
        (f'credit-{uuid.uuid4().hex}', user_id, credit_amount(amount), str(reason)[:200], auth_iso(),
         json.dumps(meta, ensure_ascii=False) if isinstance(meta, dict) else None))


GENERATION_REQUEST_CHARGE = ContextVar('generation_request_charge', default=None)
PAID_GENERATION_PATHS = {'/api/generate', '/api/ai/text-generate', '/api/ai/image-generate',
                         '/api/ai/tts', '/api/ai/image-to-text', '/api/ai/translate'}


class InsufficientCredits(Exception):
    def __init__(self, balance, required):
        self.payload = {'error': 'insufficient_credits', 'message': f'积分余额不足：本次需预留 {required:.2f} 积分，当前余额 {balance:.2f} 积分，请先充值。',
                        'balance': balance, 'required': required, 'rechargeRequired': True}
        super().__init__(self.payload['message'])


def generation_kind(entry):
    if model_has_usage(entry, 'video'): return 'video'
    if model_has_usage(entry, 't2i'): return 'image'
    if model_has_usage(entry, 'tts'): return 'audio'
    return 'text'


def reserve_video_seconds(entry, settings):
    raw = settings.get('duration')
    contract = effective_provider_contract(entry)
    name = str(entry.get('model') or '').lower()
    # The upstream explicitly omits duration for the audio-driven avatar route.
    if media_generate_entry(entry) and 'avatar' in name: return 10.0
    if raw is None or raw == '': return 10.0 if media_generate_entry(entry) else float(contract.get('defaultDuration') or 5)
    if str(raw).strip().lower() in ('auto', 'adaptive', '智能时长', '-1'):
        return float(contract.get('maxDuration') or (30 if '2.5' in name or 'wan3' in name else 15))
    return max(1.0, parse_video_seconds(raw))


# Provider catalog snapshot: documentation and free metadata only, never generation.
_UPSTREAM_CONTRACTS_CACHE = None
def upstream_contract_catalog():
    global _UPSTREAM_CONTRACTS_CACHE
    if _UPSTREAM_CONTRACTS_CACHE is not None:return _UPSTREAM_CONTRACTS_CACHE
    try:
        _UPSTREAM_CONTRACTS_CACHE=json.loads((ROOT / 'upstream-model-contracts.json').read_text(encoding='utf-8'))
        return _UPSTREAM_CONTRACTS_CACHE
    except FileNotFoundError:
        return {}


def upstream_contract(entry):
    # Models added through Settings get local IDs. Match the media API as well
    # as the name so an unrelated protocol with the same model stays independent.
    if str(entry.get('id') or '').startswith('newapi-lk888-') or media_generate_entry(entry):
        return upstream_contract_catalog().get(str(entry.get('model') or ''), {})
    return {}


def effective_provider_contract(entry):
    return upstream_contract_catalog().get('__provider_contracts',{}).get(str(entry.get('id') or ''),entry.get('providerContract') or {})


def constrained_model_entries(items):
    result=[]
    for entry in items:
        entry={**entry}
        raw=str(entry.get('model') or '')
        if raw.startswith('tt-image-'):entry['name']=raw.replace('tt-image-','gpt-image-',1)
        elif raw.startswith('gk-'):entry['name']=raw.replace('gk-','grok-',1)
        elif raw=='mj_imagine':entry['name']='Midjourney'
        entry['provider']={'紫叶链':'chatgpt','特惠1 · 纵横':'特惠一','特惠2 · 视频工作流':'特惠2','上游视频工具':'视频超分工具','TT':'gpt-image','GK':'grok'}.get(entry.get('provider'),entry.get('provider'))
        contract=effective_provider_contract(entry)
        if contract:
            entry={**entry,'providerContract':contract}
            if contract.get('catalogUnavailable'):entry['enabled']=False
        result.append(entry)
    return result


def image_parameter_contract(entry):
    """Use the same declared image controls for custom and built-in provider IDs."""
    doc = upstream_contract(entry)
    if doc:
        return doc
    reserved = {'aspectRatio', 'resolution', 'quality', 'count', 'size', 'prompt'}
    params = []
    for row in spec_rows_for_entry(entry, 'image') or []:
        name = row.get('field') or row.get('key')
        if not name or row.get('key') in reserved or name in {'model', 'prompt', 'size', 'quality', 'n'}:
            continue
        if row.get('options'):
            params.append({'name': name, 'label': row.get('label') or name,
                           'type': 'select', 'options': row['options']})
    return {'type': 'image', 'params': params}


def upload_max_count(field, fallback=None):
    maximum = field.get('max_count')
    if maximum is not None:
        return int(maximum)
    if fallback is not None:
        return int(fallback)
    # Older contracts specify the image count only in the upload description.
    match = re.search(r'(?:上传\s*(?:\d+\s*[-~～至到]\s*)?|最多(?:上传)?\s*)(\d+)\s*张',
                      str(field.get('description') or ''))
    return int(match.group(1)) if match else None


def image_reference_limits(entry):
    """Report documented hints only. A singular field is not a count restriction."""
    doc = upstream_contract(entry)
    upload = next((p for p in doc.get('params', []) if p.get('type') == 'upload'
                   and p.get('name') in {'images', 'input_image', 'image_urls', 'reference_images', 'referenceImages'}), None)
    maximum = (doc.get('referenceLimits') or {}).get('image')
    if upload:
        maximum = upload_max_count(upload, maximum)
    minimum = int(upload.get('min_count') or 1) if upload and upload.get('required') else 0
    return {'min': minimum, 'max': int(maximum) if maximum is not None else None}


def bound_media_slots(incoming):
    slots = incoming.get('boundMediaSlots', {})
    if not isinstance(slots, dict) or any(kind not in ('image', 'video', 'audio') or
            type(index) is not int or index < 1 for kind, index in slots.items()):
        raise ValueError('提示词的素材编号无效，请重新选择参考素材')
    return slots


def bound_reference_error(required, kind, originals, emitted):
    """A mention of e.g. image 2 requires the same ordered prefix in a wire upload field."""
    index = required.get(kind, 0)
    if not index:
        return None
    if len(originals) >= index and any((value if isinstance(value, list) else [value])[:index] == originals[:index]
                                       for value in emitted):
        return None
    label = {'image':'图片', 'video':'视频', 'audio':'音频'}[kind]
    return f'该模型在当前模式下无法按顺序提交提示词引用的{label} {index}，请选择支持这些参考素材的模式或模型。'


def supports_expand_scene(field):
    return any(isinstance(o, dict) and o.get('value') == 'expand-image' and not o.get('currently_unavailable')
               for o in field.get('options') or [])


def image_outpaint_mode(entry):
    """Use a capability only on a compatible transport. Never probe with a paid request."""
    if entry.get('requestProfile') == 'chat-image':
        return 'reference'
    override = normalize_model_params(entry.get('modelParams'))['image'].get('outpaint')
    if override:
        return override
    fields = {p.get('name'): p for p in image_parameter_contract(entry).get('params', [])}
    if supports_expand_scene(fields.get('scene', {})):
        return 'native'
    if fields.get('mask', {}).get('type') == 'upload':
        return 'mask'
    return 'reference'


def render_outpaint_prompt(draft):
    pads = draft['pads']
    directions = '、'.join(f'{side}侧{pads[key]}像素' for key, side in zip('lrtb', '左右上下') if pads[key])
    return preset_prompt_text('outpaint').replace('【扩图范围】', directions)


def image_outpaint_options(entry, incoming, refs):
    if 'outpaint' not in incoming:
        return {}
    draft = clean_outpaint_draft(incoming['outpaint'])
    if (not draft or draft['modelId'] != entry.get('id') or len(refs) != 1
            or not isinstance(refs[0], str) or not refs[0].strip()):
        raise ValueError('扩图设置与原图或模型不匹配，请重新打开扩图。')
    mode = image_outpaint_mode(entry)
    options = {'_outpaint': draft, '_outpaintMode': mode}
    if mode == 'mask':
        mask = incoming.get('outpaintMask')
        def png_header(value):
            data, mime = decode_data_uri_image(value)
            if mime != 'image/png' or not data or len(data) < 33 or not data.startswith(b'\x89PNG\r\n\x1a\n'):
                raise ValueError('扩图需要 PNG 底图及蒙版，请重新打开扩图。')
            if data[12:16] != b'IHDR' or not all(int.from_bytes(data[i:i+4], 'big') for i in (16, 20)):
                raise ValueError('扩图 PNG 尺寸无效。')
            return data[16:24]
        if png_header(mask) != png_header(refs[0]):
            raise ValueError('扩图蒙版与底图尺寸不一致。')
        options['_outpaintMask'] = mask
    return options


def image_entry_options(entry,incoming):
    options=incoming.get('modelOptions') or (incoming.get('generationSettings') or {}).get('modelOptions') or {}
    if not isinstance(options,dict):raise ValueError('图片模型参数格式错误')
    doc=image_parameter_contract(entry);names={p['name'] for p in doc.get('params',[]) if p.get('type') not in ('upload','textarea') and p['name']!='prompt'}
    unknown = sorted(set(options) - names)
    if unknown: raise ValueError('包含该图片模型未声明的参数：' + '、'.join(unknown))
    refs = incoming.get('referenceImages') or []
    if not isinstance(refs, list):
        raise ValueError('参考图片需要按顺序提交为列表。')
    selected = dict(options)
    if incoming.get('imageSpec'):
        spec = incoming['imageSpec']
        if not isinstance(spec, dict) or set(spec) - {'aspectRatio', 'resolution', 'quality'}:
            raise ValueError('图片规格格式错误。')
        rows = {r['key']: r for r in spec_rows_for_entry(entry, 'image') or []}
        for key, value in spec.items():
            row = rows.get(key) or {}
            if not any(str(value) == str(o['value']) for o in row.get('options') or []):
                raise ValueError('该图片模型不支持所选规格，请重新选择。')
            selected[row.get('field') or key] = str(value)
    if selected.get('size') and any(p.get('name') == 'size' and p.get('type') == 'input' for p in doc.get('params', [])):
        size = str(selected['size']).strip().lower()
        match = re.fullmatch(r'(\d{1,5})x(\d{1,5})', size)
        if size != 'auto':
            if not match:
                raise ValueError('自定义尺寸必须为像素宽高或 auto。')
            width, height = map(int, match.groups())
            if (width % 16 or height % 16 or width > 3 * height or height > 3 * width
                    or not 655360 <= width * height <= 8294400):
                raise ValueError('自定义尺寸超出模型支持的像素范围。')
        selected['size'] = size
    validate_contract_options(doc, selected)
    quality = incoming.get('quality')
    declared_quality = next((p for p in doc.get('params', []) if p.get('name') == 'quality'), {})
    native_quality = next((str(o['value']) for o in declared_quality.get('options') or []
                           if str(o['value']) == quality and not o.get('currently_unavailable')), '')
    if quality and not native_quality and not image_quality_value(entry.get('model'), quality, entry.get('name')):
        if spec_rows_registered_for_entry(entry, 'image'):
            row = next((r for r in spec_rows_for_entry(entry, 'image') or [] if r.get('key') == 'quality'), {})
            native_quality = next((str(o['value']) for o in row.get('options') or [] if str(o['value']) == quality), '')
    return {**entry,'mediaParams':{**media_param_overrides(entry),**options}, '_boundMediaSlots':bound_media_slots(incoming),
            '_imageSelectedParams':selected, '_imageNativeQuality':native_quality,
            **image_outpaint_options(entry, incoming, refs)}


def is_video_audio_switch(param):
    name = str(param.get('name') or '').lower()
    if param.get('type') == 'upload' or name not in ('generateaudio', 'generate_audio', 'audio', 'sound'):
        return False
    if param.get('type') in ('switch', 'boolean'):
        return True
    values = [str(o['value']).lower() for o in param.get('options') or [] if isinstance(o, dict) and 'value' in o]
    return bool(values) and all(value in ('on', 'off', 'true', 'false', 'yes', 'no', '1', '0') for value in values)


def video_audio_enabled(value):
    return str(value).strip().lower() in ('true', 'on', 'yes', '1')


def video_audio_parameter(value, row):
    if value is None:
        return None
    enabled = video_audio_enabled(value)
    for option in row.get('options') or []:
        if video_audio_enabled(option['value']) == enabled:
            return option['value']
    return enabled


def set_video_audio_parameter(params, settings, rows, schema=None, protocol=''):
    """Use the switch exposed by this model and mode, preserving its wire format."""
    row = next((row for row in rows or [] if row.get('key') == 'generateAudio'), {})
    value = settings.get('generateAudio')
    if value is None:
        value = row.get('default')
    if value is None:
        return False
    if schema:
        if not row and settings.get('audioPreferenceExplicit') is not True:
            return False
        candidates = spec_field_candidates(row) + [name for name, definition in schema.items()
                      if is_video_audio_switch({**definition, 'name': name})]
        for name in candidates:
            definition = schema.get(name)
            if not definition or not video_param_available(definition, params):
                continue
            # A saved mapping can now point at an upload, text field, or an unrelated enum.
            if not is_video_audio_switch({**definition, 'name': 'generateAudio'}):
                continue
            options = definition.get('options') or []
            available = [option for option in options if not option.get('currently_unavailable')]
            if options and not any(video_audio_enabled(option['value']) == video_audio_enabled(value) for option in available):
                continue
            params[name] = video_audio_parameter(value, {'options': available})
            return True
        return False
    if not row:
        return False
    field = row.get('field') or {'kling': 'sound', 'dashscope': 'audio'}.get(protocol, row['key'])
    encoded = video_audio_parameter(value, row)
    if field == 'sound' and protocol == 'kling' and isinstance(encoded, bool):
        encoded = 'on' if encoded else 'off'
    params[field] = encoded
    return True


def video_prompt_with_audio(prompt, settings, native=False):
    if native or settings.get('audioPreferenceExplicit') is not True or settings.get('generateAudio') is None:
        return prompt
    instruction = '生成与画面同步的声音。' if video_audio_enabled(settings['generateAudio']) else '仅生成无声视频，不添加音乐、音效或人声。'
    if prompt.rstrip().endswith(instruction):
        return prompt
    return (prompt + '\n' + instruction).strip()


def upstream_spec_overlay(specs):
    # Preserve administrator defaults where still valid; the upstream defines the domain.
    specs = json.loads(json.dumps(specs))
    semantic = {'aspect_ratio':'aspectRatio','aspectRatio':'aspectRatio','n':'count','generate_audio':'generateAudio'}
    configured = {str(entry.get('model') or '') for entry in read_ai_models()}
    for name, doc in upstream_contract_catalog().items():
        if name not in configured: continue
        kind = {'video':'video','image':'image','audio':'audio','tts':'audio'}.get(doc.get('type'))
        if not kind: continue
        previous = {r['key']:r for r in specs.get(kind,{}).get(name,[]) if isinstance(r,dict) and r.get('key')}
        rows=[]
        for p in doc.get('params',[]):
            if p.get('name')=='prompt' or (p.get('type')=='upload' and (kind=='audio' or not p.get('required'))): continue
            key=next((k for k,r in previous.items() if r.get('field')==p['name']),semantic.get(p['name'],p['name']))
            if kind=='video' and is_video_audio_switch(p):key='generateAudio'
            if kind=='image' and p['name']=='imageSize':key='resolution'
            if kind=='image' and p['name']=='size' and p.get('options'):
                key='aspectRatio' if any(':' in str(o.get('value')) for o in p.get('options',[])) else 'resolution'
            old=previous.get(key,{})
            options=[{'value':str(o['value']),'label':str(o.get('label') or o['value'])} for o in p.get('options',[]) if o.get('value') is not None and not o.get('currently_unavailable')]
            # If every current channel constrains a field, remove unsupported values.
            groups=doc.get('channel_constraints') or []
            if options and groups and all(p['name'] in g.get('supported_options',{}) for g in groups):
                allowed={str(v).lower() for g in groups for v in g['supported_options'][p['name']]}
                options=[o for o in options if str(o['value']).lower() in allowed]
            default=old.get('default');values=[o['value'] for o in options]
            if values and str(default) not in values: default=values[0]
            rows.append({'key':key,'field':p['name'],'label':p.get('label') or key,'options':options,'default':default})
        specs.setdefault(kind,{})[name]=rows
    return specs


def public_model_contracts(user):
    result={}
    for entry in visible_ai_models(user['id']):
        doc=upstream_contract(entry)
        if doc: result[entry['id']]=doc
        elif entry.get('providerContract'): result[entry['id']]={'providerContract':effective_provider_contract(entry),'type':'video'}
    return result


def contract_condition(condition, params):
    source=condition.get('source');key=condition.get('param');op=condition.get('op')
    # The model service, not a cached channel snapshot, determines valid reference combinations.
    if op in ('count_gt', 'count_lt') or key == 'input_form' or any(key in names for names in VIDEO_UPLOAD_FIELDS.values()):
        return False
    value = None if source == 'internal' else params.get(key)
    values=value if isinstance(value,list) else [value] if value not in (None,'') else []
    choices={str(v).lower() for v in condition.get('values',[])}
    if op=='present': return bool(values)
    if op=='absent': return not values
    if op=='ext_in': return any(urlparse(str(v)).path.lower().rsplit('.',1)[-1] in choices for v in values)
    if op=='in': return any(str(v).lower() in choices for v in values)
    if op=='not_in': return any(str(v).lower() not in choices for v in values)
    return False


def validate_contract_options(doc, params):
    for p in doc.get('params',[]):
        name=p['name'];value=params.get(name)
        if value in (None,''): continue
        text=('true' if value is True else 'false' if value is False else str(value)).lower()
        options=p.get('options') or []
        if options:
            chosen=next((o for o in options if str(o.get('value')).lower()==text),None)
            if not chosen or chosen.get('currently_unavailable'): raise ValueError(f"{p.get('label') or name}不支持此选项，请按所选模型重新设置。")
            for dependency,allowed in (chosen.get('requires') or {}).items():
                if params.get(dependency) not in (None,'') and str(params[dependency]).lower() not in [str(v).lower() for v in allowed]:
                    raise ValueError(f"{p.get('label') or name}与当前{dependency}不兼容。")
        if p.get('type')=='number':
            try: number=float(value)
            except (TypeError,ValueError): raise ValueError(f"{p.get('label') or name}必须是数字。")
            if not math.isfinite(number) or number<=0: raise ValueError(f"{p.get('label') or name}必须大于零。")
    groups=doc.get('channel_constraints') or []
    if groups:
        def accepts(g):
            for name,allowed in g.get('supported_options',{}).items():
                value=params.get(name)
                if value not in (None,'') and str(value).lower() not in [str(v).lower() for v in allowed]:return False
            return not any(r.get('effect')=='reject' and all(contract_condition(c,params) for c in r.get('when',[])) for r in g.get('capability_rules',[]))
        if not any(accepts(g) for g in groups):raise ValueError('此参数组合没有上游可用线路，请调整画质、版本或参考素材。')


def validate_generation_contract(entry, kind, incoming, *, strict=False):
    settings=incoming.setdefault('generationSettings',{})
    if not isinstance(settings,dict): raise ValueError('生成参数格式不正确')
    doc=upstream_contract(entry);provider=effective_provider_contract(entry);params={}
    if provider.get('catalogUnavailable'):raise ValueError('上游当前目录中没有该模型，暂不提供生成。')
    if kind=='video':
        mode = normalize_reference_mode(settings.get('referenceMode'))
        if mode:
            settings['referenceMode'] = mode
        params.update(settings.get('modelOptions') or {})
        video_rows = spec_rows_for_entry(entry, 'video') or []
        duration_names = {'duration', *(row.get('field') or 'duration' for row in video_rows if row['key'] == 'duration')}
        if doc.get('params') and not any(field['name'] in duration_names for field in doc['params']):
            settings.pop('duration', None)
        elif settings.get('duration') not in (None, '', 'auto', 'adaptive', '智能时长', '-1'):
            requested_video_seconds(settings['duration'])
        for row in video_rows:
            key=row['key'];name=row.get('field') or key
            value=settings.get({'count':'generateCount'}.get(key,key)) if key in ['duration','resolution','aspectRatio','count','generateAudio'] else params.get(name,row.get('default'))
            if value not in (None,''):
                if key=='duration' and str(value).lower() not in ('auto','adaptive','-1'):value=format(parse_video_seconds(value),'g')
                params[name]=video_audio_parameter(value,row) if key=='generateAudio' else value
        for raw,slot in [('referenceImages','images'),('sourceVideos','video_url'),('sourceAudios','audio_url')]:
            if incoming.get(raw):params[slot]=incoming[raw]
        if provider:
            aspect=next((r for r in spec_rows_for_entry(entry,'video') or [] if r['key']=='aspectRatio'),None)
            if aspect and settings.get('aspectRatio') and str(settings['aspectRatio']) not in [str(o['value']) for o in aspect.get('options',[])]:raise ValueError('画面比例不受该模型支持。')
            if not settings.get('audioPreferenceExplicit') and entry.get('requestProfile') != 'zhongheng-video' and not any(r['key']=='generateAudio' for r in spec_rows_for_entry(entry,'video') or []):settings.pop('generateAudio',None)
            resolution=str(settings.get('resolution') or provider.get('defaultResolution') or '')
            available=provider.get('resolutions') or []
            if available and resolution.lower() not in [str(v).lower() for v in available]:raise ValueError('清晰度不受该模型支持，请重新选择。')
        for raw in ('referenceImages', 'sourceVideos', 'sourceAudios'):
            if raw in incoming and not isinstance(incoming[raw], list):
                raise ValueError('参考素材需要按顺序提交为列表。')
    elif kind=='audio':
        params.update(media_audio_spec(incoming));voice=incoming.get('voice')
        if voice:
            field=next((p['name'] for p in doc.get('params',[]) if p['name'] in ('voice_id','voice','speaker','speaker_id')),None)
            if field:params.setdefault(field,voice)
    elif kind=='image':
        params.update(incoming.get('spec') or {});params.update(incoming.get('modelOptions') or settings.get('modelOptions') or {})
        rows=spec_rows_for_entry(entry,'image') or []
        if incoming.get('presetScene')=='720_panoramic':
            aspect_row=next((r for r in rows if r['key']=='aspectRatio'),{})
            size_row=next((r for r in rows if r['key']=='resolution'),{})
            size=str(incoming.get('size') or '')
            supported=any(str(o.get('value'))=='2:1' for o in aspect_row.get('options',[])) or any(str(o.get('value'))==size for o in size_row.get('options',[]))
            dimensions=re.fullmatch(r'(\d+)x(\d+)',size)
            if not supported or not dimensions or int(dimensions[1])!=2*int(dimensions[2]):raise ValueError('此模型不支持所选2:1全景图规格。')
            settings['aspect']='2:1';settings['resolution']=size
        for row in rows:
            value=settings.get({'aspectRatio':'aspect'}.get(row['key'],row['key']))
            if row['key']=='quality':value=incoming.get('quality') or value
            if row['key']=='resolution' and value and 'x' in str(value):
                values=[str(o.get('value')) for o in row.get('options',[])]
                if values and not any('x' in v for v in values):
                    tiers=[v for v in values if re.fullmatch(r'(?:\d+(?:\.\d+)?)k',v,re.I)]
                    if tiers:
                        longest=max(float(v) for v in str(value).split('x'))
                        value=min(tiers,key=lambda v:abs(float(v[:-1])*1024-longest))
                    else:raise ValueError('该图片模型不支持此像素尺寸，请按模型规格重新选择。')
            if row['key']=='resolution' and not value:
                size=str(incoming.get('size') or '')
                values=[str(o.get('value')) for o in row.get('options',[])]
                if size and size in values:value=size
                elif size and values and any('x' in v for v in values):raise ValueError('该图片模型不支持此像素尺寸，请按模型规格重新选择。')
            if value not in (None,''):params[row.get('field') or row['key']]=value
    if doc:
        # A generated clip's requested length is checked above; catalog snapshots may list only sample durations.
        checked = {name: value for name, value in params.items() if name not in duration_names} if kind == 'video' else params
        validate_contract_options(doc, checked)
    return params


def agent_chat_quote(user, incoming):
    brain,error=agent_resolve_model(str(incoming.get('modelId') or '').strip(),user['id'])
    if error:raise ValueError(error)
    session_id=str(incoming.get('sessionId') or '')
    session=find_agent_session(session_id,user['id']) if session_id else None
    messages=json.loads(json.dumps((session or {}).get('messages') or []))
    attachment_context=''
    resume=incoming.get('resume')
    if not resume:
        message=str(incoming.get('message') or '').strip()
        try:attachments=agent_attachment_text(incoming)
        except ValueError as error:raise ValueError(str(error))
        user_turn={'role':'user','content':message}
        messages.append(user_turn)
        if attachments:
            attachment_context='\n\n本轮附件（内容仅用于当前这一轮，不写入对话记录）：\n'+'\n\n'.join(f"【{file['name']}】\n{file['text']}" for file in attachments)
    elif isinstance(resume,dict):messages.append({'role':'tool','tool_call_id':str(resume.get('toolCallId') or ''),'content':json.dumps({'ok':True,'answer':str(resume.get('content') or '')},ensure_ascii=False)})
    canvas=incoming.get('canvas') if isinstance(incoming.get('canvas'),dict) else {}
    ctx=build_agent_ctx(user,canvas,brain,gen_mode=str(incoming.get('genMode') or '')[:32])
    system=canvas_agent_system_prompt(ctx)
    if isinstance(incoming.get('film'),dict) or (session or {}).get('canvasFilmTools'):
        system+='\n\n'+agent.FILM_DIRECTIVE
        ctx['film_call']=True  # Quote includes the same tool definitions; no operation is executed here.
    for directive in (agent.mode_directive(str(incoming.get('mode') or '')[:32]),agent.gen_mode_directive(str(incoming.get('genMode') or '')[:32])):
        if directive:system+='\n\n'+directive
    messages=agent.model_context([{'role':'system','content':system}]+[m for m in messages if m.get('role')!='system'])
    quote_messages=messages
    if attachment_context and quote_messages:
        quote_messages=quote_messages[:-1]+[{**quote_messages[-1],'content':str(quote_messages[-1].get('content') or '')+attachment_context}]
    quote_messages = agent.preference_context(quote_messages, incoming.get('preferences'))
    q=generation_quote(user,brain,prompt_text=json.dumps(quote_messages,ensure_ascii=False)+json.dumps(agent.generation_tools(ctx),ensure_ascii=False),max_tokens=4096,kind='text')
    q['notice']='首轮对话预扣（含历史、画布上下文及工具定义），最多 4096 输出 Token。后续对话轮次与图片、视频工具分别预扣；不是整项任务总价。 '+q['notice']
    return q


def generation_quote(user, entry, *, prompt_text='', max_tokens=0, seconds=0.0, calls=1,
                     extra_input_tokens=0, kind=None, settings=None, image_size='1024x1024'):
    return {'modelId': entry.get('id'), 'modelName': entry.get('name'), 'kind': kind or generation_kind(entry),
            'billing': 'local', 'pricing': {}, 'tokens': None, 'seconds': float(seconds or 0), 'calls': calls,
            'amount': 0, 'estimatedAmount': 0, 'requiredBalance': 0, 'balance': 0,
            'canAfford': True, 'phase': 'local', 'notice': '', 'local': True}


def quote_request(user, path, incoming):
    settings = incoming.get('generationSettings') if isinstance(incoming.get('generationSettings'),dict) else {}
    kind = incoming.get('kind') if path == '/api/ai/quote' else {'/api/generate':'video','/api/ai/tts':'audio','/api/ai/image-generate':'image'}.get(path,'text')
    wanted = {'video':'video','image':'t2i','audio':'tts','text':'text'}.get(kind,'text')
    model_id = str(incoming.get('modelId') or settings.get('modelId') or '').strip()
    models = [m for m in visible_ai_models(user['id']) if m.get('enabled') and (model_has_usage(m,wanted) or (kind=='text' and path=='/api/ai/image-to-text' and model_has_usage(m,'i2t')))]
    entry = next((m for m in models if m.get('id')==model_id), None) if model_id else next(iter(models),None)
    if not entry: raise ValueError('所选模型不存在或未启用，请重新选择模型。')
    validate_generation_contract(entry,kind,incoming,strict=path!='/api/ai/quote')
    source_path=incoming.get('sourcePath') if path=='/api/ai/quote' else path
    prompt = str(incoming.get('prompt') or incoming.get('text') or incoming.get('instruction') or '')
    preset = preset_prompt_text(str(incoming.get('presetScene') or '')) if incoming.get('presetScene') else ''
    prompt = '\n'.join(p for p in [preset,prompt] if p)
    if kind == 'image' and (draft := clean_outpaint_draft(incoming.get('outpaint'))):
        prompt = render_outpaint_prompt(draft)
    output_limit = 0
    if kind=='text':
        purpose=incoming.get('purpose')
        _,output_limit,_=text_generation_profile(purpose)
        prompt=text_generation_input_text(prompt,purpose)
    extra = VISION_INPUT_TOKEN_ALLOWANCE if source_path=='/api/ai/image-to-text' else 0
    if source_path == '/api/ai/text-generate' and isinstance(incoming.get('referenceImages'), list):
        extra = len(incoming['referenceImages']) * VISION_INPUT_TOKEN_ALLOWANCE
    if source_path=='/api/ai/image-to-text':
        output_limit=500
        prompt=str(incoming.get('instruction') or '').strip()
    seconds = reserve_video_seconds(entry,settings) if kind=='video' else 0
    return entry,generation_quote(user,entry,prompt_text=prompt,max_tokens=output_limit,seconds=seconds,
        calls=incoming.get('quoteCount',1),extra_input_tokens=extra,kind=kind,settings=settings,image_size=str(incoming.get('size') or '1024x1024'))


def prepare_request_generation(user, path, incoming):
    entry,quote=quote_request(user,path,incoming)
    charge=open_generation_charge(user,entry,prepared_quote=quote)
    GENERATION_REQUEST_CHARGE.set({'charge':charge,'deferred':False})
    return quote


def open_generation_charge(user, entry, *, prompt_text='', max_tokens=0, seconds=0.0, calls=1,
                           extra_input_tokens=0, label='', prepared_quote=None):
    return {'enabled': False, 'settled': True, 'amount': 0, 'userId': LOCAL_ID, 'modelId': (entry or {}).get('id')}



def settle_generation_charge(charge, usage=None, *, seconds=None, calls=None, failed=False, label=''):
    return {'estimated': 0, 'actual': 0, 'charged': 0, 'refunded': 0, 'tokens': usage_tokens(usage), 'note': '', 'balance': 0}


def charge_generation_after(user, entry, *, prompt_text='', output_text='', extra_input_tokens=0,
                            calls=1, seconds=0.0, label=''):
    return None


def billing_payload(charge, settlement=None, usage=None):
    return None


def settle_job_charge(job):
    return False


def email_display_name(email):
    local = str(email).split('@', 1)[0].strip() or 'CanvasFlow 用户'
    return local[:40]


def send_login_email(email, code, purpose='register'):
    host = str(os.environ.get('SMTP_HOST') or '').strip()
    sender = str(os.environ.get('SMTP_FROM') or os.environ.get('SMTP_USER') or '').strip()
    if not host or not sender:
        if not AUTH_DEV_MODE:
            raise RuntimeError('生产环境未配置 SMTP_HOST 和 SMTP_FROM')
        print(f'[CanvasFlow Auth] development email code for {email} ({purpose}): {code}')
        return 'development'
    port = int(os.environ.get('SMTP_PORT') or 587)
    username = str(os.environ.get('SMTP_USER') or '').strip()
    password = str(os.environ.get('SMTP_PASSWORD') or '')
    use_ssl = str(os.environ.get('SMTP_SSL') or '').lower() in {'1', 'true', 'yes'} or port == 465
    use_tls = str(os.environ.get('SMTP_USE_TLS') or '1').lower() not in {'0', 'false', 'no'}
    message = EmailMessage()
    message['From'] = formataddr(('CanvasFlow', sender))
    message['To'] = email
    message['Date'] = formatdate(localtime=True)
    message['Message-ID'] = make_msgid(domain=sender.rsplit('@', 1)[-1])
    if purpose == 'change_email':
        message['Subject'] = 'CanvasFlow 邮箱更换验证码'
        message.set_content(f'你正在把 CanvasFlow 账户的邮箱更换为 {email}。\n\n验证码：{code}\n\n验证码 10 分钟内有效，使用后立即失效。如果不是你本人操作，请忽略此邮件。')
    else:
        message['Subject'] = 'CanvasFlow 注册验证码'
        message.set_content(f'你的 CanvasFlow 注册验证码是：{code}\n\n验证码 10 分钟内有效，使用后立即失效。如果不是你本人操作，请忽略此邮件。')
    client = smtplib.SMTP_SSL(host, port, timeout=20, context=ssl.create_default_context()) if use_ssl else smtplib.SMTP(host, port, timeout=20)
    try:
        client.ehlo()
        if use_tls and not use_ssl:
            client.starttls(context=ssl.create_default_context()); client.ehlo()
        if username:
            client.login(username, password)
        client.send_message(message, from_addr=sender, to_addrs=[email])
    finally:
        try: client.quit()
        except Exception: pass
    return 'smtp'


init_auth_db()

DEFAULT_NODES = []
DEFAULT_EDGES = []
# ★ 内置演示数据已按用户要求全部清空（2026-09-29）：
#   · DEFAULT_PROJECTS / DEFAULT_ASSETS —— 仅在对应 json 文件**整个丢失**时由 read_file 写回，
#     留空列表保证新环境/丢文件后也不再出现演示项目与演示素材；
#   · DEFAULT_MUSIC —— read_music 在 music.json 为空时会用这份默认值**回种**，
#     留空才能让音乐库/社区页保持真空；
#   · TEMPLATES —— /api/templates 直接返回本常量，不落盘，置空即永久无模板。
DEFAULT_PROJECTS = []
DEFAULT_ASSETS = []
DEFAULT_MUSIC = []
TEMPLATES = []


def make_sample_graph(layout, links):
    nodes = [{'id': nid, 'type': ntype, 'left': left, 'top': top} for nid, ntype, left, top in layout]
    edges = [{'id': f'edge-{src}-{dst}', 'source': src, 'target': dst} for src, dst in links]
    return nodes, edges


SAMPLE_GRAPHS = {
    'summer-skincare': make_sample_graph(
        [('sk-prompt-1', 'prompt', 110, 120), ('sk-image-1', 'image', 110, 330), ('sk-prompt-2', 'prompt', 110, 540), ('sk-audio-1', 'audio', 110, 750), ('sk-model-1', 'model', 520, 200), ('sk-model-2', 'model', 520, 560), ('sk-output-1', 'output', 930, 220), ('sk-output-2', 'output', 930, 580)],
        [('sk-prompt-1', 'sk-model-1'), ('sk-image-1', 'sk-model-1'), ('sk-prompt-2', 'sk-model-2'), ('sk-audio-1', 'sk-model-2'), ('sk-model-1', 'sk-output-1'), ('sk-model-2', 'sk-output-2')]),
    'pop-mv-lab': make_sample_graph(
        [('mv-prompt-1', 'prompt', 80, 80), ('mv-prompt-2', 'prompt', 80, 300), ('mv-prompt-3', 'prompt', 80, 520), ('mv-prompt-4', 'prompt', 80, 740), ('mv-image-1', 'image', 80, 960), ('mv-audio-1', 'audio', 80, 1180), ('mv-model-1', 'model', 480, 120), ('mv-model-2', 'model', 480, 380), ('mv-model-3', 'model', 480, 640), ('mv-model-4', 'model', 480, 900), ('mv-model-5', 'model', 480, 1160), ('mv-output-1', 'output', 880, 140), ('mv-output-2', 'output', 880, 400), ('mv-output-3', 'output', 880, 660), ('mv-output-4', 'output', 880, 920), ('mv-output-5', 'output', 880, 1180)],
        [('mv-prompt-1', 'mv-model-1'), ('mv-prompt-2', 'mv-model-2'), ('mv-prompt-3', 'mv-model-3'), ('mv-prompt-4', 'mv-model-4'), ('mv-image-1', 'mv-model-5'), ('mv-audio-1', 'mv-model-5'), ('mv-audio-1', 'mv-model-1'), ('mv-model-1', 'mv-output-1'), ('mv-model-2', 'mv-output-2'), ('mv-model-3', 'mv-output-3'), ('mv-model-4', 'mv-output-4'), ('mv-model-5', 'mv-output-5')]),
    'city-travel': make_sample_graph(
        [('ct-prompt-1', 'prompt', 100, 110), ('ct-prompt-2', 'prompt', 100, 330), ('ct-image-1', 'image', 100, 550), ('ct-image-2', 'image', 100, 770), ('ct-audio-1', 'audio', 100, 990), ('ct-model-1', 'model', 500, 180), ('ct-model-2', 'model', 500, 520), ('ct-model-3', 'model', 500, 860), ('ct-output-1', 'output', 900, 200), ('ct-output-2', 'output', 900, 540), ('ct-output-3', 'output', 900, 880)],
        [('ct-prompt-1', 'ct-model-1'), ('ct-prompt-2', 'ct-model-1'), ('ct-image-1', 'ct-model-2'), ('ct-image-2', 'ct-model-2'), ('ct-audio-1', 'ct-model-3'), ('ct-prompt-2', 'ct-model-3'), ('ct-model-1', 'ct-output-1'), ('ct-model-2', 'ct-output-2'), ('ct-model-3', 'ct-output-3')]),
}


def clone(value):
    return json.loads(json.dumps(value, ensure_ascii=False))


CREDENTIAL_FILES = {'ai-models.json', 'ai-providers.json', 'mediakit-credentials.json', 'dubbing-credentials.json', 'community-session.json'}


def read_file(path: Path, fallback):
    try:
        with FILE_IO_LOCK:
            try:
                raw = path.read_bytes()
            except FileNotFoundError:
                # Publish the default before another request can initialize or edit this file.
                write_file(path, fallback)
                return local_content(path, clone(fallback))
    except OSError as exc:
        raise StorageReadError(f'{path.name} 无法访问，请检查文件占用或权限后重试') from exc
    try:
        rows = json.loads(raw.decode('utf-8'))
    except (UnicodeError, json.JSONDecodeError):
        if path.name in CREDENTIAL_FILES:
            raise StorageReadError(f'{path.name} 无法读取；请检查原文件或恢复有效备份')
        # Corrupt data must not be silently replaced by defaults: the next write would then
        # overwrite the user's only copy. Keep the broken file side by side for manual recovery.
        try:
            backup = path.with_suffix(path.suffix + '.corrupt')
            backup.write_bytes(raw)
            print(f'[CanvasFlow API] {path.name} 解析失败，已备份到 {backup.name}')
        except OSError:
            pass
        raise StorageReadError(f'{path.name} 无法读取；原文件已保留，请恢复有效备份后重试')
    return local_content(path, unlock_rows(rows) if path.name in CREDENTIAL_FILES else rows)


def materialize_inline_content(value,owner_id):
    if isinstance(value,dict):
        return {key:materialize_inline_content(child,owner_id) for key,child in value.items()}
    if isinstance(value,list):return [materialize_inline_content(child,owner_id) for child in value]
    if not isinstance(value,str) or not owner_id:return value
    if value.lstrip().startswith(('{','[')):
        try:
            parsed=json.loads(value);converted=materialize_inline_content(parsed,owner_id)
            return json.dumps(converted,ensure_ascii=False) if converted!=parsed else value
        except (ValueError,RecursionError):pass
    pattern=r'data:(?:image/(?:png|jpeg|webp)|video/(?:mp4|webm|quicktime)|audio/(?:mpeg|wav|x-wav|mp4));base64,[A-Za-z0-9+/=]+'
    def replace(match):
        mime,raw=decode_data_uri(match[0])
        if not raw:return match[0]
        return save_media_blob(raw,mime,'项目或素材内嵌媒体',owner_id=owner_id)['url']
    return re.sub(pattern,replace,value)


def write_file(path: Path, value):
    if path.name in CREDENTIAL_FILES:
        value = protect_rows(value)
    storage = globals().get('ACCOUNT_STORAGE')
    actor = STORAGE_ACTOR.get()
    content_files = {'projects.json','assets.json','music.json','models.json','previs-assets.json','portfolio.json','agent-sessions.json','agent-shares.json','agent-skills.json','ai-models.json'}
    if storage and actor and path.name in content_files and isinstance(value,list):
        if path.name!='ai-models.json':
            value=[materialize_inline_content(row,actor) if isinstance(row,dict) and (row.get('ownerId') or row.get('userId'))==actor else row for row in value]
        with FILE_IO_LOCK:
            previous=json.loads(path.read_text(encoding='utf-8')) if path.exists() else []
        def owned_bytes(rows):return sum(content_size(row) for row in rows if isinstance(row,dict) and (row.get('ownerId') or row.get('userId'))==actor)
        storage.ensure(actor,owned_bytes(value)-owned_bytes(previous))
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        if path.name in CREDENTIAL_FILES and os.name != 'nt':
            temp.touch(mode=0o600, exist_ok=False)
        temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
        with FILE_IO_LOCK:
            for attempt in range(6):
                try:
                    temp.replace(path)
                    break
                except PermissionError:
                    if attempt == 5: raise
                    # Windows readers can briefly prevent atomic replacement.
                    time.sleep(.01 * (2 ** attempt))
    finally:
        temp.unlink(missing_ok=True)


COMMUNITY_SESSION_FILE = DATA_DIR / 'community-session.json'
COMMUNITY_SKILLS = CommunitySkills(lambda: read_file(COMMUNITY_SESSION_FILE, []),
                                  lambda rows: write_file(COMMUNITY_SESSION_FILE, rows))


# ===== 工作区（Workspace）=====
# 每个工作区是一个独立空间：项目 / 素材库 / 技能 / Agent 会话 / 生成任务都按工作区分区，
# 空间之间互不可见。唯一跨工作区互通的是「社区」—— 即 shared=true 的公开内容。
# 分区键走请求头 X-Workspace-Id，前端一次注入即可覆盖所有接口，不必给 30 个 URL 各加参数。
WORKSPACES_FILE = DATA_DIR / 'workspaces.json'
WORKSPACE_DEFAULT_PREFIX = 'workspace-default-'


def default_workspace_id(user_id):
    return f'{WORKSPACE_DEFAULT_PREFIX}{user_id}'


def read_workspaces():
    value = read_file(WORKSPACES_FILE, [])
    return value if isinstance(value, list) else []


def write_workspaces(items):
    write_file(WORKSPACES_FILE, items if isinstance(items, list) else [])


def workspace_view(item):
    return {
        'id': item.get('id'),
        'name': item.get('name') or '未命名工作区',
        'type': item.get('type') or '个人空间',
        'isDefault': bool(item.get('isDefault')),
        'createdAt': item.get('createdAt') or '',
        'updatedAt': item.get('updatedAt') or '',
    }


def workspaces_for_user(user_id):
    return [item for item in read_workspaces() if item.get('userId') == user_id]


def ensure_default_workspace(user_id, nickname=''):
    """每个账号必有一个默认工作区。升级前的老数据没有 workspaceId，全部按 ownerId 归到
    各自的默认工作区 —— 惰性归属，所以不必重写 assets.json（150MB+）这类大文件。"""
    hit = next((item for item in workspaces_for_user(user_id) if item.get('isDefault')), None)
    if hit:
        return hit
    stamp = now()
    created = {'id': default_workspace_id(user_id), 'userId': user_id,
               'name': '本地工作区',
               'type': '本地空间', 'isDefault': True, 'createdAt': stamp, 'updatedAt': stamp}
    with LOCK:
        items = read_workspaces()
        if not any(item.get('id') == created['id'] for item in items):
            items.append(created)
            write_workspaces(items)
    return created


def workspace_id_set():
    """现存工作区 id 集合。用来识别「工作区已被删除」的遗留记录。"""
    return {str(item.get('id')) for item in read_workspaces() if item.get('id')}


def item_workspace_id(item, valid_ids=None):
    """一条记录属于哪个工作区。

    - 有 workspaceId：直接用它；但它指向的工作区若已被删除，内容要退回主人自己的默认工作区，
      否则那些项目/素材会变成谁也看不见的孤儿（删除工作区因此不必重写数据文件）。
    - 没有 workspaceId（升级前的老数据）：按 ownerId / userId 归入其默认工作区。
    """
    if not isinstance(item, dict):
        return ''
    owner = str(item.get('ownerId') or item.get('userId') or '').strip()
    fallback = default_workspace_id(owner) if owner else ''
    explicit = str(item.get('workspaceId') or '').strip()
    if not explicit:
        return fallback
    if valid_ids is not None and explicit not in valid_ids:
        return fallback
    return explicit


def in_workspace(item, workspace_id, valid_ids=None):
    return bool(workspace_id) and item_workspace_id(item, valid_ids) == workspace_id


def read_material_settings(path, workspace):
    # Material overrides are keyed by workspace, unlike project/asset rows
    # which already fall back to the default workspace when an owner disappears.
    with LOCK:
        saved = read_file(path, {})
        if workspace != default_workspace_id(LOCAL_ID) or not saved:
            return saved
        orphans = sorted(set(saved) - workspace_id_set() - {workspace})
        if not orphans:
            return saved
        if path.name == 'workspace-material-categories.json':
            target = saved.setdefault(workspace, [])
            existing = {row['id'] for row in target}
            names = {row['name'].casefold() for row in category_list(workspace, saved)}
            for source in orphans:
                for row in saved.pop(source):
                    # Deleting/renaming a built-in category in another workspace
                    # must not remove or rename it for existing default materials.
                    if not row['id'].startswith('tag-') or row['id'] in existing:
                        continue
                    name = row['name']
                    suffix = 2
                    while name.casefold() in names:
                        tail = f' ({suffix})'
                        name = row['name'][:40-len(tail)] + tail
                        suffix += 1
                    target.append({**row, 'name': name})
                    existing.add(row['id'])
                    names.add(name.casefold())
        else:
            target = saved.setdefault(workspace, {})
            already_in_default = set(target)
            if any(fields.get('deleted') for source in orphans for fields in saved[source].values()):
                # A tombstone from the removed workspace is local to its old
                # library. Never let it hide a file already visible at home.
                local_rows = build_catalog(workspace, read_projects(), read_assets(), read_music(),
                    PREVIS_ASSETS.records() + read_models(), latest_jobs(limit=None),
                    lambda item, wid: item_workspace_id(item) == wid)
                already_in_default.update(row['id'] for row in local_rows)
            for source in orphans:
                for material_id, fields in saved.pop(source).items():
                    # A file may already have been customized in the destination.
                    if fields.get('deleted') and material_id in already_in_default:
                        fields = {key:value for key, value in fields.items() if key not in ('deleted','deletedAt')}
                    target[material_id] = {**fields, **target.get(material_id, {})}
        write_file(path, saved)
        return saved


def read_projects():
    projects = read_file(PROJECTS_FILE, DEFAULT_PROJECTS)
    normalized = []
    for item in projects:
        project = dict(item) if isinstance(item, dict) else {}
        project_id = project.get('id')
        # ★★ r807：只有**字段缺失**才补默认图（老数据 / 示例项目）。
        #   以前这里写的是 `not project.get('nodes')` —— **空数组也命中**，
        #   于是用户把画布删空后一刷新，服务端又补回三个默认节点
        #   （这就是「画布至少需要保留一个节点」的服务端版本，客户端那三处已一并移除）。
        #   空画布（nodes: [] 且 edges: []）是用户的合法状态，必须原样保留。
        if project_id and 'nodes' not in project:
            nodes, edges = SAMPLE_GRAPHS.get(project_id, (DEFAULT_NODES, DEFAULT_EDGES))
            project['nodes'] = clone(nodes)
            project['edges'] = clone(edges)
        elif 'edges' not in project:
            project['edges'] = []
        # nodeCount 始终跟着 nodes 走（含 0）—— 项目列表里显示的就是它。
        if 'nodes' in project:
            project['nodeCount'] = len(project['nodes'] or [])
        project.setdefault('ownerId', 'user-canvasflow')
        project.setdefault('ownerName', '林默' if project_id == 'city-night-intro' else 'CanvasFlow 社区')
        project.setdefault('ownerAvatar', str(project.get('ownerName') or 'C')[:1])
        if 'shared' not in project:
            project['shared'] = project_id in {'city-night-intro', 'summer-skincare', 'pop-mv-lab'}
        normalized.append(project)
    return normalized


def read_assets():
    return read_file(ASSETS_FILE, DEFAULT_ASSETS)


# ---------------------------------------------------------------------------
# 大文件媒体（视频等）：独立落盘，不进 assets.json
# ---------------------------------------------------------------------------
# 为什么单独一套：`blob:` URL 只活在「创建它的那个浏览器标签页」里 ——
# ①分享页是另一个文档，拿不到 → 视频节点在分享页变空卡；
# ②主站刷新后 blob 被销毁 → 视频也没了。
# 所以「替换素材 / 生成的视频」必须落成服务端真实文件，节点只记 `/media/<file>`。
MEDIA_EXT_BY_MIME = {
    'model/gltf-binary': '.glb',
    'video/mp4': '.mp4', 'video/webm': '.webm', 'video/quicktime': '.mov',
    'video/x-matroska': '.mkv', 'video/ogg': '.ogv',
    'image/png': '.png', 'image/jpeg': '.jpg', 'image/webp': '.webp',
    'image/bmp': '.bmp', 'image/heic': '.heic', 'image/tiff': '.tiff', 'audio/webm': '.weba',
    'image/gif': '.gif', 'audio/mpeg': '.mp3', 'audio/wav': '.wav', 'audio/mp4': '.m4a',
    'audio/ogg': '.ogg', 'audio/flac': '.flac', 'audio/aac': '.aac',
}
MEDIA_MAX_BYTES = 200_000_000        # 200MB，本机自用够了；再大就是用户在乱选
MEDIA_UPLOAD_SLOTS = threading.BoundedSemaphore(2)
MEDIA_SAFE_NAME = re.compile(r'^media-[0-9a-f]{32}\.[a-z0-9]{1,5}$')


def media_kind_of(mime, name=''):
    mime = str(mime or '').lower()
    if mime.startswith('video/'): return 'video'
    if mime.startswith('image/'): return 'image'
    if mime.startswith('audio/'): return 'audio'
    ext = Path(str(name or '')).suffix.lower()
    if ext in ('.mp4', '.webm', '.mov', '.mkv', '.ogv'): return 'video'
    if ext in ('.png', '.jpg', '.jpeg', '.webp', '.gif'): return 'image'
    if ext in ('.mp3', '.wav', '.m4a'): return 'audio'
    return 'file'


def media_ext(mime, name=''):
    mime = str(mime or '').lower().split(';')[0].strip()
    if mime in MEDIA_EXT_BY_MIME: return MEDIA_EXT_BY_MIME[mime]
    ext = Path(str(name or '')).suffix.lower()
    if ext in ('.mp4', '.webm', '.mov', '.mkv', '.ogv', '.png', '.jpg', '.jpeg',
               '.webp', '.gif', '.mp3', '.wav', '.m4a', '.ogg', '.flac', '.aac', '.glb'):
        return '.jpg' if ext == '.jpeg' else ext
    return '.bin'


def sniff_media_mime(raw):
    """从**魔数**判断真实媒体类型；认不出返回 `''`。

    ★★★ 为什么必须有这一层（2026-09-25 真出图验证时踩到）：
      `finish_image_result` 以前把下载回来的字节**一律**写成 `data:image/png;base64,…`，
      而实测 lk888 的 `banana-2` 返回的是 **JPEG**（`ff d8 ff e0 … JFIF`）。
      后果链：data URI 的 MIME 是假的 → `persist_media_url` 信任它 → 落盘成 `.png` 文件、
      按 `image/png` 下发 → **扩展名与内容不符**。浏览器 `<img>` 会嗅探所以看不出问题，
      但严格的下游（把这张图再上传给别的生图接口当参考图、`createImageBitmap` 带类型提示、
      外部编辑器打开）会拒绝或误判 —— 这类"看得见但别处用不了"的 bug 最难查。

    ★ 判据只认**文件头**，不信任何声明（Content-Type / data URI header 都可能是错的）。
    """
    if not raw or len(raw) < 12:
        return ''
    head = bytes(raw[:16])
    if head.startswith(b'\x89PNG\r\n\x1a\n'): return 'image/png'
    if head.startswith(b'\xff\xd8\xff'): return 'image/jpeg'
    if head[:6] in (b'GIF87a', b'GIF89a'): return 'image/gif'
    if head[:2] == b'BM': return 'image/bmp'
    if head[:4] == b'RIFF':
        tag = head[8:12]
        if tag == b'WEBP': return 'image/webp'
        if tag == b'WAVE': return 'audio/wav'
        if tag == b'AVI ': return 'video/x-msvideo'
        return ''
    if head[4:8] == b'ftyp':
        brand = head[8:12]
        if brand in (b'heic', b'heix', b'mif1', b'msf1'): return 'image/heic'
        if brand == b'qt  ': return 'video/quicktime'
        return 'video/mp4'
    if head.startswith(b'\x1a\x45\xdf\xa3'): return 'video/webm'
    if head.startswith(b'ID3') or head[:2] in (b'\xff\xfb', b'\xff\xf3', b'\xff\xf2'): return 'audio/mpeg'
    if head.startswith(b'OggS'): return 'audio/ogg'
    if head.startswith(b'fLaC'): return 'audio/flac'
    return ''


def prefer_sniffed_mime(mime, raw):
    """声明类型 vs 魔数：**同一大类**以内以魔数为准；认不出或跨大类就保留声明。

    ★ 只在同大类内覆盖是有意为之：魔数认不出 HEIF 变种时不能把图判成 `''`；
      更不能因为嗅到 `ftyp` 就把一段音频改成 `video/mp4`。
    """
    sniffed = sniff_media_mime(raw)
    if not sniffed:
        return mime
    declared = str(mime or '').split(';')[0].strip().lower()
    if not declared:
        return sniffed
    return sniffed if sniffed.split('/')[0] == declared.split('/')[0] else mime


def save_media_blob(raw, mime, name='', owner_id=None):
    """把二进制写进 server-data/media/，返回可直接塞进节点的公开 URL。

    ★ 落盘前先用**魔数**校正 MIME（见 `prefer_sniffed_mime`）：这里是所有落盘路径的
      唯一收口点，在这一层修一次，图片/视频/音频/上传全覆盖。
    """
    if not raw:
        raise ValueError('空文件')
    if len(raw) > MEDIA_MAX_BYTES:
        raise ValueError(f'文件超过 {MEDIA_MAX_BYTES // 1_000_000}MB 上限')
    mime = prefer_sniffed_mime(mime, raw)
    filename = f'media-{uuid.uuid4().hex}{media_ext(mime, name)}'
    storage = globals().get('ACCOUNT_STORAGE')
    actor = owner_id if owner_id is not None else STORAGE_ACTOR.get()
    if storage and actor:
        filename=storage.write(actor, filename, raw, mime, name)
    else:
        # Legacy migration has no request context; ownership is reconstructed from records.
        (MEDIA_DIR / filename).write_bytes(raw)
    return {'mediaId': filename, 'url': f'/media/{filename}', 'kind': media_kind_of(mime, name), 'size': len(raw)}


def resolve_media_file(name):
    """把 URL 里的文件名映射到磁盘路径。**只认自己发出去的那个格式**，防目录穿越。"""
    name = str(name or '').strip()
    if not MEDIA_SAFE_NAME.match(name):
        return None
    target = (MEDIA_DIR / name).resolve()
    if target.parent != MEDIA_DIR.resolve() or not target.is_file():
        return None
    return target


# ★★ 个人素材库配额：3 GB（二进制 GB，与网盘口径一致）。
#   口径 = 该用户名下**素材行**占用的字节数（落盘文件按真实大小、内联 base64 按解码后体积）。
#   ★ 节点上直接用的图（走 `/api/upload` 但不建素材行的）**不计入** —— 那是画布资产，
#     不是素材库；否则用户在画布上贴几张参考图就被算成"空间不足"。
#   ★ 可用环境变量覆盖，方便本地验证「超限提醒 / 上传被拒」：
#       CF_USER_STORAGE_QUOTA=1048576 python server.py 5199
try:
    USER_STORAGE_QUOTA_BYTES = max(1, int(os.environ.get('CF_USER_STORAGE_QUOTA') or 3 * 1024 ** 3))
except (TypeError, ValueError):
    USER_STORAGE_QUOTA_BYTES = 3 * 1024 ** 3


def human_bytes(size):
    """把字节数写成 `1.24 GB` 这种给人看的形式（前端进度条旁边直接显示）。"""
    try:
        value = float(size)
    except (TypeError, ValueError):
        return '0 B'
    for unit, step in (('TB', 1024 ** 4), ('GB', 1024 ** 3), ('MB', 1024 ** 2), ('KB', 1024)):
        if value >= step:
            return f'{value / step:.2f}'.rstrip('0').rstrip('.') + ' ' + unit
    return f'{int(value)} B'


def asset_storage_bytes(asset):
    """一条素材实际占用的字节数。

    ★ 落盘素材（有 `mediaId`）按**文件真实大小**算。
    ★ 内联 base64 按**解码后**体积算 —— base64 有 4/3 膨胀，直接 `len()` 会虚高 33%，
      用户会觉得「没传多少就满了」。
    """
    media_id = str((asset or {}).get('mediaId') or '').strip()
    if media_id:
        path = resolve_media_file(media_id)
        if path:
            try:
                return path.stat().st_size
            except OSError:
                return 0
    data = (asset or {}).get('data')
    if isinstance(data, str) and data.startswith('data:'):
        _, _, payload = data.partition(',')
        return max(0, len(payload) * 3 // 4)
    return 0


def user_storage_usage(user_id):
    """该用户已用字节数 = 素材行（按 `ownerId`）+ **自己私有的角色卡素材**（r796）。

    ★ 官方角色库的内容**不计入**（用户明确要求）—— 那是平台资产，不是用户上传的素材。
    """
    if not user_id:
        return 0
    if globals().get('ACCOUNT_STORAGE'):
        ACCOUNT_STORAGE.sync()
        return ACCOUNT_STORAGE.used(user_id)
    assets = sum(asset_storage_bytes(item) for item in read_assets() if item.get('ownerId') == user_id)
    return assets + user_role_storage_bytes(user_id)


def user_storage_view(user_id):
    """给前端「我的素材」页用的配额视图。"""
    used = user_storage_usage(user_id)
    limit = ACCOUNT_STORAGE.quota(user_id) if globals().get('ACCOUNT_STORAGE') else USER_STORAGE_QUOTA_BYTES
    owned = [item for item in read_assets() if item.get('ownerId') == user_id]
    role_used = user_role_storage_bytes(user_id)
    mine_roles = scoped_preset_roles('mine', user_id) if user_id else {'custom': [], 'overrides': {}}
    return {
        'used': used,
        'limit': limit,
        'remaining': max(0, limit - used),
        'percent': round(min(100.0, used * 100.0 / limit), 2) if limit else (100.0 if used else 0.0),
        'over': used > limit,
        'usedLabel': human_bytes(used),
        'limitLabel': human_bytes(limit),
        'assetCount': len(owned),
        # 角色卡素材单独报一份：前端「我的素材」页可以据此解释占用来源。
        'roleUsed': role_used,
        'roleUsedLabel': human_bytes(role_used),
        'roleCount': len(mine_roles['custom']) + len(mine_roles['overrides'] or {}),
    }


def media_referenced_by(media_id, assets=None, projects=None):
    """这个落盘文件还有谁在用？返回引用方描述列表，空列表 = 可以安全删除（r686）。

    两条引用路径都要查，漏一条就会删掉别人正在用的图：
      ① 素材表：`asset['mediaId']`
      ② 项目快照：节点上的 `previewMedia` / `videoUrl`（`/media/<file>`）
         —— 「Agent 生成的图」只走这条，**不建素材行**，只查素材表会误删。
    """
    media_id = str(media_id or '').strip()
    if not media_id:
        return []
    needle = f'/media/{media_id}'
    refs = []
    def contains(value):
        if isinstance(value, dict):
            return any((key == 'mediaId' and child == media_id) or contains(child) for key, child in value.items())
        if isinstance(value, list):
            return any(contains(child) for child in value)
        if not isinstance(value, str):
            return False
        # Scene JSON, covers, audio tracks and nested material textures all count.
        if re.search(re.escape(needle) + r'''(?=$|[?#\s"'<>\\),;\]}])''', value):
            return True
        if value.lstrip().startswith(('{', '[')):
            try: return contains(json.loads(value))
            except (ValueError, TypeError, RecursionError): pass
        return False
    for asset in (read_assets() if assets is None else assets):
        if contains(asset):
            refs.append(f"素材 {asset.get('id')}")
    read_roles = globals().get('read_preset_roles_raw')
    if read_roles:
        roles = read_roles()
        batches = roles.pop('derivativeBatches', {})
        if contains(roles):
            refs.append('角色库')
        if any(contains(row.get('payload')) for batch in batches.values() if batch['status'] in ('queued','running')
               for row in batch['items']):
            refs.append('生成中的角色资产')
    with auth_db() as db:
        if db.execute('SELECT 1 FROM role_custom_marks WHERE media_id=? LIMIT 1',(media_id,)).fetchone():
            refs.append('角色贴图库')
    directory=globals().get('DATA_DIR')
    if directory is not None:
        for workspace,bucket in read_file(directory/'workspace-materials.json',{}).items():
            if contains(bucket):refs.append(f'素材管理 {workspace}')
    for item in read_music()+read_models():
        if contains(item):
            refs.append(f"社区分享 {item.get('id')}")
    library = globals().get('PREVIS_ASSETS')
    if library:
        for asset in library.records():
            if contains(asset):
                refs.append(f"3D 资产 {asset.get('id')}")
    bridge=globals().get('BLENDER_BRIDGE')
    if bridge:
        for path in bridge.directory.glob('blend-*/job.json'):
            if contains(bridge._read(path).get('asset')):refs.append('Blender model revision '+path.parent.name)
    portfolio = globals().get('PORTFOLIO')
    if portfolio:
        for work in portfolio.rows():
            if contains(work): refs.append(f"作品集 {work.get('id')}")
    for project in (read_projects() if projects is None else projects):
        if contains(project):
            refs.append(f"项目 {project.get('id')}")
    # Background jobs and public snapshots may outlive a removed canvas node.
    for reader_name in ('read_agent_sessions', 'read_agent_shares', 'read_agent_skills'):
        reader = globals().get(reader_name)
        if reader:
            for item in reader():
                if contains(item): refs.append(f"Agent 记录 {item.get('id')}")
    jobs_file = globals().get('JOBS_FILE')
    if jobs_file and jobs_file.exists():
        with jobs_file.open(encoding='utf-8') as stream:
            for line in stream:
                try:
                    item = json.loads(line)
                    if contains(item): refs.append(f"生成任务 {item.get('id')}")
                except (ValueError, AttributeError): continue
    return list(dict.fromkeys(refs))

def delete_media_file(media_id):
    """删掉落盘文件。文件不存在 / 名字不合法都返回 False，不抛。"""
    target = resolve_media_file(media_id)
    if not target:
        return False
    try:
        target.unlink()
        return True
    except OSError:
        return False


def purge_media_if_unused(media_id):
    """没人再引用了就删掉落盘文件（r686）。返回 (是否删除, 剩余引用描述)。"""
    refs = media_referenced_by(media_id)
    if refs:
        return False, refs
    return delete_media_file(media_id), []


# 供应商成片落盘：超时和上限都留够余量（视频动辄几十上百 MB），但**必须封顶**，
# 否则一个异常大的响应会把内存吃光 —— 本机自用也不该被供应商拖死。
MEDIA_FETCH_TIMEOUT = 180
MEDIA_FETCH_MAX_BYTES = 250_000_000


def persist_media_url(url, mime='', name='', *, video_content_headers=None):
    """把**远程媒体地址**下载到本地 media/ 目录，返回 save_media_blob 那种 dict。

    为什么需要它：生成的视频原本只在 job/节点里存供应商给的地址，而**那是会过期的**
    （云存储临时链接、签名链）。过期后画布上视频不可恢复、分享链接变死链。
    落盘一次就变成我们自己的 /media/<file>，永久可播。

    设计成「纯函数 + 只抛 ValueError」：调用方自己决定失败怎么降级，
    不要因为「存不下来」就把整个生成任务判成失败 —— 视频其实已经生成好了。

    **接对象存储时只需替换这一个函数体**（改成 put_object + 返回 CDN 地址），
    调用方一行都不用动。这就是现在不接 OSS 也能先把链路打通的原因。
    """
    url = str(url or '').strip()
    if not url:
        raise ValueError('空地址')
    if url.startswith('/media/'):
        # 已经是本地地址，幂等返回，别重复下载
        name=urlparse(url).path.rsplit('/',1)[-1]
        query=parse_qs(urlparse(url).query)
        if globals().get('ACCOUNT_STORAGE') and STORAGE_ACTOR.get() and not ACCOUNT_STORAGE.can_read(name,STORAGE_ACTOR.get(),str((query.get('signature') or [''])[0]),str((query.get('expires') or [''])[0])):
            raise ValueError('媒体文件已过期或当前账户没有访问权限')
        existing = resolve_media_file(name)
        if existing:
            return {'mediaId': existing.name, 'url': url,
                    'kind': media_kind_of('', existing.name), 'size': existing.stat().st_size}
        raise ValueError('本地媒体文件不存在')
    if url.startswith('data:'):
        header, _, encoded = url.partition(',')
        try:
            raw = base64.b64decode(encoded, validate=False) if ';base64' in header else unquote(encoded).encode('utf-8')
        except (binascii.Error, ValueError) as exc:
            raise ValueError(f'内联数据解码失败：{exc}') from exc
        if header.startswith('data:') and ';' in header:
            mime = mime or header[5:].split(';', 1)[0]
    else:
        request = urllib_request.Request(url, headers={
            'Accept': '*/*', 'User-Agent': 'CanvasFlow/1.0',
            **(video_content_headers.for_url(url) if video_content_headers is not None else {}),
        })
        try:
            with open_media_url(request, timeout=MEDIA_FETCH_TIMEOUT) as response:
                declared = response.headers.get('Content-Length')
                if declared and declared.isdigit() and int(declared) > MEDIA_FETCH_MAX_BYTES:
                    raise ValueError(f'远端文件超过 {MEDIA_FETCH_MAX_BYTES // 1_000_000}MB 上限')
                mime = mime or (response.headers.get_content_type() or '')
                # 按 1MB 分块读，边读边封顶 —— 不要 read() 一次性拿到内存里，
                # 供应商返回一个「没有 Content-Length 的无限流」会直接把内存吃穿。
                chunks, total = [], 0
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MEDIA_FETCH_MAX_BYTES:
                        raise ValueError(f'远端文件超过 {MEDIA_FETCH_MAX_BYTES // 1_000_000}MB 上限')
                    chunks.append(chunk)
                if declared and declared.isdigit() and total != int(declared):
                    raise ValueError('远端媒体响应长度不完整，请重新下载')
                raw = b''.join(chunks)
        except (urllib_error.URLError, OSError, ValueError, IncompleteRead) as exc:
            if isinstance(exc, ValueError):
                raise
            raise ValueError(f'下载远端媒体失败：{exc}') from exc
    if not raw:
        raise ValueError('远端媒体内容为空')
    if video_content_headers is not None:
        detected = sniff_media_mime(raw)
        if not detected.startswith('video/'):
            raise ValueError('供应商成片接口返回的内容不是可识别的视频文件')
        mime = detected
    suffix = Path(urlparse(url).path).suffix or name
    return save_media_blob(raw, mime, name or suffix)


def persist_job_video(job, entry=None):
    """把 job 上的供应商视频地址就地换成落盘后的 /media/ 地址。

    返回 True 表示发生了替换。失败**只记一笔**（`videoPersistError`），
    保留原地址继续可用 —— 供应商链接也许还能撑几天，但至少用户当场看得到。
    """
    url = str(job.get('videoUrl') or '').strip()
    if not url:
        return False
    # 已经是本地地址：**先确认文件真的在**。
    # 直接 return False 会把「指向一个不存在的本地文件」当成「已经落好了」——
    # 那种情况下用户看到的是一个永远播不出来的视频，而且还不报错。
    if url.startswith('/media/'):
        if resolve_media_file(url.rsplit('/', 1)[-1]):
            return False
        job['videoPersistError'] = '本地媒体文件已丢失'
        return False
    # Only send provider credentials to this task's own content route. Public CDN
    # links still download anonymously and cross-origin redirects strip credentials.
    task_id = str(job.get('providerJobId') or '')
    content_path = 'videos/' + quote(task_id, safe='') + '/content'
    protected = (entry and task_id and task_id not in {'.', '..'}
                 and url.partition('?')[0] in endpoint_candidates(provider_base_url(entry), content_path))
    try:
        options = {'video_content_headers': auth_headers(entry)} if protected else {}
        saved = persist_media_url(url, name=f"{job.get('id') or 'video'}.mp4", **options)
    except ValueError as exc:
        if protected:
            # The browser cannot play this endpoint without the provider key.
            job['videoUrl'] = ''
        job['videoPersistError'] = provider_error(str(exc), entry)[:300]
        return False
    job['videoUrl'] = saved['url']
    job['mediaId'] = saved['mediaId']
    job.pop('videoPersistError', None)
    return True


def prepare_panorama_image(image, size):
    """Match the requested 2:1 texture size without stretching a different projection."""
    from video_prompt import _media_binary

    target = re.fullmatch(r'(\d{1,5})x(\d{1,5})', size)
    if not target:
        raise ValueError('全景图缺少有效的输出尺寸')
    width, height = map(int, target.groups())
    if not 1 <= height <= 4096 or width != 2 * height:
        raise ValueError('全景图输出尺寸必须为 2:1')
    header, _, data = image.partition(',')
    if not header.startswith('data:image/') or not header.endswith(';base64'):
        raise ValueError('供应商未返回可读取的全景图')
    raw = base64.b64decode(data)
    if not 0 < len(raw) <= MEDIA_MAX_BYTES:
        raise ValueError('生成的全景图超出媒体大小上限')

    flags = ['-v', 'error', '-protocol_whitelist', 'file,pipe']
    opts = {'input': raw, 'capture_output': True, 'check': True, 'timeout': 45,
            'creationflags': getattr(subprocess, 'CREATE_NO_WINDOW', 0)}
    try:
        probe = subprocess.run([_media_binary(ROOT, 'ffprobe'), *flags, '-select_streams', 'v:0',
                                '-show_entries', 'stream=width,height', '-of', 'json', 'pipe:0'], **opts)
        stream = json.loads(probe.stdout)['streams'][0]
        source = (stream['width'], stream['height'])
    except (OSError, ValueError, IndexError, KeyError, subprocess.SubprocessError) as error:
        raise ValueError('无法读取生成的全景图尺寸') from error
    if source == (width, height):
        return image
    if abs(source[0] - 2 * source[1]) > 2:
        raise ValueError(f'供应商返回了 {source[0]}×{source[1]} 的图片，无法作为 2:1 球面全景图使用')
    try:
        resized = subprocess.run([_media_binary(ROOT, 'ffmpeg'), *flags, '-i', 'pipe:0',
                                  '-frames:v', '1', '-vf', f'scale={width}:{height}:flags=lanczos,setsar=1',
                                  '-c:v', 'png', '-threads', '1', '-f', 'image2pipe', 'pipe:1'], **opts).stdout
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise ValueError('无法将全景图转换到所选像素尺寸') from error
    if not 0 < len(resized) <= MEDIA_MAX_BYTES:
        raise ValueError('转换后的全景图超出媒体大小上限')
    return 'data:image/png;base64,' + base64.b64encode(resized).decode('ascii')


def complete_image_job(job, image):
    if job.get('presetScene') == '720_panoramic':
        try:
            image = prepare_panorama_image(image, job['size'])
        except ValueError as error:
            job.update({'status': 'failed', 'stage': 'failed', 'error': str(error)})
            return
    job.update({'stage': 'downloading', 'imageData': image})
    persist_job_image(job)
    job.update({'status': 'completed', 'stage': 'completed', 'progress': 100, 'completedAt': now()})


def persist_job_image(job):
    """把 job 上的图片（data URI 或供应商地址）落盘成 /media/ 直链。

    与 persist_job_video 同构：失败只记一笔 `imagePersistError`，不把任务判死
    （图确实生成好了，只是没存下来）。落盘后 job['imageUrl'] 是稳定的本地地址，
    前端直接 fetch 成 data URI 写节点。
    """
    source = str(job.get('imageData') or job.get('imageUrl') or '').strip()
    if not source:
        return False
    if source.startswith('/media/'):
        if resolve_media_file(source.rsplit('/', 1)[-1]):
            return False
        job['imagePersistError'] = '本地媒体文件已丢失'
        return False
    try:
        saved = persist_media_url(source, name=f"{job.get('id') or 'image'}.png")
    except ValueError as exc:
        job['imagePersistError'] = str(exc)[:300]
        return False
    job['imageUrl'] = saved['url']
    job['mediaId'] = saved['mediaId']
    job.pop('imageData', None)
    job.pop('imagePersistError', None)
    return True


def persist_job_audio(job):
    """把 job 上的音频（data URI 或供应商地址）落盘成 /media/ 直链。

    与 persist_job_image / persist_job_video 同构：失败只记一笔 `audioPersistError`，
    不把任务判死（音频确实生成好了，只是没存下来）。
    """
    source = str(job.get('audioData') or job.get('audioUrl') or '').strip()
    if not source:
        return False
    if source.startswith('/media/'):
        if resolve_media_file(source.rsplit('/', 1)[-1]):
            return False
        job['audioPersistError'] = '本地媒体文件已丢失'
        return False
    try:
        saved = persist_media_url(source, name=f"{job.get('id') or 'audio'}.mp3")
    except ValueError as exc:
        job['audioPersistError'] = str(exc)[:300]
        return False
    job['audioUrl'] = saved['url']
    job['mediaId'] = saved['mediaId']
    job.pop('audioData', None)
    job.pop('audioPersistError', None)
    return True


def media_data_uri(media_id):
    """把 media/ 下的文件读成 data URI。文件不在就返回空串（不抛）。"""
    target = resolve_media_file(str(media_id or '').strip())
    if not target:
        return ''
    try:
        raw = target.read_bytes()
    except OSError:
        return ''
    mime = mimetypes.guess_type(target.name)[0] or 'application/octet-stream'
    encoded = base64.b64encode(raw).decode('ascii')
    return f'data:{mime};base64,{encoded}'


# ---------------------------------------------------------------- 存量内联素材迁移
INLINE_DATA_URI = re.compile(r'^data:([^;,]+);base64,(.*)$', re.S)


def decode_data_uri(data):
    """把 data URI 解成 (mime, raw)；不是 base64 data URI 或解不出来就返回 (None, None)。

    迁移脚本和素材写库共用这一份，避免两处解码逻辑漂移。
    """
    if not isinstance(data, str) or not data.startswith('data:'):
        return None, None
    match = INLINE_DATA_URI.match(data)
    if not match:
        return None, None
    try:
        raw = base64.b64decode(match.group(2))
    except Exception:  # noqa: BLE001
        return None, None
    return (match.group(1), raw) if raw else (None, None)



def migrate_inline_assets(dry_run=True, limit=0):
    """把素材表里的内联 base64 搬到 server-data/media/，素材行只留 {mediaId, mediaUrl}。

    为什么要做：assets.json 已经一百多 MB，而 read_assets() 有 8 处调用 —— 每次都要全量解析；
    而且单条内联上限 5,000,000 字符，超限时**既不存也不报错**（用户看到永远打不开的空卡）。

    安全性：
      - 幂等（已有 mediaId 的跳过），可反复跑；
      - **先落盘、再逐字节对账（SHA-256），一致才删内联 data**；任何一步失败都原样保留并记进 errors；
      - dry_run=True 只盘点不写盘。
    """
    with LOCK:
        assets = read_assets()
        report = {
            'dryRun': bool(dry_run), 'total': len(assets), 'inline': 0, 'migrated': 0, 'skipped': [],
            'errors': [], 'alreadyMigrated': 0, 'bytesMoved': 0,
            'emptyPreview': sum(1 for a in assets if a.get('hasPreview') and not a.get('data') and not a.get('mediaId')),
        }
        targets = []
        for asset in assets:
            if asset.get('mediaId'):
                report['alreadyMigrated'] += 1
                continue
            data = asset.get('data')
            if isinstance(data, str) and data.startswith('data:'):
                targets.append(asset)
        report['inline'] = len(targets)
        if limit:
            targets = targets[:limit]
        for asset in targets:
            asset_id = asset.get('id')
            mime, raw = decode_data_uri(asset['data'])
            if not raw:
                report['skipped'].append({'id': asset_id, 'reason': '不是可解析的 base64 data URI'})
                continue
            if len(raw) > MEDIA_MAX_BYTES:
                report['skipped'].append({'id': asset_id, 'reason': f'超过落盘上限（{len(raw)} 字节）'})
                continue
            if dry_run:
                report['migrated'] += 1
                report['bytesMoved'] += len(raw)
                continue
            try:
                blob = save_media_blob(raw, mime, str(asset.get('name') or ''), owner_id=asset.get('ownerId') or '')
            except Exception as exc:  # noqa: BLE001
                report['errors'].append({'id': asset_id, 'reason': f'落盘失败：{exc}'})
                continue
            path = MEDIA_DIR / blob['mediaId']
            # ★ 逐字节对账：落盘内容和原内联内容必须完全一致，否则绝不删内联 data
            try:
                same = path.exists() and hashlib.sha256(path.read_bytes()).digest() == hashlib.sha256(raw).digest()
            except OSError as exc:
                same = False
                report['errors'].append({'id': asset_id, 'reason': f'回读失败：{exc}'})
                continue
            if not same:
                report['errors'].append({'id': asset_id, 'reason': '落盘校验不一致，已保留内联 data'})
                continue
            asset['mediaId'] = blob['mediaId']
            asset['mediaUrl'] = blob['url']
            asset.pop('data', None)
            report['migrated'] += 1
            report['bytesMoved'] += len(raw)
        if not dry_run and report['migrated']:
            # ★ 动真格之前先备份（数据迁移的底线）：assets.json.bak-inline-migration-<时间戳>
            stamp = time.strftime('%Y%m%d-%H%M%S')
            backup = ASSETS_FILE.with_name(f'assets.json.bak-inline-migration-{stamp}')
            try:
                shutil.copyfile(ASSETS_FILE, backup)
                report['backup'] = backup.name
            except OSError as exc:
                # 备份失败就不动数据 —— 宁可这次不迁，也不能没有退路
                report['errors'].append({'id': '', 'reason': f'备份失败，已放弃迁移：{exc}'})
                return report
            write_file(ASSETS_FILE, assets)
        report['assetsFileBytes'] = ASSETS_FILE.stat().st_size if ASSETS_FILE.exists() else 0
        return report


def asset_with_data(asset):
    """给素材补上 `data`（内容），供 `/api/assets/<id>` 与历史选择器消费（r684）。

    有 mediaId 就从磁盘读回来当 data URI；没有就沿用内联的 data。
    **必须返回新 dict，不能就地改** —— 就地改会把这个临时拼出来的几 MB base64
    写回 assets.json，等于白折腾。
    """
    view = dict(asset)
    if not view.get('data') and view.get('mediaId'):
        uri = media_data_uri(view['mediaId'])
        if uri:
            view['data'] = uri
    return view


def read_music():
    value = read_file(MUSIC_FILE, DEFAULT_MUSIC)
    return value if isinstance(value, list) and value else clone(DEFAULT_MUSIC)


def write_music(items):
    write_file(MUSIC_FILE, items if isinstance(items, list) else [])


# 订阅套餐（r908）：管理后台可增删改，弹窗 / 套餐管理共用同一份数据。
DEFAULT_SUBSCRIPTION_PLANS = [
    {'id': 'free', 'note': '免费版', 'price': 0, 'popular': False,
     'features': ['注册赠 500 积分', '基础视频模型', '标准清晰度导出', '社区分享与素材库']},
    {'id': 'pro', 'note': '专业版', 'price': 39, 'popular': True,
     'features': ['每月发放 600 积分', '全部视频模型', '高清无水印导出', '生成优先队列']},
    {'id': 'max', 'note': '旗舰版', 'price': 99, 'popular': False,
     'features': ['每月发放 1800 积分', '含专业版全部权益', '4K 导出与批量生成', '专属客服支持']},
]


def read_subscription_plans():
    # ★ 空表是合法状态（管理员把套餐删光了）：只在文件不存在（read_file 已回种默认）或
    #   内容损坏不是列表时才用默认值打底。旧逻辑「空了就回种默认」有两个恶果：
    #   ① 删光套餐变成不可能 —— 刷新后 3 个默认套餐又回来了；
    #   ② 空表上任何一次编辑/新增都会先把默认值克隆整体写回文件，
    #      管理后台的增删改表现为「怎么改，刷新都还原」。
    value = read_file(SUBSCRIPTION_PLANS_FILE, DEFAULT_SUBSCRIPTION_PLANS)
    if not isinstance(value, list):
        return clone(DEFAULT_SUBSCRIPTION_PLANS)
    return value


def write_subscription_plans(items):
    write_file(SUBSCRIPTION_PLANS_FILE, items if isinstance(items, list) else [])


def plan_public(item):
    try:
        price = max(0, int(item.get('price') or 0))
    except (TypeError, ValueError):
        price = 0
    features = [str(f).strip()[:80] for f in (item.get('features') or []) if str(f).strip()][:8]
    return {
        'id': str(item.get('id') or ''),
        'note': str(item.get('note') or '未命名套餐')[:40],
        'price': price,
        'popular': bool(item.get('popular')),
        'features': features,
    }


def plan_from_payload(payload, *, plan_id=None):
    note = str(payload.get('note') or '').strip()[:40]
    if not note:
        return None, {'error': 'invalid_note', 'message': '请填写套餐名称'}, 400
    try:
        price = max(0, int(payload.get('price') or 0))
    except (TypeError, ValueError):
        return None, {'error': 'invalid_price', 'message': '月费必须是不小于 0 的整数'}, 400
    raw_features = payload.get('features')
    if isinstance(raw_features, str):
        raw_features = raw_features.splitlines()
    features = [str(f).strip()[:80] for f in (raw_features or []) if str(f).strip()][:8]
    plan = {'id': plan_id or f"plan-{uuid.uuid4().hex}", 'note': note, 'price': price,
            'popular': bool(payload.get('popular')), 'features': features}
    return plan, None, None


DEFAULT_MODELS = [
    {'id': 'model-cinematic-night', 'name': '电影感城市夜景', 'description': '适合霓虹夜景、雨夜街头与电影感片头的画面风格。', 'createdAt': '2026-08-28T09:30:00+00:00', 'uses': 12, 'ownerId': 'user-canvasflow', 'ownerName': 'CanvasFlow 社区', 'ownerAvatar': '◈', 'shared': True},
    {'id': 'model-soft-product', 'name': '柔光产品特写', 'description': '适合护肤品、饮品等商业产品的柔光特写风格。', 'createdAt': '2026-08-26T14:00:00+00:00', 'uses': 7, 'ownerId': 'user-mori', 'ownerName': 'Mori Sound', 'ownerAvatar': 'M', 'shared': True},
]


def read_models():
    value = read_file(MODELS_FILE, DEFAULT_MODELS)
    return value if isinstance(value, list) else []


def write_models(items):
    write_file(MODELS_FILE, items if isinstance(items, list) else [])


from previs_assets import PrevisAssetStore
PREVIS_ASSETS = PrevisAssetStore(DATA_DIR, read_file, write_file, read_models, write_models, lambda: now())


def publish_blender_asset(job, directory, info):
    from file_formats import validate_model_file
    model=directory/'model.glb'
    validate_model_file(model)
    media=save_media_blob(model.read_bytes(),'model/gltf-binary',job['name']+'.glb',owner_id=LOCAL_ID)
    preview=save_media_blob((directory/'preview.png').read_bytes(),'image/png',job['name']+'.png',owner_id=LOCAL_ID)
    with LOCK:
        return PREVIS_ASSETS.create({**LOCAL_CONTEXT,'workspaceId':job['workspaceId']},{
            'name':job['name'],'description':'Blender 本地建模 · '+str(info['objectCount'])+' 个部件 · 可继续编辑源工程',
            'thumbnail':preview['url'],'object':{'kind':'geometry','geometryType':'model','local':True,
                'modelUrl':media['url'],'blenderJobId':job['id'],
                'transform':{'position':[0,0,0],'rotation':[0,0,0],'scale':[1,1,1]}}})


BLENDER_BRIDGE = BlenderBridge(ROOT, DATA_DIR, publish_blender_asset,
                              workspace_ids=workspace_id_set, default_workspace=default_workspace_id(LOCAL_ID))
from platform_notifications import NotificationStore, NotificationError
PLATFORM_NOTIFICATIONS = NotificationStore(DATA_DIR / 'platform-notifications.json', read_file, write_file, LOCK, lambda: now())
from portfolio import PortfolioStore, PortfolioError
PORTFOLIO = PortfolioStore(DATA_DIR / 'portfolio.json', read_file, write_file, LOCK, read_projects, read_assets, read_music, lambda: now())
from community_favorites import collect_favorites
from file_formats import validate_asset_media


def community_favorites_payload(user_id):
    payload = social_attach_likes({
        'projects':[item for item in read_projects() if item.get('shared')],
        'assets':[item for item in read_assets() if item.get('shared') or item.get('ownerId')==user_id],
        'music':[item for item in read_music() if item.get('shared',True)],
        'models':[item for item in read_models() if item.get('shared') or item.get('ownerId')==user_id],
    },user_id)
    return {'favorites':collect_favorites(payload,social_liked_set(user_id),PREVIS_ASSETS.favorites(user_id))}

from community_sharing import prepare_share, CommunityShareError
from previs_sharing import PrevisSharing, ShareDenied
PREVIS_SHARING = PrevisSharing(DATA_DIR,read_file,write_file,read_projects,lambda:now())


# ===== AI 模型接入注册表：管理员在后台维护各厂模型（密钥只存服务端，永不下发浏览器）=====
AI_MODELS_FILE = DATA_DIR / 'ai-models.json'
# ===== 画布「登记表」（规格表）：由「模型管理」面板维护，画布按它渲染选项面板 =====
# 三类：`audio`（按上游模型名索引的规格行）/ `video`（全局的生成规格）/ `camera`（摄像机库四组）。
# ★ 与 `ai-models.json` **分开存**：那个文件被多处依赖、结构不能动；这份只回答「面板长什么样」。
# ★ 从前端 `app.js` 的 AUDIO_SPEC_SCHEMAS / VIDEO_SPEC_* 与 `camera-library.js` 迁入（2026-09-25）。
MODEL_SPECS_FILE = DATA_DIR / 'model-specs.json'
# 供应商 LOGO 内联上限（约 300KB 字符）：前端缩到 128px 后通常只有 10~30KB，
# 留足余量即可；超限直接丢弃而不是截断 —— 截断的 base64 是永远打不开的坏图。
LOGO_MAX_CHARS = 300_000



PROVIDER_PROFILE_ORDER = ('openai-standard', 'grok2api')
PROVIDER_PROFILES = set(PROVIDER_PROFILE_ORDER)
# 参考文件传输方式：勾选供应商支持的方式，实际发送时按这个次序挑第一个可用的。
REFERENCE_MODE_ORDER = ('data-url', 'file-upload', 'public-url')
REFERENCE_MODES = set(REFERENCE_MODE_ORDER)
REFERENCE_KIND_ORDER = ('image', 'video', 'audio')
REFERENCE_KINDS = set(REFERENCE_KIND_ORDER)
DEFAULT_FILE_UPLOAD_PATH = '/v1/files/upload'
# 模型行的请求形态：决定这个模型走哪条调用路径。
# ★★ `media-generate`（2026-09-25 加）：走平台的**统一媒体端点** `POST /v1/media/generate`。
#   与图片那边的 `imageTransport == media-generate` 是同一套实现、两个入口 ——
#   音频模型没有「图片传输合同」这个字段（它只对 t2i 有意义），所以音频用「请求形态」这条路。
REQUEST_PROFILE_ORDER = ('auto', 'chat-image', 'async-video-task', 'openai-audio-speech',
                         'openai-audio-generation', 'media-generate', 'zhongheng-video', 'sanyuan-video', 'comfyui-video-edit')
REQUEST_PROFILES = set(REQUEST_PROFILE_ORDER)
# 生成端点的任务模式：同步（提交即回结果）/ 异步（提交后轮询查询接口）
GENERATION_MODES = {'sync', 'async'}


def normalize_enum_list(value, order):
    """把前端传来的数组收敛成「白名单内、去重、按固定次序」的列表。

    顺序很重要：参考文件传输方式要按 data-url → file-upload → public-url 的固定优先级挑，
    不能听前端的顺序，否则同一次配置在不同客户端上会发不同的请求体。
    """
    allowed = set(order)
    if isinstance(value, str):
        raw = [part.strip() for part in value.split(',')]
    elif isinstance(value, (list, tuple)):
        raw = [str(part).strip() for part in value]
    else:
        raw = []
    picked = {part for part in raw if part in allowed}
    return [part for part in order if part in picked]
AI_MODEL_TYPES = {'i2t': '图生文', 't2i': '图片生成', 'video': '视频生成', 'tts': '文字转语音'}

# 计费方式（r864）。**用户明确要求区分并标明**：同一家的 `tt-image-2.5`（按次）与
# `tt-image-2.5-token`（按 Token 计费）是两个不同模型，扣费方式与额度完全不同。
BILLING_MODES = ('per-call', 'per-token', 'per-second')


def infer_billing(model_id):
    """按模型 id 的**命名约定**推断计费方式。

    · `-token` 后缀 → 按 Token 计费（平台自己的写法，如 `tt-image-2.5-token`）；
    · `-anmiao` / 「按秒」→ 按秒计费（视频类，如 `seedance-2.5-anmiao`）；
    · 其余 → 按次计费。
    ★ 推断结果会写进模型行，管理员可在面板里改（`billing` 字段）；不要在这里写死 UI 文案。
    """
    value = str(model_id or '').strip().lower()
    if value.endswith('-token') or '-token-' in value or value.endswith('_token'):
        return 'per-token'
    if value.endswith('-anmiao') or '-anmiao-' in value or '按秒' in value:
        return 'per-second'
    return 'per-call'


# ===== 模型定价（r884，用户需求）=====
# 「偏好设置 · 模型定价」里从**主供应商**逐个模型定价，支持 按次 / 按 Token / 按秒 三种口径。
# ★★★ 这里是**唯一**的价格结构定义 —— 加字段必须同步三处白名单（本项目踩过多次静默丢弃）：
#   ① `normalize_ai_model`（保存闸门）② `ai_model_public`（后台读）③ `/api/ai/models` 内联 `model_payload`（画布读）。
MODEL_PRICING_FIELDS = ('perCall', 'inputPer1k', 'outputPer1k', 'perSecond', 'cacheReadPer1k', 'cacheWritePer1k', 'longInputPer1k', 'longOutputPer1k', 'longCacheReadPer1k', 'longCacheWritePer1k')
# 单价上限：护栏，防误填把一次生成扣成天文数字（管理员仍可改，只是被夹在区间内）。
MODEL_PRICE_MAX = 1000000.0


def _price_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if number != number or number in (float('inf'), float('-inf')):   # NaN / ±Inf
        return 0.0
    return round(max(0.0, min(MODEL_PRICE_MAX, number)), 10)


def normalize_model_pricing(value):
    """价格结构白名单。**统一返回四种口径的完整结构**（没选中的那些是 0）——
    前端不用再猜哪个键存在，这正是本项目「多处白名单」教训的正面用法。

    · `perCall`     —— 按次：每次调用多少积分
    · `inputPer1k`  —— 按 Token：每 1000 输入 token 多少积分
    · `outputPer1k` —— 按 Token：每 1000 输出 token 多少积分
    · `perSecond`   —— 按秒：每秒多少积分
    · `precharge`   —— 上游是否「先预扣、生成完多退少补」（按 Token 口径默认开）
    · `note`        —— 备注（写清上游计费口径）
    """
    raw = value if isinstance(value, dict) else {}
    out = {field: _price_number(raw.get(field)) for field in MODEL_PRICING_FIELDS}
    out['precharge'] = bool(raw.get('precharge', True))
    out['note'] = str(raw.get('note') or '').strip()[:200]
    out['updatedAt'] = str(raw.get('updatedAt') or '')[:40]
    return out


def model_pricing(item):
    item = item if isinstance(item, dict) else {}
    return normalize_model_pricing(item.get('pricing'))


def pricing_is_set(pricing, billing=''):
    """这个模型到底定没定价 —— 三种口径各自看自己那个键。

    ★ 全 0 = **未定价 = 完全不扣费**（不是「扣 0 积分」）：不给没配价格的模型凭空写流水。
    """
    mode = billing if billing in BILLING_MODES else 'per-call'
    if mode == 'per-token':
        return (pricing.get('inputPer1k') or 0) > 0 or (pricing.get('outputPer1k') or 0) > 0
    if mode == 'per-second':
        return (pricing.get('perSecond') or 0) > 0
    return (pricing.get('perCall') or 0) > 0



MODEL_USAGE_ORDER = ('text', 'image', 'video', 'audio')
MODEL_USAGE_LABELS = {'text': '语言', 'image': '图像', 'video': '视频', 'audio': '音频'}
USAGE_TO_TYPE = {'text': 'i2t', 'image': 't2i', 'video': 'video', 'audio': 'tts'}
TYPE_TO_USAGE = {value: key for key, value in USAGE_TO_TYPE.items()}


def normalize_usages(value, fallback_type=''):
    """用途集合白名单。空集合回落到单一 type（老记录零迁移）。"""
    raw = value if isinstance(value, (list, tuple, set)) else []
    wanted = {str(item).strip() for item in raw}
    out = [usage for usage in MODEL_USAGE_ORDER if usage in wanted]
    if not out:
        legacy = TYPE_TO_USAGE.get(str(fallback_type or '').strip())
        out = [legacy] if legacy else []
    return out


def model_usages(item):
    return normalize_usages(item.get('usages'), item.get('type'))


def model_has_usage(item, kind):
    """kind 既接受用途名（text/image/video/audio）也接受老类别名（i2t/t2i/...）。"""
    key = str(kind or '').strip()
    target = TYPE_TO_USAGE.get(key, key)
    if target == 'audio' and native_video_dubbing(item):
        return False
    return target in model_usages(item)


def model_param_defaults(item):
    """给前端用的「默认参数」：只带非空值，且**不含任何密钥/供应商机密**。

    前端在用户选中某个模型时把它写进生成设置（图片的比例/分辨率/质量/数量、视频的模式/时长等）。
    """
    params = normalize_model_params(item.get('modelParams'))
    out = {}
    image = {key: value for key, value in params['image'].items() if key not in ('transport', 'outpaint') and value}
    if image:
        out['image'] = image
    video = {key: value for key, value in params['video'].items() if value}
    if video:
        out['video'] = video
    if params['text'].get('multimodal'):
        out['text'] = {'multimodal': True}
    return out


def model_supports_vision(item):
    """能不能吃图片（图生文）。

    老记录：type == 'i2t' 本身就是视觉模型。
    新记录：用途里勾了「语言」，并且参数能力里勾了「多模态」。
    ★ 注意别用 model_has_usage(item, 'i2t') 代替 —— i2t 在用途映射里等于 text，
      那样所有聊天模型都会被当成视觉模型（usages 重构时踩过）。
    """
    if not model_has_usage(item, 'text'):
        return False
    if str(item.get('type') or '').strip() == 'i2t':
        return True
    params = item.get('modelParams') if isinstance(item.get('modelParams'), dict) else {}
    text_params = params.get('text') if isinstance(params.get('text'), dict) else {}
    return bool(text_params.get('multimodal'))


def model_video_understanding(item):
    from video_prompt import video_transport
    return bool(model_has_usage(item, 'text') and video_transport(item))




MODEL_PARAM_SPEC = {
    'text': {'multimodal': 'bool', 'videoInput': ('enum', ('gemini-native', 'chat-video', 'disabled'))},
    'image': {'transport': 'transport', 'outpaint': ('enum', ('native', 'mask', 'reference')), 'aspectRatio': ('text', 20), 'resolution': ('text', 20),
              'quality': ('text', 20), 'count': ('text', 4)},
    # ★ r872：`durationSteps` = 「可用档位」（逗号串，如 "4,8,12"）。上游只认固定档的模型靠它锁档。
    #   ★★★ 这个白名单是**字段闸门**：加字段不同步这里 = 静默丢弃（存进去、读出来就没了）。
    #   长度给 240 是为了装下 1~30 全档（"1,2,3,...,30" ≈ 110 字符），留足余量。
    'video': {'minDuration': ('text', 12), 'maxDuration': ('text', 12), 'durationSteps': ('text', 240),
              'aspectRatio': ('text', 20), 'resolution': ('text', 12), 'mode': ('text', 24), 'duration': ('text', 12)},
    'audio': {'requestProfile': ('enum', REQUEST_PROFILE_ORDER)},
}


def normalize_model_params(value):
    raw = value if isinstance(value, dict) else {}
    out = {}
    for usage, spec in MODEL_PARAM_SPEC.items():
        incoming = raw.get(usage) if isinstance(raw.get(usage), dict) else {}
        bucket = {}
        for field, rule in spec.items():
            if rule == 'bool':
                bucket[field] = bool(incoming.get(field))
            elif rule == 'transport':
                bucket[field] = normalize_image_transport(incoming.get(field)) or ''
            elif isinstance(rule, tuple) and rule[0] == 'enum':
                bucket[field] = incoming.get(field) if incoming.get(field) in rule[1] else ''
            else:
                bucket[field] = str(incoming.get(field) or '').strip()[:rule[1]]
        out[usage] = bucket
    return out



DEFAULT_AI_MODELS = [
    {'id': 'qwen-vl-max', 'name': '通义千问 VL Max', 'provider': '阿里云百炼', 'type': 'i2t', 'baseUrl': 'https://dashscope.aliyuncs.com/compatible-mode/v1', 'model': 'qwen-vl-max'},
    {'id': 'qwen-vl-plus', 'name': '通义千问 VL Plus', 'provider': '阿里云百炼', 'type': 'i2t', 'baseUrl': 'https://dashscope.aliyuncs.com/compatible-mode/v1', 'model': 'qwen-vl-plus'},
    {'id': 'glm-4v-plus', 'name': '智谱 GLM-4V Plus', 'provider': '智谱 BigModel', 'type': 'i2t', 'baseUrl': 'https://open.bigmodel.cn/api/paas/v4', 'model': 'glm-4v-plus'},
    {'id': 'doubao-vision-pro', 'name': '豆包视觉 Pro', 'provider': '火山方舟', 'type': 'i2t', 'baseUrl': 'https://ark.cn-beijing.volces.com/api/v3', 'model': 'doubao-1.5-vision-pro-32k'},
    {'id': 'kimi-vision', 'name': 'Kimi 视觉', 'provider': '月之暗面', 'type': 'i2t', 'baseUrl': 'https://api.moonshot.cn/v1', 'model': 'moonshot-v1-8k-vision-preview'},
    {'id': 'ernie-vision', 'name': '文心 ERNIE-4.5 VL', 'provider': '百度千帆', 'type': 'i2t', 'baseUrl': 'https://qianfan.baidubce.com/v2', 'model': 'ernie-4.5-turbo-vl'},
    {'id': 'openai-gpt-4o-mini', 'name': 'OpenAI GPT-4o mini', 'provider': 'OpenAI', 'type': 'i2t', 'baseUrl': 'https://api.openai.com/v1', 'model': 'gpt-4o-mini'},
    {'id': 'claude-sonnet', 'name': 'Claude Sonnet', 'provider': 'Anthropic', 'type': 'i2t', 'baseUrl': 'https://api.anthropic.com', 'model': 'claude-sonnet-4-5', 'protocol': 'anthropic'},
    {'id': 'claude-haiku', 'name': 'Claude Haiku', 'provider': 'Anthropic', 'type': 'i2t', 'baseUrl': 'https://api.anthropic.com', 'model': 'claude-haiku-4-5', 'protocol': 'anthropic'},
    {'id': 'siliconflow-flux-schnell', 'name': 'FLUX.1 Schnell（快速）', 'provider': '硅基流动', 'type': 't2i', 'baseUrl': 'https://api.siliconflow.cn/v1', 'model': 'black-forest-labs/FLUX.1-schnell'},
    {'id': 'siliconflow-flux-dev', 'name': 'FLUX.1 Dev（精细）', 'provider': '硅基流动', 'type': 't2i', 'baseUrl': 'https://api.siliconflow.cn/v1', 'model': 'black-forest-labs/FLUX.1-dev'},
    {'id': 'siliconflow-sd35', 'name': 'Stable Diffusion 3.5 Large', 'provider': '硅基流动', 'type': 't2i', 'baseUrl': 'https://api.siliconflow.cn/v1', 'model': 'stabilityai/stable-diffusion-3-5-large'},
    {'id': 'openai-gpt-image-1', 'name': 'OpenAI GPT Image 1', 'provider': 'OpenAI', 'type': 't2i', 'baseUrl': 'https://api.openai.com/v1', 'model': 'gpt-image-1'},
    {'id': 'dashscope-wan-2.1', 'name': '通义万相 Wan 2.1', 'provider': '阿里云百炼', 'type': 'video', 'protocol': 'dashscope', 'baseUrl': 'https://dashscope.aliyuncs.com/api/v1', 'model': 'wanx2.1-t2v-turbo'},
    {'id': 'openai-compatible-video', 'name': '通用视频任务 API', 'provider': '自定义供应商', 'type': 'video', 'protocol': 'openai-video', 'baseUrl': 'https://example.com/v1', 'model': 'video-model'},
]
# A new local installation starts with no configured generation models.
DEFAULT_AI_MODELS = []


def read_ai_models():
    value = read_file(AI_MODELS_FILE, DEFAULT_AI_MODELS)
    return constrained_model_entries(value if isinstance(value,list) else DEFAULT_AI_MODELS)


def write_ai_models(items):
    write_file(AI_MODELS_FILE, items if isinstance(items, list) else [])


PREVIS_MODELS_FILE = DATA_DIR / 'previs-models.json'


def previs_models_payload(user):
    """Only publish model metadata from the primary providers, never credentials."""
    stored = read_file(PREVIS_MODELS_FILE, {})
    selected = stored.get('selectedIds', []) if isinstance(stored, dict) else []
    selected = {i for i in selected if isinstance(i, str)} if isinstance(selected, list) else set()
    models = [{'id': m.get('id'), 'name': m.get('name') or m.get('model'),
               'provider': m.get('provider') or '', 'kind': m.get('type') or '',
               'enabled': bool(m.get('enabled')), 'supportsScene': model_has_usage(m, 'text'),
               'checked': m.get('id') in selected}
              for m in read_ai_models() if not model_owner_of(m)]
    return {'models': models, 'canEdit': user.get('role') == 'admin'}


def save_previs_models(value):
    if not isinstance(value, dict): raise ValueError('请选择有效的预演台模型')
    ids = value.get('selectedIds')
    if not isinstance(ids, list) or any(not isinstance(i, str) for i in ids):
        raise ValueError('请选择有效的预演台模型')
    allowed = {m.get('id') for m in read_ai_models() if not model_owner_of(m)}
    selected = list(dict.fromkeys(i for i in ids if i in allowed))
    write_file(PREVIS_MODELS_FILE, {'selectedIds': selected})


# ------------------------------------------------------- 画布登记表（规格表）
# 「模型管理」面板维护的三类数据。**画布不写死任何选项** —— 面板长什么样完全由这份数据决定。
# ★★ 归一化是**白名单**：前端传来的脏结构在这里被收敛，未知字段直接丢弃。
#    加新字段必须同步下面每个分支，否则会被静默丢掉（本项目踩过多次的坑）。
MODEL_SPEC_KINDS = ('audio', 'video', 'camera', 'image')
CAMERA_GROUPS = ('camera', 'lens', 'focal', 'aperture')


def _spec_text(value, limit=200):
    """规格里的文本字段：去空白、限长。None → 空串。"""
    return str(value if value is not None else '').strip()[:limit]


def normalize_spec_option(raw):
    """一个选项 → `{value, label}`；值只允许标量（对象/数组会被上游当成脏值）。"""
    if isinstance(raw, dict):
        if 'value' not in raw:
            return None
        value, label = raw.get('value'), raw.get('label')
    else:
        value, label = raw, None
    if isinstance(value, bool):
        pass
    elif isinstance(value, (int, float)):
        pass
    elif isinstance(value, str):
        value = value.strip()[:80]
        if not value:
            return None
    else:
        return None
    text = _spec_text(label, 60)
    return {'value': value, 'label': text or str(value)}


def normalize_spec_row(raw):
    """一行规格 → `{key, label, field, options, default}`。

    · `key` 必填 —— 没有它这一行取不到值，直接丢弃；
    · `field` = 模型规格的 `originalField`：**面板属性名 ≠ 上游字段名**，缺省时按 `key` 发；
    · `default` 必须落在 options 里，否则取第一项 —— 免得前端把一个上游不认的值发出去。
    """
    if not isinstance(raw, dict):
        return None
    key = _spec_text(raw.get('key'), 60)
    if not key:
        return None
    options = []
    for item in (raw.get('options') if isinstance(raw.get('options'), list) else []):
        option = normalize_spec_option(item)
        if option and not any(option['value'] == seen['value'] for seen in options):
            options.append(option)
    default = raw.get('default')
    if options:
        if not any(option['value'] == default for option in options):
            default = options[0]['value']
    else:
        default = None
    return {'key': key, 'label': _spec_text(raw.get('label'), 40) or key,
            'field': _spec_text(raw.get('field'), 60) or key,
            'options': options, 'default': default}


def normalize_camera_item(raw):
    """摄像机库的一项 → `{key, name, prompt, thumb[, type][, default]}`。"""
    if not isinstance(raw, dict):
        return None
    name = _spec_text(raw.get('name'), 60)
    key = _spec_text(raw.get('key'), 60)
    if not key and not name:
        return None
    if not key:  # 没填 key 就用名字派生一个，保证同组内可寻址
        key = re.sub(r'[^a-z0-9]+', '_', name.lower()).strip('_') or uuid.uuid4().hex[:8]
    item = {'key': key, 'name': name or key, 'prompt': _spec_text(raw.get('prompt'), 600),
            'thumb': _spec_text(raw.get('thumb'), 200)}
    kind = _spec_text(raw.get('type'), 20)
    if kind:
        item['type'] = kind
    if raw.get('default'):
        item['default'] = True
    return item


# ---------------------------------------------------------------- 生成提交规格（登记表 v2）
# 「登记表」按 kind 分四类：audio / image / video / camera。
#   · audio 一直是**按模型**的行式表；
#   · 2026-09-25（r860）起 image / video 也升级成同构结构：
#
#         "image": { "<上游模型名>": [ {key, label, field, options, default}, … ] }
#         "video": { "<上游模型名>": [ … ] }
#
# ★★★ 为什么必须按模型：图片/视频以前是「全局一套比例 / 清晰度 / 数量」，于是
#   **模型专有参数**（如 `tt-image-2.5` 的 `version=flare`、`banana-2` 的 `aspectRatio`）
#   只能靠 `modelParams.mediaParams` 直接改 JSON —— 后台界面看不见、改不了。
#   现在这些都在「偏好设置 · 模型管理」里登记，且**真的进请求体**（见 build_media_spec_params）。
# ★ `'*'` = 未登记模型的**兜底**（迁移前那套全局配置就落在这里）—— 保证行为不突变：
#   某个模型没登记时，画布看到的面板与提交的字段名与升级前逐字一致。
SPEC_WILDCARD = '*'
# 「画布有专门控件」的语义键。行里写这些 key = 接管对应控件；写别的 key = 模型专有参数。
SPEC_SEMANTIC_KEYS = {
    'image': ('aspectRatio', 'resolution', 'quality', 'count'),
    'video': ('aspectRatio', 'resolution', 'duration', 'generateAudio', 'count'),
}
# 旧版（全局一套）结构的特征键 —— 见到它们就说明是迁移前的数据，自动转成 `'*'` 兜底行。
SPEC_LEGACY_KEYS = {
    'image': ('aspectRatios', 'aspectLabels', 'resTiers', 'qualityOptions', 'counts'),
    'video': ('ratios', 'resolutions', 'counts', 'ratioLabels'),
}
# 语义键 → 默认上游字段名（行里显式写了 `field` 就以行为准；这只是迁移时的初值）。
SPEC_SEMANTIC_FIELDS = {
    'image': {'aspectRatio': 'aspectRatio', 'resolution': 'resolution', 'quality': 'quality', 'count': 'n'},
    'video': {'aspectRatio': 'aspectRatio', 'resolution': 'resolution', 'count': 'count',
              'duration': 'duration', 'generateAudio': 'generate_audio'},
}
SPEC_SEMANTIC_LABELS = {
    'image': {'aspectRatio': '画面比例', 'resolution': '清晰度', 'quality': '画质', 'count': '生成数量'},
    'video': {'aspectRatio': '画面比例', 'resolution': '清晰度', 'count': '生成数量',
              'duration': '视频时长', 'generateAudio': '生成音频'},
}


# 「生成数量」这一行的取值域**必须夹住**：改成行式之前它走 `int_list(1, 16)`，
# 若因为换结构就把它放开，`0` / `99` / `'x'` 会被原样发给上游（参数错误，或者一口气生成一堆图）。
SPEC_COUNT_RANGE = (1, 16)


def _spec_option_allowed(key, value):
    if key != 'count':
        return True
    try:
        number = int(value)
    except (TypeError, ValueError):
        return False
    return SPEC_COUNT_RANGE[0] <= number <= SPEC_COUNT_RANGE[1]


def _spec_list_row(key, values, labels, kind):
    """旧版「一个键 → 一组裸值」→ 一行规格。值里的 `label` 优先取旧版的标签表。"""
    options = []
    for item in (values if isinstance(values, list) else []):
        option = normalize_spec_option(item)
        if not option or any(option['value'] == seen['value'] for seen in options):
            continue
        if not _spec_option_allowed(key, option['value']):
            continue
        if key == 'count':
            option['value'] = int(option['value'])   # 数量统一成整数（旧行为）
        text = _spec_text((labels or {}).get(str(option['value'])), 60)
        options.append({'value': option['value'], 'label': text or option['label']})
    if not options:
        return None
    return {'key': key, 'label': SPEC_SEMANTIC_LABELS[kind].get(key, key),
            'field': SPEC_SEMANTIC_FIELDS[kind].get(key, key),
            'options': options, 'default': options[0]['value']}


def legacy_spec_rows(raw, kind):
    """旧版全局结构 → 行式规格（只在迁移/兜底时用一次）。"""
    raw = raw if isinstance(raw, dict) else {}
    if kind == 'image':
        labels = raw.get('aspectLabels') if isinstance(raw.get('aspectLabels'), dict) else {}
        quality = []
        for item in (raw.get('qualityOptions') if isinstance(raw.get('qualityOptions'), list) else []):
            option = normalize_spec_option(item)
            if option and not any(option['value'] == seen['value'] for seen in quality):
                quality.append(option)
        candidates = [
            _spec_list_row('aspectRatio', raw.get('aspectRatios'), labels, 'image'),
            _spec_list_row('resolution', raw.get('resTiers'), {}, 'image'),
            _spec_list_row('count', raw.get('counts'), {}, 'image'),
            {'key': 'quality', 'label': SPEC_SEMANTIC_LABELS['image']['quality'],
             'field': SPEC_SEMANTIC_FIELDS['image']['quality'], 'options': quality,
             'default': quality[0]['value'] if quality else None} if quality else None,
        ]
    else:
        labels = raw.get('ratioLabels') if isinstance(raw.get('ratioLabels'), dict) else {}
        candidates = [
            _spec_list_row('aspectRatio', raw.get('ratios'), labels, 'video'),
            _spec_list_row('resolution', raw.get('resolutions'), {}, 'video'),
            _spec_list_row('count', raw.get('counts'), {}, 'video'),
        ]
    return [row for row in candidates if row]


def normalize_spec_model_map(raw, kind):
    """一类规格归一化成 `{模型名: [行]}`。旧版全局结构 → 落到 `'*'` 兜底。"""
    out = {}
    if not isinstance(raw, dict):
        return out
    if any(key in raw for key in SPEC_LEGACY_KEYS.get(kind, ())):
        rows = legacy_spec_rows(raw, kind)
        if rows:
            out[SPEC_WILDCARD] = rows
        return out
    for model, rows in raw.items():
        name = _spec_text(model, 80)
        if not name:
            continue
        cleaned = []
        for item in (rows if isinstance(rows, list) else []):
            row = normalize_spec_row(item)
            if not row:
                continue
            # ★ 「生成数量」行的取值域在**两道门**都要夹（迁移一道、后台录入一道），
            #   否则管理员在面板里填 99 就等于把旧版 `int_list(1,16)` 的保护拆掉了。
            if str(row.get('key') or '') == 'count':
                row['options'] = [option for option in row['options']
                                  if _spec_option_allowed('count', option['value'])]
                if row['options']:
                    if not any(option['value'] == row['default'] for option in row['options']):
                        row['default'] = row['options'][0]['value']
                else:
                    row['default'] = None
            cleaned.append(row)
        out[name] = cleaned
    return out


def resolve_spec_rows(specs, kind, *names):
    """按模型取登记行：依次试 `names`（上游模型名 → 展示名），最后落 `'*'` 兜底。

    返回 `None` = 这类规格整块没登记（调用方保持老行为）；返回 `[]` = 登记过但空表（如实为空）。
    """
    table = (specs or {}).get(kind) if isinstance(specs, dict) else None
    if not isinstance(table, dict) or not table:
        return None
    for name in names:
        text = str(name or '').strip()
        if text and text in table:
            return table[text]
    return table.get(SPEC_WILDCARD)


def spec_rows_for_entry(entry, kind):
    """当前模型在登记表里的行（`None` = 没登记 → 调用方保持升级前的行为）。

    ★ 为什么要这个壳：调用点不该各自 `read_model_specs()` + 自己拼「上游模型名 / 展示名」的顺序 ——
      顺序写错就会出现「后台明明登记了、画布却不认」（本项目踩过这类静默不匹配）。
    """
    if not isinstance(entry, dict):
        return None
    return resolve_spec_rows(read_model_specs(), kind, entry.get('model'), entry.get('name'))


def spec_rows_registered_for_entry(entry, kind):
    """这个模型是不是**自己**在登记表里登记过（而不是落到 `'*'` 兜底行）。

    ★★★ 为什么必须与 `spec_rows_for_entry` 分开（r873 踩到）：
      两者语义不同，混用会**破坏零回归**。以「时长」为例：
        · 老模型（没登记）→ 期望继续发 `seconds` 兜底（升级前的行为一字不变）；
        · 新模型（登记了但没有 duration 行，如视频超分）→ 期望**不发**时长
          （时长由源视频决定，发一个它没声明过的键就是纪律①的参数错误）。
      而 `'*'` 兜底行**存在但通常没有 duration 行** —— 只看
      `spec_rows_for_entry() 里有没有 duration 行` 会把老模型误判成"新模型"，悄悄停发 `seconds`。
      实测踩到：未登记的 `some-model` 请求体里时长整段消失。
    """
    if not isinstance(entry, dict):
        return False
    table = read_model_specs().get(kind) if isinstance(read_model_specs(), dict) else None
    if not isinstance(table, dict) or not table:
        return False
    for name in (entry.get('model'), entry.get('name')):
        text = str(name or '').strip()
        if text and text in table:
            return True
    return False


def spec_semantic_field(entry, kind, semantic_key, fallback=''):
    """这个模型的某个**语义键**该用哪个上游字段名发。

    ★★★ 为什么必须看登记表而不是写死（r872）：
      绝大多数模型时长的字段名是 `duration`，但**即梦 3.5 Pro 叫 `audio_duration`**。
      协议层以前一律发 `seconds` / `duration` → 那个模型的时长永远发不上去。
      登记表的 `duration` 行里 `field` 记的就是上游真实字段名（抓上游 spec 时生成），
      所以这里以行为准；没登记 / 行里没写 `field` → 回落 `fallback`（老行为）。
    """
    for row in (spec_rows_for_entry(entry, kind) or []):
        if isinstance(row, dict) and str(row.get('key') or '').strip() == semantic_key:
            name = str(row.get('field') or '').strip()
            if name:
                return name
    return fallback


def spec_semantic_values(rows, semantic):
    """登记行 + 画布语义值 → `{行 key: 要发的值}`。

    · 语义键（比例/清晰度/画质/数量…）：值来自用户本次选择（`semantic`），没给就用行里的默认值；
    · 模型专有键（version / background …）：用行里登记的默认值 —— 这就是「后台按模型声明参数」
      的那一层，以前只能直接改 `ai-models.json` 的 `mediaParams`。
    """
    out = {}
    for row in (rows or []):
        if not isinstance(row, dict):
            continue
        key = str(row.get('key') or '').strip()
        if not key:
            continue
        value = semantic.get(key) if isinstance(semantic, dict) else None
        if value in (None, ''):
            value = row.get('default')
        if value in (None, ''):
            continue
        out[key] = value
    return out


def spec_field_candidates(row):
    """一行规格可能对应的上游字段名，按优先级排。

    ★ 登记表里的 `field` 是**首选**，不是铁律：平台自己声明的 schema 才是真源
      （纪律①「只发 schema 里声明过的键」）。而平台两种命名都有
      （`banana-2` 用 `aspectRatio`、`tt-image-2.5` 用 `aspect_ratio`），
      所以这里把蛇形 / 驼峰互转也作为候选一起给出去。
    """
    names = []
    for raw in (row.get('field'), row.get('key')):
        text = str(raw or '').strip()
        if text and text not in names:
            names.append(text)
    for name in list(names):
        snake = re.sub(r'(?<!^)(?=[A-Z])', '_', name).lower()
        camel = re.sub(r'_([a-z])', lambda match: match.group(1).upper(), name)
        for variant in (snake, camel):
            if variant and variant not in names:
                names.append(variant)
    return names


def normalize_model_specs(raw):
    """整份登记表归一化。**读写都过这一个入口**，别在别处再写一套。"""
    raw = raw if isinstance(raw, dict) else {}

    audio = {}
    audio_raw = raw.get('audio') if isinstance(raw.get('audio'), dict) else {}
    for model, rows in audio_raw.items():
        name = _spec_text(model, 80)
        if not name:
            continue
        cleaned = []
        for item in (rows if isinstance(rows, list) else []):
            row = normalize_spec_row(item)
            if row:
                cleaned.append(row)
        audio[name] = cleaned

    camera_raw = raw.get('camera') if isinstance(raw.get('camera'), dict) else {}
    camera = {}
    for group in CAMERA_GROUPS:
        items, seen = [], set()
        for item in (camera_raw.get(group) if isinstance(camera_raw.get(group), list) else []):
            cleaned = normalize_camera_item(item)
            if cleaned and cleaned['key'] not in seen:
                seen.add(cleaned['key'])
                items.append(cleaned)
        camera[group] = items

    # 图片 / 视频规格：**按模型**的行式表（见文件上方 SPEC_* 常量处的说明）。
    # 旧版「全局一套」的结构由 `normalize_spec_model_map` 自动转成 `'*'` 兜底行 —— 行为不突变。
    return {'version': 2, 'audio': audio,
            'video': normalize_spec_model_map(raw.get('video'), 'video'),
            'camera': camera,
            'image': normalize_spec_model_map(raw.get('image'), 'image')}


def read_model_specs():
    """读登记表。文件缺失 → `read_file` 用默认值建好；损坏 → 回落默认值（已备份 .corrupt）。"""
    value = read_file(MODEL_SPECS_FILE, DEFAULT_MODEL_SPECS)
    if not isinstance(value, dict):
        return normalize_model_specs(DEFAULT_MODEL_SPECS)
    return upstream_spec_overlay(normalize_model_specs(value))


def write_model_specs(specs):
    """写登记表。**按 kind 局部更新**由调用方先读后合并 —— 这里只负责整份落盘。"""
    write_file(MODEL_SPECS_FILE, normalize_model_specs(specs if isinstance(specs, dict) else {}))


# ★ 例外白名单（r860）：这几个参数**上游声明成 input/textarea**（自由文本），但它们在画布上
#   有专门控件（底栏「音色」），必须能被拉进登记表 —— 否则会出现
#   「上游明明声明了 voice_id，后台却拉不到、音色控件被判成不支持而藏起来」。
#   实测：`doubao-tts-2.0` 的 `voice_id` 是 input、`gem-3.1-tts` 的 `voice_id` 还是 **required**。
#   收进来的行**没有 options** —— 前端据此渲染成「自由输入」而不是选项按钮。
SPEC_FREETEXT_PARAMS = ('voice_id', 'voice', 'speaker_id', 'speaker', 'timbre', 'voice_name')
# ★ 提示词类参数**永不登记**：画布有自己的提示词输入框（且会走 collectGenerationPrompt 组装），
#   收进登记表只会多出一行没人用的空白框，还容易让用户以为要在那里写词。
SPEC_PROMPT_PARAMS = ('prompt', 'text', 'text_prompt', 'content', 'input_text')


def spec_row_is_free_text(row):
    """这一行是不是「自由文本」行（上游声明成 input/textarea，没有 options）。

    ★★ 判据只有这一处 —— 前端 / 组装 / 对账都从这里取，别各写一套。
      · 上游 input 型参数（音色 `voice_id`、超分的 `video_url`…）没有 options；
      · 前端据此渲染成**输入框**（`input/textarea`）而不是选项按钮；
      · `build_media_generate_params` 据此判断「原样收字符串」。
    """
    if not isinstance(row, dict):
        return False
    if row.get('options'):
        return False
    field = str(row.get('field') or '').strip().lower()
    if field in ('input', 'textarea'):
        return True
    # 兼容：没写 field 的行（老数据 / 手填行）—— 上游 input 型也没有 options。
    return not str(row.get('field') or '').strip()


# ★★★ 上游「带 options 的枚举型」参数 —— **必须当成 select 收**（2026-09-25 实测）。
#   踩过的坑：`upstream_spec_rows()` 以前只认 `type == 'select'`，于是上游用
#   `radio` / `switch` 声明的枚举被**整条丢掉**：
#     wan2.6-image.size(8档) / qwen-image.size(8档) / wan2.7-image.size(7档)+quality(2档) /
#     vidu-image-2.aspect_ratio(10档)+resolution(3档)+quality(3档) / banana-2.web_search(2档)
#   症状极具欺骗性：拉取「成功」（ok=true）却只回 2 行，看起来像「上游就给了这么多字段」，
#   实际是**我们自己的过滤器把它们扔了** → 登记表里比例/清晰度全无 → 画布回落到内置默认
#   → 用户点了比例卡片发不出去（假控件）。
#   ★ 判据放宽：**只要带 options 就是枚举**，与上游叫它 select / radio / switch 无关。
#     反过来 `type == 'select'` 但 options 为空的，仍然丢弃（那种是配置不全，收了没法渲染）。
SPEC_OPTION_TYPES = ('select', 'radio', 'switch')

# ★★★ 上游字段名 → **画布语义键** 的识别表（2026-09-25）。
#   为什么必须有它：画布上的「画面比例 / 清晰度 / 画质」控件只认语义键
#   （`SPEC_SEMANTIC_KEYS` = aspectRatio / resolution / quality / count…），
#   而上游各家字段名完全不统一，甚至**语义和名字是错位的**：
#     · `wan2.6-image` / `qwen-image` 的 `size` 里装的是**宽高比**（label 写着「宽高比」）；
#     · `doubao-seedream` 的 `size` 里装的才是**分辨率档位**（1K/2K），比例另走 `aspect_ratio`；
#     · `banana-*` 用 `imageSize` 装分辨率档位、`aspectRatio` 装比例；
#     · `kling-v3` / `gk-image-2.0` 用 `resolution` + `aspect_ratio`（最规整的那种）。
#   ★ 所以**不能只看字段名**：`size` 到底算比例还是清晰度，得看它的 options 长什么样。
#     判定顺序：先看字段名能否直接对上语义键；对不上再按 **选项值形态**推断。
#   ★ 只做「能确定」的映射：认不出来就保持上游原字段名（当模型专有参数发出去），不硬猜。
SPEC_FIELD_ALIASES = {
    'aspectratio': 'aspectRatio',
    'aspect_ratio': 'aspectRatio',
    'ratio': 'aspectRatio',
    'imageaspectratio': 'aspectRatio',
    'imageratio': 'aspectRatio',
    'resolutionsize': 'resolution',
    'imagesize': 'resolution',
    'size': 'resolution',        # ★ 兜底：见下面 _spec_infer_semantic_key 的形态判断（ratio 形态会改判成比例）
    'resolution': 'resolution',
    'quality': 'quality',
    'imagequality': 'quality',
    'count': 'count',
    'n': 'count',
    'numimages': 'count',
    'numberofimages': 'count',
}
# 比例形态：`16:9` / `1:1` / `9:16` …
_SPEC_RATIO_RE = re.compile(r'^\s*\d{1,3}\s*:\s*\d{1,3}\s*$')
# 分辨率档位形态：`1K` / `2k` / `4K` / `1080p` / `720P` …
_SPEC_TIER_RE = re.compile(r'^\s*\d{3,4}\s*[kKpP]\s*$|^\s*[1-8]\s*[kK]\s*$')


def _spec_infer_semantic_key(field, options):
    """按「字段名 + 选项值形态」推断语义键；认不出来返回空串（保持原字段名）。

    ★ 形态判断优先于字段名 —— 因为 `size` 这个名字在两个模型上装着两种东西：
      `wan2.6-image.size` 是 `16:9`（比例），`doubao-seedream.size` 是 `2K`（档位）。
    """
    name = str(field or '').strip().lower().replace('-', '').replace('_', '')
    values = [str(option.get('value')) for option in (options or []) if isinstance(option, dict)]
    ratio_hits = sum(1 for value in values if _SPEC_RATIO_RE.match(value))
    tier_hits = sum(1 for value in values if _SPEC_TIER_RE.match(value))
    total = len(values) or 1
    # ① 形态明确：过半是比例 → 比例；过半是档位 → 清晰度
    if ratio_hits and ratio_hits / total >= 0.5:
        return 'aspectRatio'
    if tier_hits and tier_hits / total >= 0.5:
        return 'resolution'
    # ② 形态说不清（自由值 / 混装）→ 退回字段名
    if name in ('aspect_ratio', 'aspectratio', 'ratio', 'imageaspectratio', 'imageratio'):
        return 'aspectRatio'
    if name in ('resolution', 'imagesize', 'size'):
        return 'resolution'
    if name in ('quality', 'imagequality'):
        return 'quality'
    if name in ('count', 'n', 'numimages', 'numberofimages'):
        return 'count'
    return ''


def upstream_spec_rows(payload):
    """把上游 `GET /v1/skills/models/{name}` 的 `params` 归一化成规格行。

    ★ 只收两类参数，其余一律不要：
      ① **带 options 的枚举**（`SPEC_OPTION_TYPES` = select / radio / switch）—— 渲染成选项按钮；
      ② **必传（required）的自由文本**参数 —— 渲染成输入框。
    ★★★ 为什么「必传」必须收（2026-09-25 补，实测 `video-enhance` 的 `video_url`）：
      以前只收 select，且自由文本只放 `SPEC_FREETEXT_PARAMS`（音色那几个）——
      于是**上游必传的 `video_url` 被整个丢掉**，登记表里连它的存在都看不见。
      后果不是"少一行 UI"，而是**用户拿不到任何提示**：面板看着完整、点生成 → 上游硬 400
      「缺少必传参数」，而这个参数在后台根本无处登记。所以
      **required + 自由文本 → 必收**（label 里会写清是必传）。
      ★ 非必传的自由文本（`prompt` / 备注这类）仍然不收 —— 画布有自己的提示词输入框，
        收进来只会多一行没人用的空白框。
      ★ 音色那几个例外（`SPEC_FREETEXT_PARAMS`）**不管必不必传都收**：它们在画布上有专门控件。
    ★ 默认值：上游**不给** `default` 字段，只在 label 里标「（推荐）」→ 优先取那一项，
      否则取第一项。实测 `suno-v4.5` 的 `mv` 标了「V4.5 最新（推荐）」，取它是对的。
    """
    params = payload.get('params') if isinstance(payload, dict) else None
    if not isinstance(params, list):
        return []
    rows = []
    seen_keys = set()
    for param in params:
        if not isinstance(param, dict):
            continue
        key = _spec_text(param.get('name'), 60)
        if not key:
            continue
        # ★ 提示词不收：画布有自己的输入框，收了只会多一行没人用的空白框（`prompt_extend` 之类保留）。
        if key.lower() in SPEC_PROMPT_PARAMS:
            continue
        kind = 'select' if param.get('options') else str(param.get('type') or '').strip().lower()
        required = bool(param.get('required'))
        audio_switch = payload.get('type') == 'video' and is_video_audio_switch(param)
        options = []
        if kind in SPEC_OPTION_TYPES:
            for item in (param.get('options') or []):
                option = normalize_spec_option(item)
                if option and not any(option['value'] == seen['value'] for seen in options):
                    options.append(option)
        else:
            # 自由文本：只有「必传」或「画布有专门控件」才收
            if not required and key.lower() not in SPEC_FREETEXT_PARAMS and not audio_switch:
                continue
        # 枚举型但没吐出任何选项 → 上游声明不全，收了也没法渲染，丢弃。
        # ★ 注意判据是「options 为空」而不是「kind != 'select'」—— radio/switch 同样在这条守卫下。
        if kind in SPEC_OPTION_TYPES and not options and not audio_switch:
            continue
        recommended = next((option['value'] for option in options if '推荐' in str(option.get('label') or '')), None)
        label = _spec_text(param.get('label'), 40) or key
        if not options and required:
            label = f'{label}（必传）'
        # ★★★ 语义键映射（2026-09-25）：上游字段名 → 画布语义键。
        #   画布的比例/清晰度控件只认语义键；上游却各叫各的（size / imageSize / aspect_ratio…），
        #   而且 `size` 在两家装的还是两种东西（比例 vs 档位）→ 按选项形态推断。
        #   · 认出来了 → `key` 换成语义键（控件就能接管），`field` 保留上游真名（提交时发这个）；
        #   · 没认出来 → 原样保留（当模型专有参数，仍会按行的 default 提交）。
        semantic_key = _spec_infer_semantic_key(key, options) if options else ''
        row_key = 'generateAudio' if audio_switch else semantic_key or key
        # ★ 同一个语义键只留**第一个**：上游偶有重复声明（如同时给 `size` 与 `aspect_ratio`），
        #   两行都映射到 aspectRatio 会让面板出现两个「画面比例」，改一个另一个还是旧的。
        if row_key in seen_keys:
            continue
        seen_keys.add(row_key)
        rows.append({'key': row_key, 'label': label,
                     # ★ 自由文本行必须自带 `field` —— 它就是「原样收字符串」的标记（见 spec_row_is_free_text）。
                     # ★ 枚举行也要显式写 `field`：语义键与上游字段名不同名时必须靠它转发。
                     'field': key if options or audio_switch else 'input',
                     'required': required,
                     'options': options,
                     'default': recommended if recommended is not None else (options[0]['value'] if options else None)})
    return rows


def prune_model_specs(drop=None, kind_map=None):
    """把**已不在模型表里**的登记行删掉，返回 `(清理掉的清单, 是否真的改了)`。

    ★★★ 生命周期同步（2026-09-25，用户需求）：后台把模型**停用或删除**后，
      「模型管理」里对应的规格配置要跟着走 —— 否则登记表会越积越多：
      删掉的模型还占着下拉里一项、换模型时还会命中一份永远不会生效的配置。
    ★ 停用或删除**都**清（用户原话：停用或者直接删除，配置也要一起删）。
      理由：停用的模型不会出现在画布的模型选择器里 → 它的登记行永远不会被命中，
      留着只会在后台下拉框里堆死项。重新启用时点一次「从上游拉取」就回来了（成本极低）。
    ★★ `'*'` 兜底行**永不清理** —— 它不属于任何模型，是"没登记的模型"的公共兜底
      （迁移前那套全局配置就落在那里）。摄像头库（`camera`）同样不参与。
    ★ 按**上游模型名**匹配（登记表的键就是上游名），同时兼容历史上误用展示名登记的情况。
    ★ 返回的清单形如 `['audio:suno-v4.5', 'image:banana-2']`，供接口回报给用户。
    """
    drop = drop if isinstance(drop, (list, set, tuple)) else []
    live = {}  # {上游模型名: set(展示名)}
    for item in drop:
        if not isinstance(item, dict):
            continue
        name = str(item.get('model') or '').strip()
        if not name:
            continue
        bucket = live.setdefault(name, set())
        display = str(item.get('name') or '').strip()
        if display:
            bucket.add(display)
    specs = read_model_specs()
    removed = []
    changed = False
    for kind in (kind_map or ('audio', 'image', 'video')):
        table = specs.get(kind)
        if not isinstance(table, dict):
            continue
        for subject in list(table.keys()):
            if subject == '*':
                continue
            if subject in live:
                continue
            # 上游名对不上，但登记时用的是展示名 → 也认（历史数据）
            if any(subject in names for names in live.values()):
                continue
            table.pop(subject, None)
            removed.append(f'{kind}:{subject}')
            changed = True
    if changed:
        write_model_specs(specs)
    return removed, changed


def find_model_for_spec_fetch(models, subject='', model_id=''):
    """在模型表里找「这次拉取该用哪一行」的凭据，返回 `(entry, error)`。

    ★★★ 为什么要这个函数（2026-09-25，用户反馈「从上游拉取失败」）：
      API Key **永不下发浏览器**（安全铁律），所以前端只能告诉我们「是哪个模型」，
      由服务端自己把 `baseUrl` / `apiKey` 找回来。而"怎么找"就是失败的高发点：

      · 老逻辑只认 `entry['model'] == 传入的模型名` 这一种键，且**大小写敏感、不认别名**。
        前端传的是**登记表的键**（用户可能填了展示名 `视频超分（按次）`、或大小写不一致的名称），
        一旦不严格相等 → 回查失败 → 直接抛「缺少接口地址或 API Key」。
        用户看到的就是"拉取失败"，但其实是**本地回查没命中**，跟上游一点关系都没有。
      · 点「新增模型」手输名字后立刻点拉取：那一行**还没保存**（不在模型表里），
        以前无条件要求带 key → 必然失败。现在支持显式带凭据（从面板当前编辑的供应商行取）。

    ★ 匹配顺序（从准到松，命中即止）：
      ① 显式 `modelId` —— 前端选中已启用模型时带的最强凭据；
      ② `model` / `name` 字段**精确**匹配（先区分大小写，再忽略大小写）；
      ③ 去掉「（按次）/（按 Token）」这类**计费后缀**后再比一次 —— 展示名带后缀是常态
         （`视频超分（按次）` 的真实上游名是 `video-enhance`）。
    ★ 只在**主供应商**（`ownerId` 空）与当前用户名下的模型里找 —— 与 `visible_ai_models` 同口径。
    """
    subject = str(subject or '').strip()
    model_id = str(model_id or '').strip()
    # ★ `models` 为空时回落到读盘（调用点大多不传）。★ 别把回落写成"总是读盘"——
    #   那会让传进来的池形同虚设，测试与调用点都无法注入（本函数踩过这个坑）。
    source = models if isinstance(models, (list, tuple)) and models else read_ai_models()
    pool = [m for m in source if isinstance(m, dict)]
    if not pool:
        return None, '本地还没有任何供应商模型，请先到「主供应商设置」接入并在「模型」列表里启用'

    def usable(entry):
        return entry and str(entry.get('baseUrl') or '').strip() and provider_has_credentials(entry)

    if model_id:
        for entry in pool:
            if str(entry.get('id') or '').strip() == model_id:
                if usable(entry):
                    return entry, ''
                return None, '该模型没有填接口地址或 API Key，请先到「主供应商设置」补全'

    if subject:
        def strip_billing(text):
            # 「视频超分（按次）」→「视频超分」；「GPT Image 2.5 · 官转（按 Token）」→「GPT Image 2.5 · 官转」
            return re.sub(r'[（(]\s*按(?:次|秒|Token)[^）)]*[）)]\s*$', '', str(text or '')).strip()

        wanted = {subject, subject.lower()}
        loose = {strip_billing(subject), strip_billing(subject).lower()}
        candidates = []
        for entry in pool:
            if not usable(entry):
                continue
            fields = (str(entry.get('model') or '').strip(), str(entry.get('name') or '').strip())
            if any(f in wanted for f in fields):
                return entry, ''
            if any(strip_billing(f) in loose for f in fields):
                candidates.append(entry)
        if candidates:
            return candidates[0], ''

    return None, (f'没找到「{subject}」对应的供应商行 —— 请确认「上游模型名」与'
                  f'「主供应商设置」里该模型的「模型标识」完全一致（含大小写）')


def fetch_upstream_specs(model_name, base_url, api_key, timeout=20, auth_mode=None):
    """去上游拉某个模型的参数表，返回 `(rows, meta, error)`。"""
    model_name = str(model_name or '').strip()
    base_url = str(base_url or '').strip().rstrip('/')
    api_key = str(api_key or '').strip()
    if not model_name:
        return [], {}, '缺少上游模型名'
    if not base_url or not provider_has_credentials({'apiKey':api_key,'authMode':auth_mode}):
        return [], {}, '缺少接口地址或 API Key'
    url = f'{base_url}/skills/models/{quote(model_name, safe="")}' if base_url.endswith('/v1') else f'{base_url}/v1/skills/models/{quote(model_name, safe="")}'
    status, payload, error = http_json_request(url, headers=auth_headers({'baseUrl':base_url,'authMode':auth_mode}, api_key), timeout=timeout)
    if error:
        return [], {}, f'HTTP {status}：{error}'
    if not isinstance(payload, dict):
        return [], {}, f'上游返回的不是 JSON 对象（HTTP {status}）'
    params = payload.get('params', [])
    if not isinstance(params, list):
        return [], {}, '上游参数表格式错误：params 必须为数组'
    rows = upstream_spec_rows(payload)
    meta = {'name': model_name,
            'displayName': _spec_text(payload.get('display_name'), 80),
            'description': _spec_text(payload.get('description'), 400),
            'inputHint': _spec_text(payload.get('input_hint'), 400),
            'totalParams': len(params)}
    return rows, meta, ''


# ★★★ 模型的两个作用域（r794，用户需求）：
#   · global —— 「主供应商设置」：`ownerId` 为空，**所有用户可见、可调用**，仅管理员可改；
#   · mine   —— 「供应商设置」：`ownerId` = 当前用户，**只有本人可见、可调用**，管理员 + VIP 可改。
#   ★ 存量条目没有 `ownerId` → 天然属于 global，行为与升级前一致（向后兼容）。
MODEL_SCOPES = ('global', 'mine')


def model_owner_of(item):
    return str((item or {}).get('ownerId') or '').strip()


def visible_ai_models(user_id):
    return [with_user_timeouts(m, LOCAL_ID) for m in read_ai_models()]


def scoped_ai_models(scope, user_id):
    return read_ai_models()


def write_scoped_ai_models(scope, user_id, items):
    write_ai_models([dict(item, ownerId='') for item in items])


# Connection records survive removal of the last model. They are never generation models.
AI_PROVIDERS_FILE = DATA_DIR / 'ai-providers.json'
BUILTIN_PROVIDER_ID = 'provider-builtin-zzzapi'
BUILTIN_PROVIDER_FIELDS = {
    'baseUrl': 'https://ai.zzzapi.xyz',
    'docsUrl': 'https://ai.zzzapi.xyz',
}
BUILTIN_PROVIDERS = {
    BUILTIN_PROVIDER_ID: {'provider': 'CanvasFlow · 文本', 'kind': 'text'},
    'provider-builtin-zzzapi-image': {'provider': 'CanvasFlow · 图片', 'kind': 'image'},
    'provider-builtin-zzzapi-video': {'provider': 'CanvasFlow · 视频', 'kind': 'video'},
    'provider-builtin-zzzapi-audio': {'provider': 'CanvasFlow · 音频', 'kind': 'audio'},
}
AI_PROVIDER_FIELDS = ('provider', 'baseUrl', 'protocol', 'authMode', 'apiKey',
    'docsUrl', 'logoUrl', 'textProtocol', 'imageTransport', 'submitPath', 'statusPath',
    'imageSubmitPath', 'imageEditPath', 'providerProfile', 'referenceInputModes',
    'fileUploadPath', 'fileUploadMediaKinds', 'imageTaskMode', 'imageStatusPath',
    'imageCancelPath', 'videoTaskMode', 'videoCancelPath', 'generationTimeouts')


def read_ai_providers():
    rows = read_file(AI_PROVIDERS_FILE, [])
    rows = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    builtin = []
    for provider_id, config in BUILTIN_PROVIDERS.items():
        saved = next((row for row in rows if row.get('id') == provider_id), {})
        builtin.append({'protocol': 'openai', 'authMode': 'bearer', **saved,
                        'id': provider_id, 'provider': config['provider'], **BUILTIN_PROVIDER_FIELDS})
    return builtin + [row for row in rows if row.get('id') not in BUILTIN_PROVIDERS]


def provider_identity(item):
    return tuple(str(item.get(key) or default).strip() for key, default in
                 (('provider', ''), ('baseUrl', ''), ('protocol', 'openai')))


def provider_record(incoming, existing=None):
    normalized = normalize_ai_model(incoming, existing)
    saved = {'id': (existing or {}).get('id') or 'provider-' + uuid.uuid4().hex[:12],
             **{key: normalized[key] for key in AI_PROVIDER_FIELDS if key in normalized}}
    if normalized.get('protectedApiKey'):
        saved['protectedApiKey'] = normalized['protectedApiKey']
    group = (existing or {}).get('providerGroup') or incoming.get('providerGroup')
    if group:
        if group != 'canvasflow':
            raise ValueError('无效的供应商分组')
        kind = incoming.get('configKind', (existing or {}).get('configKind', 'text'))
        if kind not in ('text', 'image', 'video', 'audio'):
            raise ValueError('无效的子配置类型')
        saved.update(providerGroup=group, configKind=kind, **BUILTIN_PROVIDER_FIELDS)
    return saved


def ai_provider_public(item):
    public = ai_model_public(item)
    config = BUILTIN_PROVIDERS.get(item.get('id'))
    return {'builtIn': config is not None, 'builtInKind': config['kind'] if config else '',
            'providerGroup': 'canvasflow' if config else item.get('providerGroup', ''),
            'configKind': config['kind'] if config else item.get('configKind', ''),
            **{key: public.get(key) for key in (*AI_PROVIDER_FIELDS, 'id', 'apiKeySet', 'apiKeyHint')
               if key != 'apiKey'}}


def remember_ai_provider(model):
    """Called under LOCK before deleting a model; retain a nonempty saved credential."""
    rows = read_ai_providers()
    existing = next((row for row in rows if provider_identity(row) == provider_identity(model)), None)
    if existing and (existing.get('id') in BUILTIN_PROVIDERS or existing.get('providerGroup') == 'canvasflow'):
        return
    saved = provider_record(model, existing)
    if existing and not saved.get('apiKey'):
        saved['apiKey'] = existing.get('apiKey') or ''
    write_file(AI_PROVIDERS_FILE, [saved if row is existing else row for row in rows]
               if existing else rows + [saved])


def ai_model_public(item):
    key = str(item.get('apiKey') or '')
    return {
        'id': item.get('id'), 'name': item.get('name'), 'provider': item.get('provider'),
        'type': item.get('type'), 'usages': model_usages(item),
        # 计费方式（按次 / 按 Token / 按秒）—— 画布与后台都要标出来，别让用户猜。
        'billing': item.get('billing') or infer_billing(item.get('model') or item.get('name')),
        # ★ r884：定价必须一起下发 —— 后台「模型定价」面板靠它回显，画布靠它标「本次大概多少钱」。
        'pricing': model_pricing(item),
        'modelParams': normalize_model_params(item.get('modelParams')),
        'baseUrl': item.get('baseUrl'), 'model': item.get('model'),
        'protocol': item.get('protocol') or 'openai', 'submitPath': item.get('submitPath') or '', 'statusPath': item.get('statusPath') or '',
        'imageTransport': item.get('imageTransport') or '', 'imageSubmitPath': item.get('imageSubmitPath') or '',
        'imageEditPath': item.get('imageEditPath') or '',
        'authMode': item.get('authMode') or 'bearer', 'docsUrl': item.get('docsUrl') or '',
        'textProtocol': item.get('textProtocol') or '', 'logoUrl': item.get('logoUrl') or '',
        'providerProfile': item.get('providerProfile') or '',
        'referenceInputModes': list(item.get('referenceInputModes') or []),
        'fileUploadPath': item.get('fileUploadPath') or '',
        'fileUploadMediaKinds': list(item.get('fileUploadMediaKinds') or []),
        'imageTaskMode': item.get('imageTaskMode') or '', 'imageStatusPath': item.get('imageStatusPath') or '',
        'imageCancelPath': item.get('imageCancelPath') or '',
        'videoTaskMode': item.get('videoTaskMode') or '', 'videoCancelPath': item.get('videoCancelPath') or '',
        'requestProfile': item.get('requestProfile') or '',
        # 独立生成超时（供应商级覆盖）：**字段不存在 = 开关关闭 = 走全局**。
        # ★ 这是第二处白名单（第一处是 normalize_ai_model）：只加 normalize 忘了这里，
        #   前端拿到的永远是 undefined → 开关打开后一刷新又变回关闭（本项目踩过的经典静默丢弃）。
        'generationTimeouts': dict(item['generationTimeouts']) if isinstance(item.get('generationTimeouts'), dict) and item['generationTimeouts'] else None,
        'enabled': bool(item.get('enabled')), 'apiKeySet': bool(key),
        'apiKeyHint': ('请在当前 Windows 账户重新填写密钥' if item.get('protectedApiKey')
                       else f'****{key[-4:]}' if len(key) >= 8 else ('已设置' if key else '')),
        # 作用域（r794）：前端据此在模型选择器里标「主供应商 / 我的」
        'ownerId': model_owner_of(item),
        'scope': 'mine' if model_owner_of(item) else 'global',
    }


def normalize_ai_model(incoming, existing=None):
    for field in ('id','type','billing','protocol','authMode','textProtocol','providerProfile',
                  'imageTaskMode','videoTaskMode','requestProfile'):
        if field in incoming and incoming[field] is not None and not isinstance(incoming[field], str):
            raise ValueError(field + ' 必须是文本')
    item = dict(existing or {})
    item['id'] = str(item.get('id') or incoming.get('id') or f'aimodel-{uuid.uuid4().hex[:10]}')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', item['id']):
        raise ValueError('模型 ID 只能包含字母、数字、下划线和短横线')
    item['name'] = str(incoming.get('name') or item.get('name') or '').strip()[:40]
    item['provider'] = str(incoming.get('provider') or item.get('provider') or '').strip()[:30]
    item['type'] = incoming.get('type') if incoming.get('type') in AI_MODEL_TYPES else item.get('type', 'i2t')
    # 用途集合：空 = 回落到单一 type；type 始终跟随「主用途」，让老逻辑继续可用。
    if 'usages' in incoming:
        # 显式传空 = 保持原样（用途不允许被清空），前端取消最后一个开关时也不会把记录打坏。
        usages = normalize_usages(incoming.get('usages'), '') or normalize_usages(item.get('usages'), item.get('type'))
    else:
        usages = normalize_usages(item.get('usages'), item.get('type'))
    item['usages'] = usages
    if usages and TYPE_TO_USAGE.get(item['type']) not in usages:
        item['type'] = USAGE_TO_TYPE[usages[0]]
    # ★★ 计费方式：加字段必须同步白名单，否则前端传上来会被**静默丢弃**（本项目踩过多次）。
    billing = incoming.get('billing') if 'billing' in incoming else item.get('billing')
    item['billing'] = billing if billing in BILLING_MODES else infer_billing(item.get('model') or item.get('name'))
    # ★★★ r884 定价：与 `billing` 同一条纪律 —— 加字段不同步这里，前端传上来的价格会被**静默丢弃**
    #   （表现：面板里填了、保存成功、一刷新全变 0）。`'pricing' in incoming` 判据保证
    #   只改别的字段（如启停）时不会把已有定价清掉。
    previous_pricing = normalize_model_pricing(item.get('pricing'))
    item['pricing'] = normalize_model_pricing(incoming.get('pricing') if 'pricing' in incoming else item.get('pricing'))
    # ★ 定价**真的变了**才盖时间戳 —— 前端不必自己造时间，也不会因为忘了传而显示空白。
    #   比较时排除 `updatedAt` 自身，否则每次保存都会判为「变化」（自指比较）。
    if any(item['pricing'][key] != previous_pricing[key] for key in MODEL_PRICING_FIELDS) \
            or item['pricing']['note'] != previous_pricing['note']:
        item['pricing']['updatedAt'] = auth_iso()
    item['protocol'] = incoming.get('protocol') if incoming.get('protocol') in {'openai', 'anthropic', 'dashscope', 'kling', 'openai-video'} else item.get('protocol', 'openai')
    item['submitPath'] = str(incoming.get('submitPath') or item.get('submitPath') or '').strip()[:200]
    item['statusPath'] = str(incoming.get('statusPath') or item.get('statusPath') or '').strip()[:200]
    # 图片传输合同：空 / auto 表示「按供应商身份自动推断」，见 resolve_image_transport()
    transport = incoming.get('imageTransport') if 'imageTransport' in incoming else item.get('imageTransport')
    item['imageTransport'] = '' if str(transport or '').strip() in ('', 'auto') else (normalize_image_transport(transport) or '')
    item['imageSubmitPath'] = str(incoming.get('imageSubmitPath') or item.get('imageSubmitPath') or '').strip()[:200]
    item['imageEditPath'] = str(incoming.get('imageEditPath') or item.get('imageEditPath') or '').strip()[:200]
    item['authMode'] = incoming.get('authMode') if incoming.get('authMode') in AUTH_MODES else item.get('authMode', 'bearer')
    # 文本协议：空 / auto 表示按默认（chat-completions）
    text_protocol = incoming.get('textProtocol') if 'textProtocol' in incoming else item.get('textProtocol')
    item['textProtocol'] = '' if str(text_protocol or '').strip() in ('', 'auto') else (
        text_protocol if text_protocol in TEXT_PROTOCOLS else '')
    item['docsUrl'] = str(incoming.get('docsUrl') or item.get('docsUrl') or '').strip()[:200]
    # 供应商 LOGO：前端已把用户选的图缩到 128px 再转 data URI，这里只做协议白名单 + 体积兜底。
    # 走内联而不是媒体库：媒体库有「孤儿回收」，LOGO 不被任何项目引用，会被 gc 当垃圾删掉。
    logo = incoming.get('logoUrl') if 'logoUrl' in incoming else item.get('logoUrl')
    logo = str(logo or '').strip()
    item['logoUrl'] = logo[:LOGO_MAX_CHARS] if re.match(r'^data:image/(png|jpeg|webp|gif);base64,[A-Za-z0-9+/=]+$', logo) else ''
    item['baseUrl'] = str(incoming.get('baseUrl') or item.get('baseUrl') or '').strip()[:200].rstrip('/')
    # ===== 供应商能力位（全部默认空 = 走老行为，零回归）=====
    profile = incoming.get('providerProfile') if 'providerProfile' in incoming else item.get('providerProfile')
    item['providerProfile'] = profile if profile in PROVIDER_PROFILES else ''
    modes = incoming.get('referenceInputModes') if 'referenceInputModes' in incoming else item.get('referenceInputModes')
    item['referenceInputModes'] = normalize_enum_list(modes, REFERENCE_MODE_ORDER)
    item['fileUploadPath'] = str(incoming.get('fileUploadPath') or item.get('fileUploadPath') or '').strip()[:200]
    kinds = incoming.get('fileUploadMediaKinds') if 'fileUploadMediaKinds' in incoming else item.get('fileUploadMediaKinds')
    item['fileUploadMediaKinds'] = normalize_enum_list(kinds, REFERENCE_KIND_ORDER)
    for field in ('imageTaskMode', 'videoTaskMode'):
        value = incoming.get(field) if field in incoming else item.get(field)
        item[field] = value if value in GENERATION_MODES else ''
    for field in ('imageStatusPath', 'imageCancelPath', 'videoCancelPath'):
        item[field] = str(incoming.get(field) or item.get(field) or '').strip()[:200]
    request_profile = incoming.get('requestProfile') if 'requestProfile' in incoming else item.get('requestProfile')
    item['requestProfile'] = request_profile if request_profile in REQUEST_PROFILES else ''
    item['modelParams'] = normalize_model_params(incoming.get('modelParams') if 'modelParams' in incoming else item.get('modelParams'))
    # 请求形态只有一个真相：模型级 requestProfile。参数能力弹窗「音频」段里的请求形态是同一字段的
    # 另一个入口 —— 这里双向同步，避免出现「卡片下拉显示 A、弹窗显示 B」的假象。
    audio_params = item['modelParams'].get('audio')
    if not isinstance(audio_params, dict):
        audio_params = {}
    if audio_params.get('requestProfile') and not incoming.get('requestProfile'):
        item['requestProfile'] = audio_params['requestProfile']
    audio_params['requestProfile'] = item.get('requestProfile') or ''
    item['modelParams']['audio'] = audio_params
    item['model'] = str(incoming.get('model') or item.get('model') or '').strip()[:80]
    # 独立生成超时（供应商级覆盖全局）：**字段缺失 = 开关关闭 = 无覆盖**，老记录一个字节不用迁移。
    # 只接受已知键、逐项夹紧到 TIMEOUT_LIMITS；一个合法键都没有时直接删掉整个字段，
    # 免得落一个空对象让「开关是开还是关」产生歧义（判据统一成「字段在不在」）。
    if 'generationTimeouts' in incoming or 'generationTimeouts' in item:
        raw_timeouts = incoming.get('generationTimeouts') if 'generationTimeouts' in incoming else item.get('generationTimeouts')
        cleaned = {}
        if isinstance(raw_timeouts, dict):
            for tkey, (low, high) in TIMEOUT_LIMITS.items():
                if tkey not in raw_timeouts:
                    continue
                try:
                    tvalue = int(raw_timeouts[tkey])
                except (TypeError, ValueError):
                    continue
                cleaned[tkey] = max(low, min(high, tvalue))
        if cleaned:
            item['generationTimeouts'] = cleaned
        else:
            item.pop('generationTimeouts', None)
    key = str(incoming.get('apiKey') or '').strip()
    if existing and (existing.get('apiKey') or existing.get('protectedApiKey')) and not key:
        validate_provider_access('admin', item['baseUrl'])
        if http_origin(item['baseUrl']) != http_origin(existing['baseUrl']):
            raise NetworkAccessError('更换接口主机后必须重新填写 API Key，不能把原密钥转发到其他主机',400)
    if key:
        if len(key) > 8192:
            raise ValueError('API Key 超过 8192 字符，请检查输入内容')
        item['apiKey'] = key
        item.pop('protectedApiKey', None)
    elif 'apiKey' not in item: item['apiKey'] = ''
    item['enabled'] = bool(incoming.get('enabled', item.get('enabled', False)))
    return item


def migrate_provider_credentials():
    if os.name != 'nt':
        return
    for path in (AI_MODELS_FILE, AI_PROVIDERS_FILE):
        if path.is_file():
            try:
                rows = json.loads(path.read_text(encoding='utf-8'))
            except (UnicodeError, json.JSONDecodeError):
                # The normal configuration reader reports a damaged file without
                # overwriting it or copying a potentially unprotected legacy key.
                continue
            if isinstance(rows, list) and any(isinstance(row, dict) and row.get('apiKey') for row in rows):
                write_file(path, rows)


migrate_provider_credentials()
if not AI_MODELS_FILE.exists(): write_ai_models(DEFAULT_AI_MODELS)


def merge_default_ai_models():
    """新版本预置的模型自动补进注册表；管理员删除过的预设记录在豁免名单里不再复活。"""
    stored = read_ai_models()
    known = {m.get('id') for m in stored}
    try:
        dismissed = json.loads((DATA_DIR / 'ai-models-dismissed.json').read_text(encoding='utf-8'))
    except (FileNotFoundError, json.JSONDecodeError):
        dismissed = []
    missing = [m for m in DEFAULT_AI_MODELS if m.get('id') not in known and m.get('id') not in dismissed]
    if missing: write_ai_models(stored + missing)


merge_default_ai_models()


# ===== 预设提示词（管理员统一管理）=====
# 画布内所有预设（斜杠预设 15 项 + 情绪调节）的提示词正文都归这里管：
#   · 只有管理员能拿到正文（GET 会按角色过滤）；
#   · 生成时由服务端按 presetScene 注入，前端不需要持有正文；
#   · 实际生效值 = server-data/preset-prompts.json（管理员改过的），缺项回落到本表。
# ★ 本表由 `_extract_preset_prompts.js` 从 app.js 的 SLASH_PRESETS / MOOD_ADJUST_PROMPT 提取生成，
#   两边必须逐字一致 —— 守卫测试 `_test_preset_prompt_defaults.py` 盯着这件事。
PRESET_PROMPT_DEFAULTS = {
    "storyboard_canvas_skill_new": {
        'title': "调度故事板",
        'desc': "生成带有运动轨迹等调度草图分镜",
        'placeholder': "描述一个 10-15 秒内能演完的小剧情片段。可补充角色、场景、道具、动作过程、走位、对白或参考图，系统会整理为 4-6 个中文调度分镜手绘版",
        'icon': "slashStoryboard",
        'prompt': "把这段剧情整理成 4-6 个连续的中文调度分镜手绘版，按时间顺序排成一条连贯的格子长图。\n每个分镜标注镜头机位与运动轨迹：用箭头画出摄影机或主体的运动方向，标出起止位置。\n保持角色外观、服装、场景与道具在所有格子间严格一致，只变化机位、景别与动作阶段。\n画风为白底黑线的手绘草图。所有格子、说明栏和留白均铺不透明白色纸底，文字和箭头用清晰的深色线条；不渲染色彩和光影。",
    },
    "storyboard_canvas_skill": {
        'title': "故事板",
        'desc': "生成完整剧情片段",
        'placeholder': "描述一个 10-15 秒内能演完的小剧情片段，系统会整理为 4-8 个连续分镜，内容过长时会自动提炼关键剧情。提供角色三视图、美术设定图及准确的需求描述，生成效果会更好。",
        'icon': "slashStoryboard",
        'prompt': "把这 10-15 秒的剧情拆成 4-8 个连续分镜，按时间顺序排成一张连贯的故事板长图。\n每个分镜给出景别与机位（远/全/中/近/特写、平/俯/仰），画面要能一眼看出前后镜头的衔接关系。\n保持角色外观、服装、场景、光源方向与色调在所有分镜间完全一致。\n按剧情节奏分配画面比重，关键情绪点给更大的画面或更强的构图对比。\n输出为带细边框的彩色故事板，每个分镜角落标注镜号。",
    },
    "continuous_storyboard_grid_25": {
        'title': "25宫格连贯分镜",
        'desc': "生成连续分镜长图",
        'placeholder': "点击生成，直接基于当前图像进行25宫格剧情推演；支持文生/参考图生成。",
        'icon': "storyboard25",
        'prompt': "基于当前图像推演后续剧情，输出一张 5×5 共 25 格的连贯分镜长图，按从左到右、从上到下的顺序阅读。\n25 格必须构成一段完整连续的叙事：有起承转合，最后一格收束到明确的结果。\n保持主角外观、服装、场景与美术风格在全部 25 格中严格一致，只推进动作、机位与景别。\n每格节奏均匀，避免连续多格画面雷同；关键转折格给更强的构图与更近的景别。",
    },
    "story_beat_grid_4": {
        'title': "剧情推演四宫格",
        'desc': "生成四格剧情推演",
        'placeholder': "点击生成，直接基于当前图像进行4宫格剧情推演；支持文生/参考图生成。",
        'icon': "storyBeat4",
        'prompt': "基于当前图像做 2×2 四宫格剧情推演，四格按「起 → 承 → 转 → 合」排列。\n第一格还原当前画面作为起点，后三格依次推进事件，第四格给出明确的结果或反转。\n保持主体、场景、光线与美术风格在四格间完全一致，只变化动作、机位与景别。\n四格要有清晰的情绪递进，不要四格都是同一个瞬间的不同角度。",
    },
    "frame_prediction_plus_3s": {
        'title': "画面推演 - 3秒后",
        'desc': "推演画面后续动作",
        'placeholder': "",
        'icon': "framePlus3s",
        'prompt': "基于当前画面推演 3 秒后的状态，严格遵循物理规律与动作惯性。\n保持主体外观、材质、服装、场景与光线方向完全不变，只让动作、姿态与位置向前推进。\n优先把用户指定的后续动作变成一眼可见的变化，例如主体位置、姿势或车灯状态变化。未指定动作时，依据画面里的动作线索延续正在发生的运动，静止物体保留原位。\n不要改变构图与机位，输出与当前画面同视角的同规格图像。",
    },
    "frame_prediction_minus_5s": {
        'title': "画面推演 - 5秒前",
        'desc': "还原画面前置状态",
        'placeholder': "基于物理逻辑，反推5秒前的动作起因。",
        'icon': "frameMinus5s",
        'prompt': "基于当前画面反推 5 秒前的状态，严格遵循物理规律与动作因果。\n保持主体外观、材质、服装、场景与光线方向完全不变，只把动作回退到它的起因阶段。\n按用户指定或参考图可见的动作，将主体回退到可见的起始位置或姿势。例如飞溅回到尚未溅起，位移回到尚未到达。保留与动作无关的静止物体。\n不要改变构图与机位，输出与当前画面同视角的同规格图像。",
    },
    "portrait_texture_adjustment": {
        'title': "人像质感调节",
        'desc': "降低 AI 感，优化人物质感与光影",
        'placeholder': "",
        'icon': "portrait",
        'prompt': "在完全不改变人物长相、身份与姿态的前提下，提升人脸与皮肤的真实质感。\n减弱 AI 生成常见的塑料感与过度磨皮：保留自然的毛孔、细小绒毛、皮肤纹理与浅层瑕疵。\n重塑体积感光照明暗过渡，让高光柔和收敛、阴影保留细节，避免死黑与死白。\n头发与胡须保持发丝分明的边缘，眼睛补上自然的高光与湿润感。\n输出为高清写实的人像特写，肤色自然、光影通透，整体不增删画面内容。",
    },
    "cinematic_lighting_correction": {
        'title': "电影级光影校正",
        'desc': "调整画面光影质感",
        'placeholder': "点击生成，直接对当前图像进行电影机光影矫正、景别视角；支持通过文本/参考图生成。",
        'icon': "cinematic",
        'prompt': "保持主体、构图与画面内容不变，只对当前图像做电影级的光影矫正。\n建立明确的单一主光方向，让亮部与暗部形成有层次的明暗过渡，暗部保留细节而非压死。\n补上环境光与轮廓光，让主体从背景中分离出来，增强空间纵深与体积感。\n统一色温与色调，向电影胶片的色彩倾向收拢，降低高饱和廉价感。\n输出为高动态范围、低噪点的成片级画面。",
    },
    "720_panoramic": {
        'title': "720全景",
        'desc': "生成全景场景图",
        'placeholder': "点击生成，直接将场景图像转为720全景图；支持文生/参考图生成。",
        'icon': "panoramic720",
        'prompt': "生成一张可贴到球面上的等距柱状全景图。参考图确定场景、主体、材质和光线，向四周补全同一空间。\n左边缘与右边缘是同一条经线，建筑轮廓、线条、材质和亮度在接缝处无缝衔接。上、下边缘对应球面两极。\n输出单幅严格 2:1 全景，无边框、文字或拼格，避免在环绕时重复出现同一主体。",
    },
    "multi_camera_grid_9": {
        'title': "多机位九宫格",
        'desc': "生成多视角机位图",
        'placeholder': "点击生成，直接基于当前图生成约9个不同的角度、景别视角；支持模型图像分辨率。",
        'icon': "grid9",
        'prompt': "基于当前图像，输出一张 3×3 九宫格的多机位视图，九格为同一主体与场景的九个不同视角。\n从左到右、从上到下依次为正面全景、左前斜视、右前斜视、左侧、右侧、背面、低机位、高机位俯视、近景。每格是同一时刻的新机位，方位或机位高度有明确区别。\n保持主体外观、服装、材质、场景与光照条件在九格间严格一致——只有观察角度在变。\n九格都必须出现同一个可辨认的主要人物或物体。远景也要把主体放在可辨认的位置，近景保留主体的识别特征。保持 3 行 3 列等大，不生成空格、纯环境或重复视角。",
    },
    "character_face_turnaround_3view": {
        'title': "角色脸部三视图",
        'desc': "基于一张参考图生成脸部细节三视图",
        'placeholder': "点击生成，直接基于当前图像生成带正面肖像特写的白底三视图；支持通过文本/参考图生成。",
        'icon': "charFace3view",
        'prompt': "基于当前图像生成角色脸部三视图，并附带一张正面肖像特写。\n三视图为正面、正侧面、背面，同一角色、同一光照、同一比例横向并排，高度对齐。\n正面肖像特写要放大脸部细节：五官结构、皮肤质感、发丝走向与眼神高光都要清晰可辨。\n严格保持角色的脸型、发型、发色、瞳色与配饰一致，不发生身份漂移。\n背景纯白，无投影、无道具、无多余元素，只保留角色本体。",
    },
    "character_setting_sheet": {
        'title': "角色设定图",
        'desc': "角色主视觉与设定拆解",
        'placeholder': "点击生成，直接基于当前图像生成完整的角色设定图；支持通过文本/参考图生成。",
        'icon': "person",
        'prompt': "基于当前图像生成一张完整的角色设定图，用于后续所有镜头的形象基准。\n版面包含：主视觉半身立绘、正面全身、背面全身，以及头部、服装、配饰的局部细节特写。\n标注角色的关键识别特征：发型与发色、瞳色、体型比例、服装结构与材质、随身道具。\n同一角色在全部视图与特写中必须完全一致，允许在其中标注色彩与材质说明。\n背景干净中性，不抢主体，便于直接作为美术设定的参考图。",
    },
    "character_turnaround_3view": {
        'title': "角色三视图",
        'desc': "正侧背视图与脸部特写",
        'placeholder': "点击生成，直接基于当前图像生成带正面肖像特写的白底三视图；支持通过文本/参考图生成。",
        'icon': "char3view",
        'prompt': "基于当前图像生成角色全身三视图：正面、正侧面、背面，横向并排、高度对齐、同一比例。\n三视图必须严格保持角色一致：身高体型、发型发色、五官、服装结构与材质、配饰位置全部吻合。\n另附一张正面脸部特写，交代五官细节与神态。\n人物为自然站姿、双臂自然下垂，不做夸张动作，方便测量比例。\n整张图从边缘到四幅视图之间均为均匀纯白底（#FFFFFF）。参考图的背景、环境光、地面和道具不带入设定稿；没有投影、色块或渐变。",
    },
    "scene_setting_sheet": {
        'title': "场景设定图",
        'desc': "角色主视觉与设定拆解",
        'placeholder': "点击生成，直接基于当前图像生成完整的角色设定图；支持通过文本/参考图生成。",
        'icon': "layers",
        'prompt': "基于当前图像生成一张完整的场景设定图，用于后续所有镜头的空间基准。\n版面包含：场景全景主视图，以及关键区域、建筑结构、地面与道具的局部细节特写。\n交代清晰的空间关系与光照条件：主光方向、光源性质（日光/夜灯/火光）、时段氛围与色温倾向。\n标注材质与环境细节：建筑用料、植被、地貌、天气与空气感（雾气、尘埃、湿度）。\n同一空间在全部视图与特写中保持一致，不要出现结构与陈设的矛盾。",
    },
    "product_setting_sheet": {
        'title': "产品设定图",
        'desc': "角色主视觉与设定拆解",
        'placeholder': "点击生成，直接基于当前图像生成完整的角色设定图；支持通过文本/参考图生成。",
        'icon': "product",
        'prompt': "基于当前图像生成一张完整的产品设定图，用于后续所有镜头的产品一致性基准。\n版面包含：产品主视觉图，以及多个角度的整体视图（正面/侧面/背面/俯视）。\n补上关键细节特写：材质肌理、表面工艺、接口和结构接缝。只保留参考产品上能确认的标识、文字或包装，不添加新品牌和型号。\n交代材质与工艺信息：金属/塑料/玻璃/织物等材质属性，以及表面处理（磨砂、镜面、拉丝）。\n产品外观、配色与比例在所有视图与特写中必须完全一致。参考图没有给定实测尺寸时，不填写具体测量数值，只保留相对比例。\n默认使用均匀的纯白背景（#FFFFFF），沿画布四边和视图之间均保持白色，不继承参考图的场景或环境光。使用干净的影棚布光凸显产品形体；用户明确另选背景时按其要求。",
    },
    "outpaint": {
        'title': "扩图",
        'desc': "确认扩图时，【扩图范围】会替换为实际方向和像素，例如左侧300像素、上侧100像素。",
        'placeholder': "",
        'icon': "outpaint",
        'prompt': "扩图：只补全原图外的白色延展区（【扩图范围】）。保持原图内容、主体大小和位置不变，自然延续场景透视、光线、色彩与纹理，消除接缝，不要复制主体或保留白边。",
    },
    "mood_adjustment": {
        'title': "情绪调节",
        'desc': "截取人脸 / 角色后打开表情编辑器，调整人物情绪",
        'placeholder': "",
        'icon': "emotion",
        'prompt': "以参考图一（原图）为主参考图，保持人物长相、发型、发色、服装、配饰、姿态、构图、景别、背景与光线方向完全不变。\n只把人物的表情与情绪表达设置成提示词中指定的情绪，让神态自然贴合，面部肌肉、眉眼与口型的变化符合真实解剖与情绪逻辑。\n不要替换人物、不要改变年龄与性别特征、不要调整机位与景别、不要增删画面中的任何元素。\n输出与参考图同视角、同规格的高清图像。",
    },
    # ===== 脚本节点「智能合成」用的两段改写指令（r783）=====
    # ★ 正文里用 `【字段名】` 做占位，服务端在 `render_preset_template()` 里替换成这一镜的实际值。
    #   占位名必须和前端 `PROMPT_FIELD_TOKENS` / `SCRIPT_PROMPT_FIELDS` 保持一致。
    # ★ 为什么模板放服务端而不是前端：预设提示词正文按设计**只下发给管理员**
    #   （`preset_prompts_for_role()` 会给非管理员剥掉 prompt），普通用户合成时拿不到正文，
    #   所以只能由服务端注入。
    "script_prompt_image": {
        'title': "脚本节点 · 分镜提示词",
        'desc': "「合成提示词」里生成分镜提示词（用于生图）的那段改写指令",
        'placeholder': "把下面这一镜的分镜信息，改写成一段可直接用于 AI 生成图片的画面提示词",
        'icon': "slashStoryboard",
        'prompt': "你是影视分镜师。下面是这一镜的分镜信息，请改写为一段可直接用于 AI 生成图片的画面提示词。\n\n【时长】\n【画面描述】\n【景别】\n【光影构图】\n【对白旁白】\n【音效】\n\n硬性要求：\n1. 只使用上面给出的信息，不得添加任何未提及的情绪、故事、人物关系或心理活动；\n2. 输出一段话，用逗号连接，不要分号分句、不要换行、不要小标题、不要编号、不要解释；\n3. 上面每一项字段都要落到文字里，尤其是时长（写成「5 秒」这种）、景别、光影与运镜，一项都不能丢；\n4. 形如「@角色名」的引用要写成角色名本身（去掉 @ 符号）—— @ 只是画布里的引用语法，不能进最终提示词；\n5. 按「主体与动作 → 景别与构图 → 光影氛围 → 画面质感」的顺序组织；\n6. 结尾用一句画质描述收尾（例如「高清细腻画质」）；\n7. 全段 60–120 字，信息要铺开写，不要压缩成短句，也不要重复同一个意思；\n参考下面这段的信息密度与句式（只学写法，内容一律以本次分镜信息为准，绝对不要照抄）：\n主体在逆光氛围中缓慢向前走动，近景构图，逆光勾勒出柔和轮廓光，画面温暖朦胧，电影级光影质感，镜头缓慢拉远，高清细腻画质。",
    },
    "script_prompt_video": {
        'title': "脚本节点 · 视频运动提示词",
        'desc': "「合成提示词」里生成视频运动提示词（用于生视频）的那段改写指令",
        'placeholder': "把下面这一镜的分镜信息，改写成一段可直接用于 AI 生成视频的镜头运动提示词",
        'icon': "cinematic",
        'prompt': "你是影视分镜师。下面是这一镜的分镜信息，请改写为一段可直接用于 AI 生成视频的镜头运动提示词。\n\n【时长】\n【画面描述】\n【景别】\n【光影构图】\n【对白旁白】\n【音效】\n\n硬性要求：\n1. 只使用上面给出的信息，不得添加任何未提及的情绪、故事、人物关系或心理活动；\n2. 输出一段话，用逗号连接，不要分号分句、不要换行、不要小标题、不要编号、不要解释；\n3. 上面每一项字段都要落到文字里，尤其是时长（写成「5 秒」这种）、景别、光影与运镜，一项都不能丢；\n4. 形如「@角色名」的引用要写成角色名本身（去掉 @ 符号）—— @ 只是画布里的引用语法，不能进最终提示词；\n5. 重点写清楚镜头怎么动：起幅、运动方式与节奏、落幅，以及主体的动作；\n6. 结尾用一句画质描述收尾（例如「高清细腻画质」）；\n7. 全段 60–120 字，信息要铺开写，不要压缩成短句，也不要重复同一个意思；\n参考下面这段的信息密度与句式（只学写法，内容一律以本次分镜信息为准，绝对不要照抄）：\n镜头以缓慢平滑的节奏向后拉远，展现主体逆光剪影与轮廓，持续 5 秒后落幅于近景全身，捕捉其向前行走的动态，高清细腻画质。",
    },
}

# 脚本节点「智能合成」模板里的占位名（与前端 PROMPT_FIELD_TOKENS 一一对应）
SCRIPT_PROMPT_FIELDS = ('时长', '画面描述', '景别', '光影构图', '对白旁白', '音效')


def render_preset_template(template, fields):
    """把模板里的 `【字段名】` 占位替换成这一镜的实际值。

    ★ 只替换**已知的 6 个字段名** —— 模板里可能还有别的方括号内容（比如示例文案），
      无条件替换会把它们也吃掉。
    """
    text = str(template or '')
    values = fields if isinstance(fields, dict) else {}
    for name in SCRIPT_PROMPT_FIELDS:
        token = '【' + name + '】'
        if token in text:
            text = text.replace(token, str(values.get(name) or '').strip())
    return text

# ===== 角色库的「全局角色」（管理员维护的那一份）=====
# ★★ 角色库的**增 / 改 / 删全部按角色分层**（用户明确要求）：
#   · **管理员**：新增 → 所有人可见；编辑 → 所有人看到新内容；删除 → 所有人都看不到。
#   · **普通用户 / VIP**：新增 / 编辑 / 删除**都只影响自己**，别人的角色库不受任何影响。
#   所以这里只存**管理员**那一份，字段分三块：
#     · `deleted`   —— 被管理员全局删掉的预置角色 id；
#     · `overrides` —— 被管理员改过的预置角色（id → 角色对象，覆盖内置默认值）；
#     · `custom`    —— 管理员**新增**的角色（全局可见，别人也能用）。
#   普通用户的任何写操作都不会进这个文件（前端只写自己的 localStorage）。
PRESET_ROLES_FILE = DATA_DIR / 'preset-roles.json'


ROLE_MEDIA_IMAGE = re.compile(r'/media/media-[0-9a-f]{32}\.(?:png|jpe?g|webp|gif|bmp|heic|tiff)')
ROLE_CUSTOM_MARK = 'features.marks.customImage'
ROLE_MARK_ITEMS = 'features.marks.items'
ROLE_MARK_GEOMETRY = {'x': (0, 100), 'y': (0, 100), 'size': (3, 80), 'turn': (-180, 180)}
ROLE_MARK_FIELDS = {'id', 'preset', 'src', 'view', *ROLE_MARK_GEOMETRY}


def role_mark_items(encoded):
    if not isinstance(encoded, str):
        return None
    try:
        items = json.loads(encoded)
    except (ValueError, RecursionError):
        return None
    if not isinstance(items, list):
        return None
    ids = set()
    for item in items:
        if not isinstance(item, dict) or item.keys() - ROLE_MARK_FIELDS:
            return None
        item_id = item.get('id')
        if not isinstance(item_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', item_id) or item_id in ids:
            return None
        ids.add(item_id)
        preset = item.get('preset')
        if not isinstance(preset, str) or not preset.strip() or len(preset) > 100:
            return None
        src = item.get('src')
        if preset == '自定义' or src:
            if preset != '自定义' or not isinstance(src, str) or not ROLE_MEDIA_IMAGE.fullmatch(src):
                return None
        if item.get('view', 'half') not in ('half', 'full'):
            return None
        for key, (low, high) in ROLE_MARK_GEOMETRY.items():
            number = item.get(key)
            if type(number) not in (int, float) or not low <= number <= high:
                return None
    return items


def canonical_preset_role_id(value):
    # Match the original reserved namespace without changing custom role identifiers.
    prefix, sep, code = value.partition('-')
    if sep and len(prefix) == 5 and len(code) == 3 and code.isascii() and code.isdigit():
        if hashlib.sha256(prefix.encode('utf8')).hexdigest() == '88952307729a6d15e615c57ad099aa2b2282fead46c765f39cbf38ab1d459ec6':
            return 'preset-' + code
    return value


def role_source_image(value):
    if not isinstance(value, str):
        return ''
    if ROLE_MEDIA_IMAGE.fullmatch(value):
        return value
    bundled = re.fullmatch(r'/?(?:role-library|_[a-z0-9-]+_roles)/web/(\d{3}-[1-4]\.jpg)', value)
    return 'role-library/web/' + bundled[1] if bundled else ''


def _clean_role(item):
    """把前端传来的角色对象收敛成服务端认可的形状（字段白名单 + 长度夹紧）。"""
    if not isinstance(item, dict):
        return None
    role_id = canonical_preset_role_id(str(item.get('id') or '').strip()[:80])
    name = str(item.get('name') or '').strip()[:40]
    if not role_id or not name:
        return None
    images = item.get('images')
    tags = item.get('tags') if isinstance(item.get('tags'), list) else []
    role = {
        'id': role_id,
        'name': name,
        'value': str(item.get('value') or item.get('prompt') or '').strip(),
        'tags': [str(tag).strip()[:20] for tag in tags if str(tag or '').strip()][:8],
        'images': [img if isinstance(img, str) else '' for img in (images if isinstance(images, list) else [])[:4]],
    }
    styling = item.get('styling')
    if isinstance(styling, dict) and styling.get('version') == 1:
        controls = {}
        for key, value in (styling['controls'] if isinstance(styling.get('controls'), dict) else {}).items():
            if not re.fullmatch(r'[A-Za-z0-9_.-]{1,120}', key):
                continue
            if type(value) in (str, bool):
                controls[key] = value
            elif type(value) in (int, float):
                controls[key] = max(-100, min(100, value))
        role['styling'] = {'version': 1, 'controls': controls, 'prompt': str(styling.get('prompt') or '')}
        batch_id = styling.get('derivativeBatchId')
        if isinstance(batch_id, str) and re.fullmatch(r'[a-f0-9-]{36}', batch_id):
            role['styling']['derivativeBatchId'] = batch_id
        model_id = styling.get('renderModelId')
        if isinstance(model_id, str) and 0 < len(model_id) <= 200:
            role['styling']['renderModelId'] = model_id
        basis = styling.get('renderBasisKey')
        if isinstance(basis, str) and re.fullmatch(r'[0-9a-f]{32}', basis):
            role['styling']['renderBasisKey'] = basis
        models = styling.get('renderSlotModels')
        if isinstance(models, list) and len(models) == 4 and all(isinstance(m, str) and len(m) <= 200 for m in models):
            role['styling']['renderSlotModels'] = list(models)
        ready = styling.get('renderReadySlots')
        if isinstance(ready, list):
            role['styling']['renderReadySlots'] = [i for i, image in enumerate(role['images'])
                                                   if image and any(type(slot) is int and slot == i for slot in ready)]
        if ROLE_MARK_ITEMS in controls and role_mark_items(controls[ROLE_MARK_ITEMS]) is None:
            controls.pop(ROLE_MARK_ITEMS)
        if ROLE_CUSTOM_MARK in controls:
            mark = controls[ROLE_CUSTOM_MARK]
            if not isinstance(mark, str) or not ROLE_MEDIA_IMAGE.fullmatch(mark):
                controls.pop(ROLE_CUSTOM_MARK)
        if isinstance(styling.get('sourceImages'), list):
            source_images = [role_source_image(url) for url in styling['sourceImages'][:4]]
            role['styling']['sourceImages'] = (source_images + [''] * 4)[:4]
            flags = styling.get('renderedSlots')
            slots = [i for i, image in enumerate(role['images']) if image and isinstance(flags, list)
                     and any(type(slot) is int and slot == i for slot in flags)]
            role['styling']['renderedSlots'] = slots
            role['styling']['halfPreviewOnly'] = styling.get('halfPreviewOnly') is True and 1 in slots
            half = role_source_image(styling.get('halfPreviewUrl'))
            if half:
                role['styling']['halfPreviewUrl'] = half
                role['styling']['halfPreviewModel'] = str(styling.get('halfPreviewModel') or '')[:200]
        outfit = styling.get('outfitUrl')
        if 'outfitUrls' in styling:
            urls = styling['outfitUrls']
            urls = list(dict.fromkeys(u for u in urls if isinstance(u, str) and ROLE_MEDIA_IMAGE.fullmatch(u))) if isinstance(urls, list) else []
            role['styling']['outfitUrls'] = urls
            outfit = urls[0] if urls else ''
        if isinstance(outfit, str) and ROLE_MEDIA_IMAGE.fullmatch(outfit):
            role['styling']['outfitUrl'] = outfit
    return role


def read_preset_roles():
    """读取管理员维护的全局角色（删除列表 / 预置覆盖 / 新增角色）。"""
    stored = read_file(PRESET_ROLES_FILE, {})
    if not isinstance(stored, dict):
        stored = {}
    deleted = stored.get('deleted')
    ids = [canonical_preset_role_id(str(item).strip()[:80]) for item in deleted if str(item or '').strip()][:500] if isinstance(deleted, list) else []
    overrides = {}
    raw_overrides = stored.get('overrides')
    if isinstance(raw_overrides, dict):
        for key, value in list(raw_overrides.items())[:500]:
            cleaned = _clean_role(value)
            if cleaned:
                overrides[canonical_preset_role_id(str(key)[:80])] = cleaned
    custom = []
    raw_custom = stored.get('custom')
    if isinstance(raw_custom, list):
        for value in raw_custom[:200]:
            cleaned = _clean_role(value)
            if cleaned:
                custom.append(cleaned)
    return {'deleted': ids, 'overrides': overrides, 'custom': custom}


def write_preset_roles(payload):
    """管理员保存全局角色（整表覆盖）。"""
    payload = payload if isinstance(payload, dict) else {}
    deleted = payload.get('deleted')
    ids = [canonical_preset_role_id(str(item).strip()[:80]) for item in deleted if str(item or '').strip()][:500] if isinstance(deleted, list) else []
    overrides = {}
    raw_overrides = payload.get('overrides')
    if isinstance(raw_overrides, dict):
        for key, value in list(raw_overrides.items())[:500]:
            cleaned = _clean_role(value)
            if cleaned:
                overrides[canonical_preset_role_id(str(key)[:80])] = cleaned
    custom = []
    raw_custom = payload.get('custom')
    if isinstance(raw_custom, list):
        for value in raw_custom[:200]:
            cleaned = _clean_role(value)
            if cleaned:
                custom.append(cleaned)
    result = {'deleted': ids, 'overrides': overrides, 'custom': custom}
    write_file(PRESET_ROLES_FILE, {'version': 2, 'updatedAt': auth_iso(), **result})
    return result


# ===== 角色库的双作用域（r796）=====
# 与「模型注册表」（r794）同一套思路，但这里的两个作用域是**产品语义**：
#   global = **官方角色库** —— 所有账号都看得到，只有管理员能改；
#   mine   = **我的角色库** —— 该账号自己那份（自建角色 + 对官方卡的私有改动），别人看不到。
# 存储形状（preset-roles.json）：
#   { version:3, deleted:[], overrides:{}, custom:[],
#     users: { '<userId>': {deleted:[], overrides:{}, custom:{}} } }
# ★ 向后兼容：老文件没有 `users` → 天然「谁都没有私有那份」，不用迁移。
ROLE_SCOPES = ('global', 'mine')


def read_preset_roles_raw():
    stored = read_file(PRESET_ROLES_FILE, {})
    if not isinstance(stored, dict):
        stored = {}
    if not isinstance(stored.get('users'), dict):
        stored = {**stored, 'users': {}}
    return stored


def _clean_role_bucket(raw):
    """把 `{deleted, overrides, custom}` 三件套收敛成服务端认可的形状。"""
    raw = raw if isinstance(raw, dict) else {}
    deleted = raw.get('deleted')
    ids = [canonical_preset_role_id(str(item).strip()[:80]) for item in deleted if str(item or '').strip()][:500] if isinstance(deleted, list) else []
    overrides = {}
    raw_overrides = raw.get('overrides')
    if isinstance(raw_overrides, dict):
        for key, value in list(raw_overrides.items())[:500]:
            cleaned = _clean_role(value)
            if cleaned:
                overrides[canonical_preset_role_id(str(key)[:80])] = cleaned
    custom = []
    raw_custom = raw.get('custom')
    if isinstance(raw_custom, list):
        for value in raw_custom[:200]:
            cleaned = _clean_role(value)
            if cleaned:
                custom.append(cleaned)
    return {'deleted': ids, 'overrides': overrides, 'custom': custom}


def role_revision(value):
    serialized = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(serialized).hexdigest()


def role_bucket_versions(bucket):
    revisions = {item['id']: role_revision(item) for item in bucket['custom']}
    revisions.update({key: role_revision(item) for key, item in bucket['overrides'].items()})
    revisions.update({key: 'deleted' for key in bucket['deleted']})
    return {**bucket, 'recordRevisions': revisions, 'revision': role_revision(bucket)}


def scoped_preset_roles(scope, user_id):
    """取某个作用域那一批（**不合并**）。"""
    stored = read_preset_roles_raw()
    if scope == 'mine':
        if not user_id:
            return {'deleted': [], 'overrides': {}, 'custom': []}
        return _clean_role_bucket((stored.get('users') or {}).get(user_id))
    return _clean_role_bucket(stored)


def write_scoped_preset_roles(scope, user_id, payload, *, derivative=None):
    """**只替换该作用域那一批** —— 别的用户 / 全局那份原样保留（私有隔离的命门）。"""
    bucket = _clean_role_bucket(payload)
    stored = read_preset_roles_raw()
    if derivative:
        stored.setdefault('derivativeBatches', {})[derivative['id']] = derivative
    if scope == 'mine':
        if not user_id:
            raise ValueError('missing user')
        users = dict(stored.get('users') or {})
        users[str(user_id)] = bucket
        stored = {**stored, 'users': users}
    else:
        stored = {**stored, **bucket}
    stored['version'] = 3
    stored['updatedAt'] = auth_iso()
    write_file(PRESET_ROLES_FILE, stored)
    return bucket


def visible_preset_roles(user_id):
    """下发给某个账号的**合并视图**：全局那份 + 他自己的私有那份（私有优先）。

    `deleted` 取并集；`overrides` 私有覆盖全局；`custom` 两边相加（再去掉被删的）。
    ★ 额外回一份 `mine` —— 前端要靠它区分「我的角色库」的卡（以及配额只算这一份）。
    """
    global_bucket = scoped_preset_roles('global', '')
    mine = scoped_preset_roles('mine', user_id)
    deleted = list(dict.fromkeys([*global_bucket['deleted'], *mine['deleted']]))
    gone = set(deleted)
    overrides = {**global_bucket['overrides'], **mine['overrides']}
    custom = [item for item in [*global_bucket['custom'], *mine['custom']] if str(item.get('id') or '') not in gone]
    # `global` 单独回一份：前端要拿它当"官方原版"的基线，判断某张预置卡到底有没有被我改过
    # （不这么做，非管理员保存一次就会把 24 张预置卡全部冻结成自己的旧副本）。
    return {'deleted': deleted, 'overrides': overrides, 'custom': custom, 'mine': role_bucket_versions(mine), 'global': role_bucket_versions(global_bucket), 'imageLineageVersion': 5}


def derivative_view(batch):
    result = {k: batch[k] for k in ('id', 'roleId', 'status', 'initialRevision', 'revision')}
    result['items'] = [{k: row[k] for k in ('slot', 'status', 'jobId', 'imageUrl', 'error') if k in row}
                       for row in batch['items']]
    return result


class SharedRoleReferences(ValueError):
    def __init__(self, urls):
        super().__init__('请将公开参考图保存到自己的本地媒体库')
        self.urls = sorted(urls)


def prepare_role_derivatives(request, owner, role, workspace, valid_workspaces):
    if not isinstance(request, dict) or not role or not role.get('styling'):
        raise ValueError('请选择需要生成资产的角色')
    batch_id = request.get('id')
    if not isinstance(batch_id, str) or not re.fullmatch(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', batch_id):
        raise ValueError('角色资产任务标识无效')
    project = request.get('projectId') or ''
    if project and not any(p.get('id') == project and p.get('ownerId') == owner
                           and in_workspace(p, workspace, valid_workspaces) for p in read_projects()):
        raise ValueError('角色资产所属项目不可用，请切换到正确的工作区')
    items = request.get('items')
    if not isinstance(items, list) or not 1 <= len(items) <= 3:
        raise ValueError('请选择一至三张角色资产图')
    slots, rows, shared = set(), [], set()
    for item in items:
        slot = item.get('slot') if isinstance(item, dict) else None
        if type(slot) is not int or slot not in (1, 2, 3) or slot in slots:
            raise ValueError('角色资产图位无效或重复')
        slots.add(slot)
        incoming = item.get('payload')
        if not isinstance(incoming, dict) or not isinstance(incoming.get('modelId'), str) or not incoming['modelId'].strip():
            raise ValueError('请选择资产生成模型')
        payload = {key: incoming[key] for key in ('prompt','modelId','size','quality','presetScene','modelOptions','imageSpec',
                                                   'referenceImages','referenceImage') if key in incoming}
        if 'modelOptions' not in payload and isinstance(incoming.get('generationSettings'), dict):
            payload['modelOptions'] = incoming['generationSettings'].get('modelOptions') or {}
        if len(json.dumps(payload, ensure_ascii=False)) > 256 * 1024:
            raise ValueError('角色资产请求过大，请先保存参考图')
        refs = payload.get('referenceImages', [])
        if not isinstance(refs, list):
            raise ValueError('角色参考图列表无效')
        for url in [*refs, *([payload['referenceImage']] if payload.get('referenceImage') else [])]:
            media = ACCOUNT_STORAGE.file_row(url[7:]) if isinstance(url, str) and ROLE_MEDIA_IMAGE.fullmatch(url) else None
            if (not media or not str(media.get('mime', '')).startswith('image/')
                    or not ACCOUNT_STORAGE.can_read(url[7:], owner)):
                raise ValueError('请先将角色参考图保存到自己的本地媒体库')
            if media['ownerId'] != owner:
                shared.add(url)
        payload['projectId'] = project
        rows.append({'slot':slot, 'status':'queued', 'payload':payload, 'modelId':payload['modelId']})
    if shared:
        raise SharedRoleReferences(shared)
    role['styling']['derivativeBatchId'] = batch_id
    rev = role_revision(role)
    return {'id':batch_id, 'owner':owner, 'workspace':workspace, 'roleId':role['id'],
            'status':'queued', 'items':rows, 'revision':rev, 'initialRevision':rev}


class RoleDerivativeWorker:
    """Keep the receipt and role in the same atomic file. Submit each paid job at most once."""
    def __init__(self):
        self.stop = threading.Event()
        self.thread = None

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join()

    def resume(self):
        with LOCK:
            if self.stop.is_set() or (self.thread and self.thread.is_alive()):
                return
            if any(b['status'] in ('queued','running') for b in read_preset_roles_raw().get('derivativeBatches', {}).values()):
                self.thread = threading.Thread(target=self.run, name='role-asset-queue', daemon=True)
                self.thread.start()

    def run(self):
        while not self.stop.is_set():
            with LOCK:
                batches = read_preset_roles_raw().get('derivativeBatches', {})
                active = [key for key, b in batches.items() if b['status'] in ('queued', 'running')]
                if not active:
                    self.thread = None
                    return
            for key in active:
                if self.stop.is_set():
                    return
                self.advance(key)
            self.stop.wait(2)

    @staticmethod
    def current(stored, key):
        batch = stored['derivativeBatches'][key]
        bucket = stored.get('users', {}).get(batch['owner'], {})
        role = next((r for r in bucket.get('custom', []) if r.get('id') == batch['roleId']), None)
        if not role or role_revision(role) != batch['revision'] or role['id'] in bucket.get('deleted', []):
            batch['status'] = 'superseded'
            for row in batch['items']:
                if row['status'] in ('queued', 'running'):
                    row['status'] = 'superseded'
                row.pop('payload', None)
            write_file(PRESET_ROLES_FILE, stored)
            return batch, None
        return batch, role

    def advance(self, key):
        with LOCK:
            stored = read_preset_roles_raw()
            batch, role = self.current(stored, key)
            if not role:
                return
            row = next(r for r in batch['items'] if r['status'] in ('queued', 'running'))
            submit = row['status'] == 'queued'
            if submit:
                if IMAGE_UPDATE_LEASE_UNTIL > time.monotonic():
                    return
                # Persist the local receipt before contacting the provider. After an ambiguous
                # crash, a missing job is reported for review instead of spending credits again.
                row.update(status='running', jobId='job-' + uuid.uuid4().hex)
                batch['status'] = 'running'
                write_file(PRESET_ROLES_FILE, stored)
            previous = index_jobs().get(row['jobId']) if not submit else None
        token = STORAGE_ACTOR.set(batch['owner'])
        try:
            if submit:
                job, failure = create_image_job({'id':batch['owner']}, row['payload'], batch['workspace'], job_id=row['jobId'])
                if failure:
                    raise ValueError(failure.get('message') or '提交角色资产任务失败')
            elif previous and previous.get('userId') == batch['owner']:
                if not previous.get('providerJobId') and previous.get('status') == 'running':
                    with IMAGE_JOB_LOCK:
                        executing = row['jobId'] in IMAGE_JOB_PAYLOADS
                    if not executing:
                        with LOCK:
                            previous = index_jobs().get(row['jobId']) or previous
                        if previous.get('status') == 'running':
                            raise ValueError('应用已中断该同步任务，请在生成历史核对后重试')
                job = _refresh_job_view(dict(previous))
            else:
                raise ValueError('上次提交回执不完整，请先到生成历史核对，以免重复生成')
            if job.get('status') in ('running', 'queued'):
                return
            url = job.get('imageUrl') or ''
            if job.get('status') != 'completed' or not ROLE_MEDIA_IMAGE.fullmatch(url) or not ACCOUNT_STORAGE.can_read(url[7:], batch['owner']):
                raise ValueError(job.get('error') or job.get('imagePersistError') or '角色资产未返回可保存的图片')
            self.finish(key, row['slot'], url)
        except ImageUpdateReserved:
            # The update guard ran before create_image_job contacted the provider.
            with LOCK:
                stored = read_preset_roles_raw()
                current = stored['derivativeBatches'][key]
                item = next(r for r in current['items'] if r['slot'] == row['slot'])
                item['status'] = 'queued'
                item.pop('jobId', None)
                write_file(PRESET_ROLES_FILE, stored)
        except Exception as exc:
            self.finish(key, row['slot'], '', str(exc)[:400] or '角色资产生成失败')
        finally:
            STORAGE_ACTOR.reset(token)

    def finish(self, key, slot, url, error=''):
        with LOCK:
            stored = read_preset_roles_raw()
            batch, role = self.current(stored, key)
            if not role:
                return
            row = next(r for r in batch['items'] if r['slot'] == slot)
            row.pop('payload', None)
            if error:
                row.update(status='failed', error=error)
                for other in batch['items']:
                    if other['status'] == 'queued':
                        other.update(status='failed', error='前一张资产图失败，尚未提交此图')
                        other.pop('payload', None)
                batch['status'] = 'failed'
            else:
                row.update(status='completed', imageUrl=url)
                role['images'] = (role['images'] + [''] * 4)[:4]
                role['images'][slot] = url
                style = role['styling']
                for field in ('renderedSlots', 'renderReadySlots'):
                    style[field] = sorted(set(style.get(field, [])) | {slot})
                style['renderSlotModels'] = (style.get('renderSlotModels', []) + [''] * 4)[:4]
                style['renderSlotModels'][slot] = row['modelId']
                if slot == 1:
                    style['halfPreviewOnly'] = False
                # Older clients may omit provenance fields that the role normalizer drops.
                cleaned = _clean_role(role)
                role.clear()
                role.update(cleaned)
                batch['revision'] = role_revision(role)
                if all(r['status'] == 'completed' for r in batch['items']):
                    batch['status'] = 'completed'
            write_file(PRESET_ROLES_FILE, stored)


def role_image_references(role):
    if not isinstance(role, dict):
        return []
    images = list(role.get('images') or [])
    styling = role.get('styling') or {}
    if isinstance(styling, dict):
        images.extend(styling.get('sourceImages') or [])
        images.append(styling.get('halfPreviewUrl'))
        controls = styling.get('controls') or {}
        images.extend(styling.get('outfitUrls') or [])
        images.extend([styling.get('outfitUrl'), controls.get(ROLE_CUSTOM_MARK)])
        if ROLE_MARK_ITEMS in controls:
            images.extend(mark.get('src') for mark in role_mark_items(controls[ROLE_MARK_ITEMS]) or [])
    return list(dict.fromkeys(image for image in images if isinstance(image, str) and image))


def role_custom_marks(owner):
    # Include uploads placed in private roles before the account's mark library existed.
    mine = scoped_preset_roles('mine', owner)
    older = set()
    for role in [*mine['custom'], *mine['overrides'].values()]:
        controls = (role.get('styling') or {}).get('controls') or {}
        urls = [controls.get(ROLE_CUSTOM_MARK)]
        urls.extend(item.get('src') for item in (role_mark_items(controls.get(ROLE_MARK_ITEMS)) or []))
        older.update(url[7:] for url in urls if isinstance(url, str) and ROLE_MEDIA_IMAGE.fullmatch(url))
    with auth_db() as db:
        query = '''SELECT f.media_id, f.name, m.rowid FROM media_storage f
                   LEFT JOIN role_custom_marks m ON m.owner_id=f.owner_id AND m.media_id=f.media_id
                   WHERE f.owner_id=? AND f.expires_at>? AND f.mime IN ('image/jpeg','image/png','image/webp')
                   ORDER BY m.rowid DESC, f.created_at DESC'''
        return [{'url':'/media/'+mid, 'name':name} for mid, name, registered in db.execute(query, (owner, time.time()))
                if (registered is not None or mid in older) and (MEDIA_DIR/mid).is_file()]


def role_image_validation(raw_role, user_id):
    if not isinstance(raw_role, dict):
        return ''
    style = raw_role.get('styling')
    if isinstance(style, dict):
        sources = style.get('sourceImages')
        if style.get('halfPreviewUrl') and not role_source_image(style['halfPreviewUrl']):
            return '半身预览图无效'
        if sources is not None and (not isinstance(sources, list) or len(sources) > 4
                or any(url and not role_source_image(url) for url in sources)):
            return '原始身份图无效'
        controls = style.get('controls')
        if isinstance(controls, dict) and ROLE_MARK_ITEMS in controls and role_mark_items(controls[ROLE_MARK_ITEMS]) is None:
            return '特征贴图列表无效，请重新选择本地图片'
        if 'outfitUrls' in style:
            urls = style['outfitUrls']
            if not isinstance(urls, list) or any(not isinstance(url, str) or not ROLE_MEDIA_IMAGE.fullmatch(url) for url in urls):
                return '服装参考图无效，请选择本地图片'
        mark = controls.get(ROLE_CUSTOM_MARK) if isinstance(controls, dict) else None
        for image in (mark, style.get('outfitUrl')):
            if image and (not isinstance(image, str) or not ROLE_MEDIA_IMAGE.fullmatch(image)):
                return '自定义特征图或服装参考图无效'
    role = _clean_role(raw_role)
    cleaned_style = (role or {}).get('styling') or {}
    outfits = set(cleaned_style.get('outfitUrls') or [])
    if cleaned_style.get('outfitUrl'):
        outfits.add(cleaned_style['outfitUrl'])
    for image in role_image_references(role):
        if image.startswith('/media/'):
            media_id = urlparse(image).path[7:]
            if not ACCOUNT_STORAGE.can_read(media_id, user_id):
                return '角色引用的本地媒体不存在或不可访问'
            if image in outfits:
                mime = (ACCOUNT_STORAGE.file_row(media_id) or {}).get('mime', '').lower().partition(';')[0]
                if mime not in {'image/png','image/jpeg','image/webp','image/gif','image/bmp','image/heic','image/tiff'}:
                    return '服装参考文件必须是图片'
    return ''


def role_storage_bytes(role):
    """Count each media image once across the card, its original views, wardrobe and custom stickers."""
    total = 0
    for image in role_image_references(role):
        value = str(image or '')
        if value.startswith('data:'):
            _, _, payload = value.partition(',')
            total += max(0, len(payload) * 3 // 4)
        elif value.startswith('/media/'):
            path = resolve_media_file(value.rsplit('/', 1)[-1])
            if path:
                try:
                    total += path.stat().st_size
                except OSError:
                    pass
    return total


def user_role_storage_bytes(user_id):
    """该账号**私有**角色卡的素材占用（官方角色库不计入，用户明确要求）。

    ★ 私有那份里既可能有自建角色（`custom`），也可能有对官方卡的私有改动（`overrides`）——
      两者都是"我自己的内容"，一起算。
    """
    if not user_id:
        return 0
    mine = scoped_preset_roles('mine', user_id)
    roles = [*mine['custom'], *(mine['overrides'] or {}).values()]
    return sum(role_storage_bytes(role) for role in roles)


# ===== 预设提示词的读取 / 保存 / 注入 =====

PRESET_PROMPTS_FILE = DATA_DIR / 'preset-prompts.json'
_PRESET_PROMPTS_CACHE = {'value': None}


def read_preset_prompts():
    """读取预设提示词表（内置默认 + 管理员改过的覆盖值，合并后）。

    ★ 返回的是**完整表**，只在服务端内部使用 —— 对外一律走 `preset_prompts_for_role()`，
      它会给非管理员剥掉 prompt 正文。这是「普通用户看不到提示词」的服务端保证。
    """
    if _PRESET_PROMPTS_CACHE['value'] is not None:
        return _PRESET_PROMPTS_CACHE['value']
    stored = read_file(PRESET_PROMPTS_FILE, {})
    overrides = stored.get('prompts') if isinstance(stored, dict) and isinstance(stored.get('prompts'), dict) else {}
    merged = {}
    for scene, default in PRESET_PROMPT_DEFAULTS.items():
        item = dict(default)
        override = overrides.get(scene)
        if isinstance(override, str) and override.strip():
            item['prompt'] = override
        merged[scene] = item
    _PRESET_PROMPTS_CACHE['value'] = merged
    return merged


def write_preset_prompts(incoming):
    """管理员保存。

    ★ 只落"与默认值不同"的项：以后改了 app.js 里的默认文案，没被管理员动过的那些会自动跟着变，
      不会被一份陈旧的整表快照钉死。
    """
    prompts = incoming.get('prompts') if isinstance(incoming, dict) else None
    if not isinstance(prompts, dict):
        return None
    overrides = {}
    for scene, value in prompts.items():
        key = str(scene)[:80]
        if key not in PRESET_PROMPT_DEFAULTS:
            continue
        text = str(value or '').strip()
        if not text or text == PRESET_PROMPT_DEFAULTS[key]['prompt']:
            continue
        overrides[key] = text
    payload = {'version': 1, 'updatedAt': auth_iso(), 'prompts': overrides}
    write_file(PRESET_PROMPTS_FILE, payload)
    _PRESET_PROMPTS_CACHE['value'] = None      # 下次读重新合并
    return payload


def reset_preset_prompts():
    """恢复默认：清空全部覆盖值。"""
    payload = {'version': 1, 'updatedAt': auth_iso(), 'prompts': {}}
    write_file(PRESET_PROMPTS_FILE, payload)
    _PRESET_PROMPTS_CACHE['value'] = None
    return payload


def preset_prompt_text(scene):
    """按 scene 取提示词正文（生成时注入用）。取不到返回空串。"""
    key = str(scene or '').strip()[:80]
    if not key:
        return ''
    item = read_preset_prompts().get(key)
    return str(item.get('prompt') or '') if item else ''


PRESET_IMAGE_INPUTS = {
    'storyboard_canvas_skill_new': 'prompt',
    'storyboard_canvas_skill': 'prompt',
    'continuous_storyboard_grid_25': 'either',
    'frame_prediction_plus_3s': 'image',
    'frame_prediction_minus_5s': 'image',
    'cinematic_lighting_correction': 'image',
    'multi_camera_grid_9': 'image',
}


def preset_image_input_error(scene, prompt, has_image):
    requirement = PRESET_IMAGE_INPUTS.get(scene)
    if requirement == 'prompt' and not prompt:
        return '请先补充要拆解的剧情描述。'
    if requirement == 'image' and not has_image:
        return '此预设需要至少一张参考图。'
    if requirement == 'either' and not (prompt or has_image):
        return '请填写剧情描述或添加参考图。'
    return ''


def preset_prompts_for_role(is_admin):
    """对外视图：**非管理员拿不到 `prompt` 字段**（正文不下发）。"""
    out = {}
    for scene, item in read_preset_prompts().items():
        default_prompt = PRESET_PROMPT_DEFAULTS.get(scene, {}).get('prompt')
        entry = {
            'title': item.get('title') or '',
            'desc': item.get('desc') or '',
            'placeholder': item.get('placeholder') or '',
            'icon': item.get('icon') or '',
            # 让管理员一眼看出哪些项被改过（前端给这些项打「已自定义」标记）
            'custom': item.get('prompt') != default_prompt,
        }
        if is_admin:
            entry['prompt'] = item.get('prompt') or ''
        out[scene] = entry
    return out


# ===== 运镜广场 / 表情编辑器的提示词（r832 · 全局一套，只有管理员能编辑）=====
#
# 与 `PRESET_PROMPT_DEFAULTS` 同一套「内置默认表 + 管理员覆盖」的机制，**但有一条关键差别**：
#   · 预设提示词：正文**只下发给管理员**（非管理员生成时由服务端注入）；
#   · 这两张表：正文**对所有登录用户下发**。
#     原因：`[[运镜:固定镜头]]` / `[[表情:愤怒|3]]` 这两个 token 是**浏览器侧**展开的
#     （`resolvePromptTokens()` 在提交前把 token 换成自然语言），非管理员拿不到正文就会
#     落回短名（等于没有提示词）。
#   → 所以「只有管理员可以看到和编辑」在这里的落点是：**编辑入口只对管理员渲染**。
### DOCK_PROMPT_DEFAULTS_START ###
# ★★★ 本表由 `_extract_dock_prompts.js` 从 app.js 的 CAMERA_MOTION_PRESETS / EMOTION_WHEEL /
#   EMOTION_CALM / EMOTION_DYNAMIC_TEMPLATE_FIELDS 生成（运镜正文在该脚本里人工撰写）。
#   **别手改这里** —— 改完跑：
#     node _extract_dock_prompts.js --write
#   守卫测试 `_test_dock_prompt_defaults.py` 盯着两边逐字一致。

# ===== 运镜广场的提示词（key = CAMERA_MOTION_PRESETS 的 id）=====
CAMERA_PROMPT_DEFAULTS = {
    "motion-01": {'title': "固定镜头", 'prompt': "镜头固定不动，机位、焦段与构图全程保持稳定，画面内只有主体与环境元素在运动。"},
    "motion-02": {'title': "跟随拍摄", 'prompt': "镜头跟随主体同步移动，与主体保持相对固定的距离与高度，背景持续向后掠过。"},
    "motion-03": {'title': "盘旋抬升", 'prompt': "镜头围绕主体盘旋的同时逐渐向上抬升，视角由平视转为俯视。"},
    "motion-04": {'title': "盘旋下降", 'prompt': "镜头围绕主体盘旋的同时逐渐向下降低，视角由平视转为仰视。"},
    "motion-05": {'title': "镜头上摇", 'prompt': "镜头机位不动，镜头向上摇摄，画面由下往上扫过场景。"},
    "motion-06": {'title': "镜头下摇", 'prompt': "镜头机位不动，镜头向下摇摄，画面由上往下扫过场景。"},
    "motion-07": {'title': "镜头左摇", 'prompt': "镜头机位不动，镜头向左水平摇摄，画面由右向左扫过场景。"},
    "motion-08": {'title': "镜头右摇", 'prompt': "镜头机位不动，镜头向右水平摇摄，画面由左向右扫过场景。"},
    "motion-09": {'title': "镜头上升", 'prompt': "镜头垂直向上运动，机位升高，画面自上而下展开更开阔的视野。"},
    "motion-10": {'title': "镜头下降", 'prompt': "镜头垂直向下运动，机位降低，视角逐渐贴近地面。"},
    "motion-11": {'title': "镜头左移", 'prompt': "镜头水平向左平移，与主体保持等距，前景与背景产生视差。"},
    "motion-12": {'title': "镜头右移", 'prompt': "镜头水平向右平移，与主体保持等距，前景与背景产生视差。"},
    "motion-13": {'title': "镜头前推", 'prompt': "镜头向主体缓慢推进，主体在画面中逐渐放大，景别由中景收向近景。"},
    "motion-14": {'title': "镜头后移", 'prompt': "镜头从主体缓慢向后拉远，主体逐渐变小，环境全貌依次展开。"},
    "motion-15": {'title': "变焦推进", 'prompt': "机位不动，焦段向长焦推进，视角收窄、主体放大，背景压缩感增强。"},
    "motion-16": {'title': "变焦拉远", 'prompt': "机位不动，焦段向广角拉远，视角变宽、主体缩小，环境纳入更多。"},
    "motion-17": {'title': "柯克变焦", 'prompt': "机位向后移动的同时焦段向前推进，主体大小基本不变而背景剧烈伸缩，形成眩晕的希区柯克变焦效果。"},
    "motion-18": {'title': "环绕拍摄", 'prompt': "镜头围绕主体做水平环绕运动，始终保持主体在画面中心，背景连续变化。"},
    "motion-19": {'title': "滚筒旋转", 'prompt': "镜头沿光轴方向旋转，画面产生滚筒式倾斜与翻滚。"},
    "motion-20": {'title': "第一视角", 'prompt': "采用第一人称视角，镜头即人物双眼，随人物动作与头部转动自然变化。"},
    "motion-21": {'title': "无人机", 'prompt': "无人机视角跟拍，镜头在空中平滑移动并保持对主体的跟随。"},
    "motion-22": {'title': "高空航拍", 'prompt': "高空俯瞰航拍，镜头自高处缓慢平移或下降，展现大范围地形与场景布局。"},
    "motion-23": {'title': "手持拍摄", 'prompt': "手持拍摄，画面带有轻微自然的晃动与呼吸感，构图略有漂移，纪实风格。"},
}

# ===== 表情编辑器 · 静态提示词（key = `calm` 或 `<情绪 id>-<强度 1..5>`）=====
EMOTION_PROMPT_DEFAULTS = {
    'calm': {'title': "平静", 'prompt': "眉眼自然放松，双唇轻合，下颌保持松弛"},
    "joy-1": {'title': "喜悦 · 微露笑意", 'prompt': "嘴角轻提并保持对称，双颊微微上托，眼睑轻柔收窄"},
    "joy-2": {'title': "喜悦 · 浅笑", 'prompt': "嘴角清楚向外上扬，双颊轻度隆起，眼下出现柔和笑意"},
    "joy-3": {'title': "喜悦 · 明朗笑容", 'prompt': "嘴角向外上方展开，双颊明显抬起，唇间微分并露出上齿"},
    "joy-4": {'title': "喜悦 · 大笑", 'prompt': "嘴角大幅上扬，双颊饱满高抬，双眼因笑意明显收窄，上齿自然显露"},
    "joy-5": {'title': "喜悦 · 开怀大笑", 'prompt': "下颌自然打开，上下齿清楚可见，双颊高抬，眼角笑纹清晰"},
    "surprise-1": {'title': "吃惊 · 轻微意外", 'prompt': "双眉轻轻抬起，上眼睑略微打开，嘴唇保持自然闭合"},
    "surprise-2": {'title': "吃惊 · 察觉意外", 'prompt': "双眉明显上提，双眼睁大，双唇轻微分开"},
    "surprise-3": {'title': "吃惊 · 明显吃惊", 'prompt': "眉毛高抬并形成弧形，双眼明显睁大，嘴唇张成小圆形"},
    "surprise-4": {'title': "吃惊 · 强烈震惊", 'prompt': "双眉高高抬起，眼白明显显露，下颌快速下落，嘴巴张开"},
    "surprise-5": {'title': "吃惊 · 极度震惊", 'prompt': "额眉充分上提，双眼圆睁，下颌大幅打开，嘴巴形成纵向圆口"},
    "fear-1": {'title': "恐惧 · 隐约害怕", 'prompt': "眉头轻抬并向内靠拢，双眼略微睁大，嘴角轻向两侧绷紧"},
    "fear-2": {'title': "恐惧 · 不安恐惧", 'prompt': "双眉内侧上提，眼白略微显露，嘴唇横向绷紧"},
    "fear-3": {'title': "恐惧 · 明显恐惧", 'prompt': "眉头高抬并紧靠，双眼睁大，嘴角向两侧拉开，唇间微张"},
    "fear-4": {'title': "恐惧 · 强烈惊恐", 'prompt': "眉头高抬紧缩，双眼圆睁，嘴唇向两侧拉紧，下颌明显打开"},
    "fear-5": {'title': "恐惧 · 极度惊恐", 'prompt': "双眉高抬并强烈内收，眼白大幅显露，嘴角极度横拉，下颌大幅张开"},
    "anxiety-1": {'title': "焦虑 · 轻微焦虑", 'prompt': "眉头略微上提，目光保持警觉，双唇轻轻抿住"},
    "anxiety-2": {'title': "焦虑 · 紧张不安", 'prompt': "眉头向内上方聚拢，双眼略微睁大，嘴角向两侧收紧"},
    "anxiety-3": {'title': "焦虑 · 明显焦虑", 'prompt': "眉头明显内聚上提，上眼睑抬高，嘴唇绷紧，下颌轻度紧张"},
    "anxiety-4": {'title': "焦虑 · 强烈焦虑", 'prompt': "双眉紧靠并抬起，双眼警觉睁大，嘴角横向拉紧，下唇轻颤般绷住"},
    "anxiety-5": {'title': "焦虑 · 濒临崩溃", 'prompt': "眉头高抬紧缩，双眼紧张圆睁，嘴唇强烈绷紧，下颌僵住"},
    "sadness-1": {'title': "悲伤 · 淡淡悲伤", 'prompt': "眉头轻轻上提，上眼睑略微下垂，嘴角轻度下沉"},
    "sadness-2": {'title': "悲伤 · 低落", 'prompt': "眉头向内上方抬起，双眼显得沉重，嘴角明显下弯"},
    "sadness-3": {'title': "悲伤 · 明显悲伤", 'prompt': "眉头明显抬起并靠拢，眼睑低垂，嘴角向下牵拉，下巴轻皱"},
    "sadness-4": {'title': "悲伤 · 深切悲伤", 'prompt': "眉头高抬紧靠，双眼湿润般半垂，嘴角显著下沉，下唇轻微推出"},
    "sadness-5": {'title': "悲伤 · 悲恸欲哭", 'prompt': "眉头强烈上提内收，双眼痛苦收窄，嘴角大幅下拉，下巴明显颤紧"},
    "pain-1": {'title': "痛苦 · 轻微不适", 'prompt': "眉头轻轻下压，眼睑略微收紧，嘴角轻度下沉"},
    "pain-2": {'title': "痛苦 · 忍受疼痛", 'prompt': "双眉向内下方压紧，双眼明显眯起，嘴唇轻轻绷住"},
    "pain-3": {'title': "痛苦 · 明显痛苦", 'prompt': "眉头紧锁，双眼用力收窄，鼻翼轻皱，嘴角向下绷紧"},
    "pain-4": {'title': "痛苦 · 强烈疼痛", 'prompt': "双眉强烈压紧，双眼几乎闭合，鼻部皱起，嘴巴痛苦张开"},
    "pain-5": {'title': "痛苦 · 剧烈痛苦", 'prompt': "眉眼极度紧缩，鼻根深皱，嘴角大幅下拉，下颌明显张开"},
    "suppression-1": {'title': "压抑 · 轻微克制", 'prompt': "眼睑轻度收紧，双唇轻轻抿住，下颌保持克制"},
    "suppression-2": {'title': "压抑 · 压住情绪", 'prompt': "眉眼略显紧张，双唇明显抿紧，嘴角保持水平"},
    "suppression-3": {'title': "压抑 · 明显压抑", 'prompt': "双眉轻度内压，眼睑明显收紧，嘴唇压紧，下巴轻皱"},
    "suppression-4": {'title': "压抑 · 强忍情绪", 'prompt': "眉头明显内压，双眼紧绷，嘴唇用力压住，下颌僵紧"},
    "suppression-5": {'title': "压抑 · 极度压抑", 'prompt': "眉眼强烈紧缩，嘴唇死死压紧，下巴明显隆起，下颌用力咬住"},
    "disgust-1": {'title': "厌恶 · 轻微反感", 'prompt': "鼻翼轻轻提起，上唇略微抬高，眼睑轻度收紧"},
    "disgust-2": {'title': "厌恶 · 明显嫌弃", 'prompt': "鼻部轻皱，上唇清楚抬起，双眼略微眯起"},
    "disgust-3": {'title': "厌恶 · 明显厌恶", 'prompt': "鼻翼明显皱起，上唇向上翻提，眼睑收紧，嘴角略向下"},
    "disgust-4": {'title': "厌恶 · 强烈厌恶", 'prompt': "鼻根和鼻翼显著皱缩，上唇高高抬起，双眼明显眯起，下唇略向下拉"},
    "disgust-5": {'title': "厌恶 · 极度厌恶", 'prompt': "鼻部强烈皱缩，上唇大幅翻起，双眼厌恶般收窄，嘴角向下扭曲"},
    "anger-1": {'title': "愤怒 · 轻微不悦", 'prompt': "眉头轻轻下压，目光变得集中，双唇略微收紧"},
    "anger-2": {'title': "愤怒 · 恼怒", 'prompt': "双眉向内下方聚拢，眼睑轻度收紧，嘴唇明显绷住"},
    "anger-3": {'title': "愤怒 · 明显愤怒", 'prompt': "眉头明显压紧，双眼锐利收窄，嘴唇用力抿紧，鼻翼轻张"},
    "anger-4": {'title': "愤怒 · 强烈愤怒", 'prompt': "双眉深深压紧，双眼怒视，鼻翼明显张开，嘴唇紧压，下颌前顶"},
    "anger-5": {'title': "愤怒 · 暴怒", 'prompt': "眉眼极度压紧，双眼强烈怒视，鼻翼扩张，嘴巴愤怒张开，下颌前冲"},
    "contempt-1": {'title': "轻蔑 · 轻微不屑", 'prompt': "一侧嘴角轻轻收紧，同侧眼睑略微收窄，另一侧保持平静"},
    "contempt-2": {'title': "轻蔑 · 浅露轻蔑", 'prompt': "一侧嘴角向上收紧，同侧面颊轻抬，目光略显冷淡"},
    "contempt-3": {'title': "轻蔑 · 明显轻蔑", 'prompt': "一侧嘴角明显上挑，同侧眼睑收窄，下唇略向反侧偏移"},
    "contempt-4": {'title': "轻蔑 · 强烈鄙视", 'prompt': "一侧嘴角高高挑起，同侧鼻翼轻提，同侧眼睛明显眯起，另一侧冷淡放松"},
    "contempt-5": {'title': "轻蔑 · 极度轻蔑", 'prompt': "一侧嘴角强烈扭起，同侧鼻翼皱缩，同侧眼睑紧收，下颌轻微侧偏"},
}

# ===== 表情编辑器 · 动态提示词（key = `tpl-*` 通用文案 / `<情绪 id>-<强度>` 每档正文）=====
#   ★ 每档正文默认是**空串** —— 语义是「沿用静态那一档」（管理员单独写了才落盘）。
EMOTION_DYNAMIC_PROMPT_DEFAULTS = {
    "tpl-head": {'title': "开头标记", 'prompt': "@表情变化："},
    "tpl-range": {'title': "时间范围", 'prompt': "{start}至{end}秒内，"},
    "tpl-prefix-first": {'title': "首帧前缀", 'prompt': "开场"},
    "tpl-prefix-mid": {'title': "中间帧前缀", 'prompt': "随后"},
    "tpl-prefix-last": {'title': "末帧前缀", 'prompt': "结尾"},
    "tpl-cue-joiner": {'title': "同帧要点分隔", 'prompt': "、"},
    "tpl-segment-joiner": {'title': "帧与帧分隔", 'prompt': "；"},
    "tpl-tail-normal": {'title': "结尾语", 'prompt': "；过渡连续自然"},
    "tpl-tail-loop": {'title': "循环结尾语", 'prompt': "；循环回到开场"},
    "tpl-fallback": {'title': "兜底要点", 'prompt': "眉眼放松"},
    "tpl-empty": {'title': "无关键帧整句", 'prompt': "@表情变化：全程眉眼放松、嘴唇自然闭合"},
    'calm': {'title': "平静", 'prompt': ""},
    "joy-1": {'title': "喜悦 · 微露笑意", 'prompt': ""},
    "joy-2": {'title': "喜悦 · 浅笑", 'prompt': ""},
    "joy-3": {'title': "喜悦 · 明朗笑容", 'prompt': ""},
    "joy-4": {'title': "喜悦 · 大笑", 'prompt': ""},
    "joy-5": {'title': "喜悦 · 开怀大笑", 'prompt': ""},
    "surprise-1": {'title': "吃惊 · 轻微意外", 'prompt': ""},
    "surprise-2": {'title': "吃惊 · 察觉意外", 'prompt': ""},
    "surprise-3": {'title': "吃惊 · 明显吃惊", 'prompt': ""},
    "surprise-4": {'title': "吃惊 · 强烈震惊", 'prompt': ""},
    "surprise-5": {'title': "吃惊 · 极度震惊", 'prompt': ""},
    "fear-1": {'title': "恐惧 · 隐约害怕", 'prompt': ""},
    "fear-2": {'title': "恐惧 · 不安恐惧", 'prompt': ""},
    "fear-3": {'title': "恐惧 · 明显恐惧", 'prompt': ""},
    "fear-4": {'title': "恐惧 · 强烈惊恐", 'prompt': ""},
    "fear-5": {'title': "恐惧 · 极度惊恐", 'prompt': ""},
    "anxiety-1": {'title': "焦虑 · 轻微焦虑", 'prompt': ""},
    "anxiety-2": {'title': "焦虑 · 紧张不安", 'prompt': ""},
    "anxiety-3": {'title': "焦虑 · 明显焦虑", 'prompt': ""},
    "anxiety-4": {'title': "焦虑 · 强烈焦虑", 'prompt': ""},
    "anxiety-5": {'title': "焦虑 · 濒临崩溃", 'prompt': ""},
    "sadness-1": {'title': "悲伤 · 淡淡悲伤", 'prompt': ""},
    "sadness-2": {'title': "悲伤 · 低落", 'prompt': ""},
    "sadness-3": {'title': "悲伤 · 明显悲伤", 'prompt': ""},
    "sadness-4": {'title': "悲伤 · 深切悲伤", 'prompt': ""},
    "sadness-5": {'title': "悲伤 · 悲恸欲哭", 'prompt': ""},
    "pain-1": {'title': "痛苦 · 轻微不适", 'prompt': ""},
    "pain-2": {'title': "痛苦 · 忍受疼痛", 'prompt': ""},
    "pain-3": {'title': "痛苦 · 明显痛苦", 'prompt': ""},
    "pain-4": {'title': "痛苦 · 强烈疼痛", 'prompt': ""},
    "pain-5": {'title': "痛苦 · 剧烈痛苦", 'prompt': ""},
    "suppression-1": {'title': "压抑 · 轻微克制", 'prompt': ""},
    "suppression-2": {'title': "压抑 · 压住情绪", 'prompt': ""},
    "suppression-3": {'title': "压抑 · 明显压抑", 'prompt': ""},
    "suppression-4": {'title': "压抑 · 强忍情绪", 'prompt': ""},
    "suppression-5": {'title': "压抑 · 极度压抑", 'prompt': ""},
    "disgust-1": {'title': "厌恶 · 轻微反感", 'prompt': ""},
    "disgust-2": {'title': "厌恶 · 明显嫌弃", 'prompt': ""},
    "disgust-3": {'title': "厌恶 · 明显厌恶", 'prompt': ""},
    "disgust-4": {'title': "厌恶 · 强烈厌恶", 'prompt': ""},
    "disgust-5": {'title': "厌恶 · 极度厌恶", 'prompt': ""},
    "anger-1": {'title': "愤怒 · 轻微不悦", 'prompt': ""},
    "anger-2": {'title': "愤怒 · 恼怒", 'prompt': ""},
    "anger-3": {'title': "愤怒 · 明显愤怒", 'prompt': ""},
    "anger-4": {'title': "愤怒 · 强烈愤怒", 'prompt': ""},
    "anger-5": {'title': "愤怒 · 暴怒", 'prompt': ""},
    "contempt-1": {'title': "轻蔑 · 轻微不屑", 'prompt': ""},
    "contempt-2": {'title': "轻蔑 · 浅露轻蔑", 'prompt': ""},
    "contempt-3": {'title': "轻蔑 · 明显轻蔑", 'prompt': ""},
    "contempt-4": {'title': "轻蔑 · 强烈鄙视", 'prompt': ""},
    "contempt-5": {'title': "轻蔑 · 极度轻蔑", 'prompt': ""},
}

DOCK_PROMPT_DEFAULTS = {
    'camera': CAMERA_PROMPT_DEFAULTS,
    'emotion': EMOTION_PROMPT_DEFAULTS,
    'emotionDynamic': EMOTION_DYNAMIC_PROMPT_DEFAULTS,
    'roleStudio': json.loads((PUBLIC_DIR / 'role-studio-prompts.json').read_text(encoding='utf-8')),
}
### DOCK_PROMPT_DEFAULTS_END ###

DOCK_PROMPTS_FILE = DATA_DIR / 'dock-prompts.json'
_DOCK_PROMPTS_CACHE = {'value': None}
# The film catalog (including user-created palettes) lives on the client. Store
# sparse edits by stable material or camera-option ID without duplicating it.
FILM_PROMPT_KEY = re.compile(r'(?:style:|palette:|composition:|rhythm:|camera:(?:camera|lens|focal|aperture):)[^\x00-\x1f]{1,120}')


def read_dock_prompts():
    """运镜 / 表情提示词（内置默认 + 管理员改过的覆盖值，合并后）。

    ★ 返回**完整表**，服务端内部与对外下发都用它（与 preset_prompts_for_role 不同，这里不剥正文）。
    """
    if _DOCK_PROMPTS_CACHE['value'] is not None:
        return _DOCK_PROMPTS_CACHE['value']
    stored = read_file(DOCK_PROMPTS_FILE, {})
    overrides = stored.get('prompts') if isinstance(stored, dict) and isinstance(stored.get('prompts'), dict) else {}
    merged = {}
    for kind, defaults in DOCK_PROMPT_DEFAULTS.items():
        kind_overrides = overrides.get(kind) if isinstance(overrides.get(kind), dict) else {}
        table = {}
        for key, default in defaults.items():
            item = dict(default)
            override = kind_overrides.get(key)
            if isinstance(override, str) and override.strip():
                item['prompt'] = override
            table[key] = item
        merged[kind] = table
    film_edits = overrides.get('filmGuidance')
    merged['filmGuidance'] = {
        key: {'prompt': value, 'custom': True} for key, value in film_edits.items()
        if FILM_PROMPT_KEY.fullmatch(key) and isinstance(value, str) and value.strip()
    } if isinstance(film_edits, dict) else {}
    _DOCK_PROMPTS_CACHE['value'] = merged
    return merged


def write_dock_prompts(incoming):
    """管理员保存。

    ★ 只落「与默认值不同」的项 —— 以后改了默认文案，没被管理员动过的那些会自动跟着变
      （口径与 `write_preset_prompts` 完全一致）。
    ★★ 与 `write_preset_prompts` 的**关键差别**：这里是**按 kind 合并**，不是整表替换。
      原因：运镜广场与表情编辑器各有各的编辑面板，一次只提交自己那张表；
      整表替换会把另一张表的覆盖值**静默清空**（实测过：存完表情，运镜的自定义就没了）。
      没提交的 kind = 保持原样；提交了但全是默认值 = 清掉该 kind 的覆盖。
    """
    prompts = incoming.get('prompts') if isinstance(incoming, dict) else None
    if not isinstance(prompts, dict):
        return None
    partial = incoming.get('partial', False)
    if not isinstance(partial, bool) or (partial and set(prompts) not in ({'roleStudio'}, {'filmGuidance'})):
        return None
    if 'filmGuidance' in prompts:
        edits = prompts['filmGuidance']
        if not isinstance(edits, dict) or any(
                not FILM_PROMPT_KEY.fullmatch(key) or not isinstance(value, str)
                for key, value in edits.items()):
            return None
    if 'roleStudio' in prompts:
        edits = prompts['roleStudio']
        if not isinstance(edits, dict) or any(
                key not in DOCK_PROMPT_DEFAULTS['roleStudio'] or not isinstance(value, str)
                for key, value in edits.items()):
            return None
    stored = read_file(DOCK_PROMPTS_FILE, {})
    overrides = {}
    if isinstance(stored, dict) and isinstance(stored.get('prompts'), dict):
        overrides = {str(k): dict(v) for k, v in stored['prompts'].items() if isinstance(v, dict)}
    for kind, defaults in (*DOCK_PROMPT_DEFAULTS.items(), ('filmGuidance', {})):
        incoming_kind = prompts.get(kind)
        if not isinstance(incoming_kind, dict):
            continue
        # Multiple editor tabs can share one kind. Patch only their submitted keys.
        kind_overrides = overrides.get(kind, {}).copy() if partial else {}
        for key, value in incoming_kind.items():
            if kind != 'filmGuidance' and key not in defaults:
                continue
            text = str(value or '').strip()
            if not text or text == defaults.get(key, {}).get('prompt'):
                kind_overrides.pop(key, None)
                continue
            kind_overrides[key] = text
        if kind_overrides:
            overrides[kind] = kind_overrides
        else:
            overrides.pop(kind, None)
    payload = {'version': 1, 'updatedAt': auth_iso(), 'prompts': overrides}
    write_file(DOCK_PROMPTS_FILE, payload)
    _DOCK_PROMPTS_CACHE['value'] = None      # 下次读重新合并
    return payload


def reset_dock_prompts(kind=None):
    """恢复默认：清空覆盖值。

    ★ `kind` 给了就**只清那一张表**（运镜 / 表情各自一个入口，别互相清掉）。
      不认识的 kind 返回 None（路由层回 400）。
    """
    if kind:
        key = str(kind).strip()[:20]
        if key != 'filmGuidance' and key not in DOCK_PROMPT_DEFAULTS:
            return None
        stored = read_file(DOCK_PROMPTS_FILE, {})
        overrides = stored.get('prompts') if isinstance(stored, dict) and isinstance(stored.get('prompts'), dict) else {}
        overrides.pop(key, None)
        payload = {'version': 1, 'updatedAt': auth_iso(), 'prompts': overrides}
    else:
        payload = {'version': 1, 'updatedAt': auth_iso(), 'prompts': {}}
    write_file(DOCK_PROMPTS_FILE, payload)
    _DOCK_PROMPTS_CACHE['value'] = None
    return payload


def dock_prompts_payload():
    """对外视图（**所有人都拿得到正文**，见本节开头的说明）。"""
    merged = read_dock_prompts()
    out = {}
    for kind, defaults in DOCK_PROMPT_DEFAULTS.items():
        table = {}
        for key, item in merged.get(kind, {}).items():
            table[key] = {
                **item,
                # 让管理员一眼看出哪些项被改过（前端给这些项打「已自定义」标记）
                'custom': item.get('prompt') != (defaults.get(key) or {}).get('prompt'),
            }
        out[kind] = table
    out['filmGuidance'] = merged['filmGuidance']
    return out


# ===== 应用级设置（偏好设置面板 · 通用设置）：生成超时等运行时参数 =====
#
# ★★★ 双作用域（r803）—— 「我改了超时，别的账号一点感觉都没有」：
#   · `timeouts`              = **全局默认**（管理员改）→ 所有没做个人覆盖的账号都吃它；
#   · `users[uid].timeouts`   = **我的生成超时**（任何登录用户改）→ 只影响自己。
#   生效顺序（从具体到笼统）：供应商条目自带 `generationTimeouts` > 我的覆盖 > 全局默认。
#   沿用项目里既有的双作用域约定（官方/我的角色库、主供应商/私有模型）。
APP_SETTINGS_FILE = DATA_DIR / 'app-settings.json'
DEFAULT_APP_SETTINGS = {
    'timeouts': {
        'textExec': 60,        # 文本执行：单次文本 / 多模态请求超时（秒）
        'imageExec': 120,      # 图片执行：单次图片生成请求超时（秒）
        'videoSubmit': 180,    # 视频提交：提交生成任务请求超时（秒）
        'statusPoll': 60,      # 单次状态查询：轮询供应商任务状态超时（秒）
        'imageTotalWait': 3,   # 图片总等待：图片生成整体预算（分钟）
        'videoTotalWait': 20,  # 视频总等待：视频任务最长等待（分钟）
    },
    'users': {},               # { <userId>: { 'timeouts': { 只存被改过的项 } } }
}
TIMEOUT_LIMITS = {
    'textExec': (5, 600), 'imageExec': (5, 900), 'videoSubmit': (5, 900),
    'statusPoll': (3, 120), 'imageTotalWait': (1, 60), 'videoTotalWait': (1, 240),
}
_APP_SETTINGS_CACHE = {'value': None}


def clamp_timeouts(payload):
    """把一组超时值按 TIMEOUT_LIMITS 夹紧，返回只含合法键的 dict。

    ★ 全局默认与个人覆盖**共用**这一个夹紧器 —— 两套阈值不一致会让「覆盖」失去意义。
    """
    out = {}
    if not isinstance(payload, dict):
        return out
    for key, (low, high) in TIMEOUT_LIMITS.items():
        if key not in payload:
            continue
        try:
            value = int(float(payload.get(key)))
        except (TypeError, ValueError, OverflowError):
            continue
        out[key] = max(low, min(high, value))
    return out


def read_app_settings():
    """读取应用设置；所有字段都按上下限夹紧，避免面板里填出会拖死服务的值。

    ★ 个人覆盖也要一起读出来（并且一起夹紧）—— 少了这一层，
      `write_app_settings()` 写回全局时会把所有人的个人覆盖**整段抹掉**。
    """
    if _APP_SETTINGS_CACHE['value'] is not None:
        return _APP_SETTINGS_CACHE['value']
    # fallback 直接用默认值：read_file 首次会用它建文件，免得落一个空对象不好手动改。
    stored = read_file(APP_SETTINGS_FILE, DEFAULT_APP_SETTINGS)
    if not isinstance(stored, dict): stored = {}
    incoming = stored.get('timeouts') if isinstance(stored.get('timeouts'), dict) else {}
    merged = {'timeouts': dict(DEFAULT_APP_SETTINGS['timeouts']), 'users': {}}
    for key, (low, high) in TIMEOUT_LIMITS.items():
        try:
            value = int(incoming.get(key))
        except (TypeError, ValueError, OverflowError):
            continue
        merged['timeouts'][key] = max(low, min(high, value))
    raw_users = stored.get('users')
    if isinstance(raw_users, dict):
        for uid, entry in raw_users.items():
            if not isinstance(entry, dict):
                continue
            clamped = clamp_timeouts(entry.get('timeouts'))
            if clamped:
                merged['users'][str(uid)] = {'timeouts': clamped}
    _APP_SETTINGS_CACHE['value'] = merged
    return merged


def write_app_settings(incoming):
    """写**全局默认**超时（仅管理员）。个人覆盖原样保留。"""
    current = read_app_settings()
    payload = incoming.get('timeouts') if isinstance(incoming, dict) and isinstance(incoming.get('timeouts'), dict) else incoming
    if isinstance(payload, dict):
        for key, (low, high) in TIMEOUT_LIMITS.items():
            if key not in payload: continue
            try:
                value = int(payload.get(key))
            except (TypeError, ValueError, OverflowError):
                continue
            current['timeouts'][key] = max(low, min(high, value))
    write_file(APP_SETTINGS_FILE, current)
    _APP_SETTINGS_CACHE['value'] = current
    return current


def user_timeout_overrides(user_id):
    """该账号的个人超时覆盖（只含被改过的项；没改过就是空 dict）。"""
    uid = str(user_id or '').strip()
    if not uid:
        return {}
    users = read_app_settings().get('users')
    entry = users.get(uid) if isinstance(users, dict) else None
    timeouts = entry.get('timeouts') if isinstance(entry, dict) else None
    return dict(timeouts) if isinstance(timeouts, dict) else {}


def effective_timeouts(user_id):
    """该账号**实际生效**的一组超时 = 全局默认 + 个人覆盖（面板上显示的就是它）。"""
    merged = dict(read_app_settings()['timeouts'])
    merged.update(user_timeout_overrides(user_id))
    return merged


def with_user_timeouts(entry, user_id):
    """把「我的生成超时」投影进供应商条目副本。

    ★★ 这是**唯一**的注入点，挂在 `visible_ai_models()` 的出口上 —— 所有「按 modelId 取条目
       去调上游」的路径都经过它，于是底层那些 `call_xxx(entry, ...)` 一个都不用改签名
       （它们本来就拿不到用户身份，全项目 15 个函数都无 user 上下文）。
    ★ 供应商条目自带 `generationTimeouts`（卡片上的「独立生成超时」）**优先** ——
      它比账号级设置更具体，属于该供应商的拥有者。
    """
    overrides = user_timeout_overrides(user_id)
    if not overrides or not isinstance(entry, dict):
        return entry
    own = entry.get('generationTimeouts') if isinstance(entry.get('generationTimeouts'), dict) else {}
    projected = dict(entry)
    projected['generationTimeouts'] = {**overrides, **own}
    return projected


def write_user_timeouts(user_id, payload):
    """写某个账号的个人超时覆盖。值为 None / 空串的键 = **恢复默认**（删掉该键）。

    ★ 只落盘「真的被改过」的项：与全局默认相同的值不留痕，
      以后管理员调全局默认时，没动过的项会自然跟着走。
    """
    uid = str(user_id or '').strip()
    if not uid:
        return read_app_settings()
    current = read_app_settings()
    users = current.get('users') if isinstance(current.get('users'), dict) else {}
    entry = dict(users.get(uid) or {})
    mine = dict(entry.get('timeouts') or {})
    source = payload.get('timeouts') if isinstance(payload, dict) and isinstance(payload.get('timeouts'), dict) else payload
    if isinstance(source, dict):
        for key, (low, high) in TIMEOUT_LIMITS.items():
            if key not in source:
                continue
            raw = source.get(key)
            if raw is None or raw == '':
                mine.pop(key, None)          # 恢复默认 = 从覆盖层里移除
                continue
            try:
                value = int(float(raw))
            except (TypeError, ValueError, OverflowError):
                continue
            mine[key] = max(low, min(high, value))
    if mine: entry['timeouts'] = mine
    else: entry.pop('timeouts', None)
    if entry: users[uid] = entry
    else: users.pop(uid, None)
    current['users'] = users
    write_file(APP_SETTINGS_FILE, current)
    _APP_SETTINGS_CACHE['value'] = current
    return current


def timeout_value(key, fallback):
    try:
        return int(read_app_settings()['timeouts'].get(key, fallback))
    except (KeyError, TypeError, ValueError, OverflowError):
        return fallback


def app_settings_payload(user):
    """下发给偏好设置面板的设置视图：全局默认 + **我的**覆盖 + 我实际生效的那组。

    ★★ 只下发自己的个人覆盖，**绝不下发 `users` 全表** —— 那是别人账号的设置。
    """
    settings = read_app_settings()
    uid = (user or {}).get('id')
    mine = user_timeout_overrides(uid) if uid else {}
    return {
        'settings': {'timeouts': dict(settings['timeouts'])},
        'mine': {'timeouts': mine},
        'effective': {**settings['timeouts'], **mine},
        'limits': TIMEOUT_LIMITS,
        'role': (user or {}).get('role') or '',
        'canEditGlobal': (user or {}).get('role') == 'admin',
    }





def provider_timeout_value(entry, key, fallback):
    """按供应商取超时值：该供应商开了「独立生成超时」就用它的，否则回落全局。

    ★ 必须自己校验并夹紧，不能信任落盘的值：
      历史数据可能是手改的、或来自没有前端夹紧的接口调用，
      一个超大的值会让请求永久挂住（而「超时」这件事本身就是为了防这个）。
      夹紧规则与全局共用 TIMEOUT_LIMITS —— 两套阈值不一致会让「覆盖」失去意义。
    """
    if isinstance(entry, dict):
        overrides = entry.get('generationTimeouts')
        if isinstance(overrides, dict) and key in overrides:
            try:
                value = int(overrides[key])
            except (TypeError, ValueError, OverflowError):
                value = None
            if value is not None:
                low, high = TIMEOUT_LIMITS.get(key, (1, 3600))
                return max(low, min(high, value))
    return timeout_value(key, fallback)


# ---------------------------------------------------------------------------
# 对话式 Agent：会话存储
# ---------------------------------------------------------------------------
# 一条会话 = 一个 projectId 下的一段对话。messages 直接存模型能吃的原始形态
# （含 assistant.tool_calls 与 tool 消息），这样「刷新页面 / 重启服务后继续」都不丢上下文。

@lru_cache(maxsize=1)
def _project_workspaces(projects_path, revision):
    # Keyed by the atomically replaced project file so polling need not
    # parse large canvas snapshots again until a project changes.
    return {(row.get('ownerId'), row.get('id')): item_workspace_id(row)
            for row in read_projects() if row.get('id')}


def project_workspaces():
    try:
        stat = PROJECTS_FILE.stat()
        revision = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
    except FileNotFoundError:
        revision = None
    return _project_workspaces(PROJECTS_FILE, revision)


def apply_project_workspace(row, workspaces):
    workspace = workspaces.get((row.get('userId'), row.get('projectId')))
    if workspace:
        row['workspaceId'] = workspace
    return row


def read_agent_sessions():
    items = read_file(AGENT_SESSIONS_FILE, [])
    if not isinstance(items, list):
        return []
    if any(row.get('projectId') for row in items):
        workspaces = project_workspaces()
        for row in items:
            apply_project_workspace(row, workspaces)
    return items


def write_agent_sessions(items):
    write_file(AGENT_SESSIONS_FILE, items if isinstance(items, list) else [])










AGENT_SHARES_FILE = DATA_DIR / 'agent-shares.json'
AGENT_ACTIVE_SESSIONS = set()


def read_agent_shares():
    value = read_file(AGENT_SHARES_FILE, [])
    return value if isinstance(value, list) else []


def write_agent_shares(items):
    write_file(AGENT_SHARES_FILE, items if isinstance(items, list) else [])


def find_agent_share(share_id):
    for item in read_agent_shares():
        if item.get('shareId') == share_id:
            return item
    return None


AGENT_SKILLS_FILE = DATA_DIR / 'agent-skills.json'

CREATION_SKILL_IDS = ('canvasflow-use', 'canvasflow-to-treatment', 'canvasflow-blender-live-action', 'music-driven-product-ad')


@lru_cache(maxsize=1)
def builtin_creation_skills():
    skills = []
    for skill_id in CREATION_SKILL_IDS:
        path = PUBLIC_DIR / 'assets' / 'agent-skills' / 'canvasflow' / skill_id / 'bundle.bin'
        if not PUBLIC_FILES.allowed(path):
            raise ValueError(f'创作技能未打包：{skill_id}')
        bundle = json.loads(path.read_text(encoding='utf-8'))
        primary = bundle['primarySkillFilePath']
        prompt = next(f['content'] for f in bundle['files'] if f['path'] == primary)
        skills.append({'id': skill_id, 'name': bundle['name'], 'description': bundle['description'],
                       'source': 'builtin', 'files': bundle['files'], 'primarySkillFilePath': primary,
                       'prompt': prompt})
    return tuple(skills)


def canvas_agent_system_prompt(ctx):
    return '\n\n'.join((agent.build_system_prompt('CanvasFlow'), builtin_creation_skills()[0]['prompt'],
                        agent.canvas_digest(ctx['canvas'])))


def agent_project_directory(user_id, workspace_id):
    valid = workspace_id_set()
    return [{'id':p['id'],'name':p.get('projectName') or '未命名项目','workspaceId':workspace_id,
             'canEdit':p.get('ownerId')==user_id} for p in read_projects()
            if in_workspace(p,workspace_id,valid) and (p.get('ownerId')==user_id or p.get('shared'))]


def read_agent_skills():
    value = read_file(AGENT_SKILLS_FILE, [])
    return value if isinstance(value, list) else []


def write_agent_skills(items):
    write_file(AGENT_SKILLS_FILE, items if isinstance(items, list) else [])


def agent_skill_view(item):
    return {
        'id': item.get('id'), 'name': item.get('name') or '未命名技能',
        'description': item.get('description') or '', 'prompt': item.get('prompt') or '',
        'icon': item.get('icon') or 'wand', 'source': item.get('source') or 'user',
        'files': item.get('files') or [], 'primarySkillFilePath': item.get('primarySkillFilePath') or '',
        'metadata': item.get('metadata') or {},
        'createdAt': item.get('createdAt') or '', 'updatedAt': item.get('updatedAt') or '',
    }


def save_agent_skill(user_id, name, description='', prompt='', icon='wand', source='user', files=None, primary_path='', skill_id=None, create_only=False, metadata=None):
    """存一个技能（用户在面板里手写/导入，或 Agent 用 create_skill 工具存）。
    返回 (skill, error)。编辑器及 update_skill 按 ID 更新；create_only 防止新建时覆盖同名条目。
    技能**不按工作区隔离**：它是「我这个人的能力」，换个空间也该带着走，所以重名判据只看 userId。"""
    name = str(name or '').strip()[:60]
    prompt = str(prompt or '').strip()
    if not name:
        return None, '技能名不能为空'
    if not prompt:
        return None, '技能内容不能为空'
    if metadata is not None:
        if not isinstance(metadata, dict): return None, '无效的 Skill 信息'
        clean = {}
        for key, label in (('useScenario', '使用场景'), ('inputType', '如何使用'), ('outputContent', '输出内容')):
            value = metadata.get(key)
            if not isinstance(value, str) or not value.strip(): return None, f'请填写{label}'
            if len(value) > 5000: return None, f'{label}不能超过 5000 字'
            clean[key] = value.strip()
        clean['kind'] = metadata.get('kind', '图片')
        if clean['kind'] not in ('图片', '视频', '音频', '文本'): return None, '无效的 Skill 类型'
        clean['cover'] = metadata.get('cover') or ''
        if not isinstance(clean['cover'], str) or (clean['cover'] and not re.fullmatch(r'/media/[A-Za-z0-9_-]+\.(?:png|jpg|jpeg|webp|gif)', clean['cover'], re.I)):
            return None, '请上传有效的 Skill 封面图片'
        metadata = clean
    documents = []
    if files is not None:
        if not isinstance(files, list) or len(files) > 100:
            return None, 'Skill 最多包含 100 个文档'
        for file in files:
            if not isinstance(file, dict): return None, '无效的 Skill 文档'
            path = str(file.get('path') or '').replace('\\', '/')
            if not path or path.startswith('/') or ':' in path or any(part in ('', '.', '..') for part in path.split('/')):
                return None, '无效的 Skill 文件路径'
            if not path.lower().endswith(('.md', '.markdown', '.txt')): return None, '只支持 Markdown 文档'
            documents.append({'path': path, 'content': str(file.get('content') or ''), 'primary': path == primary_path})
        if len({file['path'].lower() for file in documents}) != len(documents): return None, 'Skill 文件路径重复'
        if sum(len(file['content'].encode('utf-8')) for file in documents) > 2_000_000: return None, 'Skill 文档超过 2 MB'
        if documents and primary_path not in {file['path'] for file in documents}: return None, '缺少主 Skill 文件'
    with LOCK:
        items = read_agent_skills()
        named = next((i for i in items if i.get('userId') == user_id and i.get('name') == name), None)
        exist = next((i for i in items if i.get('userId') == user_id and i.get('id') == skill_id), None) if skill_id else named
        if skill_id and not exist: return None, '技能不存在或无权编辑'
        if (skill_id and named and named is not exist) or (create_only and named): return None, '已有同名技能，请修改名称'
        if exist:
            if files is None and exist.get('files'):
                if prompt != exist.get('prompt'):
                    return None, '多文档 Skill 请使用 update_skill 按 ID 更新指定文件，不能用单段正文覆盖'
                documents = exist['files']
                primary_path = exist.get('primarySkillFilePath', '')
            exist.update({'name': name, 'description': str(description or '').strip()[:200], 'prompt': prompt,
                          'icon': icon or 'wand', 'updatedAt': now()})
            exist.update(files=documents, primarySkillFilePath=primary_path if documents else '')
            if metadata is not None: exist['metadata'] = metadata
            write_agent_skills(items)
            return agent_skill_view(exist), None
        skill = {
            'id': f"skill-{secrets.token_hex(6)}", 'userId': user_id, 'name': name,
            'description': str(description or '').strip()[:200], 'prompt': prompt,
            'icon': icon or 'wand', 'source': source, 'createdAt': now(), 'updatedAt': now(),
            'files': documents, 'primarySkillFilePath': primary_path if documents else '',
            'metadata': metadata or {},
        }
        items.append(skill)
        write_agent_skills(items)
        return agent_skill_view(skill), None


def update_agent_skill(user_id, skill_id, changes):
    """Patch an owned skill atomically. Unmentioned documents and metadata survive."""
    if not isinstance(changes, dict): return None, '无效的 Skill 更新'
    with LOCK:
        old = next((s for s in read_agent_skills() if s.get('id') == skill_id and s.get('userId') == user_id), None)
        if not old: return None, '技能不存在或无权编辑'
        documents = [dict(f) for f in old.get('files', [])]
        primary = old.get('primarySkillFilePath') or (documents[0]['path'] if documents else 'SKILL.md')
        if not documents: documents = [{'path': primary, 'content': old.get('prompt', '')}]
        updates = changes.get('fileUpdates', [])
        if not isinstance(updates, list) or len(updates) > 100: return None, '无效的文档更新'
        seen = set()
        for update in updates:
            if not isinstance(update, dict) or not isinstance(update.get('path'), str) or not isinstance(update.get('content'), str):
                return None, '文档更新需要 path 和 content'
            path = update['path']
            if path.lower() in seen: return None, '文档更新路径重复'
            seen.add(path.lower())
            current = next((f for f in documents if f['path'].lower() == path.lower()), None)
            if current: current['content'] = update['content']
            else: documents.append({'path': path, 'content': update['content']})
        if not next((f['content'].strip() for f in documents if f['path'] == primary), ''):
            return None, '主 Skill 文件内容不能为空'
        prompt = documents[0]['content'] if len(documents) == 1 else '\n\n'.join(f"文件：{f['path']}\n{f['content']}" for f in documents)
        return save_agent_skill(user_id, changes.get('name', old['name']), changes.get('description', old.get('description', '')),
                                prompt, icon=old.get('icon', 'wand'), files=documents, primary_path=primary, skill_id=skill_id)


def tool_result_summary(text, name=''):
    """把工具结果压成一句人话，给分享页用。

    工具返回的是一坨 JSON（`{"ok":true,"count":2,"optimized":[...]}`）。直接截 300 字
    会在分享页上摊出一片花括号，对方根本读不下去。这里按常见结构挑出「最有信息量的那句话」：
      ① 有 message/error 就直接用（那是给人看的）
      ② 有 count/n/数量 就报数
      ③ 否则退化成「调用成功 / 调用失败」
    拿不准的结构宁可少说，也不要把原始 JSON 倒出去。
    """
    raw = str(text or '').strip()
    label = str(name or '').strip()
    if not raw:
        return ''
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        # 不是 JSON：多半本来就是纯文本结果，截断即可
        return raw[:300]
    if not isinstance(data, dict):
        if isinstance(data, list):
            return f'返回 {len(data)} 条结果'
        return raw[:300]
    for key in ('message', 'error', 'reason', 'detail'):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:300]
    if data.get('ok') is False:
        return '调用未成功'
    for key in ('count', 'total', 'n'):
        value = data.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            return f'共 {value} 项'
    for key, prefix in (('optimized', '优化了'), ('created', '创建了'), ('updated', '更新了'),
                        ('deleted', '删除了'), ('nodes', '涉及'), ('items', '共')):
        value = data.get(key)
        if isinstance(value, list) and value:
            return f'{prefix} {len(value)} 项'
    if data.get('ok') is True:
        return '调用成功'
    return f'{label} 已完成' if label else '已完成'


def share_message_view(item):
    """把一条会话消息压成分享页要用的最小形态。

    **有意丢掉的东西**：tool_calls 的原始 arguments、tool 结果的完整 JSON、
    base64 内嵌图。分享页是给人读的，不是给模型吃的 —— 把后端细节原样端出去
    既没必要（对方看不懂），也容易夹带不该外露的东西（节点 id、路径、报错栈）。
    只留下「谁说的 / 说了什么 / 调了哪个工具 / 这个工具的结果摘要」。
    """
    role = item.get('role') or ''
    content = item.get('content')
    if isinstance(content, (list, dict)):
        # 多模态内容：只取文本片段，图/音一律丢掉（它们的体积也扛不住）
        parts = content if isinstance(content, list) else [content]
        content = ' '.join(str(p.get('text') or '') for p in parts if isinstance(p, dict))
    text = str(content or '').strip()
    # 用户消息尾部可能挂着自动化控制块（<<...>>）。前端气泡显示时剥掉了，
    # 分享页也要一致 —— 不然对方看到的是 `<<FAKE:{"turns":[...]}>>` 这种噪声。
    if role == 'user':
        text = agent.strip_control_block(text).strip()
    view = {'role': role, 'content': text[:8000]}
    if role == 'assistant':
        calls = []
        for call in item.get('tool_calls') or []:
            fn = call.get('function') if isinstance(call, dict) else None
            if isinstance(fn, dict) and fn.get('name'):
                calls.append({'id': call.get('id'), 'name': str(fn.get('name'))[:60]})
        if calls:
            view['tools'] = calls
    if role == 'tool':
        view['toolCallId'] = item.get('tool_call_id')
        # 工具消息本身不带函数名（名字在对应的 assistant.tool_calls 里），
        # 但分享页要显示「这步调了什么」—— 调用方在这里补 name 进来。
        if item.get('name'):
            view['name'] = str(item.get('name'))[:60]
        # 工具结果可能是一大坨 JSON，压成一句「这步干了什么」。
        # 摘要只是兜底，name 由 agent_share_payload 回填，这里不强求。
        view['summary'] = tool_result_summary(text, view.get('name'))
    return view


_SHARE_DATA_URI_RE = re.compile(r'data:[a-z0-9.+-]+/[a-z0-9.+-]+;base64,', re.I)


def _share_plain_text(value, limit=400):
    """把可能进分享快照的文本洗成「安全的纯文字」。

    分享快照是公开的，所以这里做两件事：① 压掉换行/连续空白（卡片上就一行）；
    ② 拦下任何形态的 base64 / data URI —— 一个素材节点的 base64 有几百 KB 到几 MB，
    跟着快照走既臃肿又没必要（分享页要的是「可读的文字」，不是图片本体）。
    """
    if not isinstance(value, str):
        return ''
    text = re.sub(r'\s+', ' ', value).strip()
    if _SHARE_DATA_URI_RE.search(text):
        return ''
    if text.startswith('data:') or len(text) > limit * 4:
        # 长到不合理的基本就是被塞了 base64（正常正文不会有这个量级）
        return text[:limit] if not text.startswith('data:') else ''
    return text[:limit]


def agent_share_payload(session, message_id, canvas_summary, owner):
    """打包一份分享快照。"""
    messages = session.get('messages') or []
    # 只截到 lastMessageId 为止 —— 用户点分享那一刻之后的消息不该进快照
    if message_id:
        cut = None
        for i, item in enumerate(messages):
            if item.get('id') == message_id:
                cut = i
                break
        if cut is not None:
            messages = messages[:cut + 1]
    # tool 消息自己不带函数名（名字挂在对应 assistant.tool_calls 上）。分享页要显示
    # 「这步调了什么」，所以先建一张 toolCallId -> name 的表，回填给 tool 消息。
    call_names = {}
    for item in messages:
        for call in item.get('tool_calls') or []:
            fn = call.get('function') if isinstance(call, dict) else None
            if isinstance(fn, dict) and call.get('id') and fn.get('name'):
                call_names[call.get('id')] = str(fn.get('name'))[:60]
    views = []
    for item in messages:
        view = share_message_view(item)
        if view.get('role') == 'tool' and not view.get('name'):
            view['name'] = call_names.get(view.get('toolCallId')) or 'tool'
        views.append(view)
    return {
        'sessionId': session.get('id'),
        'title': session.get('title') or '新对话',
        'mode': session.get('mode') or '',
        'messages': views,
        'canvas': canvas_summary
            if isinstance(canvas_summary, dict) else {'nodeCount': 0, 'nodes': [], 'edges': []},
        'ownerName': str(owner.get('name') or 'CanvasFlow 用户')[:40],
        'createdAt': now(),
    }


def agent_session_view(item, with_messages=False):
    view = {
        'id': item.get('id'), 'projectId': item.get('projectId') or '',
        'title': item.get('title') or '新对话',


        'mode': item.get('mode') or '',
        'createdAt': item.get('createdAt') or '', 'updatedAt': item.get('updatedAt') or '',
        'messageCount': len(item.get('messages') or []),
        # 上下文预算：前端拿它画「上下文剩余 N%」那个环
        'contextLimit': agent.HISTORY_KEEP,
        'contextUsed': sum(m.get('role') != 'system' for m in agent.model_context(item.get('messages') or [])),
    }
    if with_messages:
        view['messages'] = item.get('messages') or []
        view['pendingAsk'] = item.get('pendingAsk') or None
        snapshots = item.get('agentTaskSnapshots')
        view['agentTaskSnapshots'] = snapshots if isinstance(snapshots,dict) else {}
    return view


def find_agent_session(session_id, user_id):
    for item in read_agent_sessions():
        if item.get('id') == session_id and item.get('userId') == user_id:
            return item
    return None


def save_agent_session(session, *, existing_turn=False, original_title=None):
    with LOCK:
        items = read_agent_sessions()
        index = next((i for i, item in enumerate(items) if item.get('id') == session.get('id')), None)
        if index is None:
            if existing_turn:
                # A successful delete while streaming must survive a delayed reply.
                return None
            items.insert(0, session)
        else:
            if existing_turn:
                session['workspaceId'] = items[index].get('workspaceId')
                if items[index].get('title') != original_title:
                    session['title'] = items[index].get('title')
            items[index] = session
        # Account quotas control growth; one user's activity must never evict
        # another user's history.
        write_agent_sessions(items)
    return session


AUTH_MODES = {'bearer': 'Bearer Token', 'x-api-key': 'x-api-key', 'api-key': 'api-key', 'none': '无鉴权'}


TEXT_PROTOCOLS = {'chat-completions', 'responses'}


def provider_has_credentials(entry):
    """An explicitly anonymous provider needs no invented credential."""
    return bool(str(entry.get('apiKey') or '').strip() or
                (str(entry.get('authMode') or '').lower() == 'none' and
                 str(entry.get('protocol') or '').lower() != 'kling'))


class ProviderHeaders(dict):
    """Keep credential origin attached until the final request URL is known."""
    def __init__(self,values,base_url):
        super().__init__(values);self.base_url=base_url
    def for_url(self,url):
        if http_origin(url)==http_origin(self.base_url):return dict(self)
        return {key:value for key,value in self.items() if key.lower() not in {'authorization','proxy-authorization','api-key','x-api-key','xi-api-key','cookie'}}


def auth_headers(entry, api_key=None, extra=None):
    """按供应商配置的鉴权方式生成请求头。默认 bearer，与历史行为完全一致。
    Anthropic 协议固定用 x-api-key，由协议分支自己构造，不走这里。"""
    key = str(api_key if api_key is not None else (entry or {}).get('apiKey') or '').strip()
    mode = str((entry or {}).get('authMode') or 'bearer').lower()
    headers = dict(extra or {})
    if key and mode != 'none':
        if mode == 'x-api-key': headers['x-api-key'] = key
        elif mode == 'api-key': headers['api-key'] = key
        else: headers['Authorization'] = f'Bearer {key}'
    return ProviderHeaders(headers,str((entry or {}).get('baseUrl') or ''))


def now():
    return datetime.now(timezone.utc).isoformat()


QUEUE_SECONDS = 1.5
RENDER_SECONDS = 9.0


VIDEO_PROTOCOLS = {'dashscope', 'kling', 'openai-video'}
VIDEO_MAX_IMAGE = 5_000_000


def requested_video_seconds(value):
    match = re.fullmatch(r'\s*(\d+(?:\.0+)?)\s*(?:秒|s)?\s*', str(value), re.I)
    if not match or not 4 <= (seconds := float(match[1])) <= 30:
        raise ValueError('视频时长请选择 4 至 30 之间的整数秒。')
    return int(seconds)


def parse_video_seconds(value):
    match = re.search(r'\d+(?:\.\d+)?', str(value or ''))
    try:
        return max(0.01, float(match.group(0))) if match else 5
    except (TypeError, ValueError):
        return 5


def video_size(aspect):
    return {
        '16:9': '1280*720', '9:16': '720*1280', '1:1': '1024*1024',
        '4:3': '1024*768', '3:4': '768*1024', '21:9': '1280*544',
    }.get(str(aspect or '').strip(), '1280*720')


# Permit a full inline media result up to the existing media limit, including
# base64 expansion. Read in bounded chunks; partial generated files are never successes.
UPSTREAM_JSON_MAX_BYTES = (MEDIA_MAX_BYTES * 4 // 3) + 1_000_000
UPSTREAM_BINARY_MAX_BYTES = MEDIA_MAX_BYTES


class UnconfirmedProviderRequest(str):
    """A POST may have reached the provider, but its result is unavailable."""


class UpstreamResponseError(ValueError):
    pass


class UpstreamResponseTooLarge(UpstreamResponseError):
    pass


def read_upstream_response(response, limit):
    declared = str(getattr(response, 'headers', {}).get('Content-Length') or '')
    if declared.isdigit() and int(declared) > limit:
        raise UpstreamResponseTooLarge(f'供应商响应超过 {limit // 1_000_000}MB 上限；未自动重发生成请求，请到供应商任务记录获取结果')
    data = io.BytesIO()
    while True:
        try:
            chunk = response.read(min(1024 * 1024, limit + 1 - data.tell()))
        except IncompleteRead as exc:
            raise UpstreamResponseError('供应商响应传输中断；未自动重发生成请求，请到供应商任务记录获取结果') from exc
        if not chunk:
            if declared.isdigit() and data.tell() != int(declared):
                raise UpstreamResponseError('供应商响应长度不完整；未自动重发生成请求，请到供应商任务记录获取结果')
            return data.getvalue()
        data.write(chunk)
        if data.tell() > limit:
            raise UpstreamResponseTooLarge(f'供应商响应超过 {limit // 1_000_000}MB 上限；未自动重发生成请求，请到供应商任务记录获取结果')


def diagnostic_credentials(headers):
    tokens = []
    for name, value in headers:
        if name.lower() in {'authorization', 'proxy-authorization', 'api-key', 'x-api-key', 'xi-api-key', 'cookie'}:
            tokens.append(value)
            if name.lower().endswith('authorization') and ' ' in value:
                tokens.append(value.split(' ', 1)[1])
    return tokens


_DIAGNOSTIC_URL = re.compile(r"""https?://[^\s"'<>]+""", re.I)
_DIAGNOSTIC_AUTH = re.compile(r'(?i)\b(?:bearer|basic)\s+[A-Za-z0-9._~+/=%-]+')
_DIAGNOSTIC_SECRET = re.compile(
    r"""(?ix)(\b(?:authorization|api[_-]?key|xi?-api-key|access[_-]?token|refresh[_-]?token|token|"""
    r"""secret(?:[_-]?key)?|signature|password|cookie|set-cookie|credential)\b["']?\s*[:=]\s*)"""
    r"""(?:\[已隐藏\]|"[^"\r\n]*"?|'[^'\r\n]*'?|[^\s,;&}\]]+)""")


def safe_provider_diagnostic(value, credentials=(), limit=800):
    """Sanitize diagnostic text only. Generated media and successful content stay intact."""
    text = str(value or '').replace('\x00', '')
    for token in sorted({key for key in credentials if isinstance(key, str) and key}, key=len, reverse=True):
        text = text.replace(token, '[已隐藏]')
    text = _DIAGNOSTIC_URL.sub('[链接已隐藏]', text)
    text = _DIAGNOSTIC_AUTH.sub('[已隐藏]', text)
    return _DIAGNOSTIC_SECRET.sub(r'\1[已隐藏]', text)[:limit]


def read_provider_http_error(exc, headers):
    # A gateway can return a whole HTML page or a JSON error with a large debug field.
    # Only extract messages from complete JSON. Never echo a truncated response.
    limit = 64 * 1024
    with exc:
        raw = exc.read(limit + 1)
    denied = exc.code == 403
    fallback = ('访问被拒绝。请核对所选模型的使用权限，或联系供应商查看网关拦截记录。'
                if denied else '供应商返回了较大的错误响应，详情已省略。')
    prefix = raw[:512].decode('utf-8-sig', errors='replace').lstrip().lower()
    response_headers = {name.lower(): value for name, value in (exc.headers or {}).items()}
    content_type = response_headers.get('content-type', '').lower()
    ray_id = response_headers.get('cf-ray', '').strip()
    if not re.fullmatch(r'[0-9a-f]{16}(?:-[A-Z]{3})?', ray_id, re.I | re.ASCII):
        ray_id = ''
    credentials = diagnostic_credentials(headers)
    if denied and (prefix.startswith(('<!doctype html', '<html')) or
                   ('text/html' in content_type and not prefix.startswith('{'))):
        detail = '供应商或网关返回了拒绝访问的网页。请联系供应商查看访问规则。'
        if ray_id or response_headers.get('server', '').lower() == 'cloudflare':
            # The CDN may relay an origin's 403. Name a specific denial only when
            # the error page itself identifies it in the code element or title.
            cf_1010 = re.search(rb"""class=["']cf-error-code["'][^>]*>\s*1010\s*<|<title[^>]*>[^<]*\berror\s+1010\b""", raw, re.I)
            detail = ('Cloudflare 错误 1010：站点拒绝了此次请求的浏览器签名。' if cf_1010
                      else '经 Cloudflare 收到了拒绝访问的网页。')
            detail += '请联系供应商核对安全事件。'
    elif len(raw) > limit or (denied and not raw.strip()):
        detail = fallback
    else:
        detail = upstream_error_detail(raw.decode('utf-8-sig', errors='replace'), exc.reason,
                                       credentials, fallback if len(raw) > 4000 else '')
    if exc.code == 503 and 'no available channel for model' in detail.lower():
        detail = '供应商当前分组没有可用的模型通道，请检查分组或稍后重试。' + detail
    if denied and ray_id:
        detail += ' Ray ID: ' + safe_provider_diagnostic(ray_id, credentials)
    return detail


def provider_connection_error(exc, credentials=()):
    cause = exc.reason if isinstance(exc, urllib_error.URLError) else exc
    if isinstance(cause, TLSHandshakeEOF):
        return 'TLS 握手连续两次中断，本轮请求尚未发送。网络恢复后可重试。'
    if is_tls_eof(cause):
        return 'TLS 连接提前中断，无法确认服务商是否收到本轮请求。'
    return '无法连接模型服务：' + safe_provider_diagnostic(cause, credentials)


def send_request(req, timeout=120):
    """统一的上游请求发送 + JSON 解析，返回 (status, data, error)。绝不回传密钥。"""
    # Identify the API client explicitly; urllib's default identity is rejected by
    # some provider gateways. Keep any adapter-specific identity supplied by callers.
    if not req.has_header('User-agent'):
        req.add_header('User-Agent', 'CanvasFlow/1.0')
    try:
        with open_http_url(req, timeout=timeout) as response:
            raw = read_upstream_response(response, getattr(req, 'json_byte_limit', UPSTREAM_JSON_MAX_BYTES))
            if not raw:
                return response.status, {}, None
            try:
                return response.status, json.loads(raw.decode('utf-8')), None
            except (UnicodeDecodeError, json.JSONDecodeError):
                return response.status, {'raw': raw[:2000].decode('utf-8', errors='replace')}, None
    except UpstreamResponseError as exc:
        error = UnconfirmedProviderRequest(str(exc)) if req.get_method() == 'POST' else str(exc)
        return 0, {}, error
    except urllib_error.HTTPError as exc:
        try:
            detail = read_provider_http_error(exc, req.header_items())
        except Exception:
            detail = ''
        return exc.code, {}, f'供应商返回 HTTP {exc.code}：{detail or "请求失败"}'
    except (urllib_error.URLError, TimeoutError, OSError) as exc:
        error = provider_connection_error(exc, diagnostic_credentials(req.header_items()))
        cause = exc.reason if isinstance(exc, urllib_error.URLError) else exc
        interrupted = isinstance(cause, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, TimeoutError)) or is_tls_eof(cause)
        if req.get_method() == 'POST' and interrupted and not isinstance(cause, TLSHandshakeEOF):
            error = UnconfirmedProviderRequest(error)
        return 0, {}, error


def http_json_request(url, payload=None, headers=None, method=None, timeout=120):
    """Small JSON HTTP client used by provider adapters; never returns raw secrets."""
    safe_headers=headers.for_url(url) if isinstance(headers,ProviderHeaders) else headers
    request_headers = {'Accept': 'application/json', **(safe_headers or {})}
    body = None
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        request_headers.setdefault('Content-Type', 'application/json')
    req = urllib_request.Request(url, data=body, method=method or ('POST' if body is not None else 'GET'), headers=request_headers)
    if getattr(headers, 'voice_catalog', False):
        req.same_origin_only = True
        req.json_byte_limit = 4 * 1024 * 1024
    return send_request(req, timeout)


def http_body_request(url, body, headers=None, timeout=120):
    """发送已编码好的请求体（如 multipart 上传），返回 (status, data, error)。"""
    safe_headers=headers.for_url(url) if isinstance(headers,ProviderHeaders) else headers
    request_headers = {'Accept': 'application/json', **(safe_headers or {})}
    req = urllib_request.Request(url, data=body, method='POST', headers=request_headers)
    return send_request(req, timeout)


def response_text(status, payload, error):
    """把一次响应摊平成小写文本，供「路由级 404 vs 业务级 404」判定用。

    ★ 必须**同时**看 payload 与 error：`send_request` 在 4xx/5xx 时把响应体
    压进了 error 字符串（payload 是空 dict），只读 payload 会把业务级 404 看成空响应。
    """
    body = json.dumps(payload, ensure_ascii=False) if isinstance(payload, dict) else ''
    return (body + ' ' + str(error or '')).lower()


def is_route_miss(status, payload, error):
    """路由级 404（端点根本不存在）→ True；业务级 404（端点存在、id 不存在）→ False。"""
    if status != 404:
        return False
    text = response_text(status, payload, error)
    return any(mark in text for mark in ('invalid url', 'page not found', 'unknown endpoint'))


def request_json_first_hit(urls, headers, timeout):
    """按候选顺序请求，跳过「路由级 404」的候选，返回第一个有效响应 (status, payload, error, hit_url)。

    供应商的 BaseURL 形态各异（带 /v1 / 不带 /v1），候选链里的无效路径会返回
    `404 Invalid URL` —— 那种要跳过继续试下一个，不能当成最终结果。
    """
    last = (0, {}, '没有可用端点', '')
    for url in urls or []:
        status, payload, error = http_json_request(url, headers=headers, timeout=timeout)
        if is_route_miss(status, payload, error):
            last = (status, payload, error, url)
            continue
        return status, payload, error, url
    return last




def unique_strings(items):
    """保序去重，顺手丢掉空值。"""
    seen, result = set(), []
    for item in items:
        value = str(item or '').strip()
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result


def endpoint_candidates(base_url, endpoint):
    """生成上游端点的候选 URL（按优先级）。

    供应商填的 BaseURL 形态各异：有的带 /v1、有的只有域名。项目原有实现是直接
    拼 f'{base}/{endpoint}'，用户只填域名时会拼出 .../chat/completions 而 404。
    这里把**原有拼接保持为第一候选**（已配好的供应商行为完全不变），再补上 FTV
    的两条兜底：{base}/v1/{endpoint}，以及 {base}/v1beta/openai/{endpoint}
    （后者是 Gemini 的 OpenAI 兼容层）。
    """
    base = str(base_url or '').strip().rstrip('/')
    if not base:
        return []
    path = str(endpoint or '').strip().lstrip('/')
    if not path:
        return []
    # ★★ 顺序有讲究：BaseURL 只填域名时，`{base}/chat/completions` 这类路径**可能返回 200 +
    #   非 OpenAI 结构的响应**（网站首页 / 错误页），而 `request_json_candidates` 只看"有没有 error"，
    #   于是拿着垃圾数据往下走，上层只报「AI 接口未返回内容」，非常难查。
    #   实测踩过：ziyelian 的 `deepseek-v4-flash-0731` —— `/chat/completions` 返回 200 但无 content，
    #   `/v1/chat/completions` 完全正常（脚本节点的「合成提示词」因此全军覆没）。
    #   所以 `/v1/` 变体**优先**；真配错了路径时 404 会继续试下一个，行为不变。
    candidates = []
    if not base.endswith('/v1'):
        candidates.append(f'{base}/v1/{path}')
    candidates.append(f'{base}/{path}')
    if not base.endswith('/v1'):
        candidates.append(f'{base}/v1beta/openai/{path}')
    return unique_strings(candidates)


def request_json_candidates(candidates, payload=None, headers=None, timeout=120, method=None):
    """依次尝试候选端点，返回 (data, 命中的 url, error)。

    - 2xx            → 立即返回
    - 401 / 403      → 立即中断：鉴权问题，换路径也没用，直接把原因报出来
    - 404 / 405 / 其它 → 继续试下一个

    ★★ 全部失败时**报哪个错误**（2026-09-24 修正）：
    以前是 `return last_error`（= 最后一个候选的错误），于是**回退候选的路由级 404
    会把前面候选的真实错误盖掉**。实测症状：视频生成报
    `供应商返回 HTTP 404：Invalid URL (POST /v1/videos/generations)`，看着像"路径配错了"，
    而排在最前面的 `/v1/videos`（server.py:3058）其实返回的是 400 `prompt is required`
    —— 端点存在、只是参数缺；用户被这个 404 误导了整轮排查。
    现在的规则：**优先报第一个「有信息量」的错误** —— 即非路由级 404 的错误
    （400 / 422 / 429 / 5xx，以及**业务级** 404，如 `IMAGE_TASK_NOT_FOUND`）；
    只有当所有候选都是路由级 404 时，才退回报**第一个**候选的错误。
    回归测试：`_test_error_pick.py`（本地假上游，零外部请求）。
    """
    first_error = ''
    meaningful_error = ''
    for url in candidates or []:
        status, data, error = http_json_request(url, payload, headers=headers, method=method, timeout=timeout)
        if not error:
            return data, url, None
        if not first_error:
            first_error = error
        # 路由级 404（`Invalid URL` / `page not found`）只说明「这个路径不存在」，
        # 换路径本来就会好，对用户没有信息量；其余错误都是上游在说真话 → 优先报它。
        if not meaningful_error and not is_route_miss(status, data, error):
            meaningful_error = error
        if status not in (404, 405) or (status == 404 and not is_route_miss(status, data, error)):
            break
    return None, None, meaningful_error or first_error or '请求上游失败'


# ---------------------------------------------------------------- 模型列表解析

MODEL_ID_KEYS = ('id', 'model', 'name', 'model_id', 'modelId', 'slug', 'key')


def _model_ids_from_list(items):
    """从一个数组里抽出模型标识。元素可能是字符串，也可能是带 id/name 的对象。"""
    ids = []
    for item in items or []:
        value = ''
        if isinstance(item, str):
            value = item.strip()
        elif isinstance(item, dict):
            for key in MODEL_ID_KEYS:
                candidate = item.get(key)
                if isinstance(candidate, str) and candidate.strip():
                    value = candidate.strip()
                    break
                if isinstance(candidate, (int, float)) and not isinstance(candidate, bool):
                    value = str(candidate)
                    break
        if value:
            ids.append(value)
    return ids


def extract_model_ids(payload, depth=0):
    """从各种形态的响应体里抠出模型标识列表。

    上游返回的形态五花八门：{data:[{id}]}、{models:[{name}]}、{data:{models:[…]}}、
    {result:[…]}，甚至顶层直接是数组。这里按常见键优先找，找不到再深度遍历，返回
    第一个「确实解析出模型标识」的数组；都找不到就返回空列表。
    """
    if payload is None or depth > 4:
        return []
    if isinstance(payload, list):
        return _model_ids_from_list(payload)
    if not isinstance(payload, dict):
        return []
    for key in ('data', 'models', 'model_list', 'modelList', 'result', 'items', 'list', 'records', 'rows'):
        value = payload.get(key)
        if isinstance(value, list):
            ids = _model_ids_from_list(value)
            if ids:
                return ids
        elif isinstance(value, dict):
            ids = extract_model_ids(value, depth + 1)
            if ids:
                return ids
    # 兜底：结构不认识时，深度遍历任意数组 / 对象字段。
    for value in payload.values():
        if isinstance(value, list):
            ids = _model_ids_from_list(value)
            if ids:
                return ids
    for value in payload.values():
        if isinstance(value, dict):
            ids = extract_model_ids(value, depth + 1)
            if ids:
                return ids
    return []


def response_snippet(payload, limit=160):
    """把响应体压成一行短摘要，用于把真实原因回显给用户。"""
    if isinstance(payload, dict):
        text = payload.get('raw') or json.dumps(payload, ensure_ascii=False)
    else:
        text = str(payload)
    return ' '.join(str(text).split())[:limit]


def fetch_remote_models(base_url, api_key, protocol='openai', auth_mode=None, timeout=20):
    """拉取供应商的模型列表，返回 (ids, diagnostics, error)。

    与 request_json_candidates 的关键差别：**HTTP 200 不等于成功**。不少网关或站点
    会把未知路径吞掉、返回 200 的 HTML 首页 / 空响应 / 与模型无关的 JSON；照单全收
    就会误报「供应商没有返回可用的模型列表」，还会让候选链提前终止、永远试不到
    {base}/v1/models。所以这里要求响应体真的能解析出模型标识，否则继续试下一个候选，
    并把每个候选的真实结果记进 diagnostics 回显给用户。
    """
    base_url = str(base_url or '').strip().rstrip('/')
    api_key = str(api_key or '').strip()
    if protocol == 'anthropic':
        candidates = [f'{base_url}/models' if base_url.endswith('/v1') else f'{base_url}/v1/models']
        headers = auth_headers({'baseUrl':base_url,'authMode':'none' if str(auth_mode or '').lower()=='none' else 'x-api-key'}, api_key, {'anthropic-version':'2023-06-01'})
    else:
        candidates = endpoint_candidates(base_url, 'models')
        headers = auth_headers({'authMode': auth_mode,'baseUrl':base_url}, api_key)
    diagnostics, http_error, shape_error = [], '', ''
    for url in candidates:
        status, payload, error = http_json_request(url, headers=headers, timeout=timeout)
        if error:
            diagnostics.append({'url': url, 'status': status, 'detail': error})
            if status in (401, 403):
                # 鉴权/权限问题是根因，直接回传上游原文，不再往下试（换路径也救不了）。
                return [], diagnostics, error
            http_error = http_error or error
            continue
        ids = extract_model_ids(payload)
        if ids:
            return ids, diagnostics, ''
        detail = f'HTTP {status} 但响应里没有模型列表（{response_snippet(payload)}）'
        diagnostics.append({'url': url, 'status': status, 'detail': detail})
        shape_error = shape_error or detail
    # 「地址通了但响应不是模型列表」比前面的 404 更有诊断价值，优先回传它。
    return [], diagnostics, shape_error or http_error or '没有可用的候选端点'


# 平台目录的 `type` → 我们的 `usages`。**这是权威映射**，别再靠模型名猜 ——
# 实测（2026-09-25）：`banana-2` / `banana-pro` / `mj_imagine` 是**图片**模型，
# 按名字猜会判成「文本」→ 画布上它们跑到文本模型选择器里，图片选择器里反而没有。
PLATFORM_TYPE_TO_USAGES = {
    'image': ['image'], 'video': ['video'], 'audio': ['audio'],
    'text': ['text'], 'chat': ['text'], 'llm': ['text'], 'music': ['audio'], 'speech': ['audio'],
}


def fetch_remote_catalog(base_url, api_key, protocol='openai', auth_mode=None, timeout=25):
    """拉供应商的模型清单（**带开通状态与模态**），返回 `(entries, diagnostics, error)`。

    `entries` = `[{id, name, type, usages, available}]`；`available` 为 `None` = 平台没提供这个信息。

    ★★★ 为什么先试平台的**目录**接口 `GET /v1/skills/models`（2026-09-25 用户实测）：
      · `/v1/models` **不管开通没开通都把模型列出来** —— 用户在 lk888 只开通 19 个，它回 23 个，
        面板显示「读取到 23 个模型」，用户困惑「我明明只开了 20 个」（差的 4 个是
        `tt-image-2.5-flare` / `-sunburst` 及其 token 版，**没开通，用了会失败**）；
      · 它**不给模态** → 只能按模型名猜，于是 `banana-2` 被判成文本模型。
      目录接口的 `available_for_this_key` 与 `type` 才是权威。
    ★ 目录拿不到就回落到 `/v1/models`（只有一串 id → `available=None, type=''`，前端不做标注、不猜模态）。
    """
    base_url = str(base_url or '').strip().rstrip('/')
    api_key = str(api_key or '').strip()
    diagnostics = []
    if protocol != 'anthropic':
        headers = auth_headers({'authMode': auth_mode,'baseUrl':base_url}, api_key)
        for url in endpoint_candidates(base_url, 'skills/models'):
            status, payload, error = http_json_request(url, headers=headers, timeout=timeout)
            if error:
                diagnostics.append({'url': url, 'status': status, 'detail': error})
                if status in (401, 403):
                    break
                continue
            items = payload.get('models') if isinstance(payload, dict) else None
            if isinstance(items, list) and items:
                entries = []
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    name = str(item.get('name') or '').strip()
                    if not name:
                        continue
                    kind = str(item.get('type') or '').strip().lower()
                    entries.append({'id': name,
                                    'name': str(item.get('display_name') or '').strip() or name,
                                    'type': kind,
                                    'usages': PLATFORM_TYPE_TO_USAGES.get(kind, []),
                                    'billing': infer_billing(name),
                                    'available': item.get('available_for_this_key') is True})
                if entries:
                    return entries, diagnostics, ''
            diagnostics.append({'url': url, 'status': status, 'detail': '响应里没有模型目录'})
    ids, more, error = fetch_remote_models(base_url, api_key, protocol, auth_mode, timeout)
    diagnostics.extend(more)
    return [{'id': i, 'name': i, 'type': '', 'usages': [], 'billing': infer_billing(i),
             'available': None} for i in ids], diagnostics, error


def request_body_candidates(candidates, build_body, headers=None, timeout=120):
    """Only retry a generation POST when the server explicitly rejected its route."""
    last_error = ''
    for url in candidates or []:
        status, data, error = http_body_request(url, build_body(url), headers=headers, timeout=timeout)
        if not error:
            return data, url, None
        last_error = error
        if status != 405 and not is_route_miss(status, data, error):
            break
    return None, None, last_error or '请求上游失败'


def request_bytes_candidates(candidates, payload=None, headers=None, timeout=120, expected_audio=False):
    """TTS binary responses use the same non-idempotent fallback rule as JSON."""
    body = json.dumps(payload, ensure_ascii=False).encode('utf-8') if payload is not None else None
    last_error = ''
    for url in candidates or []:
        safe_headers = headers.for_url(url) if isinstance(headers, ProviderHeaders) else headers
        request_headers = {'Accept': '*/*', 'User-Agent': 'CanvasFlow/1.0', **(safe_headers or {})}
        if body is not None:
            request_headers.setdefault('Content-Type', 'application/json')
        req = urllib_request.Request(url, data=body, method='POST', headers=request_headers)
        try:
            with open_http_url(req, timeout=timeout) as response:
                raw = read_upstream_response(response, UPSTREAM_BINARY_MAX_BYTES)
                if raw:
                    if expected_audio:
                        mime = str(response.headers.get('Content-Type') or '').split(';')[0].strip().lower()
                        sniffed = sniff_media_mime(raw)
                        prefix = raw[:256].lstrip(b'\xef\xbb\xbf \t\r\n')
                        if (prefix.startswith((b'<', b'{', b'[')) or
                                mime.startswith('text/') or 'json' in mime or 'xml' in mime or
                                not (mime.startswith('audio/') or
                                     mime in ('', 'application/octet-stream', 'binary/octet-stream') and sniffed.startswith('audio/')) or
                                sniffed.startswith('image/')):
                            last_error = '供应商返回的不是音频文件，可能是错误页面或错误 JSON；未自动重发生成请求'
                            break
                    return raw, url, None
                last_error = '接口未返回数据'
                break
        except urllib_error.HTTPError as exc:
            try:
                detail = read_provider_http_error(exc, req.header_items())
            except (IncompleteRead, urllib_error.URLError, TimeoutError, OSError) as read_error:
                last_error = f'供应商返回 HTTP {exc.code}，错误响应读取中断；未自动重发生成请求'
                break
            last_error = f'供应商返回 HTTP {exc.code}：{detail}'
            if exc.code != 405 and not is_route_miss(exc.code, {}, last_error):
                break
        except UpstreamResponseError as exc:
            last_error = str(exc)
            break
        except (urllib_error.URLError, TimeoutError, OSError) as exc:
            last_error = provider_connection_error(exc, diagnostic_credentials(req.header_items()))
            break
    return None, None, last_error or '请求上游失败'


def provider_error(message, entry=None):
    return safe_provider_diagnostic(message or '视频模型未返回可用任务信息', [(entry or {}).get('apiKey')])


JOB_DIAGNOSTIC_FIELDS = ('error', 'pollError', 'videoPersistError', 'imagePersistError', 'audioPersistError')


def configured_diagnostic_credentials():
    keys = set()
    for path in (AI_MODELS_FILE, AI_PROVIDERS_FILE):
        if not path.exists():
            continue
        try:
            rows = read_file(path, [])
        except (OSError, StorageReadError):
            continue
        if isinstance(rows, list):
            keys.update(row['apiKey'] for row in rows if isinstance(row, dict) and isinstance(row.get('apiKey'), str) and row['apiKey'])
    return keys


def scrub_job_diagnostics(job, credentials=()):
    safe = job
    for field in JOB_DIAGNOSTIC_FIELDS:
        value = job.get(field)
        if not value:
            continue
        clean = safe_provider_diagnostic(value, credentials)
        if value != clean:
            if safe is job:
                safe = dict(job)
            safe[field] = clean
    return safe


def encode_jwt_hs256(access_key, secret_key):
    """Kling uses an HS256 token; keep this dependency-free for the local server."""
    header = base64.urlsafe_b64encode(json.dumps({'alg': 'HS256', 'typ': 'JWT'}, separators=(',', ':')).encode()).rstrip(b'=').decode()
    current = int(time.time())
    payload = base64.urlsafe_b64encode(json.dumps({'iss': access_key, 'exp': current + 1800, 'nbf': current - 5}, separators=(',', ':')).encode()).rstrip(b'=').decode()
    unsigned = f'{header}.{payload}'
    signature = base64.urlsafe_b64encode(hmac.new(secret_key.encode(), unsigned.encode(), hashlib.sha256).digest()).rstrip(b'=').decode()
    return f'{unsigned}.{signature}'


def kling_auth(api_key):
    raw = str(api_key or '').strip()
    access_key = secret_key = ''
    if raw.startswith('{'):
        try:
            parsed = json.loads(raw)
            access_key = str(parsed.get('accessKey') or parsed.get('access_key') or '').strip()
            secret_key = str(parsed.get('secretKey') or parsed.get('secret_key') or '').strip()
        except json.JSONDecodeError:
            pass
    if not access_key and any(separator in raw for separator in (':', '\n')):
        access_key, secret_key = re.split(r'[:\n]', raw, maxsplit=1)
        access_key, secret_key = access_key.strip(), secret_key.strip()
    if not access_key or not secret_key:
        return '', 'Kling API Key 请填写 accessKey:secretKey（两段密钥只保存在服务端）'
    return encode_jwt_hs256(access_key, secret_key), None


def response_value(payload, *keys):
    if not isinstance(payload, dict):
        return None
    for key in keys:
        value = payload.get(key)
        if value not in (None, ''):
            return value
    for parent in ('output', 'data', 'result'):
        nested = payload.get(parent)
        if isinstance(nested, dict):
            value = response_value(nested, *keys)
            if value not in (None, ''):
                return value
    return None


def extract_provider_job_id(payload):
    return extract_task_id(payload)


def extract_provider_video_url(payload, response_url=''):
    value = response_value(payload, 'video_url', 'videoUrl', 'watermark_free_url', 'video')
    if isinstance(value, dict):
        value = value.get('url')
    if (isinstance(response_url, str) and response_url.startswith(('https://', 'http://'))
            and isinstance(value, str) and value.startswith('/') and not value.startswith('//')
            and '\\' not in value and not any(ord(c) < 32 for c in value)):
        return urljoin(response_url, value)
    return extract_video_url(payload)


def extract_provider_progress(payload):
    value = response_value(payload, 'progress', 'percent', 'percentage')
    # ★ 有的平台把进度写成**百分比字符串**（lk888 的 /v1/skills/task-status 返回 "50%"），
    #   直接 float("50%") 会抛 ValueError → 进度静默丢失、退回「不确定滑动」动效。
    text = str(value if value is not None else '').strip().rstrip('%').strip()
    try:
        number = float(text)
        if number <= 1: number *= 100
        return max(0, min(99, int(number)))
    except (TypeError, ValueError):
        return None


def normalize_provider_status(payload):
    """把上游状态收敛成 completed / failed / running / queued。

    ★★ 两个必须按**字段**而不是按词表判的特例（2026-09-25 接入 lk888 统一媒体端点时加）：
      ① `is_final === true` —— `/v1/skills/task-status` 用它标终态，且它的 `status` 是
         **中文**（"生成完成"），不在任何英文词表里；
      ② 该接口的失败判据是 `error != null`，不是 status 文案（平台文档明确写的）。
      所以先按这两个字段判，再走通用词表。
    ★ 另外 `response_value` 按固定键序取**第一个非空值**：该接口同时有 `status`
      （"生成完成"）和 `state`（"success"），老写法取到中文 → 落到兜底 `running`
      → 任务永远"进行中"、进度条永不收敛。改成**把所有候选值都过一遍词表**，任一命中即返回。
    """
    if isinstance(payload, dict) and payload.get('is_final') is True:
        return 'failed' if response_value(payload, 'error') else 'completed'
    values = []
    for key in ('state', 'task_status', 'taskStatus', 'status'):
        raw = str(response_value(payload, key) or '').strip().lower()
        if raw and raw not in values:
            values.append(raw)
    for value in values:
        if value in {'succeed', 'succeeded', 'success', 'completed', 'complete', 'done', 'finished'} \
                or value in {'生成完成', '已完成', '成功'}:
            return 'completed'
        if value in {'failed', 'failure', 'error', 'canceled', 'cancelled', 'rejected'} \
                or value in {'生成失败', '失败', '已取消'}:
            return 'failed'
    for value in values:
        if value in {'running', 'processing', 'in_progress', 'in-progress', 'generating'} \
                or value in {'生成中', '处理中'}:
            return 'running'
        if value in {'queued', 'pending', 'submitted', 'created', 'waiting'} \
                or value in {'排队中', '等待中', '已提交'}:
            return 'queued'
    return 'running' if values else 'queued'






# 可能装着结果资源的数组键
RESOURCE_ARRAY_KEYS = ('data', 'output', 'result', 'images', 'image_urls', 'assets')
# 可能直接装着结果地址的键
RESOURCE_VALUE_KEYS = ('url', 'cover_url', 'image_url', 'video_url', 'watermark_free_url', 'fallback_url')
# 正文里可能夹带结果地址的键
EMBEDDED_URL_TEXT_KEYS = ('', 'content', 'message', 'output', 'output_text', 'response', 'result', 'text')

_MEDIA_URL_PATTERNS = (
    re.compile(r'!\[[^\]]*\]\((https?://[^)\s]+|data:image/[^)\s]+)\)', re.I),
    re.compile(r'\[[^\]]*\]\((https?://[^)\s]+|data:image/[^)\s]+)\)', re.I),
    re.compile(r'(https?://[^\s"\'<>）)]+|data:image/[a-z0-9.+-]+;base64,[a-z0-9+/=]+)', re.I),
)
_MEDIA_FILE_RE = re.compile(r'\.(?:png|jpe?g|webp|gif|mp4|webm|mov|m4v|mp3|wav|m4a|aac|ogg|oga|opus|flac)(?:[?#].*)?$', re.I)
_VIDEO_FILE_RE = re.compile(r'\.(?:mp4|webm|mov|m4v)(?:[?#].*)?$', re.I)
# ★★ 音频扩展名必须一起收（2026-09-25 接音频 media/generate 时补）：
#   `GET /v1/skills/task-status` 把结果放在顶层 `result_url`，音乐生成返回的是 `.mp3`。
#   少了这几个后缀 → `looks_like_media_resource('.mp3')` 判否 → `extract_generation_urls`
#   **整条结果被丢掉**，表现为「任务已完成、但服务端说供应商没返回音频地址」（与视频那边同款坑）。
_MEDIA_AUDIO_RE = re.compile(r'\.(?:mp3|wav|m4a|aac|ogg|oga|opus|flac)(?:[?#].*)?$', re.I)


def looks_like_media_resource(value):
    """像不像一个可用的媒体地址（宽松版：用于把非 URL 的字符串筛掉）。"""
    text = str(value or '').strip()
    if not text:
        return False
    return bool(re.match(r'^(?:https?://|/|blob:|data:(?:image|video|audio)/)', text, re.I)) or bool(_MEDIA_FILE_RE.search(text))


def looks_like_media_file(value):
    """是不是明确指向媒体文件（严格版：用于排序，避免把状态/文档链接当结果）。"""
    text = str(value or '').strip()
    if not text:
        return False
    if re.match(r'^data:(?:image|video|audio)/', text, re.I):
        return True
    return bool(_MEDIA_FILE_RE.search(text)) or bool(re.search(r'/(?:assets|files|media|download)/', text, re.I))


def extract_generation_urls(payload):
    """从任意结构的响应里挖出结果媒体地址。

    既遍历已知容器（data[] / output[] / result.images[] / result.image_urls[] /
    result.assets[]），也扫任意 *_url 键，最后再从正文里用正则抠 URL。
    """
    found = []

    def push(value):
        if isinstance(value, str) and looks_like_media_resource(value):
            found.append(value.strip())

    def push_record(record):
        if not isinstance(record, dict):
            return
        for key in RESOURCE_VALUE_KEYS:
            value = record.get(key)
            if isinstance(value, str):
                push(value)
            elif isinstance(value, dict):
                push(value.get('url'))
        b64 = record.get('b64_json')
        if isinstance(b64, str) and b64:
            # ★ 同样不能写死 `image/png`：上游 b64_json 里也可能是 JPEG。
            #   只解**开头 24 个 base64 字符**（= 18 字节）判魔数，不用把整张图解一遍。
            try:
                prefix = base64.b64decode(b64[:24], validate=False)
            except (binascii.Error, ValueError):
                prefix = b''
            found.append(f'data:{sniff_media_mime(prefix) or "image/png"};base64,{b64}')

    def push_any(value):
        if isinstance(value, str):
            push(value)
        else:
            push_record(value)

    def from_text(value):
        for pattern in _MEDIA_URL_PATTERNS:
            for match in pattern.findall(value):
                push(match)

    def walk(node, key=''):
        if isinstance(node, str):
            lowered = str(key).lower()
            if lowered in ('url', 'image', 'video') or lowered.endswith('_url'):
                push(node)
            elif lowered in EMBEDDED_URL_TEXT_KEYS:
                from_text(node)
            return
        if isinstance(node, list):
            for item in node:
                if key in RESOURCE_ARRAY_KEYS:
                    push_any(item)
                walk(item, key)
            return
        if not isinstance(node, dict):
            return
        push_record(node)
        for entry_key, entry_value in node.items():
            walk(entry_value, str(entry_key).lower())

    if isinstance(payload, dict):
        for container in ('data', 'output'):
            items = payload.get(container)
            if isinstance(items, list):
                for item in items:
                    push_any(item)
        result = payload.get('result')
        if isinstance(result, dict):
            for container in ('images', 'image_urls', 'assets'):
                items = result.get(container)
                if isinstance(items, list):
                    for item in items:
                        push_any(item)
            push_record(result)
        push_record(payload)
    walk(payload)
    return unique_strings(found)


def prefer_media_files(urls):
    """排序偏好：内联 data: URI（无需下载）→ 明确是媒体文件的地址 → 其余兜底。"""
    urls = list(urls or [])
    inline = [url for url in urls if url.lower().startswith('data:')]
    files = [url for url in urls if not url.lower().startswith('data:') and looks_like_media_file(url)]
    rest = [url for url in urls if not url.lower().startswith('data:') and not looks_like_media_file(url)]
    return inline + files + rest


def find_string_by_keys(payload, keys, depth=0):
    """按给定的键名优先级深度遍历，找第一个像媒体地址的字符串值。"""
    if depth > 6:
        return ''
    if isinstance(payload, list):
        for item in payload:
            found = find_string_by_keys(item, keys, depth + 1)
            if found: return found
        return ''
    if not isinstance(payload, dict):
        return ''
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str) and looks_like_media_resource(value):
            return value.strip()
        if isinstance(value, dict):
            inner = value.get('url')
            if isinstance(inner, str) and looks_like_media_resource(inner):
                return inner.strip()
    for value in payload.values():
        found = find_string_by_keys(value, keys, depth + 1)
        if found: return found
    return ''


def extract_video_url(payload):
    """视频结果地址。优先按视频相关键名找，其次找带视频扩展名的地址。

    刻意不接受相对路径（`/api/...`）—— 拿不到 base 就没法播放，属于误报。
    """
    candidate = find_string_by_keys(payload, ('video_url', 'videoUrl', 'watermark_free_url', 'video', 'url'))
    if candidate and re.match(r'^(?:https?://|data:video/)', candidate, re.I):
        return candidate[:4000]
    for url in extract_generation_urls(payload):
        if _VIDEO_FILE_RE.search(url) or url.startswith('data:video/'):
            return url[:4000]
    return ''


def extract_text_content(payload):
    """从响应里取文本（对齐 FTV 的 7 级兜底）。"""
    def flatten(value):
        if isinstance(value, str):
            return value
        if isinstance(value, list):
            parts = []
            for part in value:
                if isinstance(part, str):
                    parts.append(part)
                elif isinstance(part, dict):
                    parts.append(str(part.get('text') or part.get('content') or part.get('value') or ''))
            return ''.join(parts)
        return ''

    if not isinstance(payload, dict):
        return ''
    for key in ('output_text', 'text'):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    choices = payload.get('choices')
    if isinstance(choices, list) and choices:
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            message = choice.get('message') if isinstance(choice.get('message'), dict) else {}
            delta = choice.get('delta') if isinstance(choice.get('delta'), dict) else {}
            for candidate in (flatten(message.get('content')), flatten(delta.get('content')), flatten(choice.get('text'))):
                if candidate.strip():
                    return candidate.strip()
    elif isinstance(payload.get('message'), str) and payload['message'].strip():
        return payload['message'].strip()
    output = payload.get('output')
    if isinstance(output, list):
        for item in output:
            if isinstance(item, dict):
                candidate = flatten(item.get('content')) or flatten(item.get('text'))
                if candidate.strip():
                    return candidate.strip()
    return ''


def extract_task_id(payload):
    """任务 ID：task_id / taskId / job_id / request_id / id，并递归进 data（对齐 FTV）。"""
    keys = ('task_id', 'taskId', 'job_id', 'jobId', 'request_id', 'requestId', 'id')

    def search(node, depth=0):
        if depth > 4 or not isinstance(node, dict):
            return ''
        for key in keys:
            value = node.get(key)
            if isinstance(value, (str, int)) and str(value).strip():
                return str(value).strip()
        for key in ('data', 'output', 'result', 'response'):
            nested = node.get(key)
            if isinstance(nested, list):
                for item in nested:
                    found = search(item, depth + 1)
                    if found: return found
            else:
                found = search(nested, depth + 1)
                if found: return found
        return ''

    return search(payload)


def extract_failure_reason(payload):
    """失败原因：fail_reason → failure_reason → error_message → message（对齐 FTV）。"""
    value = response_value(payload, 'fail_reason', 'failure_reason', 'error_message', 'error_detail', 'message')
    return str(value).strip() if value not in (None, '') else ''


def provider_base_url(entry):
    return str(entry.get('baseUrl') or '').strip().rstrip('/')


def provider_image_value(images):
    for item in images if isinstance(images, list) else []:
        data = str(item or '').strip()
        if data.startswith('data:image/') and len(data) <= VIDEO_MAX_IMAGE:
            return data
        if data.startswith('http://') or data.startswith('https://'):
            return data[:4000]
    return ''


def provider_image_values(images):
    """Keep the wire order, including explicit repeated frames."""
    values = []
    for item in images if isinstance(images, list) else []:
        data = str(item or '').strip()
        if data.startswith('data:image/') and len(data) <= VIDEO_MAX_IMAGE:
            values.append(data)
        elif data.startswith('http://') or data.startswith('https://'):
            values.append(data[:4000])
    return values


# ★★★ r873：「输入视频」（源视频）—— 视频超分 / 视频编辑 / 视频续写这类模型的**必传**素材。
#   与参考图是两码事：参考图进 `referenceImages`（前端收集、走图片键位），
#   源视频必须是**可公开访问的 URL**（上游明确写了「视频文件仍需传 URL」，不接受 base64）。
#   实测（`_upspec/video-enhance.json`）：`video_url` 是 `type=upload` + `required=true`。
VIDEO_INPUT_VIDEO_MAX_LEN = 4000
VIDEO_PROVIDER_UPLOAD_LIMIT = 25 * 1024 * 1024


def accepts_video_reference_url(entry):
    if media_generate_entry(entry):
        return True
    profile = entry.get('requestProfile')
    if profile in ('zhongheng-video', 'sanyuan-video'):
        return False
    protocol = 'openai-video' if profile == 'async-video-task' else entry.get('protocol') or 'openai-video'
    # The generic adapter can attach an optional video_url as well as a required video slot.
    return protocol in ('openai-video', 'openai', 'kling', 'dashscope')


def video_provider_upload_path(entry):
    if 'file-upload' in reference_modes(entry) and 'video' in (entry.get('fileUploadMediaKinds') or []):
        return str(entry.get('fileUploadPath') or '').strip() or DEFAULT_FILE_UPLOAD_PATH
    return ''


def direct_video_files(entry):
    return entry.get('requestProfile') in ('zhongheng-video','sanyuan-video','comfyui-video-edit') or video_reference_format(entry) == 'inline'


def supports_local_video_reference(entry):
    if direct_video_files(entry):
        return True
    return accepts_video_reference_url(entry) and bool(
        video_provider_upload_path(entry) or video_reference_store.configured() or video_reference_store.can_use_original(entry.get('id')))


def video_job_sources(entry, user_id, values):
    """Keep validated local asset IDs in durable jobs, not expiring delivery URLs."""
    if not isinstance(values, list) or not values:
        return []
    sources = []
    for source in values:
        if isinstance(source, str) and len(source) <= VIDEO_INPUT_VIDEO_MAX_LEN:
            if source.startswith(('https://', 'http://')):
                sources.append(source)
                continue
            if source.startswith('/media/'):
                direct_upload = direct_video_files(entry)
                if not direct_upload and not accepts_video_reference_url(entry):
                    raise ValueError('该模型接口未声明可接收参考视频的 HTTPS 字段，请选择支持参考视频的模型。')
                if not supports_local_video_reference(entry):
                    raise ValueError('该供应商需要视频的 HTTPS 直链。可在供应商设置中配置返回链接的视频上传接口，或为本地部署配置私有视频中转存储。')
                media_id = urlparse(source).path.removeprefix('/media/')
                if not MEDIA_SAFE_NAME.fullmatch(media_id):
                    raise ValueError('参考视频文件地址无效')
                validate_new_media(user_id, source)
                file = resolve_media_file(media_id)
                if not file:
                    raise ValueError('参考视频文件不存在')
                if entry.get('requestProfile') == 'zhongheng-video' and file.stat().st_size > VIDEO_PROVIDER_UPLOAD_LIMIT:
                    raise ValueError('参考视频超过上游 25 MB 限制')
                if not direct_upload and video_provider_upload_path(entry) and file.stat().st_size > 100 * 1024 * 1024:
                    raise ValueError('上传的参考视频超过 100 MB 限制')
                from file_formats import validate_asset_media
                validate_asset_media('video', path=file)
                sources.append('/media/' + media_id)
                continue
        raise ValueError('源视频需要有效的 HTTP 链接，且不得超过允许的长度')
    return sources


def deliver_video_sources(entry, job):
    sources = job['sourceVideos']
    if not sources or direct_video_files(entry):
        return sources
    has_local = any(source.startswith('/media/') for source in sources)
    if not has_local:
        return sources
    enabled_hevc = video_reference_store.can_use_original(entry.get('id'))
    delivered = []
    for source in sources:
        if not source.startswith('/media/'):
            delivered.append(source)
            continue
        if enabled_hevc:
            with LOCK:
                prior = next((row for row in index_jobs().values()
                              if row.get('userId') == job['userId'] and row.get('videoUrl') == source
                              and row.get('depthOriginalUrl', '').startswith('https://')
                              and float(row.get('depthExpiresAt') or 0) > time.time() + 3600), None)
            if prior:
                delivered.append(prior['depthOriginalUrl'])
                continue
        file = resolve_media_file(source.removeprefix('/media/'))
        if not file:
            raise ValueError('参考视频文件不存在')
        upload_path = video_provider_upload_path(entry)
        if upload_path:
            mime = mimetypes.guess_type(file.name)[0] or 'video/mp4'
            delivered.append(upload_video_bytes(globals(), entry, upload_path, file.read_bytes(), mime))
        else:
            delivered.append(video_reference_store.publish(file, job['userId']))
    return delivered

# 上游对「源视频」这类参数的命名比图片更不统一：单数 `video_url` / 复数 `videos` 都有，
# 还有 `video` 这种裸名。按优先级依次试（`spec_field_candidates` 里登记表声明的 field 排第一）。
VIDEO_INPUT_FIELD_CANDIDATES = ('video_url', 'videoUrl', 'video', 'videos', 'video_urls', 'input_video')


def generic_video_reference_param(entry, schema, sources):
    names = [name for row in spec_input_video_rows(entry) for name in spec_field_candidates(row)]
    names = list(dict.fromkeys([*names, *VIDEO_INPUT_FIELD_CANDIDATES, *VIDEO_UPLOAD_FIELDS['video']]))
    declared = [name for name in names if schema.get(name, {}).get('type') == 'upload']
    key = (declared or names)[0]
    if len(sources) > 1:
        key = next((name for name in declared if name.endswith('s')), key)
    return {key: reference_field_value(key, sources)}


def reference_field_value(name, values, definition=None):
    """Keep legacy scalar fields for one item, never drop additional inputs."""
    if len(values) != 1 or name.endswith('s') or (definition or {}).get('multiple'):
        return list(values)
    return values[0]


def provider_video_value(videos):
    """从候选里取**一个**可用的源视频直链；取不到返回空串。

    ★ 只认 http(s)：上游文档写明「视频文件仍需传 URL」（base64 只对图片/音频开放），
      传 data: 会被判参数格式错误 —— 所以这里**主动丢掉** data: 值，宁可不发让上游报缺参。
    ★ 相对路径（`/media/xxx.mp4`）也丢掉：那是我们自己的源，上游服务器够不到。
    """
    for item in (videos if isinstance(videos, list) else [videos]):
        data = str(item or '').strip()
        if data.startswith('http://') or data.startswith('https://'):
            return data[:VIDEO_INPUT_VIDEO_MAX_LEN]
    return ''


def spec_input_video_rows(entry, kind='video'):
    """登记表里「输入视频」这类行（= 上游 required 的视频上传参数）。

    ★ 判据：行的取值来源只能是**运行时**（用户连线的视频 / 上游生成结果），
      登记表里的 `default` 永远是 null（没有"默认源视频"这种东西）。
      所以这里认两种形态，任一条命中即算：
        ① 行 key 落在 `VIDEO_INPUT_FIELD_CANDIDATES` 里（`video_url` / `videos` …）；
        ② 行声明了 `field`，且 field 也在候选里。
    ★ 返回**空列表**而不是 None：`spec_rows_for_entry` 的 None 语义是"整块没登记"，
      这里没命中只代表"这个模型不需要源视频"，调用方不该因此改走别的分支。
    """
    rows = spec_rows_for_entry(entry, kind) or []
    hits = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        names = {str(row.get('key') or '').strip(), str(row.get('field') or '').strip()}
        if names & set(VIDEO_INPUT_FIELD_CANDIDATES):
            hits.append(row)
    return hits


def entry_needs_input_video(entry, kind='video'):
    """这个模型是不是**必须有**一个源视频才能提交。"""
    return bool(spec_input_video_rows(entry, kind))






VIDEO_REFERENCE_MODES = {
    'text2video', 'singleImage2video', 'frames2video', 'image2video', 'video2video',
    'videoEdit2video', 'audio2video', 'mixed2video', 'videoExtend2video', 'longVideo2video',
}
# 旧存档（r829 及以前）存的是中文标签，读出来要能认 —— 否则老项目一提交就静默退回旧行为。
VIDEO_REFERENCE_MODE_ALIASES = {
    '文生视频': 'text2video', '图生视频': 'singleImage2video',
    '首尾帧': 'frames2video', '首帧': 'frames2video',
    '图片参考': 'image2video', '视频参考': 'video2video', '视频编辑': 'videoEdit2video',
    '音频参考': 'audio2video', '全能参考': 'mixed2video',
    '视频续写': 'videoExtend2video', '超长视频': 'longVideo2video',
}


def normalize_reference_mode(value):
    """把前端/旧存档里的模式值归一成上面那十个 key；认不出来返回空串（= 走旧逻辑）。"""
    raw = str(value or '').strip()
    if not raw:
        return ''
    if raw in VIDEO_REFERENCE_MODES:
        return raw
    return VIDEO_REFERENCE_MODE_ALIASES.get(raw, '')


def video_reference_format(entry):
    """Determine the input layout separately from the model's display name."""
    profile = entry.get('requestProfile')
    if media_generate_entry(entry) or profile in ('sanyuan-video', 'zhongheng-video', 'comfyui-video-edit'):
        return ''
    if profile != 'async-video-task' and entry.get('protocol') in ('kling', 'dashscope'):
        return ''
    model = str(entry.get('model') or '').lower()
    base = urlparse(provider_base_url(entry))
    path = str(entry.get('submitPath') or '').rstrip('/')
    if path.endswith('/contents/generations/tasks') or (
            not path and (base.hostname or '').startswith('ark.') and (base.hostname or '').endswith('.volces.com')):
        return 'ark'
    # Only the built-in gateway documents metadata.content. Third-party routes
    # may declare completely different fields even for an identical model ID.
    if base.netloc == urlparse(BUILTIN_PROVIDER_FIELDS['baseUrl']).netloc:
        if re.match(r'^(doubao|dreamina)-seedance-2[-.]', model):
            return 'seedance'
        if model.startswith('特惠2-'):
            return 'inline'
        if model.startswith('特惠1-'):
            return 'urls'
    return ''


def video_reference_limits(entry):
    """Only report documented hints. Never infer a limit from the protocol or field name."""
    provider = effective_provider_contract(entry)
    doc = upstream_contract(entry)
    limits = dict(doc.get('referenceLimits') or {})
    for kind, names in VIDEO_UPLOAD_FIELDS.items():
        if 'max_' + kind in provider:
            limits[kind] = provider['max_' + kind]
        elif kind not in limits:
            counts = [upload_max_count(field) for field in doc.get('params', [])
                      if field.get('type') == 'upload' and field.get('name') in names]
            if counts and all(count is not None for count in counts):
                limits[kind] = max(counts)
    return limits


def video_payload(job, entry):
    settings = job.get('generationSettings') if isinstance(job.get('generationSettings'), dict) else {}
    # ★ 模式优先：`referenceMode` 认得出就用它判文生 / 图生；认不出（旧存档、没传）再退回 `videoMode`。
    #   这样老项目的请求形态一字不变，新项目才是「选了什么模式就按什么发」。
    #   ★★ 注意 `mode` 在服务端的语义只是「这次请求带不带图」（各协议分支都按 `if image:` 决定字段），
    #      **不等于**用户选的那个模式：音频参考 / 全能参考这些模式可能一张图都不带，
    #      那就必须走 text-to-video，否则会死在下面那句「请先上传或连接一张参考图片」上。
    reference_mode = normalize_reference_mode(settings.get('referenceMode'))
    # ★★★ r873：**源视频模型**（超分 / 视频编辑）不该按「图生视频」判。
    #   它们吃的是视频不是图，硬判 image-to-video 会让请求死在下面那句
    #   「请先上传或连接一张参考图片」上 —— 用户明明连了视频节点，却被告知缺图片。
    #   判据用**登记表**（模型能力），不用 `referenceMode`（用户意图）：模式是"想怎么用素材"，
    #   模型有没有源视频槽是"这个模型支不支持"，两者混用会漏判。
    has_source_video = bool(provider_video_value(job.get('sourceVideos')))
    needs_input_video = entry_needs_input_video(entry)
    if needs_input_video or has_source_video:
        # 带源视频 → 这次请求就是"视频进、视频出"，不再要求参考图（图仍可作附加参考）。
        mode = 'text-to-video' if not provider_image_value(job.get('referenceImages')) else 'image-to-video'
    elif reference_mode == 'text2video':
        mode = 'text-to-video'
    elif reference_mode:
        mode = 'image-to-video' if provider_image_value(job.get('referenceImages')) else 'text-to-video'
    else:
        mode = 'text-to-video' if settings.get('videoMode') == 'text-to-video' else 'image-to-video'
    prompt = str(job.get('prompt') or '').strip()
    image = provider_image_value(job.get('referenceImages'))
    # ★ 首尾帧要**两张**图：第一张是首帧、第二张是尾帧。只有 frames2video 用得上尾帧，
    #   多图参考由下游各协议按完整列表编码，不应把第二张参考图当成尾帧。
    last_frame = ''
    if reference_mode == 'frames2video':
        values = provider_image_values(job.get('referenceImages'))
        if len(values) >= 2:
            last_frame = values[1]
    seconds = parse_video_seconds(settings.get('duration'))



    aspect = str(settings.get('aspectRatio') or '').strip()[:20]
    if aspect.lower() in ('auto', 'adaptive'):
        aspect = ''
    advanced = job.get('advancedSettings') if isinstance(job.get('advancedSettings'), dict) else {}
    negative = str(advanced.get('negativePrompt') or '').strip()
    seed = str(advanced.get('seed') or '').strip()
    # ★★★ r873：源视频（视频超分 / 视频编辑这类模型的必传素材）。
    #   与参考图**两条独立的路**：参考图进 referenceImages（前端只收 image/），
    #   源视频单独放 `sourceVideos`（必须是 http(s) 直链，上游不收 base64）。
    #   ★ 不按 referenceMode 判：模式是"用户想怎么用素材"，而"这个模型有没有源视频槽"是
    #     模型能力（由登记表判）。两者混在一起会出现「选了视频编辑但模型其实不吃视频」的静默错发。
    source_video = provider_video_value(job.get('sourceVideos'))
    return mode, prompt, image, seconds, aspect, negative, seed, last_frame, source_video


def video_param_available(definition, params):
    conditions = definition.get('available_when') or {}
    return all(key not in params or not isinstance(allowed, list)
               or str(params[key]).lower() in [str(value).lower() for value in allowed]
               for key, allowed in conditions.items())


VIDEO_UPLOAD_FIELDS = {
    'image': ('images', 'image', 'image_url', 'image_urls', 'reference_images', 'reference_urls', 'input_image', 'lip_ref_url'),
    'video': ('video_url', 'videos', 'video', 'reference_video', 'source_video', 'clips', 'reference_videos', 'video_urls'),
    'audio': ('audio_url', 'audio', 'sound_file', 'audio_file', 'reference_audio', 'reference_audios', 'audio_urls'),
}


def build_media_video_payload(entry, job, schema):
    """Use the registered model fields; keep media inputs out of protocol fields."""
    settings = job.get('generationSettings') or {}
    advanced = job.get('advancedSettings') or {}
    params = build_media_audio_params(schema, overrides=media_param_overrides(entry))
    params.update(build_media_audio_params(schema,spec=settings.get('modelOptions') or {}))
    semantic = {'aspectRatio': settings.get('aspectRatio'),
                'resolution': settings.get('resolution'), 'duration': settings.get('duration'),
                'count': settings.get('generateCount')}
    video_rows = spec_rows_for_entry(entry, 'video') or []
    # Some native schemas provide duration before the local model registry is configured.
    if 'duration' in schema and not any(row.get('key') == 'duration' for row in video_rows):
        video_rows = [*video_rows, {'key': 'duration', 'field': 'duration'}]
    for row in video_rows:
        key = str(row.get('key') or '')
        value = semantic.get(key)
        if key == 'generateAudio':
            continue  # Resolve audio after setting the reference mode and source uploads.
        for name in spec_field_candidates(row):
            if name not in schema or schema[name].get('type') == 'upload':
                continue
            if key == 'duration' and value not in (None, '', 'auto', 'adaptive', '智能时长', '-1'):
                seconds = requested_video_seconds(value)
                params[name] = seconds if schema[name].get('type') == 'number' else str(seconds)
                break
            if key not in semantic and name in params:
                # User-selected model options take precedence over registry defaults.
                break
            allowed = media_param_options(schema, name)
            text = 'true' if value is True else 'false' if value is False else str(value or '')
            if value in (None, '') or (allowed and text not in allowed):
                value = row.get('default')
            params.update(build_media_audio_params(schema, spec={name: value}))
            break
    for source, name in [('negativePrompt', 'negative_prompt'), ('seed', 'seed')]:
        params.update(build_media_audio_params(schema, spec={name: advanced.get(source)}))
    # The reference mode chooses the provider's declared upload slot, not a guessed field.
    if 'script_name' in schema:
        params.setdefault('script_name', str(job.get('prompt') or '').split('\n')[0][:60])
    reference = str(settings.get('referenceMode') or '')
    if 'mode' in schema:
        allowed_modes = media_param_options(schema, 'mode')
        wanted = 'cankaosheng' if (job.get('sourceVideos') or job.get('sourceAudios') or reference in
                 ('image2video', 'mixed2video', 'video2video', 'videoEdit2video', 'videoExtend2video', 'audio2video')) else 'shouweizhen'
        if reference == 'text2video' and 'wensheng' in allowed_modes:
            wanted = 'wensheng'
        if wanted in allowed_modes:
            params['mode'] = wanted
    if '_quan_neng_mode' in schema and job.get('sourceVideos'):
        subtype = {'videoEdit2video': 'edit', 'videoExtend2video': 'extend'}.get(reference, 'quan_neng')
        if subtype in media_param_options(schema, '_quan_neng_mode'):
            params['_quan_neng_mode'] = subtype
    else:
        params.pop('_quan_neng_mode', None)
    images = provider_image_values(job.get('referenceImages'))
    videos = [url for source in job.get('sourceVideos', []) if (url := provider_video_value(source))]
    audios = [str(x) for x in job.get('sourceAudios', []) if isinstance(x, str) and
              x.startswith(('https://', 'http://', 'data:audio/'))]
    for name, definition in schema.items():
        if not video_param_available(definition, params):
            params.pop(name, None)
            continue
        if definition.get('type') != 'upload':
            continue
        if name in VIDEO_UPLOAD_FIELDS['audio']:
            values = audios
        elif name in VIDEO_UPLOAD_FIELDS['video']:
            values = videos
        elif name in VIDEO_UPLOAD_FIELDS['image']:
            values = images
        else:
            continue
        if values:
            params[name] = reference_field_value(name, values)
    # Catalogue fields may be missing or stale. Use the protocol's default field in that case.
    for kind, values in [('image', images), ('video', videos), ('audio', audios)]:
        names = VIDEO_UPLOAD_FIELDS[kind]
        if values and not any(name in params for name in names):
            field = next((name for name in names if schema.get(name, {}).get('type') == 'upload'), names[0])
            params[field] = reference_field_value(field, values)
    native_audio = set_video_audio_parameter(params, settings, video_rows, schema)
    prompt = video_prompt_with_audio(str(job.get('prompt') or ''), settings, native_audio)
    if 'script_content' in schema and video_param_available(schema['script_content'], params):
        params.setdefault('script_content', prompt)
    return {'model': entry.get('model'), 'prompt': prompt, 'params': params}


def build_media_video_params(entry, job, schema):
    return build_media_video_payload(entry, job, schema)['params']


def submit_video_media_generate(entry, job, trace=None):
    model = str(entry.get('model') or '')
    schema = media_model_schema(entry, model)
    # Gateways without a parameter catalogue still accept the protocol's default media fields.
    payload = build_media_video_payload(entry, job, schema)
    params = payload['params']
    for kind, field in [('image', 'referenceImages'), ('video', 'sourceVideos'), ('audio', 'sourceAudios')]:
        uploads = [params[key] for key in VIDEO_UPLOAD_FIELDS[kind] if key in params]
        error = bound_reference_error(job.get('boundMediaSlots', {}), kind, job.get(field, []), uploads)
        if error:
            return None, error
        values = job.get(field) or []
        if values and not any(value == values or (len(values) == 1 and value == values[0]) for value in uploads):
            label = {'image':'参考图片','video':'参考视频','audio':'参考音频'}[kind]
            return None, f'所选模型当前的请求格式无法传递本次选择的全部{label}。请检查供应商模型配置或更换模型。'
    missing = [str(p.get('label') or name) for name, p in schema.items()
               if p.get('required') and p.get('type') != 'upload' and name != 'prompt' and video_param_available(p, params)
               and params.get(name) in (None, '', [])]
    if missing:
        return None, '该模型还缺少必传素材或参数：' + '、'.join(missing)
    result, hit, error = request_json_candidates(
        [provider_base_url(entry) + '/v1/media/generate'], payload,
        headers=auth_headers(entry, None, {'Content-Type': 'application/json'}),
        timeout=provider_timeout_value(entry, 'videoSubmit', 180))
    if trace is not None:
        trace.update({'endpoint': hit, 'contract': 'media-generate', 'params': sorted(params)})
    if error:
        return None, provider_error(error)
    if not isinstance(result, dict) or str(result.get('code')) != '200':
        return None, '供应商拒绝了本次请求：' + media_error_text(result, entry)
    task_id = extract_task_id(result)
    if not task_id:
        return None, '供应商未返回视频任务号'
    return {'provider': entry.get('provider') or 'media-generate', 'providerProtocol': 'openai',
            'providerJobId': task_id, 'submittedAt': now(), 'progress': 0}, None


def media_video_result_url(payload):
    if not isinstance(payload, dict) or payload.get('error'):
        return ''
    values = [payload.get('result_url')] + list(payload.get('result_urls') or [])
    return next((v[:4000] for v in values if isinstance(v, str) and v.startswith(('https://', 'http://'))), '')


def provider_inline_reference(value, media_kind):
    value = str(value or '')
    if value.startswith('data:' + media_kind + '/'):
        return value
    if value.startswith('/media/'):
        media_id = urlparse(value).path.rsplit('/', 1)[-1]
        validate_new_media(STORAGE_ACTOR.get(), value)
        return media_data_uri(media_id)
    if not value.startswith(('https://', 'http://')):
        raise ValueError('参考素材必须是有效的文件或链接')
    request = urllib_request.Request(value, headers={'Accept': media_kind + '/*'})
    with open_media_url(request, timeout=60) as response:
        mime = response.headers.get_content_type()
        if not mime.startswith(media_kind + '/'):
            raise ValueError('参考素材类型不正确')
        raw = response.read(VIDEO_PROVIDER_UPLOAD_LIMIT + 1)
    if len(raw) > VIDEO_PROVIDER_UPLOAD_LIMIT:
        raise ValueError('参考素材超过 25MB')
    return 'data:' + mime + ';base64,' + base64.b64encode(raw).decode()


def zhongheng_reference(entry, value, media_kind):
    if str(value).startswith('https://'):
        return value
    inline = provider_inline_reference(value, media_kind)
    header, encoded = inline.split(',', 1);mime = header[5:].split(';')[0]
    raw = base64.b64decode(encoded, validate=True)
    if len(raw) > VIDEO_PROVIDER_UPLOAD_LIMIT:
        raise ValueError('参考素材超过上游 25MB 限制')
    boundary = 'CanvasFlow' + uuid.uuid4().hex
    ext = mimetypes.guess_extension(mime) or '.bin'
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="reference{ext}"\r\nContent-Type: {mime}\r\n\r\n'.encode() + raw + f'\r\n--{boundary}--\r\n'.encode())
    status, result, error = http_body_request(provider_base_url(entry) + '/v1/media', body,
        headers=auth_headers(entry, None, {'Content-Type': 'multipart/form-data; boundary=' + boundary}), timeout=90)
    if error or not isinstance(result, dict) or not result.get('success'):
        message = result.get('message') if isinstance(result, dict) else ''
        raise ValueError('参考素材上传失败：' + str(error or message or '上游没有返回文件地址'))
    rows = result.get('data') or []
    url = str(rows[0].get('url') or '') if rows and isinstance(rows[0], dict) else ''
    if not url.startswith('https://'):
        raise ValueError('上游没有返回 HTTPS 素材地址')
    return url


def provider_video_payload(entry, job):
    profile = entry.get('requestProfile');contract = effective_provider_contract(entry)
    settings = job.get('generationSettings') or {};advanced = job.get('advancedSettings') or {}
    raw_duration = settings.get('duration')
    duration = parse_video_seconds(raw_duration) if raw_duration in (None, '', 'auto', 'adaptive', '智能时长', '-1') else requested_video_seconds(raw_duration)
    images = provider_image_values(job.get('referenceImages'))
    sources = job.get('sourceVideos') or []
    videos = sources if profile in ('zhongheng-video', 'sanyuan-video') else [url for source in sources if (url := provider_video_value(source))]
    audios = job.get('sourceAudios') or []
    for kind, values in [('image', images), ('video', videos), ('audio', audios)]:
        original = job.get({'image':'referenceImages','video':'sourceVideos','audio':'sourceAudios'}[kind]) or []
        error = bound_reference_error(job.get('boundMediaSlots', {}), kind, original, [values])
        if error:
            raise ValueError(error)
    if profile == 'zhongheng-video':
        result = {'model': entry['model'], 'prompt': job.get('prompt') or '', 'duration': duration}
        aspect = str(settings.get('aspectRatio') or '16:9')
        if aspect not in ('adaptive', 'auto'):result['ratio'] = aspect
        resolution = str(settings.get('resolution') or contract.get('defaultResolution') or '720p').lower()
        supported = contract.get('resolutions') or []
        result['resolution'] = resolution if resolution in supported or not supported else contract['defaultResolution']
        if advanced.get('negativePrompt'):result['negative_prompt'] = advanced['negativePrompt']
        if settings.get('generateAudio') is not None:result['generate_audio'] = video_audio_enabled(settings['generateAudio'])
        image_urls = [zhongheng_reference(entry, v, 'image') for v in images]
        if settings.get('referenceMode') == 'frames2video' and image_urls:
            result['start_frame'] = image_urls[0]
            if len(image_urls) > 1:result['end_frame'] = image_urls[1]
            if len(image_urls) > 2:result['images'] = image_urls[2:]
        elif image_urls:result['images'] = image_urls
        if videos:result['reference_videos'] = [zhongheng_reference(entry, v, 'video') for v in videos]
        if audios:result['reference_audios'] = [zhongheng_reference(entry, v, 'audio') for v in audios]
        return '/v1/videos', result
    # The workflow API uses base64 inputs, POST polling, and authenticated downloads.
    result = {'workflow': entry['model'], 'prompt': video_prompt_with_audio(job.get('prompt') or '', settings), 'duration': duration,
              'context_ir_enabled': False}
    resolutions = contract.get('resolutions') or []
    wanted = str(settings.get('resolution') or '')
    if wanted not in resolutions:
        tier = wanted.lower().replace('p', '')
        orientation = '竖' if str(settings.get('aspectRatio') or '9:16') in ('9:16','3:4','2:3') else '横'
        wanted = next((r for r in resolutions if r.lower().startswith(tier) and r.endswith(orientation)), contract.get('defaultResolution'))
    if wanted and not contract.get('omitResolution'):result['resolution'] = wanted
    if images:result['image_data_urls'] = [provider_inline_reference(v, 'image') for v in images]
    if videos:result['video_data_urls'] = [provider_inline_reference(v, 'video') for v in videos]
    if audios:result['audio_data_urls'] = [provider_inline_reference(v, 'audio') for v in audios]
    if str(advanced.get('seed') or '').isdigit():result['seed'] = int(advanced['seed'])
    return '/v1/video/generate', result


def submit_provider_video(entry, job, trace=None):
    try:
        path, body = provider_video_payload(entry, job)
    except (ValueError, KeyError) as error:
        return None, str(error)
    headers = auth_headers(entry, None, {'Content-Type':'application/json'})
    if entry.get('requestProfile') == 'zhongheng-video':headers['Idempotency-Key'] = str(job.get('id') or uuid.uuid4().hex)
    url = provider_base_url(entry) + path
    status, result, error = http_json_request(url, body, headers=headers, method='POST', timeout=180)
    if trace is not None:trace['endpoint'] = url
    if error:return None, provider_error(error)
    if not isinstance(result, dict) or result.get('ok') is False or result.get('success') is False:
        return None, provider_error(str((result or {}).get('error') or (result or {}).get('message') or '上游拒绝任务'), entry)
    task_id = result.get('event_id') if entry.get('requestProfile') == 'sanyuan-video' else result.get('task_id')
    if not task_id:return None, '上游没有返回任务号'
    return {'providerJobId':str(task_id),'providerProtocol':'openai','submittedAt':now(),'progress':0}, None


def provider_video_status(entry, job):
    task_id = str(job.get('providerJobId') or '');base = provider_base_url(entry)
    if entry.get('requestProfile') == 'zhongheng-video':
        status, result, error = http_json_request(base + '/v1/tasks/' + quote(task_id, safe=''),
                                                headers=auth_headers(entry), timeout=60)
        return result, error, ''
    status, result, error = http_json_request(base + '/v1/video/check', {'event_id':task_id},
        headers=auth_headers(entry, None, {'Content-Type':'application/json'}), method='POST', timeout=60)
    if error or not isinstance(result,dict) or result.get('ok') is False:
        return {}, error or str((result or {}).get('error') or '查询任务失败'), ''
    if result.get('status') == 'done':
        path = str(result.get('download_url') or '')
        if not path.startswith('/v1/video/file/'):
            return {}, '任务完成但上游没有返回有效的下载地址', ''
        request = urllib_request.Request(base + path, headers=auth_headers(entry))
        with open_media_url(request, timeout=MEDIA_FETCH_TIMEOUT) as response:
            chunks = [];total = 0
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:break
                total += len(chunk)
                if total > MEDIA_FETCH_MAX_BYTES:raise ValueError('视频文件过大')
                chunks.append(chunk)
        saved = save_media_blob(b''.join(chunks), 'video/mp4', name=(job.get('id') or 'video') + '.mp4')
        result = {'status':'succeeded', 'canvasflow_local_video':saved['url']}
    return result, None, ''


def ark_task_url(entry):
    base = provider_base_url(entry)
    path = str(entry.get('submitPath') or '').strip()
    if path.startswith(('https://', 'http://')):
        return path.rstrip('/')
    if not path:
        path = 'contents/generations/tasks' if base.endswith('/api/v3') else 'api/v3/contents/generations/tasks'
    if base.endswith('/api/v3') and path.lstrip('/').startswith('api/v3/'):
        base = base[:-7]
    return base + '/' + path.strip('/')


def deliver_video_images(entry, job, wire_images):
    """Only URL-based gateways require a separate upload. Keep local IDs in saved jobs."""
    if video_reference_format(entry) not in ('seedance', 'urls'):
        return wire_images
    upload = 'file-upload' in reference_modes(entry) and 'image' in (entry.get('fileUploadMediaKinds') or ['image'])
    delivered = []
    for index, value in enumerate(wire_images):
        if value.startswith('https://'):
            delivered.append(value)
            continue
        if upload:
            inline = provider_inline_reference(value, 'image')
            mime, raw = decode_data_uri(inline)
            path = entry.get('fileUploadPath') or DEFAULT_FILE_UPLOAD_PATH
            url = upload_video_bytes(globals(), entry, path, raw, mime)
        elif video_reference_store.configured() and job['referenceImages'][index].startswith('/media/'):
            file = resolve_media_file(job['referenceImages'][index].removeprefix('/media/'))
            if not file:
                raise ValueError('参考图片文件不存在')
            url = video_reference_store.publish(file, job['userId'])
        else:
            raise ValueError(f'第 {index + 1} 张参考图片需要 HTTPS 直链。请在供应商设置中配置能返回 HTTPS 链接的图片上传接口，或使用私有中转存储。')
        if not url.startswith('https://'):
            raise ValueError('图片上传接口没有返回 HTTPS 直链，请检查供应商配置。')
        delivered.append(url)
    return delivered


def seedance_video_request(entry, job, native, seconds, aspect):
    settings = job.get('generationSettings') or {}
    mode = normalize_reference_mode(settings.get('referenceMode'))
    options = {}
    if aspect:
        options['ratio'] = aspect
    if settings.get('resolution'):
        options['resolution'] = str(settings['resolution']).lower()
    if settings.get('generateAudio') is not None:
        options['generate_audio'] = video_audio_enabled(settings['generateAudio'])
    seed = str((job.get('advancedSettings') or {}).get('seed') or '')
    if native and seed.isdigit():
        options['seed'] = int(seed)
    content = []
    for kind, field in [('image','referenceImages'), ('video','sourceVideos'), ('audio','sourceAudios')]:
        refs = job.get(field) or []
        issue = bound_reference_error(job.get('boundMediaSlots', {}), kind, refs, [refs])
        if issue:
            raise ValueError(issue)
        for index, url in enumerate(refs):
            role = 'reference_' + kind
            if kind == 'image' and index == 0 and mode in ('singleImage2video','frames2video'):
                role = 'first_frame'
            elif kind == 'image' and index == 1 and mode == 'frames2video':
                role = 'last_frame'
            key = kind + '_url'
            content.append({'type':key, key:{'url':url}, 'role':role})
    if native:
        return {'model':entry['model'], 'duration':int(seconds), **options,
                'content':[{'type':'text','text':job['prompt']}, *content]}
    if content:
        options['content'] = content
    return {'model':entry['model'], 'prompt':job['prompt'], 'seconds':format(seconds,'g'), 'metadata':options}


def generic_video_images(job, schema):
    images = provider_image_values(job.get('referenceImages'))
    if len(images) != len(job.get('referenceImages') or []):
        raise ValueError('有参考图片无法读取，请检查图片格式和大小。')
    fields = ('images','image_urls','reference_images','reference_urls','input_reference','image_url','input_image','image')
    field = next((name for name in fields if schema.get(name, {}).get('type') == 'upload'),
                 'input_reference' if len(images) == 1 else 'images')
    definition = schema.get(field, {})
    if (upload_max_count(definition) or 0) > 1:
        return {field:images}
    return {field:reference_field_value(field, images, definition)}


def retail_video_request(entry, job, layout, seconds, aspect):
    settings = job.get('generationSettings') or {}
    images = job.get('referenceImages') or []
    videos = job.get('sourceVideos') or []
    audios = job.get('sourceAudios') or []
    payload = {'model':entry['model'], 'prompt':job['prompt'], 'duration':int(seconds)}
    if settings.get('resolution'):
        payload['resolution'] = str(settings['resolution']).lower()
    if layout == 'inline':
        if payload.get('resolution') and not payload['resolution'].endswith(('横','竖')):
            payload['resolution'] += '竖' if aspect in ('9:16','3:4','2:3') else '横'
        seed = str((job.get('advancedSettings') or {}).get('seed') or '')
        if seed.isdigit():
            payload['seed'] = int(seed)
        if videos:
            payload['video_data_urls'] = [provider_inline_reference(v, 'video') for v in videos]
        if images:
            payload['image_data_urls'] = [provider_inline_reference(v, 'image') for v in images]
        if audios:
            payload['audio_data_urls'] = [provider_inline_reference(v, 'audio') for v in audios]
    else:
        if aspect:
            payload['ratio'] = aspect
        if settings.get('referenceMode') in ('singleImage2video','frames2video') and images:
            payload['start_frame'] = images[0]
            frames = 2 if settings.get('referenceMode') == 'frames2video' else 1
            if frames == 2 and len(images) > 1:
                payload['end_frame'] = images[1]
            if len(images) > frames:
                payload['images'] = images[frames:]
        elif images:
            payload['images'] = images
        if videos:
            payload['reference_videos'] = videos
        if audios:
            payload['reference_audios'] = audios
    return payload


def call_video_submit(entry, job, trace=None):
    if entry.get('requestProfile') == 'comfyui-video-edit':
        import comfyui_video_edit
        try:
            return comfyui_video_edit.submit(_sys.modules[__name__], entry, job), None
        except (ValueError, OSError) as error:
            return None, str(error) if isinstance(error, ValueError) else '无法读取 ComfyUI 参考素材。'
    base = provider_base_url(entry)
    api_key = str(entry.get('apiKey') or '').strip()
    model = str(entry.get('model') or '').strip()
    if not base or not provider_has_credentials(entry) or not model:
        return None, '视频模型配置不完整（接口地址 / API Key / 模型标识）'
    settings = job.get('generationSettings') or {}
    if entry.get('requestProfile') in {'zhongheng-video', 'sanyuan-video'}:
        return submit_provider_video(entry, job, trace)
    if media_generate_entry(entry):
        return submit_video_media_generate(entry, job, trace)
    mode, prompt, image, seconds, aspect, negative, seed, last_frame, source_video = video_payload(job, entry)
    protocol = str(entry.get('protocol') or 'openai-video').lower()
    # 请求形态 = 异步视频任务：这一个模型强制走通用异步任务接口，忽略供应商级协议
    # （同一家供应商里既有标准异步任务模型、又有可灵/百炼专属模型的场景）。
    if str(entry.get('requestProfile') or '').strip() == 'async-video-task':
        protocol = 'openai-video'
    video_rows = spec_rows_for_entry(entry, 'video') or []
    schema = None
    required_slots = job.get('boundMediaSlots', {})
    headers = {}
    layout = video_reference_format(entry)
    if layout:
        try:
            if layout in ('ark','seedance'):
                payload = seedance_video_request(entry, job, layout == 'ark', seconds, aspect)
            else:
                payload = retail_video_request(entry, job, layout, seconds, aspect)
        except ValueError as error:
            return None, str(error)
        headers = auth_headers(entry, api_key)
    elif protocol == 'kling':
        token, error = kling_auth(api_key)
        if error: return None, error
        headers = {'Authorization': f'Bearer {token}'}
        path = '/v1/videos/image2video' if mode == 'image-to-video' else '/v1/videos/text2video'
        payload = {'model_name': model, 'prompt': prompt, 'duration': format(seconds, 'g')}
        if aspect: payload['aspect_ratio'] = aspect
        if image: payload['image'] = image
        # ★ r830：可灵的 image2video 用 `image_tail` 承载尾帧（首尾帧模式的官方字段名）。
        if last_frame: payload['image_tail'] = last_frame
        if negative: payload['negative_prompt'] = negative
        if seed.isdigit(): payload['seed'] = int(seed)
        submit_urls = [f'{base}{path}']
    elif protocol == 'dashscope':
        headers = auth_headers(entry, api_key, {'X-DashScope-Async': 'enable'})
        parameters = {'duration': seconds}
        if aspect: parameters['size'] = video_size(aspect)
        payload = {'model': model, 'input': {'prompt': prompt}, 'parameters': parameters}
        if image: payload['input']['img_url'] = image
        # ★ r830：百炼的「首尾帧」是独立模型（`*-kf2v-*`），字段是 first_frame_url / last_frame_url。
        #   只有模型名里带 kf2v 才走这套 —— 别的模型塞进去会被判非法参数。
        if last_frame and 'kf2v' in model.lower():
            payload['input'].pop('img_url', None)
            payload['input']['first_frame_url'] = image
            payload['input']['last_frame_url'] = last_frame
        if negative: payload['parameters']['negative_prompt'] = negative
        if seed.isdigit(): payload['parameters']['seed'] = int(seed)
        submit_urls = [f'{base}/services/aigc/video-generation/video-synthesis' if not base.endswith('/video-synthesis') else base]
    elif protocol in {'openai-video', 'openai'}:
        headers = auth_headers(entry, api_key)
        # ★★★ r872：时长的上游字段名以**登记表**为准（即梦 3.5 Pro 叫 `audio_duration`，
        #   其余绝大多数叫 `duration`）。以前一律发 `seconds` → 那个模型时长永远发不上去。
        #   `seconds` 仍是兜底（没登记这个模型时行为不变，零回归）。
        # ★★ r873：**登记了但没 duration 行**的模型（视频超分）不该再吃这个兜底 ——
        #   它的时长由源视频决定，发一个它没声明过的 `seconds` 就是纪律①说的"多发一个未声明的键"。
        #   ★ 判据必须用 `spec_rows_registered_for_entry`（**自己**登记过吗）而不是
        #     `spec_rows_for_entry`（含 `'*'` 兜底）—— 否则老模型会落到兜底行、被判成"登记了"、
        #     时长整段停发（实测踩到）。没自己登记 = 零回归，继续发 `seconds`。
        duration_field = spec_semantic_field(entry, 'video', 'duration', 'seconds')
        has_duration_row = any(str((row or {}).get('key') or '').strip() == 'duration' for row in (video_rows or []))
        payload = {'model': model, 'prompt': prompt}
        if not spec_rows_registered_for_entry(entry, 'video') or has_duration_row:
            payload[duration_field] = format(seconds, 'g')
        # ★★★ r873：**其余语义键**（清晰度 / 数量 / 生成音频…）也要有机会进请求体。
        #   起因：视频超分的 `resolution` 是**必传**（720p/1080p/2k/4k/8k），而这条协议分支
        #   以前只映射了 aspectRatio 与 duration —— `resolution` 属于语义键，又被下面那段
        #   「模型专有行」循环 `if key in SPEC_SEMANTIC_KEYS['video']: continue` 排除在外，
        #   于是两头都不管 → 必传参数整段缺失 → 上游 400（用户只看到一句看不懂的参数错误）。
        #   · 值的来源：用户本次选择（`generationSettings.resolution`）→ 没有就用行里的默认值；
        #   · 字段名：行的 `field` 优先（含蛇形/驼峰变体，见 `spec_field_candidates`）；
        #   · **只在 schema 声明过这个键时才发**（纪律①）。拿不到 schema（网络抖动）→ 退回
        #     "按登记表发" —— 登记表本身就是从上游 schema 抓来的，比完全不发更可靠。
        #   · 已在 payload 里的键不覆盖（协议自己映射过的以协议为准：model / prompt / 时长 / size…）。
        #   · 只发**用户真正选过**的值，或行里登记的默认值 —— 空值不发（让上游报缺参，
        #     好过我们瞎填一个它不认的值）。
        #   ★★ 只对**自己登记过**的模型做（`spec_rows_registered_for_entry`）：落到 `'*'` 兜底行的
        #     老模型必须保持升级前的请求体一字不变 —— 实测踩到：不设这道门，兜底行里的
        #     `aspectRatio: adaptive` / `resolution: 480P` / `count: 1` 会被无中生有地塞进
        #     未登记模型的请求体（既有 `aspectRatio: adaptive` 这种上游可能不认的值）。
        schema = media_model_schema(entry, model) if hasattr(entry, 'get') else {}
        has_video_schema = bool(schema)
        job_settings = job.get('generationSettings') if isinstance(job.get('generationSettings'), dict) else {}
        semantic_defaults = {
            'resolution': str(job_settings.get('resolution') or '').strip(),
            'count': str(job_settings.get('generateCount') or '').strip(),
            # ★ 比例也走这一趟：上游字段名不统一（即梦 `ratio` / 多数 `aspect_ratio`），
            #   以前写死发 `size` → 对声明了 `ratio` 的模型等于发了个不存在的键 + 用户选择丢失。
            'aspectRatio': aspect,
        }
        registered = spec_rows_registered_for_entry(entry, 'video')
        for row in video_rows or []:
            key = str((row or {}).get('key') or '').strip()
            if not registered or key in ('duration', 'generateAudio') or key not in SPEC_SEMANTIC_KEYS['video']:
                continue
            value = semantic_defaults.get(key) or row.get('default')
            if value in (None, ''):
                continue
            text = 'true' if value is True else 'false' if value is False else str(value)
            for name in spec_field_candidates(row):
                if name in payload:
                    break
                if has_video_schema and name not in schema:
                    continue
                payload[name] = text
                break
        # ★ 比例：**登记了自己有 aspectRatio 行的模型**由上面那一趟按行里的 field 发（已发出）；
        #   其余（老模型 / 只有 `'*'` 兜底）保持老行为发 `size`，零回归。
        if aspect and not (registered and any(k in payload for k in ('ratio', 'aspect_ratio', 'aspectRatio'))):
            payload['size'] = aspect
        if image:
            try:
                payload.update(generic_video_images(job, schema or {}))
            except ValueError as error:
                return None, str(error)
        if negative: payload['negative_prompt'] = negative
        if seed.isdigit(): payload['seed'] = int(seed)
        # ★ r860：登记表里的**模型专有行**（key 不在 SPEC_SEMANTIC_KEYS['video'] 里的）合并进请求体
        #   —— 这是「后台按模型声明提交参数」的落点（以前只能直接改 ai-models.json）。
        #   · 只在这条协议里合并：`openai-video` 的请求体是我们自己拼的，加字段可控；
        #     kling / dashscope 的字段名与层级是平台钉死的（`parameters.size` 之类），硬塞会 400。
        #   · `setdefault`：协议自己映射过的字段（model / prompt / seconds / size …）不被覆盖。
        #   · 语义键（比例/清晰度/数量/时长）不在这里处理 —— 它们的字段名是**协议级**的，
        #     由上面的映射负责；登记表控制的是「这个模型允许选哪些值」（见前端 applyModelSpecs）。
        for row in (spec_rows_for_entry(entry, 'video') or []):
            key = str((row or {}).get('key') or '').strip()
            if not key or key in SPEC_SEMANTIC_KEYS['video']:
                continue
            value = row.get('default')
            if value in (None, ''):
                continue
            payload.setdefault(str(row.get('field') or key), value)
        # ★★★ r873：源视频（超分 / 视频编辑）。登记表那条行 `default=null`（没有"默认源视频"），
        #   上面那段 `if value in (None, ''): continue` 会跳过它 —— 所以**必须单独写**，
        #   否则「登记了必传源视频」一路静默到上游 400。
        #   字段名：登记行声明的 `field` 优先（含蛇形/驼峰变体），再回落通用候选；
        #   复数名一律传数组（平台点名过：直接传字符串可能被判参数格式错误）。
        if source_video:
            sources = [url for value in job.get('sourceVideos', []) if (url := provider_video_value(value))]
            try:
                payload.update(generic_video_reference_param(entry, schema or {}, sources))
            except ValueError as error:
                return None, str(error)
    else:
        return None, f'不支持的视频协议：{protocol}'
    if protocol in {'openai-video', 'openai'} or layout:
        submit_urls = video_submit_urls(entry, layout)
    audio_params = payload['parameters'] if protocol == 'dashscope' else payload
    seedance_content = layout in ('ark','seedance')
    native_audio = seedance_content or set_video_audio_parameter(audio_params, settings, video_rows, schema, protocol)
    prompt_params = payload['input'] if protocol == 'dashscope' else payload
    if not layout:
        if protocol in ('kling', 'dashscope'):
            # Preserve the protocol's native frame fields and carry any additional references too.
            frames = 2 if 'image_tail' in payload or 'last_frame_url' in prompt_params else int(bool(image))
            remaining = (job.get('referenceImages') or [])[frames:]
            if remaining:
                prompt_params['images'] = remaining
            if source_video:
                prompt_params.update(generic_video_reference_param(entry, {}, job['sourceVideos']))
        audios = job.get('sourceAudios') or []
        if audios:
            field = next((name for name in VIDEO_UPLOAD_FIELDS['audio']
                          if (schema or {}).get(name, {}).get('type') == 'upload'), 'audio_url')
            prompt_params[field] = reference_field_value(field, audios)
    if required_slots and not layout:
        # Only physical input fields count; prompt text and output audio settings cannot carry a reference.
        for kind, field in [('image','referenceImages'),('video','sourceVideos'),('audio','sourceAudios')]:
            if not required_slots.get(kind):
                continue
            names = set(VIDEO_UPLOAD_FIELDS[kind])
            if kind == 'image':
                names.update(('input_reference', 'img_url', 'first_frame_url'))
            if kind == 'video':
                names.update(VIDEO_INPUT_FIELD_CANDIDATES)
                for row in spec_input_video_rows(entry, 'video'):
                    names.update(spec_field_candidates(row))
            uploads = [prompt_params[key] for key in names if key in prompt_params]
            if kind == 'image':
                for first, last in [('image','image_tail'),('first_frame_url','last_frame_url')]:
                    if last in prompt_params:
                        uploads.append([prompt_params.get(first), prompt_params[last], *prompt_params.get('images', [])])
                    elif first in prompt_params and 'images' in prompt_params:
                        uploads.append([prompt_params[first], *prompt_params['images']])
                if 'img_url' in prompt_params and 'images' in prompt_params:
                    uploads.append([prompt_params['img_url'], *prompt_params['images']])
            error = bound_reference_error(required_slots, kind, job.get(field, []), uploads)
            if error:
                return None, error
    if not seedance_content:
        prompt_params['prompt'] = video_prompt_with_audio(prompt_params['prompt'], settings, native_audio)
    result, hit_url, error = request_json_candidates(submit_urls, payload, headers=headers, timeout=provider_timeout_value(entry, 'videoSubmit', 180))
    if trace is not None and hit_url:
        trace['endpoint'] = hit_url
    if error: return None, provider_error(error)
    provider_id = extract_provider_job_id(result)
    video_url = extract_provider_video_url(result, hit_url)
    # 任务模式=同步：提交就该拿到成片地址。拿不到就直接说清楚，
    # 而不是偷偷退回异步轮询 —— 那会让「我明明配了同步」变成一条查不出来的行为差异。
    if str(entry.get('videoTaskMode') or '').strip() == 'sync' and not video_url:
        return None, '已按「同步」任务模式提交，但供应商没有直接返回成片地址；请把任务模式改成「异步」，或确认该供应商支持同步返回'
    if not provider_id and not video_url:
        return None, provider_error(response_value(result, 'message', 'error') or '供应商未返回 task_id 或视频地址', entry)
    submitted = {'provider': entry.get('provider') or protocol, 'providerProtocol': protocol, 'providerJobId': provider_id, 'videoUrl': video_url, 'submittedAt': now(), 'progress': 100 if video_url else 0}
    # 少数供应商是同步返回成片的（提交即有地址）。这条路同样要落盘，
    # 否则「同步返回」这一支会绕过 refresh_video_job 的落盘逻辑，留下会过期的链接。
    if video_url:
        persist_job_video(submitted, entry)
    return submitted, None


def retail_video_base(base, layout):
    prefix = base.removesuffix('/v1')
    group = '/tehui1' if layout == 'urls' else '/tehui2'
    return prefix.removesuffix(group) + group + '/v1'


def video_submit_urls(entry, layout):
    if layout == 'ark':
        return [ark_task_url(entry)]
    base = provider_base_url(entry)
    path = str(entry.get('submitPath') or '').strip()
    if path:
        return [path] if path.startswith('http') else endpoint_candidates(base, path)
    if layout in ('urls', 'inline'):
        return [retail_video_base(base, layout) + '/videos']
    return endpoint_candidates(base, 'videos') + endpoint_candidates(base, 'videos/generations')


def status_endpoint_candidates(entry, job, base, safe_id):
    """异步任务状态查询的候选端点（对齐 FTV）。

    - 显式配了 statusPath（`{task_id}` 或 `{id}` 占位）→ 只用它
    - 之前命中过的路径（记在 job.statusPathHit）→ 直接用，不再每次试一圈
    - 否则按常见形态依次尝试，**项目原有默认 videos/{id} 排第一**（零回归）
    """
    configured = str(entry.get('statusPath') or '').strip()
    if configured:
        path = configured.replace('{task_id}', safe_id).replace('{id}', safe_id)
        return [path if path.startswith('http') else f'{base}/{path.lstrip("/")}']
    hit = str(job.get('statusPathHit') or '').strip()
    if hit:
        return [hit.replace('{task_id}', safe_id).replace('{id}', safe_id)]
    layout = video_reference_format(entry)
    if layout == 'ark':
        return [ark_task_url(entry) + '/' + safe_id]
    if layout in ('urls','inline'):
        return [retail_video_base(base, layout) + '/tasks/' + safe_id]
    templates = ['videos/{task_id}', 'videos/generations/{task_id}']
    if model_has_usage(entry, 't2i'):
        templates.append('images/tasks/{task_id}')
    templates.extend(['tasks/{task_id}', 'task/{task_id}', 'async/tasks/{task_id}'])
    candidates = []
    for template in templates:
        candidates.extend(endpoint_candidates(base, template.replace('{task_id}', safe_id)))
    return unique_strings(candidates)


def video_endpoint_preview(entry):
    """视频链路不做在线实测（按次计费高），这里只列出「将会尝试的端点」，方便排查配置。"""
    base = provider_base_url(entry)
    if not base:
        return {'submit': [], 'status': []}
    protocol = str(entry.get('protocol') or 'openai-video').lower()
    if protocol == 'kling':
        return {
            'submit': [f'{base}/v1/videos/text2video', f'{base}/v1/videos/image2video'],
            'status': [f'{base}/v1/videos/{{task_id}}'],
        }
    if protocol == 'dashscope':
        return {
            'submit': [f'{base}/services/aigc/video-generation/video-synthesis'],
            'status': [f'{base}/tasks/{{task_id}}'],
        }
    submit = video_submit_urls(entry, video_reference_format(entry))
    return {
        'submit': unique_strings(submit),
        'status': status_endpoint_candidates(entry, {}, base, '{task_id}'),
    }


def provider_status_request(entry, job):
    """查询异步任务状态。返回 (result, error, 命中的 URL 模板)。

    候选链命中后把 URL 模板记到 job 上，后续轮询就不用再逐个试。
    """
    if job.get('providerProtocol') == 'comfyui-video-edit':
        import comfyui_video_edit
        try:
            return comfyui_video_edit.status(_sys.modules[__name__], job), '', ''
        except (ValueError, StorageError) as error:
            return {}, str(error), ''
    if entry.get('requestProfile') in {'zhongheng-video', 'sanyuan-video'}:
        return provider_video_status(entry, job)
    protocol = str(entry.get('protocol') or 'openai-video').lower()
    provider_id = str(job.get('providerJobId') or '').strip()
    if not provider_id:
        return {}, '供应商任务 ID 缺失', ''
    base = provider_base_url(entry)
    safe_id = quote(provider_id, safe='')
    headers = {}
    if protocol == 'kling':
        token, error = kling_auth(entry.get('apiKey'))
        if error: return {}, error, ''
        headers = {'Authorization': f'Bearer {token}'}
        candidates = [f'{base}/v1/videos/{safe_id}']
    elif protocol == 'dashscope':
        headers = auth_headers(entry, None, {'X-DashScope-Async': 'enable'})
        candidates = [f'{base}/tasks/{safe_id}']
    else:
        headers = auth_headers(entry)
        candidates = status_endpoint_candidates(entry, job, base, safe_id)
    last_error = ''
    for url in candidates:
        status, result, error = http_json_request(url, headers=headers,
                                timeout=provider_timeout_value(entry, 'statusPoll', 60))
        if not error:
            if media_generate_entry(entry):
                failure = media_status_payload_error(result, entry)
                if failure: return {}, failure, ''
            return result, None, url.replace(safe_id, '{task_id}')
        last_error = error
        if status in (401, 403):
            break
    return {}, last_error or '无法查询任务状态', ''


def defer_overdue_poll(job, entry, setting, default_minutes, start_key):
    """A local wait limit cannot establish the result of an upstream task."""
    try:
        stamp = datetime.fromisoformat(job.get(start_key) or '')
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return False
    minutes = provider_timeout_value(entry, setting, default_minutes) if entry else default_minutes
    elapsed = (datetime.now(timezone.utc) - stamp).total_seconds()
    if not minutes or elapsed <= minutes * 60:
        return False
    if not job.get('providerJobId'):
        job.update(status='failed', stage='failed', error=f'等待超过 {minutes} 分钟仍未完成，已停止跟踪')
        return True
    # Check immediately on reopen, then reduce automatic polling to once a minute.
    current_time = int(time.time())
    last = job.get('overduePollAt', 0)
    if isinstance(last, (int, float)) and 0 <= current_time - last < 60:
        return True
    job['overduePollAt'] = current_time
    return False


def refresh_video_job(job):
    current = dict(job)
    if current.get('status') in {'completed', 'failed'}:
        if current.get('status') == 'completed':
            current['progress'] = 100
        # 已完成/已失败的任务不再轮询供应商，但**落盘这件事还没做**就得补。
        # 这段专门兜两类历史遗留：
        #   ① 落盘功能上线**之前**生成的任务，手上还是会过期的供应商地址；
        #   ② 上一次落盘失败（供应商暂时 5xx）留下的，下次刷新有机会自愈。
        # 没有这段的话，「已完成」会变成一个永不修补的终态 —— 视频能看几天，
        # 然后链接一过期就永久黑掉，而且没有任何报错。
        if current.get('status') == 'completed' and str(current.get('videoUrl') or '').strip() \
                and not str(current.get('videoUrl') or '').startswith('/media/'):
            persist_job_video(current)
        return current
    entry = next((item for item in read_ai_models() if item.get('id') == current.get('modelId') and model_has_usage(item, 'video')), None)
    # ★ r803：后台轮询也要吃「发起者自己那套超时」。
    #   这条路径走的是 read_ai_models()（全量），**不经过** visible_ai_models 的注入出口，
    #   所以这里补一次投影 —— job 里存了 userId（见 create_video_job），历史 job 没有则回落全局。
    entry = with_user_timeouts(entry, current.get('userId'))
    if not entry:
        current.update({'status': 'failed', 'progress': 0, 'error': '视频模型已被删除或停用'})
        return current
    if current.get('videoUrl'):
        current.update({'status': 'completed', 'progress': 100, 'simulated': False})
        return current
    if defer_overdue_poll(current, entry, 'videoTotalWait', 20, 'submittedAt'):
        return current
    result, error, status_path_hit = provider_status_request(entry, current)
    if error:
        # A query failure says nothing about whether the upstream task succeeded.
        # Keep polling until its business status or the total-wait deadline is known.
        current.update({'pollError': provider_error(error, entry), 'lastPollErrorAt': now(),
                        'pollErrorCount': int(current.get('pollErrorCount') or 0) + 1, 'simulated': False})
        return current
    for key in ('pollError', 'lastPollErrorAt', 'pollErrorCount'):
        current.pop(key, None)
    if status_path_hit:
        # 记住命中的状态路径，后续轮询直接用它，不再逐个试候选
        current['statusPathHit'] = status_path_hit
    capture_job_metering(current, result)
    provider_status = normalize_provider_status(result)
    video_url = result.get('canvasflow_local_video') or (media_video_result_url(result) if media_generate_entry(entry) else '') or extract_provider_video_url(result, status_path_hit)
    current['progress'] = extract_provider_progress(result) or (100 if video_url else int(current.get('progress') or 0))
    current['status'] = 'completed' if video_url or provider_status == 'completed' else provider_status
    if current['status'] == 'completed':
        current['progress'] = 100
    if video_url:
        current['videoUrl'] = video_url
        # **拿到地址的这一刻就落盘。** 供应商给的链接会过期，晚存不如早存 ——
        # 而且这里已经处在「正在等视频生成」的用户可接受延迟里，多花几秒下载不会更糟。
        # 失败不影响任务成功（视频确实生成好了），只留一笔 videoPersistError。
        persist_job_video(current, entry)
    if current['status'] == 'failed': current['error'] = provider_error(str(result.get('error') or '') or extract_failure_reason(result) or '供应商生成失败', entry)
    current['simulated'] = False
    return current


def completed_media_update(previous, incoming):
    """Allow only a durable-media upgrade of an existing completed result.

    Terminal status, billing and all generation metadata still come from the
    persisted snapshot, so a stale poll cannot undo cancellation or completion.
    """
    merged = dict(previous)
    if previous.get('status') != 'completed' or incoming.get('status') != 'completed':
        return merged
    for kind in ('image', 'video', 'audio'):
        url_key = kind + 'Url'
        source = str(previous.get(kind + 'Data') or previous.get(url_key) or '')
        target = str(incoming.get(url_key) or '')
        recovered = (kind == 'video' and previous.get('providerJobId')
                     and previous.get('providerJobId') == incoming.get('providerJobId'))
        if (not source and not recovered) or (source.startswith('/media/') and resolve_media_file(source.rsplit('/', 1)[-1])):
            continue
        if (recovered and incoming.get('_studioLookup') and source == incoming.get('_studioSource', '')
                and target.startswith(('https://', 'http://'))):
            merged[url_key] = target
            merged.pop('mediaId', None)
            merged.pop('videoPersistError', None)
            if incoming.get('videoPersistError'):
                merged['videoPersistError'] = incoming['videoPersistError']
            continue
        if not target.startswith('/media/') or not resolve_media_file(target.removeprefix('/media/')):
            continue
        merged[url_key] = target
        merged['mediaId'] = target.removeprefix('/media/')
        merged.pop(kind + 'Data', None)
        merged.pop(kind + 'PersistError', None)
    return merged


# The JSONL format remains compatible with older installations and backups.
# The latest immutable snapshot is indexed in memory; direct rewrites by
# history deletion or restore invalidate the index through its file signature.
_JOB_INDEX = {}
_JOB_SIGNATURE = None
_JOB_EXTRA_ROWS = 0
_JOB_NEEDS_COMPACTION = False
_JOB_NEEDS_NEWLINE = False


def job_log_signature():
    try:
        stat = JOBS_FILE.stat()
        return (JOBS_FILE, stat.st_ino, stat.st_size, stat.st_mtime_ns)
    except FileNotFoundError:
        return (JOBS_FILE, None, 0, 0)


def index_jobs():
    global _JOB_INDEX, _JOB_SIGNATURE, _JOB_EXTRA_ROWS, _JOB_NEEDS_COMPACTION, _JOB_NEEDS_NEWLINE
    signature = job_log_signature()
    if signature == _JOB_SIGNATURE:
        return _JOB_INDEX
    snapshots = {}
    count = 0
    changed = False
    trailing = False
    credentials = None
    if signature[2]:
        with JOBS_FILE.open(encoding='utf-8') as stream:
            for line in stream:
                trailing = not line.endswith('\n')
                try:
                    row = json.loads(line)
                except ValueError:
                    continue  # A partial final append never supersedes a valid snapshot.
                if not isinstance(row, dict) or not row.get('id'):
                    continue
                if credentials is None and any(row.get(field) for field in JOB_DIAGNOSTIC_FIELDS):
                    credentials = configured_diagnostic_credentials()
                clean = scrub_job_diagnostics(row, credentials or ())
                # Historical clients marked a locally expired wait as a provider failure.
                if (clean.get('status') == 'failed' and clean.get('providerJobId') and not clean.get('upstreamCancelled')
                        and re.fullmatch(r'等待超过 [0-9.]+ 分钟仍未完成，已停止跟踪', str(clean.get('error') or ''))):
                    clean = {**clean, 'status':'running', 'stage':'running'}
                    clean.pop('error', None)
                changed |= clean != row
                snapshots[row['id']] = clean
                count += 1
    _JOB_INDEX, _JOB_SIGNATURE = snapshots, signature
    _JOB_EXTRA_ROWS = count - len(snapshots)
    _JOB_NEEDS_COMPACTION = changed or (_JOB_EXTRA_ROWS > 0 and signature[2] > 4 * 1024 * 1024)
    _JOB_NEEDS_NEWLINE = trailing
    return snapshots


def append_job(job, *, voice_registration=None, depth_recovery=False):
    """Persist a single changed snapshot; periodically compact atomically."""
    global _JOB_SIGNATURE, _JOB_EXTRA_ROWS, _JOB_NEEDS_COMPACTION, _JOB_NEEDS_NEWLINE
    # A live task restored from an older journal may still carry inline references.
    # Migrate those as it progresses; a malformed legacy reference must not hide the result.
    for field, kind in (('referenceImages', 'image'), ('sourceAudios', 'audio')):
        values = job.get(field)
        if not isinstance(values, list) or not any(isinstance(v, str) and v.startswith('data:') for v in values):
            continue
        durable = list(values)
        for index, value in enumerate(values):
            if isinstance(value, str) and value.startswith('data:'):
                try:
                    durable[index], _ = video_reference_values(job.get('userId') or LOCAL_ID, value, kind)
                except ValueError:
                    pass
        job[field] = durable
    with LOCK:
        snapshots = index_jobs()
        previous = snapshots.get(job['id'])
        job.update(scrub_job_diagnostics(job))
        resume_depth = (depth_recovery and previous and previous.get('status') == 'failed'
                        and previous.get('providerProtocol') == DEPTH_PROTOCOL and previous.get('recoverable')
                        and previous.get('providerJobId') == job.get('providerJobId'))
        if previous and previous.get('status') in {'completed', 'failed'} and not resume_depth:
            merged = completed_media_update(previous, job)
            if voice_registration is not None and previous.get('roleVoiceProfile', {}).get('kind') == 'preview':
                merged['roleVoiceRegistration'] = voice_registration
            job.clear()
            job.update(merged)
        job.pop('_studioLookup', None)
        job.pop('_studioSource', None)
        if job.get('projectId'):
            apply_project_workspace(job, project_workspaces())
        if previous == job and not _JOB_NEEDS_COMPACTION:
            return
        if job.get('charge') and job.get('status') in {'completed', 'failed'}:
            settle_job_charge(job)
        encoded = json.dumps(job, ensure_ascii=False)
        owner = job.get('userId') or job.get('ownerId')
        if globals().get('ACCOUNT_STORAGE') and owner:
            ACCOUNT_STORAGE.ensure(owner, len(encoded.encode('utf-8')) + 1)
        # Complete the durable write before making the new snapshot visible.
        if _JOB_NEEDS_COMPACTION or _JOB_EXTRA_ROWS >= max(32, len(snapshots)):
            temp = JOBS_FILE.with_name(JOBS_FILE.name + '.' + uuid.uuid4().hex + '.tmp')
            try:
                with temp.open('w', encoding='utf-8') as stream:
                    for key, row in snapshots.items():
                        if key != job['id']:
                            stream.write(json.dumps(row, ensure_ascii=False) + '\n')
                    stream.write(encoded + '\n')
                temp.replace(JOBS_FILE)
            finally:
                temp.unlink(missing_ok=True)
            _JOB_EXTRA_ROWS = 0
            _JOB_NEEDS_COMPACTION = False
        else:
            with JOBS_FILE.open('a', encoding='utf-8') as stream:
                stream.write(('\n' if _JOB_NEEDS_NEWLINE else '') + encoded + '\n')
            _JOB_EXTRA_ROWS += int(previous is not None)
        _JOB_NEEDS_NEWLINE = False
        snapshots[job['id']] = json.loads(encoded)
        _JOB_SIGNATURE = job_log_signature()
    scope = GENERATION_REQUEST_CHARGE.get()
    if scope and job.get('charge') and job['charge'].get('holdId') == scope['charge'].get('holdId') and job.get('status') not in {'completed','failed'}:
        scope['deferred'] = True


def attach_generation_guidance(job, incoming):
    tone = incoming.get('styleTone')
    if isinstance(tone, dict):
        selected = {key:{'id':item['id'].strip()[:120]}
                    for key in ('filmStyle', 'palette', 'composition', 'rhythm')
                    if isinstance((item := tone.get(key)), dict) and isinstance(item.get('id'), str)
                    and item['id'].strip()}
        if selected:
            job['styleTone'] = selected
    camera = incoming.get('cameraControl')
    if isinstance(camera, dict) and camera.get('enabled') is True:
        job['cameraControl'] = clean_film_camera(camera)
    presets = incoming.get('cameraPresets')
    if isinstance(presets, list):
        chosen = [{key:item[key].strip()[:limit] for key,limit in (('id',120),('name',120),('prompt',4000))}
                  for item in presets[:24] if isinstance(item, dict)
                  and all(isinstance(item.get(key),str) and item[key].strip() for key in ('id','name','prompt'))]
        if chosen:
            job['cameraPresets'] = chosen


def attach_studio_draft(job, incoming):
    """Keep editable inputs with this workspace job, separate from the provider request."""
    draft = incoming.get('studioDraft')
    if not isinstance(draft, dict):
        return
    settings, refs = {}, {}
    def valid_key(value):
        return (isinstance(value, str) and re.fullmatch(r'[\w.:-]{1,100}', value)
                and value not in {'__proto__', 'constructor', 'prototype'})
    raw_settings = draft.get('settings')
    raw_refs = draft.get('refs')
    for key, value in (raw_settings.items() if isinstance(raw_settings, dict) else ()):
        if valid_key(key) and len(settings) < 128:
            if isinstance(value, str):
                settings[key] = value
            elif ((isinstance(value, int) and value.bit_length() <= 64)
                  or (isinstance(value, float) and math.isfinite(value))):
                settings[key] = value
    for key, values in (raw_refs.items() if isinstance(raw_refs, dict) else ()):
        if not valid_key(key) or not isinstance(values, list):
            continue
        items = []
        for item in values:
            if not isinstance(item, dict) or item.get('kind') not in ('image', 'video', 'audio'):
                continue
            url = item.get('url')
            if not isinstance(url, str) or len(url) > 4000:
                continue
            if not re.fullmatch(r'/media/[\w.-]+', url):
                try:
                    parsed = urlparse(url)
                    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
                        continue
                except ValueError:
                    continue
            items.append({'kind': item['kind'], 'url': url, 'name': str(item.get('name') or '')[:160]})
        refs[key] = items
    snapshot = {'prompt': str(draft.get('prompt') or ''), 'settings': settings, 'refs': refs}
    if len(json.dumps(snapshot, ensure_ascii=False).encode('utf-8')) <= 512000:
        job['studioDraft'] = snapshot
        if settings != raw_settings or refs != raw_refs:
            job['studioDraftPartial'] = True


# Additional reference formats accepted by video providers. These are staging
# inputs, so keep the stricter public gallery upload rules separate.
_VIDEO_REF_EXT = {'image/gif':'.gif', 'image/bmp':'.bmp', 'image/heic':'.heic',
                  'image/tiff':'.tiff', 'audio/ogg':'.ogg', 'audio/flac':'.flac',
                  'audio/aac':'.aac', 'audio/webm':'.weba'}


def extended_reference_mime(raw):
    mime = sniff_media_mime(raw)
    if mime in _VIDEO_REF_EXT:
        return mime
    if raw.startswith((b'II*\0', b'MM\0*')):
        return 'image/tiff'
    if len(raw) >= 7 and raw[0] == 0xff and (raw[1] & 0xf6) == 0xf0:
        return 'audio/aac'
    if mime == 'video/webm' and b'A_OPUS' in raw[:65536] and b'V_VP' not in raw[:65536]:
        return 'audio/webm'
    return ''


def video_reference_values(user_id, value, kind):
    """Keep a reusable local handle in history; inline bytes only on the provider request."""
    if not isinstance(value, str) or len(value) > VIDEO_MAX_IMAGE:
        raise ValueError('参考素材格式无效或文件过大')
    if value.startswith(('https://', 'http://')):
        return value, value
    from file_formats import validate_asset_media
    if value.startswith('/media/'):
        validate_new_media(user_id, value)
        media_id = urlparse(value).path.removeprefix('/media/')
        file = resolve_media_file(media_id)
        if not file or ((file.stat().st_size + 2) // 3) * 4 + 64 > VIDEO_MAX_IMAGE:
            raise ValueError('参考素材文件不存在或过大')
        if file.suffix in _VIDEO_REF_EXT.values():
            raw = file.read_bytes()
            mime = extended_reference_mime(raw)
            if not mime.startswith(kind + '/') or _VIDEO_REF_EXT[mime] != file.suffix:
                raise ValueError('参考素材类型不正确')
            return '/media/' + media_id, 'data:' + mime + ';base64,' + base64.b64encode(raw).decode()
        validate_asset_media(kind, path=file)
        return '/media/' + media_id, media_data_uri(media_id)
    if not value.startswith('data:' + kind + '/'):
        raise ValueError('参考素材需要有效文件或链接')
    mime, raw = decode_data_uri(value)
    if not raw:
        raise ValueError('参考素材内容无效')
    extended = extended_reference_mime(raw)
    if extended and extended.startswith(kind + '/'):
        mime = extended
    else:
        validate_asset_media(kind, data=value)
    saved = save_media_blob(raw, mime, owner_id=user_id)
    return saved['url'], value


def create_video_job(user, incoming, workspace_id='', *, retry_of=None):
    """提交一个视频生成任务。返回 (public_job, failure)。

    `/api/generate`（画布上点「生成」）和对话式 Agent 的 submit_video_job 工具共用这一份，
    避免两条路径对「怎么选模型、怎么记 job」产生分歧。
    failure 形如 {'error':..., 'message':..., 'status': 400}。
    """
    # ★ 与生图同一条约定：带 `presetScene` 时由**服务端**注入提示词正文
    #   （普通用户/VIP 的浏览器里根本没有正文，只传 scene id）；
    #   用户自己写的补充内容拼在后面，一起发。
    preset_scene = str(incoming.get('presetScene') or '').strip()[:80]
    preset_text = preset_prompt_text(preset_scene) if preset_scene else ''
    user_text = str(incoming.get('prompt') or '').strip()
    prompt = '\n'.join([part for part in (preset_text, user_text) if part]).strip()
    settings = incoming.get('generationSettings') if isinstance(incoming.get('generationSettings'), dict) else {}
    model_id = str(settings.get('modelId') or incoming.get('modelId') or '').strip()
    # 必须按「真的能提交」来筛：光看 enabled 会把没填 API Key 的占位模型也算进来，
    # 于是「只有一个可用模型就自动选它」这条兜底会失效 —— 实测踩过：用户有一个启用的
    # 无 Key 演示模型（可灵）+ 一个配好的模型，结果报「还没有启用中的视频模型」，
    # 而用户刚刚才接好一个，非常误导。
    element_edit = settings.get('elementEditMode') in ('replace', 'motion')
    all_video = [item for item in visible_ai_models(user['id']) if model_has_usage(item, 'video') and item.get('enabled')
                 and (element_edit or item.get('requestProfile') != 'comfyui-video-edit')]

    def submittable(item):
        if item.get('requestProfile') == 'comfyui-video-edit':
            return True
        return bool(provider_has_credentials(item) and str(item.get('baseUrl') or '').strip()
                    and str(item.get('model') or '').strip())

    models = [item for item in all_video if submittable(item)]
    entry = next((item for item in models if item.get('id') == model_id), None)
    if not entry and not model_id and len(models) == 1:
        entry = models[0]
        model_id = str(entry.get('id') or '')
    if not entry:
        if not all_video:
            message = '还没有启用中的视频模型，请先在设置里接入一个视频模型'
        elif not models:
            message = '已启用的视频模型都还没配全（缺 API Key / 接口地址 / 模型标识），请到设置里补全'
        else:
            message = '指定的视频模型不可用或没配全，请重新选一个（可以先用 list_models 看看有哪些可用）'
        return None, {'error': 'video_model_not_configured', 'message': message, 'status': 400}
    if not prompt and not upstream_contract(entry).get('promptOptional'):
        return None, {'error': 'missing_prompt', 'message': '请输入视频提示词', 'status': 400}
    if element_edit:
        videos, images = incoming.get('sourceVideos'), incoming.get('referenceImages')
        if not isinstance(videos, list) or not isinstance(images, list):
            return None, {'error':'invalid_reference', 'message':'参考素材需要按顺序提交为列表。', 'status':400}
    try:
        if entry.get('requestProfile') == 'comfyui-video-edit':
            import comfyui_video_edit
            mode = settings.get('elementEditMode')
            if mode not in comfyui_video_edit.available_modes(DATA_DIR,entry):
                raise ValueError('请配置本机 ComfyUI 地址，并安装所选编辑模式的工作流。')
            if any(not str(v).startswith('/media/') for v in videos) or any(
                    not str(img).startswith(('/media/','data:image/')) for img in images):
                raise ValueError('本机 ComfyUI 需要先将视频和参考图导入画布。')
        else:
            validate_generation_contract(entry,'video',incoming,strict=True)
    except ValueError as error:
        return None, {'error':'invalid_model_parameters','message':str(error),'status':400}
    job = {
        'id': f'job-{uuid.uuid4().hex[:10]}', 'kind': 'video', 'userId': user['id'], 'projectId': incoming.get('projectId'),
        'outputId': str(incoming.get('outputId') or '')[:100], 'modelId': model_id, 'provider': entry.get('provider') or entry.get('protocol') or 'video',
        'prompt': prompt, 'status': 'queued', 'progress': 0, 'simulated': False, 'createdAt': now(),
    }
    if retry_of:
        job['retryOf'] = str(retry_of['id'])
        job['retryCount'] = int(retry_of.get('retryCount') or 0) + 1
    # ★ r830：`referenceMode` 必须一起留下来 —— 它是「视频生成模式」的真身
    #   （text2video / singleImage2video / frames2video / image2video / video2video /
    #    videoEdit2video / audio2video / mixed2video / videoExtend2video / longVideo2video）。
    #   漏了它就等于前端选了个模式、服务端完全不知道（旧版就是这个状态：模式只是标签）。
    job['generationSettings'] = {key: settings.get(key) for key in ('modelId', 'videoMode', 'referenceMode', 'aspectRatio', 'resolution', 'duration', 'cameraMove', 'generateAudio', 'audioPreferenceExplicit', 'generateCount', 'modelOptions') if settings.get(key) is not None}
    if element_edit:
        job['generationSettings']['elementEditMode'] = settings['elementEditMode']
    attach_studio_draft(job, incoming)
    attach_generation_guidance(job, incoming)
    if preset_scene:
        job['presetScene'] = preset_scene
    if isinstance(incoming.get('advancedSettings'), dict):
        job['advancedSettings'] = {key: incoming['advancedSettings'].get(key) for key in ('seed', 'motion', 'negativePrompt') if incoming['advancedSettings'].get(key) is not None}
    if isinstance(incoming.get('upstreamInputs'), list):
        job['upstreamInputs'] = [str(item)[:120] for item in incoming['upstreamInputs'] if str(item).strip()]
    images = incoming.get('referenceImages') if isinstance(incoming.get('referenceImages'), list) else []
    try:
        slots = bound_media_slots(incoming)
        if slots:
            job['boundMediaSlots'] = slots
        job['sourceVideos'] = video_job_sources(entry, user['id'], incoming.get('sourceVideos'))
        source_audios = incoming.get('sourceAudios') or []
        if not isinstance(source_audios, list):
            raise ValueError('参考音频列表格式无效')
        stored_refs = {}
        wire_refs = {}
        for key, kind, values in [('referenceImages', 'image', images), ('sourceAudios', 'audio', source_audios)]:
            stored_refs[key], wire_refs[key] = [], []
            for value in values:
                stored, wire = video_reference_values(user['id'], value, kind)
                stored_refs[key].append(stored)
                wire_refs[key].append(wire)
        job.update(stored_refs)
        wire_refs['referenceImages'] = deliver_video_images(entry, job, wire_refs['referenceImages'])
        wire_refs['sourceVideos'] = deliver_video_sources(entry, job)
    except ValueError as error:
        return None, {'error':'invalid_reference', 'message':str(error), 'status':400}
    # ★★ r884：视频在**提交时预扣**（按次 = perCall；按秒 = 请求时长 × perSecond）。
    #   真正的「多退少补」在任务走到终态时由 `settle_job_charge()` 收口 ——
    #   上游回报的实际时长可能和请求的不一样，而且失败必须全额退回。
    #   ★ 预扣放在这里而不是端点层：`/api/generate` 与 Agent 的 submit_video_job 共用这一份，
    #     放端点层必然漏掉一条路径（本项目「多入口一致性」踩过）。
    job['charge'] = open_generation_charge(
        user, entry, prompt_text=prompt, seconds=parse_video_seconds(job['generationSettings'].get('duration')),
        label=entry.get('name'))
    trace = {}
    submitted, error = call_video_submit(entry, {**job, **wire_refs}, trace=trace)
    if error:
        # 提交失败 → 预扣全额退回（用户不该为一次没发出去的请求买单）。
        if job.get('charge'):
            job['charge']['settled'] = False
            settle_generation_charge(job['charge'], failed=True, label=entry.get('name'))
        return None, {'error': 'video_submit_failed', 'message': provider_error(error, entry), 'provider': entry.get('provider') or entry.get('protocol'), 'status': 502}
    if trace.get('usage') is not None:
        job['upstreamUsage'] = trace['usage']
    job.update(submitted)
    job['status'] = 'completed' if job.get('videoUrl') or submitted.get('videoPersistError') else 'queued'
    job['progress'] = 100 if job['status'] == 'completed' else 0
    job['workspaceId'] = workspace_id
    append_job(job)
    return {key: value for key, value in job.items() if key != 'referenceImages'}, None


def latest_jobs(user_id=None, limit=100, project_id=None, workspace_id=None, valid_ids=None):
    """Read one latest snapshot per job, scoped to the signed-in user（以及所在工作区）。"""
    with LOCK:
        rows = list(index_jobs().values())
        workspaces = project_workspaces() if any(row.get('projectId') for row in rows) else {}
    jobs = []
    for snapshot in rows:
        job = apply_project_workspace(local_job(dict(snapshot)), workspaces)
        if user_id and job.get('userId') != user_id:
            continue
        if workspace_id and not in_workspace(job, workspace_id, valid_ids):
            continue
        if project_id and str(job.get('projectId') or '') != project_id:
            continue
        jobs.append(job)
    jobs.sort(key=lambda item: str(item.get('createdAt') or ''), reverse=True)
    return clone(jobs if limit is None else jobs[:max(1, min(int(limit or 100), 200))])


def role_voice_history(jobs, project_id, project=None):
    """Keep distinct designed voices even if the provider returned identical preview bytes."""
    fields = ('id', 'status', 'roleVoiceName', 'roleVoiceProfile', 'audioUrl', 'createdAt', 'error', 'progress', 'prompt')
    rows = [{key: job[key] for key in fields if key in job} for job in jobs
            if job.get('kind') == 'audio' and job.get('roleVoiceName')]
    seen = {row.get('audioUrl') for row in rows}
    if project_id:
        for job in jobs:
            url = job.get('audioUrl')
            if (job.get('kind') == 'audio' and job.get('projectId') == project_id
                    and job.get('status') == 'completed' and url and url not in seen):
                row = {key: job[key] for key in fields if key in job}
                row['audioName'] = str(job.get('prompt') or '项目音频')[:100]
                rows.append(row)
                seen.add(url)
        for node in (project or {}).get('nodes', []):
            url = node.get('audioUrl')
            if node.get('type') == 'audio' and url and url not in seen:
                rows.append({'id': 'node:' + str(node.get('id')), 'status': 'completed', 'audioUrl': url,
                             'audioName': node.get('audioName') or node.get('title') or '项目音频',
                             'createdAt': node.get('createdAt') or ''})
                seen.add(url)
    return sorted(rows, key=lambda row: str(row.get('createdAt') or ''), reverse=True)


# ---------------------------------------------------------------- 图片生成任务（轮询式）
# 图片上游分两类：
#   ① 配了 imageTaskMode=async 的供应商 → 提交拿任务号，进度/结果由 refresh_image_job 查上游（**真进度**）；
#   ② 其余（chat-image / 标准同步协议）→ 没有任务号，由后台线程跑完整生成，
#      期间 progress 保持 None（前端显示不确定动效），但 stage 会真实推进。
# 前端只有一套：提交 → jobId → 轮询 /api/jobs/{id}，按 progress 有没有值决定显示百分比还是阶段文字。
# ★ 参考图（data URI，可能几 MB）**不进 job 快照**（jobs.jsonl 会爆），只放这张内存表；
#   进程重启会丢，那种情况下任务本就无法继续，由总等待超时保护判失败。
IMAGE_JOB_PAYLOADS = {}
IMAGE_JOB_LOCK = threading.Lock()
IMAGE_CALLS_ACTIVE = 0
IMAGE_UPDATE_LEASE_UNTIL = 0.0
ACTIVE_DUB_JOBS = set()


def desktop_image_update_gate(action):
    """The desktop reserves an idle host immediately before opening its installer."""
    global IMAGE_UPDATE_LEASE_UNTIL
    with LOCK, IMAGE_JOB_LOCK:
        busy = bool(IMAGE_CALLS_ACTIVE or IMAGE_JOB_PAYLOADS or ACTIVE_DUB_JOBS) or any(
            job.get('providerProtocol') == DEPTH_PROTOCOL and job.get('status') in ('queued', 'running')
            and not job.get('providerJobId') for job in index_jobs().values())
        if action == 'reserve' and not busy:
            IMAGE_UPDATE_LEASE_UNTIL = time.monotonic() + 60
        elif action == 'release':
            IMAGE_UPDATE_LEASE_UNTIL = 0
        return {'busy': busy}


class ImageUpdateReserved(ValueError):
    """The updater reserved the model service before a request was submitted."""


def track_image_call(function):
    @wraps(function)
    def tracked(*args, **kwargs):
        global IMAGE_CALLS_ACTIVE
        with IMAGE_JOB_LOCK:
            if IMAGE_UPDATE_LEASE_UNTIL > time.monotonic():
                raise ImageUpdateReserved('CanvasFlow 正在安装更新，请在重新打开应用后提交图片任务')
            IMAGE_CALLS_ACTIVE += 1
        try:
            return function(*args, **kwargs)
        finally:
            with IMAGE_JOB_LOCK:
                IMAGE_CALLS_ACTIVE -= 1
    return tracked
# 异步查询路径的探测结果缓存：baseUrl -> 查询路径（'' = 确认不支持）。避免每次生成都探测。
IMAGE_TASK_PATH_CACHE = {}
# 「异步图片任务是否已启用」的探测缓存：baseUrl -> bool。
IMAGE_ASYNC_READY_CACHE = {}
# 「该模型历史中位耗时」缓存：modelId -> (取数时间戳, 秒数)。5 分钟过期。
IMAGE_TYPICAL_CACHE = {}
IMAGE_TYPICAL_TTL = 300


def typical_job_seconds(kind, model_id):
    """该模型历史**成功**任务的中位耗时（秒）；样本不足 3 条返回 0。

    按 `kind`（image / audio）分别统计。用途：上游不返回 progress 时，前端拿
    「已用时间 ÷ 这个值」换算预估进度条 —— 数据来自**真实历史记录**，不是拍脑袋的固定曲线。
    样本不足就不显示预估（宁可不给，不给错的）。
    """
    kind = str(kind or '').strip() or 'image'
    model_id = str(model_id or '').strip()
    if not model_id:
        return 0
    cache_key = f'{kind}:{model_id}'
    cached = IMAGE_TYPICAL_CACHE.get(cache_key)
    if cached and time.monotonic() - cached[0] < IMAGE_TYPICAL_TTL:
        return cached[1]
    durations = []
    try:
        for job in latest_jobs(limit=200):
            if str(job.get('kind') or '') != kind or job.get('modelId') != model_id:
                continue
            if job.get('status') != 'completed':
                continue
            started, done = str(job.get('createdAt') or ''), str(job.get('completedAt') or '')
            if not started or not done:
                continue
            try:
                a = datetime.fromisoformat(started)
                b = datetime.fromisoformat(done)
                if a.tzinfo is None: a = a.replace(tzinfo=timezone.utc)
                if b.tzinfo is None: b = b.replace(tzinfo=timezone.utc)
                seconds = (b - a).total_seconds()
            except (TypeError, ValueError):
                continue
            if 1 <= seconds <= 1800:
                durations.append(seconds)
    except Exception:  # noqa: BLE001 —— 统计失败不该影响任务本身
        return 0
    value = 0
    if len(durations) >= 3:
        durations.sort()
        value = int(durations[len(durations) // 2])
    IMAGE_TYPICAL_CACHE[cache_key] = (time.monotonic(), value)
    return value


def detect_image_async_ready(entry):
    """该供应商的异步图片任务是否**已启用**（不只是端点存在）。

    ★★ 「端点存在」≠「功能启用」：sub2api 的异步功能是**部署级开关**（需配 S3 对象存储），
    未启用时 `/images/tasks/{id}` **仍返回业务级 404**，只有 async 提交端点会明确回
    `404 async image tasks are not enabled`。所以判据必须打在**提交端点**上。

    探测方式：向 async 提交端点发一个**空 prompt + 不存在的 model** 的 POST ——
    双重拒因，必定被业务校验拦下（400/403/503…），**不会创建任务、不消耗额度**；
    只有明确回 `not enabled` 才算未启用。结果按 baseUrl 缓存。
    """
    base_url = str(entry.get('baseUrl') or '').rstrip('/')
    api_key = str(entry.get('apiKey') or '').strip()
    if not base_url or not provider_has_credentials(entry):
        return False
    if base_url in IMAGE_ASYNC_READY_CACHE:
        return IMAGE_ASYNC_READY_CACHE[base_url]
    submit_path = str(entry.get('imageSubmitPath') or '').strip() or '/images/generations/async'
    ready = False
    for url in endpoint_candidates(base_url, submit_path):
        status, payload, error = http_json_request(
            url, {'model': 'canvasflow-probe-not-a-real-model'},
            headers=auth_headers(entry, api_key), timeout=20)
        text = response_text(status, payload, error)
        if 'not enabled' in text:
            ready = False
            break
        if is_route_miss(status, payload, error):
            continue  # 候选路径不对，试下一个
        ready = True   # 进了业务逻辑（400/403/502…）⇒ 功能已启用
        break
    IMAGE_ASYNC_READY_CACHE[base_url] = ready
    return ready


def detect_image_task_path(entry):
    """探测某供应商是否支持「异步图片任务查询」，返回可用查询路径（含 {task_id}）或 ''。

    ★★ 判据是 404 的**响应体语义**，不是状态码 —— 这是唯一零额度消耗的探测方式：
      · 路由级 404（`Invalid URL` / `page not found`）→ 端点不存在；
      · 业务级 404（`IMAGE_TASK_NOT_FOUND` / `task_not_exist`）→ **端点存在**，只是假任务号查不到。
    只试不带 id 的路径会把「支持异步」误判成「不支持」（本项目踩过这个坑）。
    显式配了 imageStatusPath 时直接用它，不探测。
    """
    configured = str(entry.get('imageStatusPath') or '').strip()
    if configured and detect_image_async_ready(entry):
        return configured
    base_url = str(entry.get('baseUrl') or '').rstrip('/')
    api_key = str(entry.get('apiKey') or '').strip()
    if not base_url or not provider_has_credentials(entry):
        return ''
    if base_url in IMAGE_TASK_PATH_CACHE:
        return IMAGE_TASK_PATH_CACHE[base_url]
    # ★ 功能没启用时，查询端点仍会返回业务级 404（看着"端点存在"）—— 先确认启用，否则直接判不支持。
    if not detect_image_async_ready(entry):
        IMAGE_TASK_PATH_CACHE[base_url] = ''
        return ''
    found = ''
    probe_id = 'canvasflow-probe-not-exist'
    for candidate in ('/images/tasks/{task_id}', '/tasks/{task_id}', '/images/generations/{task_id}'):
        path = candidate.replace('{task_id}', probe_id)
        urls = endpoint_candidates(base_url, path)
        status, payload, error, _hit = request_json_first_hit(urls, auth_headers(entry, api_key), 20)
        if status in (401, 403):
            break  # 认证有问题，别再猜路径了
        text = response_text(status, payload, error)
        if is_route_miss(status, payload, error):
            continue  # 所有候选都路由级 404 → 这个路径不存在
        if 'task' in text or 'not_exist' in text or 'not_found' in text:
            found = candidate
            break
    IMAGE_TASK_PATH_CACHE[base_url] = found
    return found


def run_image_job_in_background(job_id):
    """同步协议图片任务：后台线程里跑完整生成，完成后把结果写回 job 快照。"""
    with IMAGE_JOB_LOCK:
        payload = IMAGE_JOB_PAYLOADS.get(job_id)
    if not payload:
        return
    try:
        finish_background_image(payload)
    finally:
        with IMAGE_JOB_LOCK:
            IMAGE_JOB_PAYLOADS.pop(job_id, None)


def finish_background_image(payload):
    job = dict(payload.get('job') or {})
    STORAGE_ACTOR.set(job.get('userId') or job.get('ownerId') or '')
    entry = payload.get('entry') or {}
    try:
        image_data, error = call_image_generation(
            entry, payload.get('prompt'), size=payload.get('size') or '1024x1024',
            reference_image=payload.get('referenceImage'),
            reference_images=payload.get('referenceImages'),
            quality=payload.get('quality'))
        if error or not image_data:
            job.update({'status': 'failed', 'stage': 'failed', 'error': str(error or '生图失败')[:300]})
        else:
            complete_image_job(job, image_data)
    except Exception as exc:  # noqa: BLE001 —— 后台线程绝不能把异常抛出去
        job.update({'status': 'failed', 'stage': 'failed', 'error': str(exc)[:300]})
    try:
        append_job(job)
    except Exception:  # noqa: BLE001
        pass


ROLE_STYLING_SKILLS = {
    'catalog-7efd8f0969b04bf391dc3589f8aebdc9': ('妆造复刻', '三视图+换装+换发型'),
    'catalog-2247c88d1ecc496abdd7d8246eead1bb': ('人设定制造型', '角色一致性定妆师'),
}


def role_styling_prompt(selection, prompt):
    """Resolve the studio action to its packaged Skill and the current image operation."""
    if selection is None:
        return prompt, None
    skill_id = selection.get('skillId') if isinstance(selection, dict) else None
    # Historic projects can have a different catalog namespace for the same immutable template.
    template = skill_id.rsplit('-', 1)[-1] if isinstance(skill_id, str) else ''
    skill_id = 'catalog-' + template
    if skill_id not in ROLE_STYLING_SKILLS:
        raise ValueError('所选造型技能不可用，请重新选择。')
    action, title = ROLE_STYLING_SKILLS[skill_id]
    try:
        bundle_file = PUBLIC_DIR / 'assets' / 'agent-skills' / 'catalog' / template / 'bundle.bin'
        if not PUBLIC_FILES.allowed(bundle_file):
            raise ValueError()
        bundle = json.loads(bundle_file.read_text(encoding='utf-8'))
        files = bundle['files']
        if bundle.get('templateUuid') != template or not any(f['path'] == bundle['primarySkillFilePath'] for f in files):
            raise ValueError()
        documents = []
        for f in files:
            if not isinstance(f['content'], str) or not f['content'].strip():
                raise ValueError()
            documents.append(f"【{f['path']}】\n{f['content']}")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError('本地造型技能包不完整，请修复应用或选择其他技能。') from exc
    requirements = ('本次交付为下述当前视角的一张角色图。采用文件中的造型方法，'
                    '按当前参考图顺序与用户要求执行，保持角色身份；省略示例里的额外交付、拼版和文字。')
    return '\n\n'.join([f'{action} · {title}', *documents, requirements, prompt or '']), {
        'skillId': skill_id, 'name': action, 'title': title, 'version': bundle.get('version', '')
    }


@track_image_call
def create_image_job(user, incoming, workspace_id='', *, job_id=None):
    """提交一个图片生成任务。返回 (public_job, failure)。

    与 /api/ai/image-generate 的同步路径共用同一套模型校验与预设注入规则，
    区别只在「立即等结果」还是「先返回 jobId 再轮询」。
    """
    preset_scene = str(incoming.get('presetScene') or '').strip()[:80]
    preset_text = preset_prompt_text(preset_scene) if preset_scene else ''
    user_text = str(incoming.get('prompt') or '').strip()
    prompt_text = '\n'.join([part for part in (preset_text, user_text) if part]) or None
    try:
        prompt_text, role_skill = role_styling_prompt(incoming.get('roleStyling'), prompt_text)
    except ValueError as exc:
        return None, {'status': 400, 'error': 'invalid_role_styling_skill', 'message': str(exc)}
    model_id = str(incoming.get('modelId') or '').strip()
    entry = next((m for m in visible_ai_models(user['id'])
                  if m.get('id') == model_id and m.get('enabled') and model_has_usage(m, 't2i')), None) if model_id else None
    if not entry:
        return None, {'error': 'ai_model_not_found', 'message': '所选生图模型不存在或未启用，请在管理后台「模型接入」中配置', 'status': 400}
    try:
        entry = image_entry_options(entry, incoming)
    except ValueError as exc:
        return None, {'status': 400, 'error': 'invalid_image_options', 'message': str(exc)}
    size = str(incoming.get('size') or '1024x1024')
    reference_image = incoming.get('referenceImage') if isinstance(incoming.get('referenceImage'), str) else None
    raw_references = incoming.get('referenceImages')
    references = [item for item in raw_references if isinstance(item, str) and item.strip()] if isinstance(raw_references, list) else []
    if entry.get('_outpaint'):
        # Old clients supplied a fixed prompt. Resolve the current template exactly once instead.
        prompt_text = render_outpaint_prompt(entry['_outpaint'])
        preset_scene = 'outpaint'
    if issue := preset_image_input_error(preset_scene, user_text, bool(references or (reference_image or '').strip())):
        return None, {'error':'preset_input_required','message':issue,'status':400}
    quality = incoming.get('quality') if isinstance(incoming.get('quality'), str) else None
    job = {
        'id': job_id or f'job-{uuid.uuid4().hex[:10]}', 'kind': 'image', 'userId': user['id'],
        'projectId': incoming.get('projectId'), 'outputId': str(incoming.get('outputId') or '')[:100],
        'modelId': model_id, 'provider': entry.get('provider') or entry.get('protocol') or 'image',
        'prompt': str(prompt_text or ''), 'size': size,
        'status': 'queued', 'stage': 'submitted', 'progress': None,
        'simulated': False, 'createdAt': now(), 'workspaceId': workspace_id,
    }
    attach_studio_draft(job, incoming)
    attach_generation_guidance(job, incoming)
    if preset_scene:
        job['presetScene'] = preset_scene
    if entry.get('_outpaint'):
        job.update(operation='outpaint', outpaint=entry['_outpaint'], outpaintMode=entry['_outpaintMode'])
    job['inputSummary'] = {'referenceCount': len(references) if references else int(bool(reference_image)),
                           'size': size, 'quality': entry.get('_imageNativeQuality') or image_quality_value(entry.get('model'), quality, entry.get('name')),
                           'modelOptions': incoming.get('modelOptions') or {}}
    if role_skill:
        job['roleStyling'] = role_skill
    job['charge'] = open_generation_charge(user, entry, prompt_text=prompt_text or '', calls=1, label=entry.get('name'))
    # ★ 异步能力判定：显式 `imageTaskMode=async` 优先；没配时**自动探测**
    #   （一次带假任务号的 GET，零额度消耗，按 baseUrl 缓存）——用户不需要手动填配置，
    #   支持轮询的供应商自动走真进度，不支持的自动走后台线程。
    #   `imageTaskMode=sync` 可显式关掉（有些供应商端点存在但行为不靠谱时用）。
    # ★★ 统一媒体端点（/v1/media/generate）是**天生异步**的，没有"一次请求直接拿图"的形态。
    #    所以这里跳过整套能力探测（`detect_image_async_ready` 打的是 `/images/generations/async`，
    #    对这类平台必然路由级 404 → 会误判"不支持异步"→ 回落到后台线程 → 退到 `call_image_generation`
    #    的 `images/*` 路径 —— 而这类模型正是被 `images/*` **路由级拒绝**的（实测原话：
    #    「模型不支持 /v1/images/* 端点，请改用 POST /v1/media/generate」）。
    #    直接钉死：模式=异步，查询接口=平台固定的 `skills/task-status?task_id={task_id}`。
    if media_generate_entry(entry):
        task_mode = 'async'
        status_path = str(entry.get('imageStatusPath') or '').strip() or MEDIA_STATUS_PATH
        media_async_pinned = True
    else:
        task_mode = str(entry.get('imageTaskMode') or '').strip()
        status_path = str(entry.get('imageStatusPath') or '').strip()
        media_async_pinned = False
    if not media_async_pinned and task_mode != 'sync':
        # ★★ 显式配了异步（taskMode 或 statusPath）也要**先确认供应商真的启用了异步**：
        #   否则提交会打在未启用的 async 端点上（404 not enabled）→ 白白生成失败。
        #   这里确认不了就**自动回落同步**，只记一笔 asyncFallback —— 换供应商不用改配置、更不会失败。
        if status_path:
            if not detect_image_async_ready(entry):
                job['asyncFallback'] = '供应商未启用异步图片任务，已自动改用同步提交'
                status_path = ''
        else:
            status_path = detect_image_task_path(entry)
    if task_mode == 'async' or status_path:
        submitted, submit_error = submit_image_generation(
            entry, prompt_text, size=size, reference_image=reference_image,
            reference_images=references, quality=quality)
        provider_id = extract_provider_job_id(submitted) if submitted else ''
        if provider_id:
            job.update({'providerJobId': provider_id, 'providerProtocol': entry.get('protocol') or 'image',
                        'imageStatusPath': status_path, 'status': 'running', 'stage': 'running'})
            append_job(job)
            return job, None
        # ★ 提交已发出但解析不到任务号：**绝不能回落后台线程再生成一次** ——
        #   那等于同一张图提交两遍（真金白银扣两次）。这里就地收敛：
        #   ① 有些供应商的"异步"提交会直接把图带回来 → 就地完成；
        #   ② 否则判失败并把原因写清楚（用户改配置即可，不会静默重复消费）。
        job['submitFallback'] = str(submit_error or '供应商未返回任务号')[:200]
        image_data, image_error = (None, job['submitFallback'])
        if submitted:
            image_data, image_error = finish_image_result(submitted, time.monotonic() + 120)
        if image_data:
            complete_image_job(job, image_data)
        else:
            # ★ 提交阶段就失败（没拿到 submitted）时别说"已按异步模式提交" —— 那会让用户
            #   以为是任务号解析问题，实际是**请求根本没被接受**（参数错误 / 余额不足 / 模型名不对）。
            #   也**不再套一层"供应商拒绝了本次提交"** —— submit_error 本身已经是人话
            #   （如「供应商拒绝了本次请求（code=404）：模型不存在或未启用」），套两层只会更难读。
            message = (str(image_error or '')[:200] if submitted is None
                       else f'已按异步模式提交，但未能取得任务号：{str(image_error or "")[:160]}')
            job.update({'status': 'failed', 'stage': 'failed', 'error': message})
        append_job(job)
        return job, None
    with IMAGE_JOB_LOCK:
        IMAGE_JOB_PAYLOADS[job['id']] = {
            'job': dict(job), 'entry': entry, 'prompt': prompt_text, 'size': size,
            'referenceImage': reference_image, 'referenceImages': references, 'quality': quality,
        }
    job.update({'status': 'running', 'stage': 'running'})
    try:
        append_job(job)
        threading.Thread(target=run_image_job_in_background, args=(job['id'],), daemon=True).start()
    except Exception:
        with IMAGE_JOB_LOCK:
            IMAGE_JOB_PAYLOADS.pop(job['id'], None)
        raise
    return job, None


def refresh_image_job(job):
    """刷新一个图片任务。

    - 有任务号（异步供应商）→ 查上游：写回真实 progress / stage，拿到图就落盘并完成；
    - 无任务号（同步供应商）→ progress 保持 None（前端显示不确定动效），
      完成与否由后台线程写回 job 快照，这里只做总等待超时兜底。
    """
    current = dict(job)
    if current.get('status') in {'completed', 'failed'}:
        return current
    entry = next((item for item in read_ai_models() if item.get('id') == current.get('modelId')), None)
    entry = with_user_timeouts(entry, current.get('userId'))
    if defer_overdue_poll(current, entry, 'imageTotalWait', 3, 'createdAt'):
        return current
    provider_id = str(current.get('providerJobId') or '').strip()
    if not provider_id:
        # 后台线程模式：进度不可知，保持 progress=None；线程完成后会写新的 job 快照。
        return current
    if not entry:
        current.update({'status': 'failed', 'stage': 'failed', 'error': '图片模型已被删除或停用'})
        return current
    base_url = str(entry.get('baseUrl') or '').rstrip('/')
    api_key = str(entry.get('apiKey') or '').strip()
    # 查询路径优先用 job 里存的（可能是自动探测到的），再回落模型配置。
    payload, error, status_code = query_image_task_once(
        entry, provider_id, base_url, api_key,
        status_path=str(current.get('imageStatusPath') or '').strip())
    if error:
        # 单次查询失败不判死（可能是瞬时抖动），由上面的总等待兜底。
        # ★ 例外：统一媒体端点的查询接口**请求级**失败（4xx = 任务号无效 / 越权 / 端点不对）
        #   重试永远不会成功 —— 实测它回 HTTP 400 + `{"error":{"message":"task_id 参数无效"}}`，
        #   而且 `http_json_request` 在 4xx 时把响应体压进 `error`、`payload` 留空 dict，
        #   所以只能按**状态码**判，不能靠解析响应体。5xx 与传输层抖动仍走"不判死"。
        if media_generate_entry(entry) and status_code in (400, 401, 403, 404):
            current.update({'status': 'failed', 'stage': 'failed',
                            'error': f'查询任务状态失败（HTTP {status_code}）：{str(error)[:200]}'})
            return current
        current['stage'] = 'running'
        return current
    # ★ 统一媒体端点的查询接口**出错时**会回 `{code,msg}` 信封（成功时是顶层裸字段、没有 code）。
    #   不识别它 → 状态被判成 queued → 任务一直"排队中"到总超时。这里就地收敛并写明原因。
    if media_generate_entry(entry):
        status_error = media_status_payload_error(payload, entry)
        if status_error:
            current.update({'status': 'failed', 'stage': 'failed',
                            'error': f'查询任务状态失败：{status_error}'})
            return current
    capture_job_metering(current, payload)
    progress = extract_provider_progress(payload)
    if progress is not None:
        current['progress'] = progress
    if prefer_media_files(extract_generation_urls(payload)):
        current['stage'] = 'downloading'
        image_data, image_error = finish_image_result(payload, time.monotonic() + 120)
        if image_error:
            current.update({'status': 'failed', 'stage': 'failed', 'error': image_error})
            return current
        complete_image_job(current, image_data)
        return current
    provider_status = normalize_provider_status(payload)
    if provider_status == 'failed':
        current.update({'status': 'failed', 'stage': 'failed',
                        'error': provider_error(response_value(payload, 'message', 'error') or '供应商生成失败', entry)})
        return current
    # ★ 上游已报完成、却没给可用地址：别再干等到总超时，立刻判失败并写明原因
    #   （视频那边同款处理：「已完成，但供应商未返回视频地址」）。
    if provider_status == 'completed':
        current.update({'status': 'failed', 'stage': 'failed',
                        'error': '供应商已完成，但未返回可用的图片地址'})
        return current
    current['stage'] = 'running'
    if current.get('status') == 'queued':
        current['status'] = 'running'
    return current


# ---------------------------------------------------------------- 音频（TTS）生成任务
# TTS 绝大多数是**秒级同步接口**（一次请求直接返回音频，没有任务号可查），所以这里走
# 「后台线程 + 前端轮询」模式：进度不可知 → 前端按「已用时间」显示（与图片的同步分支一致）。
# ★ 若将来接入异步 TTS（提交拿任务号 + 查询接口），照 create_image_job 的 async 分支加一条即可。
AUDIO_JOB_PAYLOADS = {}
AUDIO_JOB_LOCK = threading.Lock()











AUDIO_SPEC_RESERVED_KEYS = {'model', 'input', 'voice', 'speed', 'response_format', 'mode', 'pitch', 'volume'}
AUDIO_SPEC_KEY_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]{0,40}$')


def sanitize_audio_spec(raw, reserved=None):
    """把前端传来的音频规格收敛成「可安全发往上游的键值对」。

    `reserved` = 「不能被 spec 顶掉的协议字段」集合，**两套形态各不相同**：
      · TTS 形态（默认 `AUDIO_SPEC_RESERVED_KEYS`）：`call_tts` 把 spec 平铺进**顶层** payload，
        所以 model / input / voice / speed / response_format 必须挡住；
      · media/generate 形态（传 `MEDIA_AUDIO_RESERVED_KEYS`）：spec 进**嵌套的 params**，
        只挡 model / prompt —— `speed` / `pitch` 在那边是**模型参数**（speech 类就靠它们），
        沿用 TTS 的保留键会把它们静默剔掉。
    """
    if not isinstance(raw, dict):
        return {}
    reserved = AUDIO_SPEC_RESERVED_KEYS if reserved is None else reserved
    out = {}
    for key, value in raw.items():
        name = str(key or '').strip()
        if not name or name in reserved or not AUDIO_SPEC_KEY_RE.match(name):
            continue
        # 显式挡掉 dunder（`__proto__` / `__class__`…）：它们在 Python dict 里无害，
        # 但这类键从来不是合法的模型参数，收进来只会让上游困惑。
        if name.startswith('__'):
            continue
        if isinstance(value, bool):
            out[name] = value
        elif isinstance(value, (int, float)):
            out[name] = value
        elif isinstance(value, str):
            text = value.strip()
            if text:
                out[name] = text
    return out


_AUDIO_REFERENCE_FIELDS = ('reference_audios', 'reference_audio_urls', 'audio_urls', 'reference_audio',
                           'reference_audio_url', 'audio_url', 'audio_file', 'sound_file')
_AUDIO_MODE_NAMES = {'speech': '配音旁白', 'music': '音乐配乐', 'sound-effect': '音效', 'voice-design': '音色生成'}


@lru_cache(maxsize=1)
def audio_control_catalog():
    with (PUBLIC_DIR / 'audio-model-controls.json').open(encoding='utf-8') as source:
        return json.load(source)


def official_audio_schema(entry):
    key = str(entry.get('model') or '').strip().lower().replace('_', '-')
    return audio_control_catalog().get(key.replace('mureka-v', 'mureka-'), {})


def audio_workflow_capabilities(entry):
    if native_video_dubbing(entry):
        return {'modes': [], 'designModes': [], 'referenceField': '', 'voiceProvider': ''}
    model = str(entry.get('model') or '').lower()
    params = {p.get('name') for p in upstream_contract(entry).get('params', []) if isinstance(p, dict)}
    media = media_generate_entry(entry)
    audio_generation = entry.get('requestProfile') == 'openai-audio-generation'
    if media or audio_generation:
        params.update(row.get('field') or row.get('key') for row in (spec_rows_for_entry(entry, 'audio') or []) if isinstance(row, dict))
    design = []
    ref_field = next((k for k in _AUDIO_REFERENCE_FIELDS if k in params), '') if media or audio_generation else ''
    if native_minimax_voice(entry):
        modes = ['voice-design'] if model == 'minimax-voice-design' else ['speech','voice-design']
        if model == 'minimax-voice-design':
            design = ['text']
        elif model.startswith('speech-2.8-'):
            design = ['clone']
        else:
            design = ['text','clone']
    elif model == 'dubbing_v2' or re.search(r'whisper|transcrib|(?:^|[-_])asr(?:$|[-_])', model):
        modes = []
    elif eleven_voice_model(entry):
        modes, design = ['speech', 'voice-design'], ['text', 'clone']
    elif model in ('eleven_text_to_sound_v2', 'eleven_text_to_sound_v3') and native_eleven_origin(entry):
        modes = ['sound-effect']
    elif re.search(r'suno|mureka|music|lyria|(?:^|[-_ ])udio(?:$|[-_ ])', model) or params.intersection(('lyrics', 'is_instrumental', 'make_instrumental')):
        modes = ['music'] if media or audio_generation else []
    elif re.search(r'(?:sound[-_ ]?effect|text[-_]to[-_]sound|(?:^|[-_])sfx(?:$|[-_]))', model):
        modes = ['sound-effect'] if media or audio_generation else []
    elif re.search(r'(?:voice|speaker)[-_](?:design|clone)', model):
        modes = ['voice-design'] if media or audio_generation else []
        if modes:
            design = ['clone'] if 'clone' in model and ref_field else ([] if 'clone' in model else ['text'])
            if not design:
                modes = []
    else:
        modes = ['speech']
    if model in ('seed-audio-1.0', 'seed-audio-1.5') and (audio_generation or (media and 'lyrics' in params)):
        if 'music' not in modes:
            modes.append('music')
    official_config = official_audio_schema(entry).get('config') or {}
    # The audio/generations adapter routes tasks by mode. A multi-purpose
    # media-generate checkpoint needs a scene field to select these tasks.
    if not native_minimax_voice(entry) and (audio_generation or (media and 'scene' in params)):
        if (official_config.get('audioToolScenes') or {}).get('soundEffect') and 'sound-effect' not in modes:
            modes.append('sound-effect')
        methods = (official_config.get('voiceDesign') or {}).get('modes', [])
        if methods:
            design = [method for method in methods if method == 'text' or (method == 'clone' and ref_field)]
            if design and 'voice-design' not in modes:
                modes.append('voice-design')
    music = {'music': audio_music_controls(model, official_audio_schema(entry), params, audio_generation)} if 'music' in modes else {}
    return {'modes': modes, 'designModes': design, 'referenceField':ref_field, **music,
            **({'cloneDenoise':True} if 'clone' in design and (native_minimax_voice(entry) or eleven_voice_model(entry)) else {}),
            'voiceProvider':'minimax' if native_minimax_voice(entry) else 'elevenlabs' if eleven_voice_model(entry) else ''}


_MUSIC_STYLE_FIELDS = ('musicStyleTags', 'style_tags', 'styleTags', 'tags', 'styles', 'musicStyle', 'style', 'genre')


def music_style_request(text, composer, schema):
    """Return the provider's dedicated style field or a single prompt representation."""
    tags = composer.get('styleTags') or []
    if not tags:
        return text, {}
    for field in _MUSIC_STYLE_FIELDS:
        if field not in schema:
            continue
        row = schema[field] or {}
        kind = str(row.get('type') or row.get('component') or '').lower()
        multiple = field == 'musicStyleTags' or kind in ('array','multiselect','multi-select','checkbox')
        options = [str(item.get('value')) for item in row.get('options') or [] if isinstance(item,dict)]
        if options and (not all(tag in options for tag in tags) or (not multiple and len(tags) > 1)):
            continue
        return text, {field:tags if multiple else ', '.join(tags)}
    style = (composer.get('styleSeparator') or ', ').join(tags)
    if composer.get('inputType') == 'lyrics':
        return style, {}
    return style + '\n' + text, {}


def audio_music_controls(model, official, params, audio_generation):
    mureka = bool(re.fullmatch(r'mureka[-_]v?(8|9|9\.5)', model))
    vocal = model in ('music_v1', 'vocal-music')
    known_styles = mureka or vocal or model in ('seed-audio-1.0', 'seed-audio-1.5')
    config = official.get('config') or {}
    properties = official.get('properties') or {}
    forms = config.get('textModes') or ['text2audio']
    lyrics = 'lyrics' in params or audio_generation
    instrumental = bool(params.intersection(('is_instrumental', 'make_instrumental', 'force_instrumental'))) or audio_generation
    singing = bool(params.intersection(('voice_id','voice'))) or audio_generation
    official_model = model.replace('_', '-').replace('mureka-v', 'mureka-')
    if official:
        singing = singing and official_model in ('mureka-8', 'mureka-9.5')
        setting_fields = []
        for section in ('settings', 'advancedSettings'):
            settings = config.get(section) or []
            if isinstance(settings, dict):
                settings = settings.get('text2audio') or []
            setting_fields.extend(settings)
        instrumental = instrumental and any((properties.get(field) or {}).get('originalField', field) == 'force_instrumental' for field in setting_fields)
        lyrics = lyrics and 'lyrics2audio' in forms
    features = config.get('musicFeatures') or {}
    return {
        'instrumental': instrumental, 'lyrics': lyrics, 'lyricsOnly': lyrics and forms == ['lyrics2audio'],
        'singingVoice': singing if official else bool(params.intersection(('voice_id','voice'))),
        'voiceFilterModel': official_model if singing and official_model in ('mureka-8', 'mureka-9.5') else '',
        'styleTags': features.get('styleTags', known_styles or bool(params.intersection(('style', 'genre', 'style_tags', 'styleTags', 'tags', 'styles', 'musicStyle')))),
        'lyricsSections': features.get('lyricsSections', known_styles),
        'maxSelected': (properties.get('musicStyle') or {}).get('maxSelected'),
        'limits': {'style':1024, 'lyrics':5000, 'description':1024} if mureka else {'combined':4096} if vocal else {},
    }


# Content hashes verified against the public recordings bundled with the role studio.
# Keep unknown/custom recordings local until an actual provider request needs them.
_ROLE_SAMPLE_ORIGIN = 'https://video.zzzapi.xyz/catalog-media/sd-gen-save-img/genius_playground/audio/26867b52384f44d6ad5f717dbd710ff7'
_ROLE_SAMPLE_HASHES = frozenset({
    '11080d6319949b36ee672e29c0e1b5fe3885ef1fbf091a5a92ff808778db2b65',
    '0321bf9f4090c15e06e4095c77209cbc3cda734a63b1fb5d4c4f100b6ec60a84',
    '9df683839b3a53e7ed0e365502f211cb83bda112167d1461b25622194c727167',
    '1449319beb97fdae8cc4e232afc5a2468a5076ce857a976b5449ffd6416b8948',
    'ee0824250ea5f40b45c3a0cf136f7c309f678a71ba045f62579f92f48bd97f1c',
    '4e8575ff6da629cec9fe2a44eefd8ac409cca6b7c1436ce1d03b3761b0159b6b',
    'ece0854be56db1b1678ca949c118fd3276a241151bd76bc9f01b9dfb004c0b80',
    'fbaae1bc4728c73f4dd4e48949af38eaaa6c1fcc3ab1b93fabdeeb7a19b85c2a',
    '34aa6f178dd988b5825d25f51cda8b6a8fadd72183a779741454fee7d4c159bf',
    '89c1ff8b93205f0bd11c26326f7a43d4a8f914165ce9881f9bfe701ea121c81b',
    'f78bdaff47a57d0dc43f02e7cc3ce008da81f80d6b7ddcd0fd4c591fbee77d3a',
    'ed4975bb8d702870fb9a00bf1ba5ba423486311139c2e37177ea38751a58c6c9',
    'b09f85209569d67fb18e68fe0b07a45cc655041c588907db051962f6930e7e26',
    '4a00ff1c7b6bd59adff533f745db409f28255abfec2d340445e65e6abf301bbf',
    'd904c6fd08f71f2261c6f0c0c5bd9159aea7d0a85347a1648e6fc0fa7e22003d',
    '3cd28df25645ea2f72e63f2b53c69dd643a09f007b2c1dbd484458bdb304aaca',
    '963d43e9da14a38d240774da3d49bc3bceec4f081d5c1e82553933c4033e6f23',
    '480fb26f320d3b350297059e1427a77beca4f9a454804b0af36bbc2672724140',
    'bd3c8553f2daec3b102462238bff825c65524e2cfdc98329a65df3d29387eaf4',
    '74bab327b65c371b975f70bb8e25b800a09d21a049f80fb77aba94f6471f090e',
})


def speaker_sample_url(value, user_id):
    """Resolve only the selected local samples to provider-readable links at submission."""
    if re.fullmatch(r'/?assets/role-studio/voices/[a-z0-9-]+\.mp3', value):
        file = PUBLIC_DIR / value.lstrip('/')
        if file.is_file():
            digest = hashlib.sha256(file.read_bytes()).hexdigest()
            if digest in _ROLE_SAMPLE_HASHES:
                return f'{_ROLE_SAMPLE_ORIGIN}/{digest}.mp3'
    elif value.startswith('/media/') and MEDIA_SAFE_NAME.fullmatch(value[7:]):
        validate_new_media(user_id, value)
        file = resolve_media_file(value[7:])
    elif urlparse(value).scheme in ('https', 'http') and urlparse(value).hostname:
        return value
    else:
        raise ValueError('参考音色缺少可访问的音频地址')
    if not file or not file.is_file():
        raise ValueError('本地参考音色文件不存在')
    from file_formats import validate_asset_media
    validate_asset_media('audio', path=file)
    if not video_reference_store.configured():
        raise ValueError('当前模型需要可访问的音色链接。使用本地音色前请配置私有中转存储，或选择供应商的在线音色。')
    return video_reference_store.publish(file, user_id)


def speech_speaker_inputs(entry, text, selections, *, user_id):
    config = (official_audio_schema(entry).get('properties', {}).get('voiceCard') or {}).get('voiceConfig') or {}
    if not selections and config.get('submitMode') != 'speakers':
        return text, []
    if not isinstance(selections, list):
        raise ValueError('参考音色列表格式无效')
    by_id, by_slot = {}, {}
    for item in selections:
        if not isinstance(item, dict) or not isinstance(item.get('id'), str) or type(item.get('slot')) is not int:
            raise ValueError('参考音色无效，请重新选择')
        url = item.get('voiceUrl')
        if not isinstance(url, str) or not url:
            raise ValueError('参考音色缺少可访问的音频地址')
        by_id[item['id']] = url
        by_slot[str(item['slot'])] = item['id']
    ordered = []

    def reference(match):
        voice_id = unquote(match[1]) if match[1] else by_slot.get(match[2])
        if voice_id not in by_id:
            raise ValueError('提示词中的音色已移除，请重新引用')
        if voice_id not in ordered:
            ordered.append(voice_id)
        return '{{Voice %d}}' % (ordered.index(voice_id) + 1)

    tag = re.compile(r'\{\{Voice(?::([^{}\s]+)|\s+(\d+))\}\}')
    if re.search(r'\{\{\s*voice(?::|\s|\d)', tag.sub('', text), re.I):
        raise ValueError('提示词中的音色引用格式无效')
    text = tag.sub(reference, text)
    # Keep explicitly numbered speakers first, then the remaining selections in picker order.
    mentioned = set(ordered)
    ordered.extend(key for key in by_id if key not in mentioned)
    return text, [{'voiceUrl':speaker_sample_url(by_id[voice_id], user_id)} for voice_id in ordered]


def checked_clone_sample(entry, value, recorded):
    """Validate a local sample against its model and encode a microphone take for Mureka."""
    if not value.startswith('data:'):
        return value
    mureka = bool(re.fullmatch(r'mureka[-_]v?9\.5', str(entry.get('model') or ''), re.I))
    mime, raw = decode_data_uri(value)
    if not raw:
        raise ValueError('无法读取音色样本，请重新选择音频')
    media_format = {'audio/mpeg':'mp3','audio/mp3':'mp3','audio/mp4':'mov','audio/x-m4a':'mov',
                    'audio/wav':'wav','audio/x-wav':'wav'}.get(mime)
    if mureka:
        hint = 'MP3 或 M4A，小于 10MB；至少 15 秒，建议 15～30 秒，超过 30 秒由上游裁剪。'
        allowed = ('mp3','mov','wav') if recorded else ('mp3','mov')
        valid_size = len(raw) < 10 * 1048576
    else:
        hint = '单个 MP3、M4A 或 WAV 文件，不超过 20MB；时长须为 10 秒至 5 分钟的清晰人声。'
        allowed = ('mp3','mov','wav')
        valid_size = len(raw) <= 20 * 1048576
    if media_format not in allowed or not valid_size:
        raise ValueError(hint)
    try:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'sample'
            source.write_bytes(raw)
            input_options = ['-v','error','-protocol_whitelist','file,pipe','-f',media_format,'-i',str(source)]
            metadata = run_media([media_executable(ROOT,'ffprobe'), *input_options,'-show_entries',
                                  'format=duration','-of','default=noprint_wrappers=1:nokey=1'],15)
            try:
                duration = float(metadata)
            except ValueError as exc:
                raise ValueError('无法读取音频时长，请重新选择有效的音频文件') from exc
            minimum = 15 if mureka else 10
            maximum = (30 if mureka else 60) if recorded else (math.inf if mureka else 300)
            if not minimum <= duration <= maximum:
                raise ValueError(hint)
            if mureka and recorded and media_format == 'wav':
                mp3 = run_media([media_executable(ROOT,'ffmpeg'), '-nostdin', *input_options,
                                 '-map','0:a:0','-ar','24000','-ac','1','-codec:a','libmp3lame','-b:a','192k','-f','mp3','pipe:1'],30)
                return 'data:audio/mpeg;base64,' + base64.b64encode(mp3).decode()
    except DepthError as exc:
        raise ValueError('未能读取克隆音频，请确认 FFmpeg 和 FFprobe 已安装并检查音频格式') from exc
    return value


def prepare_audio_composition(user_id, entry, incoming):
    composer = incoming.get('audioComposer')
    if not isinstance(composer, dict):
        raise ValueError('音频节点参数无效')
    mode = str(incoming.get('mode') or '')
    caps = audio_workflow_capabilities(entry)
    if mode not in caps['modes'] or mode != composer.get('mode'):
        raise ValueError('当前模型的接口不支持' + _AUDIO_MODE_NAMES.get(mode, '此音频模式'))
    submode = composer.get('voiceDesignMode', 'text') if mode == 'voice-design' else ''
    if mode == 'voice-design' and submode not in caps['designModes']:
        raise ValueError('当前模型不支持所选的音色生成方式')
    if composer.get('removeNoise') and (submode != 'clone' or not caps.get('cloneDenoise')):
        raise ValueError('当前模型的接口未提供克隆音频降噪')
    refs = incoming.get('sourceAudios') or []
    if not isinstance(refs, list):
        raise ValueError('参考音频列表格式无效')
    if submode == 'clone' and not refs:
        raise ValueError('请先上传、录制或从画布选择至少一段用于克隆的音频')
    inputs = [video_reference_values(user_id, ref, 'audio')[1] for ref in refs]
    if submode == 'clone' and official_audio_schema(entry):
        inputs = [checked_clone_sample(entry, sample, composer.get('recorded') is True and i == 0)
                  for i, sample in enumerate(inputs)]
    text = str(incoming.get('text') or '').strip()
    if submode != 'clone' and not text:
        raise ValueError('请先填写' + _AUDIO_MODE_NAMES[mode] + '的内容')
    spec = dict(incoming.get('spec') or {}) if isinstance(incoming.get('spec'), dict) else {}
    voice = str(composer.get('voice', incoming.get('voice')) or '').strip()
    speaker_inputs = []
    if mode == 'speech':
        text, speaker_inputs = speech_speaker_inputs(entry, text, composer.get('speakers', []), user_id=user_id)
        expression = composer.get('expression')
        language = composer.get('language')
        if voice:
            if 'voice_id' in spec:
                spec['voice_id'] = voice
        language_key = next((key for key in ('language','language_code','language_boost') if key in spec), None)
        expression_key = next((key for key in ('expression','emotion','emotion_type','stability') if key in spec), None)
        if language and language_key:
            spec[language_key] = language
        if expression not in (None, '') and expression_key:
            spec[expression_key] = expression
        # Older projects may carry a composer-only direction. New controls send the typed value
        # in the model's declared field (including numeric stability = 0).
        missing_expression = expression not in (None, '', 'natural') and not expression_key
        missing_language = language not in (None, '', 'auto', 'zh', 'zh-CN') and not language_key
        if missing_expression or missing_language:
            directions = []
            if missing_expression:
                directions.append('声音表现力 ' + {'deep':'深沉','bright':'明亮','soft':'柔和','warm':'温暖'}.get(expression, str(expression)))
            if missing_language:
                directions.append('朗读语言 ' + str(language))
            if native_minimax_voice(entry):
                if missing_language:
                    spec['language'] = language
                if missing_expression:
                    spec['expression'] = expression
            elif str(entry.get('model') or '').startswith('gpt-4o-mini-tts') or 'instructions' in spec:
                spec['instructions'] = '。'.join(filter(None, [spec.get('instructions'), *directions]))
            elif re.match(r'^(?:gem-3\.1-tts|gemini-.*-tts)$', str(entry.get('model') or '')):
                text = '。'.join(directions) + '\n请只朗读以下台词：\n' + text
            else:
                raise ValueError('此模型的接口不支持所选的表现力或语言，请调整参数或切换配音模型')
    elif mode == 'music':
        form = composer.get('inputType', 'instrumental')
        if form not in ('instrumental', 'description', 'lyrics'):
            raise ValueError('请选择有效的音乐输入形态')
        if caps['music']['lyricsOnly'] and form != 'lyrics':
            raise ValueError('此模型的音乐输入形态为歌词创作')
        tags = composer.get('styleTags') or []
        if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
            raise ValueError('音乐风格选项无效')
        tags = list(dict.fromkeys(tag.strip() for tag in tags if tag.strip()))
        music = caps['music']
        composer = {**composer, 'styleTags':tags, 'styleSeparator':', ' if music['styleTags'] else '、'}
        if music.get('voiceFilterModel'):
            spec.pop('voice', None)
            spec.pop('voice_id', None)
            if voice and form != 'instrumental':
                spec['voice_id'] = voice
        if music['maxSelected'] and len(tags) > music['maxSelected']:
            raise ValueError('最多选择 ' + str(music['maxSelected']) + ' 个音乐风格')
        style = composer['styleSeparator'].join(tags)
        spec.pop('lyrics', None)
        if form == 'lyrics':
            if not caps['music']['lyrics']:
                raise ValueError('此模型的接口没有歌词输入字段')
            if caps['music']['lyricsSections']:
                sections = {'主歌':'Verse', '副歌':'Chorus', '前奏':'Intro', '预副歌':'Pre-Chorus', '桥段':'Bridge', '尾奏':'Outro'}
                def section_line(match):
                    name = match.group(1)
                    start, end = match.span()
                    before = '\n' if start and text[start - 1] != '\n' else ''
                    after = '\n' if end < len(text) and text[end] != '\n' else ''
                    return before + '[' + sections.get(name, name) + ']' + after
                labels = '|'.join((*sections, *sections.values()))
                text = re.sub(r'[ \t]*[\[【](' + labels + r')[\]】][ \t]*', section_line, text)
        if form == 'lyrics':
            spec['lyrics'], text = text, '根据所给歌词创作人声歌曲'
        if form == 'instrumental':
            text = '纯乐器演奏，无人声。' + text
            voice = ''
            for key in ('voice_id', 'voice', 'vocal_gender'):
                spec.pop(key, None)
    if not text and submode == 'clone' and not (eleven_voice_model(entry) or native_minimax_voice(entry)):
        text = '根据所提供的参考音频克隆音色'
    return {**incoming, 'text':text, 'voice':voice, 'spec':spec, 'sourceAudios':inputs,
            'audioComposer':{**composer, 'speakerInputs':speaker_inputs, 'voiceDesignMode':submode}}


def run_audio_job_in_background(job_id):
    """音频（TTS）任务：后台线程里跑完整合成，完成后把结果写回 job 快照。"""
    with AUDIO_JOB_LOCK:
        payload = AUDIO_JOB_PAYLOADS.pop(job_id, None)
    if not payload:
        return
    job = dict(payload.get('job') or {})
    STORAGE_ACTOR.set(job.get('userId') or job.get('ownerId') or '')
    entry = payload.get('entry') or {}
    try:
        if job.get('roleVoiceProfile', {}).get('kind') == 'preview':
            save_eleven_voice_previews(job, entry)
            return
        audio_data, error = call_audio_composer(
            entry, payload.get('text'),
            job=job, composer=payload.get('audioComposer'), refs=payload.get('sourceAudios') or [],
            voice=payload.get('voice') or 'alloy',
            speed=payload.get('speed') or 1.0,
            pitch=payload.get('pitch') or 0,
            volume=1.0 if payload.get('volume') is None else payload.get('volume'),
            mode=payload.get('mode') or 'speech',
            spec=payload.get('spec'))
        if error or not audio_data:
            job.update({'status': 'failed', 'stage': 'failed', 'error': str(error or '配音失败')[:300]})
        else:
            job['stage'] = 'downloading'
            job['audioData'] = audio_data
            persist_job_audio(job)
            job.update({'status': 'completed', 'stage': 'completed', 'progress': 100, 'completedAt': now()})
    except Exception as exc:  # noqa: BLE001 —— 后台线程绝不能把异常抛出去
        job.update({'status': 'failed', 'stage': 'failed', 'error': str(exc)[:300]})
    try:
        append_job(job)
    except Exception:  # noqa: BLE001
        pass


def create_audio_job(user, incoming, workspace_id=''):
    """提交一个音频（TTS）生成任务。返回 (public_job, failure)。

    与 /api/ai/tts 的同步路径共用同一套模型校验，区别只在「立即等结果」还是「先返回 jobId 再轮询」。
    """
    text = str(incoming.get('text') or '').strip()
    if not text and 'audioComposer' not in incoming:
        return None, {'error': 'missing_text', 'message': '请先写下要朗读的文本', 'status': 400}
    model_id = str(incoming.get('modelId') or '').strip()
    entry = next((m for m in visible_ai_models(user['id'])
                  if m.get('id') == model_id and m.get('enabled') and model_has_usage(m, 'tts')), None) if model_id else None
    if not entry:
        return None, {'error': 'tts_model_not_found', 'message': '所选 TTS 模型不存在或未启用，请在管理后台「模型接入」中配置文字转语音模型', 'status': 400}
    if 'audioComposer' in incoming:
        try:
            incoming = prepare_audio_composition(user['id'], entry, incoming)
        except ValueError as exc:
            return None, {'error':'invalid_audio_options', 'message':str(exc), 'status':400}
    original_text = text
    text = str(incoming.get('text') or '').strip()
    job = {
        'id': f'job-{uuid.uuid4().hex[:10]}', 'kind': 'audio', 'userId': user['id'],
        'projectId': incoming.get('projectId'), 'outputId': str(incoming.get('outputId') or '')[:100],
        'modelId': model_id, 'provider': entry.get('provider') or entry.get('protocol') or 'tts',
        'prompt': original_text, 'audioMode': str(incoming.get('mode') or 'speech')[:20],
        'status': 'queued', 'stage': 'submitted', 'progress': None,
        'simulated': False, 'createdAt': now(), 'workspaceId': workspace_id,
    }
    if isinstance(incoming.get('roleVoiceName'), str) and incoming['roleVoiceName'].strip():
        job['roleVoiceName'] = incoming['roleVoiceName'].strip()[:100]
        job['roleVoiceProfile'] = {'modelId': model_id, 'voice': str(incoming.get('voice') or '')[:160],
                                   'description': str(incoming.get('roleVoiceDescription') or '')[:8000]}
        if eleven_voice_model(entry):
            if not str(entry.get('apiKey') or '').strip():
                return None, {'error':'missing_voice_key','message':'请先在模型配置中填写 ElevenLabs API Key。','status':400}
            description = job['roleVoiceProfile']['description'].strip()
            if not 20 <= len(description) <= 1000 or not 100 <= len(text) <= 1000:
                return None, {'error':'invalid_voice_design','message':'音色描述需 20–1000 字，试听台词需 100–1000 字。','status':400}
            job['roleVoiceProfile'].update(kind='preview', voice='', provider='elevenlabs')
    if job['audioMode'] == 'voice-design' and eleven_voice_model(entry) and incoming.get('audioComposer', {}).get('voiceDesignMode') == 'text':
        job['roleVoiceName'] = original_text[:30]
        job['roleVoiceProfile'] = {'kind':'preview', 'provider':'elevenlabs', 'modelId':model_id, 'description':original_text}
    job['charge'] = open_generation_charge(user, entry, prompt_text=text, calls=1, label=entry.get('name'))
    # ★★ 统一媒体端点（`POST /v1/media/generate`）是**天生异步**的：提交拿任务号，进度靠轮询。
    #    与图片那边（create_image_job）同款分流 —— 不进「后台线程 + 无任务号」的同步模式。
    #    判据：图片用「图片传输合同」，音频用「请求形态」，同一个 media_generate_entry()。
    if media_generate_entry(entry):
        submitted, submit_error = submit_audio_media_generate(
            entry, text, voice=str(incoming.get('voice') or ''),
            spec=media_audio_spec(incoming), **({'composer':incoming['audioComposer'], 'refs':incoming['sourceAudios']} if 'audioComposer' in incoming else {}))
        provider_id = extract_provider_job_id(submitted) if submitted else ''
        if provider_id:
            job.update({'providerJobId': provider_id, 'providerProtocol': entry.get('protocol') or 'audio',
                        'imageStatusPath': str(entry.get('imageStatusPath') or '').strip() or MEDIA_STATUS_PATH,
                        'status': 'running', 'stage': 'running'})
            append_job(job)
            return job, None
        # ★ 提交阶段就失败（或拿不到任务号）时**绝不回落后台线程再生成一次** ——
        #   那等于同一首曲子提交两遍（真金白银扣两次）。就地收敛并把原因写成人话。
        message = (str(submit_error or '')[:200] if submitted is None
                   else f'已按异步模式提交，但未能取得任务号：{str(submit_error or "")[:160]}')
        job.update({'status': 'failed', 'stage': 'failed', 'error': message})
        append_job(job)
        return job, None
    with AUDIO_JOB_LOCK:
        AUDIO_JOB_PAYLOADS[job['id']] = {
            'job': dict(job), 'entry': entry, 'text': text,
            'voice': incoming.get('voice'), 'speed': incoming.get('speed'),
            'pitch': incoming.get('pitch'), 'volume': incoming.get('volume'),
            'mode': incoming.get('mode'),
            'audioComposer': incoming.get('audioComposer'), 'sourceAudios': incoming.get('sourceAudios') or [],
            # ★ 音频规格（模型专有参数）必须显式带上 —— 白名单漏一个键 = 静默丢弃。
            'spec': sanitize_audio_spec(incoming.get('spec')),
        }
    job.update({'status': 'running', 'stage': 'running'})
    append_job(job)
    threading.Thread(target=run_audio_job_in_background, args=(job['id'],), daemon=True).start()
    return job, None


def refresh_audio_job(job):
    """刷新一个音频任务。

    - **有任务号**（统一媒体端点等异步供应商）→ 查上游：写回真实 progress / stage，
      拿到音频就落盘并完成；
    - 无任务号（老式同步 TTS）→ TTS 没有任务号可查，只做总等待超时兜底，
      完成与否由后台线程写回 job 快照。
    """
    current = dict(job)
    if current.get('status') in {'completed', 'failed'}:
        return current
    entry = next((item for item in read_ai_models() if item.get('id') == current.get('modelId')), None)
    entry = with_user_timeouts(entry, current.get('userId'))
    if defer_overdue_poll(current, entry, 'imageTotalWait', 3, 'createdAt'):
        return current
    # ---- 异步分支（有任务号）：与图片的 refresh_image_job 同一套判据 ----
    provider_id = str(current.get('providerJobId') or '').strip()
    if not provider_id:
        # 后台线程模式：进度不可知，保持 progress=None；线程完成后会写新的 job 快照。
        return current
    if not entry:
        current.update({'status': 'failed', 'stage': 'failed', 'error': '音频模型已被删除或停用'})
        return current
    base_url = str(entry.get('baseUrl') or '').rstrip('/')
    api_key = str(entry.get('apiKey') or '').strip()
    payload, error, status_code = query_image_task_once(
        entry, provider_id, base_url, api_key,
        status_path=str(current.get('imageStatusPath') or '').strip())
    if error:
        # 单次查询失败不判死（瞬时抖动），由上面的总等待兜底。
        # ★ 例外：统一媒体端点的查询接口**请求级**失败（4xx = 任务号无效 / 越权 / 端点不对）
        #   重试永远不会成功 —— 实测回 HTTP 400 + `{"error":{"message":"task_id 参数无效"}}`，
        #   而且 4xx 时响应体被压进 `error`、`payload` 留空 dict，只能按**状态码**判。
        if media_generate_entry(entry) and status_code in (400, 401, 403, 404):
            current.update({'status': 'failed', 'stage': 'failed',
                            'error': f'查询任务状态失败（HTTP {status_code}）：{str(error)[:200]}'})
            return current
        current['stage'] = 'running'
        return current
    # ★ 统一媒体端点的查询接口**出错时**回 `{code,msg}` 信封（成功时是顶层裸字段、没有 code）。
    #   不识别它 → 状态被判成 queued → 任务一直"排队中"到总超时。
    if media_generate_entry(entry):
        status_error = media_status_payload_error(payload, entry)
        if status_error:
            current.update({'status': 'failed', 'stage': 'failed',
                            'error': f'查询任务状态失败：{status_error}'})
            return current
    capture_job_metering(current, payload)
    progress = extract_provider_progress(payload)
    if progress is not None:
        current['progress'] = progress
    if prefer_media_files(extract_generation_urls(payload)):
        current['stage'] = 'downloading'
        audio_data, audio_error = finish_audio_result(payload, time.monotonic() + 120)
        if audio_error:
            current.update({'status': 'failed', 'stage': 'failed', 'error': audio_error})
            return current
        current['audioData'] = audio_data
        persist_job_audio(current)
        current.update({'status': 'completed', 'stage': 'completed', 'progress': 100, 'completedAt': now()})
        return current
    provider_status = normalize_provider_status(payload)
    if provider_status == 'failed':
        current.update({'status': 'failed', 'stage': 'failed',
                        'error': provider_error(response_value(payload, 'message', 'error') or '供应商生成失败', entry)})
        return current
    # ★ 上游已报完成、却没给可用地址：别再干等到总超时，立刻判失败并写明原因。
    if provider_status == 'completed':
        current.update({'status': 'failed', 'stage': 'failed',
                        'error': '供应商已完成，但未返回音频地址'})
        return current
    current['stage'] = 'running'
    return current


# ---------------------------------------------------------------------------
# 「粗档进度」降级（r841）
#
# 上游的 progress 有两种语义，长得一样但**不能一样用**：
#   ① 真百分比 —— 12% → 37% → 68%…（图片/视频的异步任务常见）
#   ② 阶段档位 —— 只有 0 / 10 / 100 三档（实测 api.lk888.ai 的 suno-v4.5 音乐生成）
# ② 是**真数据**，但画成百分比条会「冻在中间档一分钟再瞬间跳满」，比不给进度还难看。
# 而前端 `job.progress != null` 这个判据只看「有没有值」，分不出 ①② →
# 所以必须在这里拦掉，别让它流到前端（前端因此**零改动**，自动落到「不确定滑动 + 阶段文案」）。
#
# ★ 判据只能是「观察到的取值够不够多」—— 单看一个值永远分不出它是 10% 还是第 2 档。
# ★ 这个降级是**单向**的：档位攒够就永久升级成真进度条，不会反过来。
#   任务刚开始档位必然少，此时先按阶段显示；一旦凑够就切真进度，信息量只增不减，用户不会觉得异常。
# ---------------------------------------------------------------------------
PROGRESS_TRACE = {}
PROGRESS_TRACE_LOCK = threading.Lock()
COARSE_PROGRESS_MIN_LEVELS = 5
PROGRESS_TRACE_MAX = 800


def _coarse_progress_view(view):
    """把「档位太粗」或「服务端自己编的」进度降级成阶段。返回是否发生了降级。

    降级动作：`progress` 置 None + `typicalSeconds` 置 0。
    后者是为了**不让前端回落到「预估条」形态** —— 半透明斜纹的预估条同样是一个（猜出来的）
    百分比观感，而这里要的是「三步走 + 条子一直在滑」。
    """
    if not view:
        return False
    job_id = str(view.get('id') or '')
    status = str(view.get('status') or '')
    if job_id and status in {'completed', 'failed'}:
        # 任务已终结 → 不再需要观察，顺手清掉，避免内存表无限长。
        with PROGRESS_TRACE_LOCK:
            PROGRESS_TRACE.pop(job_id, None)
        return False
    # ① 服务端自己编的假进度（`_refresh_job_view` 的 simulated 分支）→ 一律不认。
    #    ★ 前端根本不读 `simulated` 字段（app.js 里零次出现），所以这层必须在这里拦，
    #      否则那条 9 秒假曲线会被前端当真进度画出来，且不报错、不告警。
    if view.get('simulated') is True:
        view['progress'] = None
        view['typicalSeconds'] = 0
        view['coarseProgress'] = True
        return True
    raw = view.get('progress')
    if raw is None or not job_id:
        return False
    try:
        value = int(round(float(raw)))
    except (TypeError, ValueError):
        return False
    with PROGRESS_TRACE_LOCK:
        if len(PROGRESS_TRACE) >= PROGRESS_TRACE_MAX:
            # 兜底：极端情况下（大量任务卡在未完成）丢最早的一半，别让它无限长。
            for key in list(PROGRESS_TRACE.keys())[:PROGRESS_TRACE_MAX // 2]:
                PROGRESS_TRACE.pop(key, None)
        trace = PROGRESS_TRACE.setdefault(job_id, [])
        if value not in trace:
            trace.append(value)
        levels = len(trace)
        if levels >= COARSE_PROGRESS_MIN_LEVELS:
            # 够细 → 永久放行（留一点余量后不再增长）。
            if len(trace) > COARSE_PROGRESS_MIN_LEVELS * 4:
                del trace[:COARSE_PROGRESS_MIN_LEVELS * 2]
            return False
    view['progress'] = None
    view['typicalSeconds'] = 0
    view['coarseProgress'] = True
    view['progressLevels'] = levels
    return True


def recover_studio_video(job, depth_service=None):
    """Re-query the existing provider task without re-submitting generation."""
    if job.get('kind', 'video') != 'video' or job.get('status') != 'completed':
        return {**job, 'videoUrl': '', 'videoPersistError': '任务尚无已完成的视频'}
    source = job.get('videoUrl') or ''
    if source.startswith('/media/') and resolve_media_file(source.removeprefix('/media/')):
        return job
    if not job.get('providerJobId'):
        return {**job, 'videoUrl': '', 'videoPersistError': '没有可查询的供应商任务编号'}
    if job.get('providerProtocol') == DEPTH_PROTOCOL:
        if depth_service is None:
            return {**job, 'videoUrl': '', 'videoPersistError': '深度提取服务暂不可用'}
        current = dict(job)
        try:
            depth_service.fetch_result(current)
        except DepthPaused:
            return {**job, 'videoUrl': '', 'videoPersistError': '深度提取服务正在关闭，请在重新打开画布后取回'}
        except (DepthError, ValueError, OSError) as error:
            return {**job, 'videoUrl': '', 'videoPersistError': str(error)}
        return current
    # Only the status lookup uses this copy. The original terminal state is authoritative.
    lookup = {**job, 'videoUrl': '', 'status': 'running', 'submittedAt': ''}
    lookup.pop('videoPersistError', None)
    result = refresh_video_job(lookup)
    target = result.get('videoUrl') or ''
    if (target.startswith('/media/') and resolve_media_file(target.removeprefix('/media/'))
            or (target.startswith(('https://', 'http://')) and (target != source or not result.get('videoPersistError')))):
        current = {**job, 'videoUrl': target, '_studioLookup': True, '_studioSource': source}
        current.pop('videoPersistError', None)
        if result.get('videoPersistError'):
            current['videoPersistError'] = result['videoPersistError']
        append_job(current)
        current.pop('_studioLookup', None)
        current.pop('_studioSource', None)
        return current
    failure = result.get('videoPersistError') or result.get('pollError') or result.get('error')
    if failure:
        return {**job, 'videoUrl': '', 'videoPersistError': failure}
    return {**job, 'videoUrl': ''}


def media_result_view(job):
    """Return the output a canvas node can use, omitting the job's input media."""
    kind = job.get('kind') or 'video'
    fields = ('id', 'status', 'projectId', 'outputId', 'name', 'prompt', 'createdAt', 'rating')
    result = {key: job[key] for key in fields if key in job}
    result['kind'] = kind
    if kind in {'image', 'video', 'audio'}:
        url_key, data_key = kind + 'Url', kind + 'Data'
        if job.get(url_key):
            result[url_key] = job[url_key]
        elif job.get(data_key):
            result[data_key] = job[data_key]
    return result


def studio_job_view(job):
    fields = ('id', 'kind', 'status', 'stage', 'progress', 'modelId', 'prompt', 'error',
              'upstreamCancelled', 'createdAt', 'imageUrl', 'videoUrl', 'providerJobId',
              'generationSettings', 'studioDraft', 'studioDraftPartial', 'size', 'inputSummary', 'advancedSettings')
    view = {k: job[k] for k in fields if k in job}
    if job.get('kind') == 'image' and not view.get('imageUrl') and job.get('imageData'):
        view['imageData'] = job['imageData']
    if not job.get('studioDraft'):
        for key in ('referenceImages', 'sourceVideos', 'sourceAudios'):
            values = job.get(key)
            if not isinstance(values, list):
                continue
            urls = [value if isinstance(value, str) and len(value) <= 4000
                    and value.startswith(('/media/', 'https://', 'http://')) else '' for value in values]
            if any(urls):
                view[key] = urls  # Preserve frame positions when a legacy inline frame cannot be restored.
    return view


def job_view(job, sync=True):
    """对外 job 视图。图片/音频任务额外带上「该模型历史中位耗时」（typicalSeconds），
    供前端在**没有真实进度**时用「已用时间 ÷ 中位耗时」画预估进度条；有真实进度时前端忽略它。

    ★ 出口处统一做一次「粗档进度降级」，见 `_coarse_progress_view` 的说明 ——
      所有对外出口（单任务查询 / 列表 / 统计 / 下载）都走这里，所以只需拦这一处。
    """
    view = _refresh_job_view(job, sync)
    coarse = _coarse_progress_view(view)
    kind = str(view.get('kind') or '') if view else ''
    if kind in {'image', 'audio'} and not coarse:
        view['typicalSeconds'] = typical_job_seconds(kind, view.get('modelId'))
    return view


def _refresh_job_view(job, sync=True):
    if not job:
        return None
    if job.get('providerProtocol') == DEPTH_PROTOCOL:
        return dict(job)
    is_real = job.get('simulated') is False or job.get('providerJobId') or job.get('providerProtocol')
    if is_real:
        if not sync:
            return dict(job)
        # 三类任务共用这套 job 轮询，刷新逻辑各不相同：
        # image/audio 都有「没有任务号」的同步分支，video 走供应商状态查询。
        kind = str(job.get('kind') or '')
        if kind == 'image':
            current = refresh_image_job(job)
        elif kind == 'audio':
            current = refresh_audio_job(job)
        else:
            current = refresh_video_job(job)
        # Also reconcile unchanged poll responses with a concurrent terminal
        # snapshot. append_job skips identical snapshots and preserves terminal states.
        append_job(current)
        return current
    current = dict(job)
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(job['createdAt'])).total_seconds()
    except (KeyError, TypeError, ValueError):
        age = RENDER_SECONDS
    if age >= RENDER_SECONDS:
        current['status'], current['progress'] = 'completed', 100
    elif age >= QUEUE_SECONDS:
        current['status'] = 'running'
        current['progress'] = max(5, min(95, int(5 + (age - QUEUE_SECONDS) / max(0.001, RENDER_SECONDS - QUEUE_SECONDS) * 90)))
    else:
        current['status'], current['progress'] = 'queued', 0
    current['simulated'] = True
    return current


# ---------------------------------------------------------------------------
# 富文本净化（r686）
#
# 文本节点的 `copyHtml` 是唯一一个「服务端数据会被塞进 innerHTML」的字段
# （`app.js` 的 `applyNodeContent` 里 `copyEl.innerHTML = options.copyHtml`）。
# 项目又可以被社区分享给别人打开，所以这里不做净化就等于开了一条**存储型 XSS**。
#
# 用 `HTMLParser` 走白名单重建，不用正则 —— 正则净化 HTML 是经典翻车点。
# 策略：
#   * 白名单外的标签 → **拆掉标签、保留文字**（unwrap），比整段删更符合用户预期。
#   * `script`/`style`/`iframe` 等危险容器 → **连内容一起丢**（它们的文字内容没有意义）。
#   * 属性只留 `style`，且只留白名单属性 + 值要过字符与关键字检查。
# ---------------------------------------------------------------------------
RICH_TEXT_TAGS = {
    'b', 'strong', 'i', 'em', 'u', 's', 'strike', 'del', 'ins', 'mark',
    'span', 'font', 'div', 'p', 'br', 'ul', 'ol', 'li',
    'sub', 'sup', 'code', 'pre', 'blockquote',
}
RICH_TEXT_VOID_TAGS = {'br'}
# 这些容器连**内容**一起丢：它们的文字不是用户想看的正文。
RICH_TEXT_DROP_TAGS = {
    'script', 'style', 'iframe', 'object', 'embed', 'svg', 'math',
    'template', 'noscript', 'form', 'input', 'button', 'select', 'textarea',
    'link', 'meta', 'base', 'title', 'head',
}
# 只放行编辑器真的会产生的那几个属性（见 app.js 的格式栏实现）。
RICH_TEXT_STYLE_PROPS = {
    'font-size', 'font-weight', 'font-style', 'color',
    'text-decoration', 'text-align', 'background-color', 'line-height',
}
# 值只允许这些字符：px / rgb(...) / #hex / 关键字都能过，url(...) 之类过不了。
_RICH_TEXT_STYLE_VALUE_RE = re.compile(r"^[A-Za-z0-9#%.,()\s\-+/'\"]{1,120}$")
_RICH_TEXT_STYLE_BAD = ('url(', 'expression', 'javascript', '\\', '@import', 'behavior', 'binding')


def _rich_text_style_ok(value):
    if not _RICH_TEXT_STYLE_VALUE_RE.match(value):
        return False
    low = value.lower()
    return not any(bad in low for bad in _RICH_TEXT_STYLE_BAD)


def _rich_text_clean_style(value):
    """把 style 串按声明拆开，只留白名单属性 + 合法值。"""
    kept = []
    for chunk in str(value or '').split(';'):
        prop, sep, val = chunk.partition(':')
        if not sep:
            continue
        prop, val = prop.strip().lower(), val.strip()
        if prop not in RICH_TEXT_STYLE_PROPS or not _rich_text_style_ok(val):
            continue
        kept.append(f'{prop}: {val}')
    return '; '.join(kept)


class _RichTextSanitizer(HTMLParser):
    """白名单重建 HTML。`convert_charrefs=True` → 文字里的实体先还原，输出时再统一转义。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []
        self._drop_depth = 0     # >0 = 正处在危险容器里，内容整段丢
        self._open = []          # 还开着的标签栈，用来补闭合

    def _clean_attrs(self, attrs):
        for name, value in attrs:
            if name.lower() != 'style':
                continue
            cleaned = _rich_text_clean_style(value)
            if cleaned:
                return f' style="{html_escape(cleaned, quote=True)}"'
        return ''

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in RICH_TEXT_DROP_TAGS:
            self._drop_depth += 1
            return
        if self._drop_depth:
            return
        if tag not in RICH_TEXT_TAGS:
            return                      # unwrap：丢标签，文字照留
        self.out.append(f'<{tag}{self._clean_attrs(attrs)}>')
        if tag not in RICH_TEXT_VOID_TAGS:
            self._open.append(tag)

    def handle_startendtag(self, tag, attrs):
        tag = tag.lower()
        if self._drop_depth or tag in RICH_TEXT_DROP_TAGS or tag not in RICH_TEXT_TAGS:
            return
        self.out.append(f'<{tag}{self._clean_attrs(attrs)}>')

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in RICH_TEXT_DROP_TAGS:
            self._drop_depth = max(0, self._drop_depth - 1)
            return
        if self._drop_depth or tag not in RICH_TEXT_TAGS or tag in RICH_TEXT_VOID_TAGS:
            return
        if tag not in self._open:
            return                      # 没开过 / 已经闭合过 → 忽略，不产生游离闭合标签
        while self._open:
            opened = self._open.pop()
            self.out.append(f'</{opened}>')
            if opened == tag:
                break

    def handle_data(self, data):
        if self._drop_depth:
            return
        self.out.append(html_escape(data, quote=False))

    def result(self):
        for tag in reversed(self._open):     # 收尾补齐未闭合的标签
            self.out.append(f'</{tag}>')
        self._open = []
        return ''.join(self.out)


def sanitize_rich_text(raw, limit=None):
    """把用户富文本净化成白名单 HTML。解析失败时**退化成纯文本**，绝不原样放行。"""
    text = str(raw or '')
    if not text.strip():
        return ''
    if limit is not None:
        text = text[:limit]
    parser = _RichTextSanitizer()
    try:
        parser.feed(text)
        parser.close()
        cleaned = parser.result()
    except Exception:
        cleaned = html_escape(re.sub(r'<[^>]*>', '', text), quote=False)
    return cleaned if limit is None else cleaned[:limit]


def clean_canvas_role_snapshots(value):
    snapshots = []
    seen = set()
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, dict):
            continue
        ref = item.get('ref')
        if not isinstance(ref, str) or not re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}', ref) or ref in seen:
            continue
        if not all(isinstance(item.get(k), str) and item[k] for k in ('name','roleId','version')):
            continue
        seen.add(ref)
        raw = item.get('images')
        images = [role_source_image(url) or (url if isinstance(url, str) and len(url) <= 5600000 and
                  re.fullmatch(r'data:image/(?:png|jpeg|webp|gif|bmp|heic|tiff);base64,[A-Za-z0-9+/]+=*',url) else '')
                  for url in (raw if isinstance(raw, list) else [])[:4]]
        snapshots.append({'ref':ref,'roleId':item['roleId'][:80],'name':item['name'][:40],'version':item['version'][:200],
                          'stateId':'default','stateName':'默认状态','originalPrompt':str(item.get('originalPrompt') or ''),
                          'prompt':str(item.get('prompt') or ''),'images':(images + [''] * 4)[:4],
                          'mainReferenceImageUrl':next((url for url in images if url), ''),
                          'voice':item['voice'][:20000] if isinstance(item.get('voice'), str) else ''})
        batch_id = item.get('derivativeBatchId')
        if isinstance(batch_id, str) and re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', batch_id):
            snapshots[-1]['derivativeBatchId'] = batch_id
    return snapshots


def finite_canvas_number(value, default=0.0):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return number if math.isfinite(number) else default


def clean_element_draft(value):
    draft = value if isinstance(value, dict) else {}

    def media(item):
        if not isinstance(item, dict):
            return None
        name = str(item.get('name') or '')[:200]
        node_id = item.get('nodeId')
        if isinstance(node_id, str) and node_id.strip():
            return {'nodeId': node_id.strip()[:100], 'name': name}
        url = item.get('url')
        if not isinstance(url, str) or not url or len(url) > 8192 or any(ord(c) < 32 for c in url):
            return None
        if not re.fullmatch(r'/media/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*', url):
            try:
                parts = urlparse(url)
                if parts.scheme not in ('https', 'http') or not parts.hostname or parts.username is not None or '\\' in url:
                    return None
            except ValueError:
                return None
        return {'url':url, 'name':name}

    images = draft.get('images')
    return {'mode':'motion' if draft.get('mode') == 'motion' else 'replace',
            'images':[m for item in images if (m := media(item))] if isinstance(images, list) else [],
            'video':media(draft.get('video')),
            **{key:str(draft.get(key) or '')[:limit] for key, limit in (
                ('prompt', 60000), ('modelId', 200), ('resolution', 80), ('duration', 40))}}


def clean_film_camera(value):
    return {'enabled': value.get('enabled') is True,
            **{key: str(value.get(key) or '')[:120] for key in ('camera', 'lens', 'focal', 'aperture')}}


def clean_film_source(source):
    if not isinstance(source, dict) or source.get('kind') not in ('style', 'palette', 'composition', 'rhythm'):
        return None
    item = source.get('item')
    if not isinstance(item, dict) or not all(isinstance(item.get(k), str) and item[k].strip() for k in ('id','name','prompt')):
        return None
    cleaned = {k: item[k][:limit] for k,limit in (('id',120),('name',180),('prompt',24000))}
    if isinstance(item.get('linkedPrompt'), str):
        cleaned['linkedPrompt'] = item['linkedPrompt'][:24000]
    for key in ('source','authorName','category','paletteRule'):
        if isinstance(item.get(key), str):
            cleaned[key] = item[key][:160]
    for key in ('cover','preview','sourceImageUrl','coverUrl'):
        url = item.get(key)
        if not isinstance(url, str):
            continue
        if len(url) <= 4096 and url.startswith(('assets/','_relight_presets/','/assets/','/media/','https://')):
            cleaned[key] = url
        elif len(url) <= 1500000 and re.fullmatch(r'data:image/(?:png|jpeg|gif|webp);base64,[A-Za-z0-9+/]+=*', url):
            cleaned[key] = url
    if isinstance(item.get('colors'), list):
        cleaned['colors'] = [v for v in item['colors'][:32] if isinstance(v,str) and re.fullmatch(r'#[0-9a-fA-F]{3,8}', v)]
    if isinstance(item.get('models'), list):
        cleaned['models'] = [v[:120] for v in item['models'][:40] if isinstance(v,str)]
    if isinstance(item.get('samplePoints'), list):
        cleaned['samplePoints'] = [{k:max(0, min(1, finite_canvas_number(point.get(k)))) for k in ('x','y')}
                                   for point in item['samplePoints'][:32] if isinstance(point,dict)]
    return {'kind':source['kind'], 'owner':str(source.get('owner') or '')[:100], 'item':cleaned}


def clean_outpaint_draft(value):
    """Keep source-relative geometry only; never store inline references or masks in projects."""
    if not isinstance(value, dict) or not isinstance(value.get('pads'), dict):
        return None
    draft = {}
    for key, limit in [('sourceId', 100), ('modelId', 160), ('aspect', 32), ('resolution', 40)]:
        part = value.get(key)
        if not isinstance(part, str) or not part.strip() or len(part) > limit:
            return None
        draft[key] = part
    for key in ('width', 'height'):
        if type(value.get(key)) is not int or not 0 < value[key] <= 2**31-1:
            return None
        draft[key] = value[key]
    count = str(value.get('count', ''))
    if not re.fullmatch(r'[1-9][0-9]{0,3}', count):
        return None
    pads = {k: value['pads'].get(k) for k in 'lrtb'}
    if not all(type(v) is int and 0 <= v <= 2**31-1 for v in pads.values()) or not any(pads.values()):
        return None
    return {**draft, 'count': count, 'pads': pads}


def clean_graph(incoming):
    incoming = incoming if isinstance(incoming, dict) else {}
    for field in ('nodes', 'edges', 'groups'):
        if field in incoming and not isinstance(incoming[field], list):
            raise ValueError(field + ' 必须为列表，项目未保存')
    nodes, seen_nodes = [], set()
    for item in incoming.get('nodes') or []:
        if not isinstance(item, dict):
            continue
        node_id = str(item.get('id') or '').strip()[:100]
        node_type = str(item.get('type') or 'prompt').strip()[:40]
        if node_type == 'storyboard' and 'cells' in item and not isinstance(item['cells'], list):
            raise ValueError('分镜格子必须为列表，项目未保存')
        if not node_id or node_id in seen_nodes:
            continue
        seen_nodes.add(node_id)
        node = {'id': node_id, 'type': node_type,
                'left': round(finite_canvas_number(item.get('left')), 2),
                'top': round(finite_canvas_number(item.get('top')), 2)}
        # 前端总是发送字符串（可能为空）：空值代表用户清空了文案，必须落盘，否则刷新后旧文字会回来。
        snapshots = clean_canvas_role_snapshots(item.get('roleSnapshots'))
        if snapshots:
            node['roleSnapshots'] = snapshots
            asset = item.get('roleAsset')
            if isinstance(asset, dict) and any(s['ref'] == asset.get('ref') for s in snapshots) and type(asset.get('slot')) is int and 0 <= asset['slot'] <= 3:
                node['roleAsset'] = {'ref':asset['ref'],'slot':asset['slot']}
        title, copy_text = str(item.get('title') or ''), str(item.get('copy') or '')
        if item.get('title') is not None: node['title'] = title
        if item.get('copy') is not None: node['copy'] = copy_text
        if node_type == 'prompt' and (guide := clean_film_source(item.get('filmSource'))):
            node['filmSource'] = guide
        if node_type in ('image','model','output'):
            tone = item.get('styleTone')
            if isinstance(tone, dict):
                selections = {}
                for field, kind in [('filmStyle','style'), ('palette','palette'), ('composition','composition'), ('rhythm','rhythm')]:
                    if kind == 'rhythm' and node_type == 'image':
                        continue
                    if guide := clean_film_source({'kind':kind, 'item':tone.get(field)}):
                        selections[field] = guide['item']
                if selections:
                    node['styleTone'] = selections
            if item.get('filmGuideClosed') is True:
                node['filmGuideClosed'] = True
            if isinstance(item.get('filmCamera'), dict):
                node['filmCamera'] = clean_film_camera(item['filmCamera'])
        if node_type == 'element-replace':
            node['elementDraft'] = clean_element_draft(item.get('elementDraft'))
        if node_type == 'shot-breakdown':
            from shot_breakdown import DIMENSIONS, request_marker
            dimensions = item.get('breakdownDimensions', list(DIMENSIONS))
            node['breakdownDimensions'] = [key for key in DIMENSIONS if isinstance(dimensions, list) and key in dimensions]
            node['breakdownModel'] = str(item.get('breakdownModel') or '')[:200]
            if item.get('breakdownRequest') is not None:
                node['breakdownRequest'] = request_marker(item['breakdownRequest'])
        if node_type in ('image', 'model', 'output', 'audio') and 'mediaPrompt' in item and (item['mediaPrompt'] is None or isinstance(item['mediaPrompt'], str)):
            node['mediaPrompt'] = item['mediaPrompt']
        mention_draft = item.get('scriptTheme') if node_type == 'script' else node.get('mediaPrompt')
        mentions = item.get('mediaPromptMentions')
        if isinstance(mentions, list) and isinstance(mention_draft, str):
            end_limit = len(mention_draft.encode('utf-16-le', errors='surrogatepass')) // 2
            saved_mentions = []
            for mention in mentions:
                if not isinstance(mention, dict):
                    continue
                start, end = mention.get('start'), mention.get('end')
                if type(start) is not int or type(end) is not int or not 0 <= start < end <= end_limit:
                    continue
                entry = {'start': start, 'end': end, 'nodeId': str(mention.get('nodeId') or '')[:100],
                         'type': str(mention.get('type') or '')[:40]}
                if type(mention.get('index')) is int and mention['index'] > 0:
                    entry['index'] = mention['index']
                if mention.get('mediaType'):
                    entry['mediaType'] = str(mention['mediaType'])[:40]
                saved_mentions.append(entry)
            if saved_mentions: node['mediaPromptMentions'] = saved_mentions
        if node_type in ('image', 'model', 'output', 'audio'):
            for key in ('modelId', 'modelName'):
                if isinstance(item.get(key), str) and item[key].strip():
                    node[key] = item[key].strip()[:128]
            if isinstance(item.get('referenceNodeIds'), list):
                node['referenceNodeIds'] = [r[:100] for r in item['referenceNodeIds'] if isinstance(r, str) and r]
        profile = item.get('generationProfile')
        if node_type in ('image', 'model', 'output', 'script') and isinstance(profile, dict) and isinstance(profile.get('model'), str):
            cleaned = {'model': profile['model'][:128], 'specs': []}
            for key in ('mode', 'operation', 'modelId'):
                if isinstance(profile.get(key), str):
                    cleaned[key] = profile[key][:80]
            if isinstance(profile.get('specs'), list):
                cleaned['specs'] = [s[:80] for s in profile['specs'][:12] if isinstance(s, str)]
            if isinstance(profile.get('boundMediaSlots'), dict):
                cleaned['boundMediaSlots'] = {kind: count for kind,count in profile['boundMediaSlots'].items()
                                             if kind in ('image','video','audio') and type(count) is int and count > 0}
            for key in ('audio', 'useWorkspace', 'firstFrameOnly'):
                if isinstance(profile.get(key), bool):
                    cleaned[key] = profile[key]
            if cleaned['model']:
                node['generationProfile'] = cleaned
        if node_type in ('prompt', 'image', 'model', 'output', 'audio'):
            for field in ('expandedGeneratorWidth', 'expandedGeneratorHeight'):
                if type(item.get(field)) is int and 0 < item[field] <= 32768:
                    node[field] = item[field]
        # Text generation instructions and generated body are independent fields.
        if node_type == 'prompt' and item.get('textInstruction') is not None:
            node['textInstruction'] = str(item.get('textInstruction') or '')
        # 手动改过标题的输出卡：自动命名不再覆盖，需要跨会话记住这个标记。
        if item.get('titleCustom') is True: node['titleCustom'] = True
        track_id = str(item.get('trackId') or '').strip()[:100]
        if track_id: node['trackId'] = track_id
        audio_url = str(item.get('audioUrl') or '')
        if audio_url.startswith('data:audio/') or (audio_url.startswith('/media/') and resolve_media_file(audio_url[7:])):
            node['audioUrl'] = audio_url
        if item.get('audioName'):
            node['audioName'] = str(item['audioName'])[:200]
        if item.get('type') == 'audio' and isinstance(item.get('audioComposer'), dict):
            composer = item['audioComposer']
            modes = ('speech', 'music', 'sound-effect', 'voice-design')
            values = composer.get('byMode')
            node['audioComposer'] = {
                'mode': composer.get('mode') if composer.get('mode') in modes else 'speech',
                'byMode': {key: values[key] for key in modes if isinstance(values.get(key), dict)}
                    if isinstance(values, dict) else {},
            }
        if item.get('type') == 'audio' and isinstance(item.get('roleVoice'), str):
            node['roleVoice'] = item['roleVoice'][:20000]
        for field in ('generationJobId', 'appliedGenerationJobId'):
            if item.get(field):
                node[field] = str(item[field])[:100]
        if node_type in ('image', 'model', 'output', 'audio') and item.get('mediaReplaced') is True:
            node['mediaReplaced'] = True
        # The full base64 preview (previewData) stays client-side only; the server keeps just the
        # asset reference so projects.json does not balloon to tens of megabytes.
        generated = item.get('generated')
        if generated is True: node['generated'] = True
        preview_asset = str(item.get('previewAsset') or '').strip()[:100]
        if preview_asset: node['previewAsset'] = preview_asset
        preview_name = item.get('previewName')
        if isinstance(preview_name, str) and preview_name:
            node['previewName'] = preview_name
        # 落盘直链（r685）。**必须存**：`clean_graph` 是字段白名单，漏了就等于静默丢弃。
        # 「Agent 生成的图」这条链路只有 previewMedia、没有 previewAsset，
        # 服务端不存它 → 刷新后这个节点没有任何图片来源 → 空白卡。
        preview_media = str(item.get('previewMedia') or '').strip()[:300]
        if preview_media: node['previewMedia'] = preview_media
        if node_type == 'image':
            results = item.get('imageResults')
            if isinstance(results, list):
                images = []
                for result in results:
                    if not isinstance(result, dict):
                        continue
                    url = result.get('url')
                    if isinstance(url, str) and url.startswith('/media/') and MEDIA_SAFE_NAME.fullmatch(url[7:]):
                        images.append({'url': url, 'name': str(result.get('name') or '')[:200],
                                       'jobId': str(result.get('jobId') or '')[:100]})
                if images:
                    node['imageResults'] = images
            if item.get('imageBatchAction') in ('start', 'append'):
                node['imageBatchAction'] = item['imageBatchAction']
        # 卡片层级（右键「置于顶层 / 置于底层」）：`applySavedNodeLayers` 载入时按它排序。
        # 同样漏了 → 刷新后叠放次序悄悄回到默认，用户只会觉得「怎么又乱了」。
        try:
            layer = int(float(item.get('layer')))
        except (TypeError, ValueError):
            layer = None
        if layer is not None: node['layer'] = max(0, min(100000, layer))
        # 资产评级（1–5 星）：资产管理面板按它筛选，也随项目走。
        try:
            rating = int(float(item.get('rating')))
        except (TypeError, ValueError):
            rating = 0
        if rating > 0: node['rating'] = max(1, min(5, rating))
        # 图片节点级属性（720 全景投影标记 / 21:9 比例覆盖 / 2K 清晰度 / 尺寸文案）。
        for field, limit in (('imageProjection', 20), ('aspectRatio', 12), ('frameAspect', 12), ('resolution', 20), ('dimension', 30)):
            value = str(item.get(field) or '').strip()[:limit]
            if value: node[field] = value
        # ★★★ 卡片尺寸的两个数值句柄（必须与 app.js `nodeSnapshot()` 的字段名一致）：
        #   nodeScale  = 节点级整体缩放（角色参考卡片 0.6、三视图按行宽算）
        #   mediaRatio = 媒体真实比例（高/宽）
        #   漏了 = 刷新后卡片按 1 倍渲染，而 left/top 仍是按缩放后尺寸排的 →
        #   角色四件套互相压在一起（用户报的 bug）。夹在 0.05–8，防脏数据把卡片撑爆。
        for field in ('nodeScale', 'mediaRatio'):
            try:
                number = float(item.get(field))
            except (TypeError, ValueError):
                continue
            if number > 0:
                node[field] = round(max(0.05, min(8.0, number)), 4)
        # 输出节点的成片与任务状态：丢了它们，刷新后下载/重试就永久不可用。
        video_url = str(item.get('videoUrl') or '').strip()[:200_000]
        if video_url: node['videoUrl'] = video_url
        if item.get('videoTool') == 'depth':
            node['videoTool'] = 'depth'
        if node_type == 'output' and 'dubbingJobId' in item:
            from video_dubbing import JOB_ID, LANGUAGES
            job_id, language = item['dubbingJobId'], item.get('dubbingLanguage')
            if isinstance(job_id,str) and JOB_ID.fullmatch(job_id) and isinstance(language,str) and language in LANGUAGES:
                node.update(dubbingJobId=job_id, dubbingLanguage=language)
        try:
            start, end = float(item['trimStart']), float(item['trimEnd'])
            if math.isfinite(start) and math.isfinite(end) and 0 <= start < end:
                node.update(trimStart=start, trimEnd=end)
        except (KeyError, TypeError, ValueError, OverflowError):
            pass
        source_director = str(item.get('sourceDirectorId') or '').strip()[:100]
        if source_director: node['sourceDirectorId'] = source_director
        if source_director and node['type'] == 'output':
            previous_video = item.get('directorContinueFromNodeKey')
            if isinstance(previous_video, str) and 0 < len(previous_video) <= 100:
                node['directorContinueFromNodeKey'] = previous_video
        job_id = str(item.get('jobId') or '').strip()[:100]
        if job_id: node['jobId'] = job_id
        job_status = str(item.get('jobStatus') or '').strip()[:40]
        if job_status: node['jobStatus'] = job_status
        job_error = str(item.get('jobError') or '').strip()[:500]
        if job_error: node['jobError'] = job_error
        # 图片生成历史：只存资产 ID 列表（最近 8 条），画面本体仍在素材库。
        if node_type == 'image' and (draft := clean_outpaint_draft(item.get('outpaintDraft'))):
            node['outpaintDraft'] = draft
        history = item.get('imageHistory')
        if isinstance(history, str):
            try:
                history = json.loads(history)
            except (ValueError, RecursionError):
                history = None
        if isinstance(history, list) and history:
            node['imageHistory'] = [entry.strip()[:100] for entry in history if isinstance(entry, str) and entry.strip()][-8:]
            versions = item.get('outpaintHistory')
            if node_type == 'image' and isinstance(versions, dict):
                saved = {key: draft for key in node['imageHistory'] if (draft := clean_outpaint_draft(versions.get(key)))}
                if saved:
                    node['outpaintHistory'] = saved


        preset_scene = str(item.get('presetScene') or '').strip()[:60]
        if preset_scene:
            node['presetScene'] = preset_scene
            # ★★ 预设节点的卡片文案 = **用户自己写的补充内容**，照常保存。
            #   这里只做一件事：把「历史残留的提示词正文」清掉 —— 如果 copy 恰好等于该预设的正文，
            #   说明是早期版本写进去的（那时正文会落进节点数据），清空它。
            #   ★ 正文本身**永不落进节点数据**：否则本机 localStorage 的项目快照里就有它，
            #     "普通用户/VIP 看不到提示词"这条承诺就破了。
            legacy_prompt = str(PRESET_PROMPT_DEFAULTS.get(preset_scene, {}).get('prompt') or '').strip()
            if node.get('copy') and legacy_prompt and node['copy'].strip() == legacy_prompt:
                node['copy'] = ''
        preset_entry = str(item.get('presetEntry') or '').strip()[:40]
        if preset_entry:
            node['presetEntry'] = preset_entry
        # 预设指定的节点标题（底部输入框的「预设胶囊」用它做标题）。同样必须进白名单，
        # 否则刷新后胶囊标题退化成预设默认名（如「人像质感调节」而不是用户要的「人像调节」）。
        preset_title = str(item.get('presetTitle') or '').strip()[:80]
        if preset_title:
            node['presetTitle'] = preset_title




        shots_raw = str(item.get('shots') or '')
        if shots_raw:
            node['shots'] = shots_raw
        script_assets = str(item.get('scriptAssets') or '')
        if script_assets:
            node['scriptAssets'] = script_assets
        script_theme = str(item.get('scriptTheme') or '')
        if script_theme:
            node['scriptTheme'] = script_theme
        script_style = str(item.get('scriptStyle') or '').strip()[:120]
        if script_style:
            node['scriptStyle'] = script_style
        auto_link = str(item.get('autoLink') or '').strip()[:4]
        if auto_link: node['autoLink'] = auto_link
        # 逐帧动画的帧数。
        if node_type == 'animation':
            try:
                node['frames'] = max(2, min(12, int(item.get('frames', 4))))
            except (TypeError, ValueError):
                node['frames'] = 4
            node['layout'] = str(item.get('layout') or '1x').strip()[:8]
            try:
                node['speed'] = max(40, min(600, int(item.get('speed', 140))))
            except (TypeError, ValueError):
                node['speed'] = 140
            node['modelId'] = str(item.get('modelId') or '').strip()[:60]
        # 3D 导演台的场景数据（JSON 字符串）。director.js 只把它 JSON.parse 进 dataset，
        # 没有任何 innerHTML 落点，所以存下来是安全的 —— 不存就等于「刷新后舞台清空」。
        if node_type == 'director':
            # read_json already caps the complete request at 8 MB. Never truncate JSON:
            # many per-axis/path keys can exceed 200 KB and must survive a save/reload.
            director_project = str(item.get('directorProject') or '').strip()
            if director_project: node['directorProject'] = director_project
            draft = item.get('directorComposer')
            if isinstance(draft, dict):
                cleaned = {'prompt': str(draft.get('prompt') or '')[:24000]}
                if isinstance(draft.get('mentions'), list):
                    references = []
                    seen = set()
                    for ref in draft['mentions'][:600]:
                        if not isinstance(ref, dict):
                            continue
                        token, object_id = ref.get('token'), ref.get('id')
                        if (isinstance(token, str) and re.fullmatch(r'@【[^【】\r\n]{1,120}】', token)
                                and token in cleaned['prompt'] and token not in seen
                                and isinstance(object_id, str) and 0 < len(object_id) <= 120):
                            references.append({'token': token, 'id': object_id})
                            seen.add(token)
                    if references:
                        cleaned['mentions'] = references
                reference = draft.get('reference')
                if isinstance(reference, dict) and re.fullmatch(r'/media/[A-Za-z0-9_.-]+', str(reference.get('url') or '')):
                    cleaned['reference'] = {'url': reference['url'], 'name': str(reference.get('name') or '参考图片')[:160]}
                if draft.get('status') in ('running', 'done', 'error'):
                    cleaned.update(status=draft['status'], message=str(draft.get('message') or '')[:600])
                node['directorComposer'] = cleaned
        # 文本节点富文本正文（r686）。**必须净化后才能存** ——
        # 它是唯一一个「服务端数据被塞进 innerHTML」的字段（app.js `applyNodeContent`），
        # 项目又能被社区分享给别人打开，不净化 = 存储型 XSS。
        # 纯文本正文继续走 `copy`，这里只在真的带标签时才有值（旧数据零迁移）。
        if node_type == 'prompt':
            rich_html = sanitize_rich_text(item.get('copyHtml'))
            if rich_html: node['copyHtml'] = rich_html
            baseline = item.get('promptPresetBaseline')
            if isinstance(baseline, dict) and isinstance(baseline.get('hash'), str) and re.fullmatch(r'[0-9a-z]{1,8}-[0-9a-z]{1,7}', baseline['hash']):
                node['promptPresetBaseline'] = {'hash': baseline['hash']}
        # 分组成员标记：分组框渲染依赖它。
        node_group = str(item.get('groupId') or '').strip()[:60]
        if node_group: node['groupId'] = node_group
        # 分镜宫格：布局与逐格数据。格子里的 base64 预览图与节点预览同理，只保留资产引用。
        if node_type == 'sourcefile':
            for field in ('fileName', 'fileKind', 'fileSize', 'fileAsset'):
                value = str(item.get(field) or '').strip()
                if field == 'fileName': value = value[:150]
                elif field in ('fileKind',): value = value[:20]
                elif field == 'fileSize': value = value[:20]
                else: value = value[:100]
                if value: node[field] = value
        if node_type == 'charview':
            node['charName'] = str(item.get('charName') or '').strip()[:60]
            ref_asset = str(item.get('refAsset') or '').strip()[:100]
            if ref_asset: node['refAsset'] = ref_asset
            node['modelId'] = str(item.get('modelId') or '').strip()[:60]
        if node_type == 'storyboard':
            try:
                grid_cols, grid_rows = int(item.get('cols', 2)), int(item.get('rows', 2))
            except (TypeError, ValueError):
                grid_cols, grid_rows = 2, 2
            node['cols'], node['rows'] = min(3, max(2, grid_cols)), min(3, max(2, grid_rows))
            cells = []
            for cell in (item.get('cells') or [])[:node['cols'] * node['rows']]:
                if not isinstance(cell, dict):
                    continue
                entry = {'prompt': str(cell.get('prompt') or '').strip()}
                cell_asset = str(cell.get('previewAsset') or '').strip()[:100]
                if cell_asset: entry['previewAsset'] = cell_asset
                cell_name = str(cell.get('previewName') or '').strip()[:200]
                if cell_name: entry['previewName'] = cell_name
                cells.append(entry)
            node['cells'] = cells
        nodes.append(node)
    # 分组框：纯排版元数据，限制字段长度与坐标范围即可。
    groups = []
    for group in (incoming.get('groups') or []):
        if not isinstance(group, dict):
            continue
        entry = {'id': str(group.get('id') or '').strip()[:60], 'name': str(group.get('name') or '').strip()[:40], 'color': str(group.get('color') or '').strip()[:10], 'collapsed': bool(group.get('collapsed'))}
        if not entry['id']:
            continue
        if group.get('showNodeCount') is False:
            entry['showNodeCount'] = False
        # ★★★ 生成器组的身份字段（r802）：这里是**字段白名单**，漏一个就是静默丢弃 ——
        #   漏掉的后果是「刷新后生成器组退回普通组」：外观（浮在框上的标题）、
        #   以及「整组执行」要靠的 `scriptNodeId` / `memberShots` 全没了。
        for field, limit in (('kind', 20), ('generatorType', 20), ('scriptNodeId', 100)):
            value = str(group.get(field) or '').strip()[:limit]
            if value:
                entry[field] = value
        raw_members = group.get('memberShots')
        if isinstance(raw_members, list):
            member_shots = []
            for item in raw_members:
                if not isinstance(item, dict):
                    continue
                node_id = str(item.get('nodeId') or '').strip()[:100]
                shot_id = str(item.get('shotId') or '').strip()[:80]
                if node_id and shot_id:
                    member_shots.append({'nodeId': node_id, 'shotId': shot_id})
            if member_shots:
                entry['memberShots'] = member_shots
        for field in ('x', 'y', 'w', 'h'):
            entry[field] = round(finite_canvas_number(group.get(field)), 2)
        groups.append(entry)
    node_ids = {item['id'] for item in nodes} | {group['id'] for group in groups}
    edges, seen_edges = [], set()
    for item in incoming.get('edges') or []:
        if not isinstance(item, dict): continue
        source, target = str(item.get('source') or '').strip(), str(item.get('target') or '').strip()
        key = (source, target)
        if source not in node_ids or target not in node_ids or source == target or key in seen_edges: continue
        seen_edges.add(key); edges.append({'id': str(item.get('id') or f'edge-{uuid.uuid4().hex[:8]}')[:100], 'source': source, 'target': target})
    return nodes, edges, groups


def project_revision(item):
    """项目的保存版本号。老记录没有这个字段 = 0，行为与改造前一致。"""
    try:
        return max(0, int(item.get('revision') or 0))
    except (TypeError, ValueError):
        return 0


def clean_project(incoming, project_id=None):
    incoming = incoming if isinstance(incoming, dict) else {}
    project = {'id': project_id or str(incoming.get('id') or f'project-{uuid.uuid4().hex[:8]}')[:100]}
    project['projectName'] = str(incoming.get('projectName') or '未命名创作项目').strip()[:120] or '未命名创作项目'
    nodes, edges, groups = clean_graph(incoming)
    project['nodes'], project['edges'] = nodes, edges
    snapshots = clean_canvas_role_snapshots(incoming.get('roleSnapshots'))
    if snapshots:
        project['roleSnapshots'] = snapshots
    if 'groups' in incoming:
        project['groups'] = groups
    if 'nodes' in incoming:
        project['nodeCount'] = len(nodes)
    else:
        try:
            raw_count = int(float(incoming.get('nodeCount') or 0))
        except (TypeError, ValueError):
            raw_count = 0
        project['nodeCount'] = max(0, min(500, raw_count))
    zoom = finite_canvas_number(incoming.get('zoom'), 1.0)
    project['zoom'] = round(max(.1, min(8, zoom)), 3)
    for key in ('panX', 'panY'):
        project[key] = round(finite_canvas_number(incoming.get(key)), 3)
    generation = incoming.get('generationSettings')
    if isinstance(generation, dict):
        model_id = str(generation.get('modelId') or 'wan-2.1').strip()[:80]
        video_mode = str(generation.get('videoMode') or 'image-to-video').strip().lower()
        if video_mode not in {'text-to-video', 'image-to-video'}:
            video_mode = 'image-to-video'
        aspect = str(generation.get('aspectRatio') or 'adaptive').strip()[:12]
        duration = str(generation.get('duration') or '5 秒').strip()[:20]
        # ★★★ r830：`referenceMode` 必须进这个白名单 —— 它是**字段白名单**，漏一个就是静默丢弃。
        #   漏掉的后果：用户在底栏选了「首尾帧」，一刷新又变回「全能参考」（模式根本没存住）。
        #   存的是 key（10 个之一）；旧存档里的中文标签在读取侧由 normalize_reference_mode 兜底。
        reference_mode = normalize_reference_mode(generation.get('referenceMode'))
        project['generationSettings'] = {
            'modelId': model_id,
            'videoMode': video_mode,
            'aspectRatio': aspect,
            'duration': duration,
            'resolution': str(generation.get('resolution') or '720P')[:40],
            'cameraMove': str(generation.get('cameraMove') or '')[:120],
            'generateAudio': video_audio_enabled(generation.get('generateAudio', True)),
            **({'audioPreferenceExplicit': True} if generation.get('audioPreferenceExplicit') is True else {}),
            'generateCount': generation.get('generateCount') if generation.get('generateCount') in (1, 2, 4) else 1,
            **({'modelOptions': generation['modelOptions']} if isinstance(generation.get('modelOptions'), dict) else {}),
            **({'referenceMode': reference_mode} if reference_mode else {}),
        }
    image_generation = incoming.get('imageGenerationSettings')
    if isinstance(image_generation, dict):
        image_mode = str(image_generation.get('mode') or 'text-to-image').strip()
        if image_mode not in {'text-to-image', 'image-to-image'}: image_mode = 'text-to-image'
        image_resolution = str(image_generation.get('resolution') or '1024x1024').strip()[:20]

        image_aspect = str(image_generation.get('aspect') or '1:1').strip()[:12]
        if not re.fullmatch(r'\d{1,2}:\d{1,2}', image_aspect): image_aspect = '1:1'
        try:
            image_count = int(image_generation.get('count') or 1)
        except (TypeError, ValueError):
            image_count = 1
        if image_count not in (1, 2, 4): image_count = 1
        project['imageGenerationSettings'] = {'modelId': str(image_generation.get('modelId') or 'flux-1.1').strip()[:80], 'mode': image_mode, 'resolution': image_resolution, 'aspect': image_aspect, 'count': image_count}
        # Keep the exact controls that will be restored into the generation dock.
        project['imageGenerationSettings']['quality'] = str(image_generation.get('quality') or 'standard')[:40]
        camera = image_generation.get('cameraControl')
        if isinstance(camera, dict):
            project['imageGenerationSettings']['cameraControl'] = clean_film_camera(camera)
        options = image_generation.get('modelOptions')
        if isinstance(options, dict):
            project['imageGenerationSettings']['modelOptions'] = options

    # Dock 里针对模型/输出节点写的提示词也随项目保存，刷新后可复现已提交过的生成。
    if incoming.get('modelPrompt') is not None:
        project['modelPrompt'] = str(incoming.get('modelPrompt') or '')
    advanced = incoming.get('advancedSettings')
    if isinstance(advanced, dict):
        motion = str(advanced.get('motion') or 'medium').strip().lower()
        project['advancedSettings'] = {
            'seed': str(advanced.get('seed') or '').strip()[:20],
            'motion': motion if motion in {'low', 'medium', 'high'} else 'medium',
            'negativePrompt': str(advanced.get('negativePrompt') or '').strip(),
        }
    project['ownerId'] = str(incoming.get('ownerId') or 'user-canvasflow').strip()[:100]
    project['ownerName'] = str(incoming.get('ownerName') or '林默').strip()[:120] or '林默'
    project['ownerAvatar'] = str(incoming.get('ownerAvatar') or project['ownerName'][:1]).strip()[:4]
    project['shared'] = bool(incoming.get('shared'))
    project['description'] = str(incoming.get('description') or '').strip()[:1000]
    if incoming.get('thumbnail'):
        project['thumbnail'] = str(incoming['thumbnail'])[:1_500_000]
    # Running/simulated jobs are remembered per output node so a reload can resume tracking them.
    bindings = incoming.get('jobBindings')
    if isinstance(bindings, list):
        cleaned_bindings = []
        for item in bindings:
            if not isinstance(item, dict):
                continue
            job_id = str(item.get('jobId') or '').strip()[:100]
            output_id = str(item.get('outputId') or '').strip()[:100]
            if not job_id or not output_id:
                continue
            cleaned_bindings.append({'jobId': job_id, 'outputId': output_id})
            if len(cleaned_bindings) >= 20:
                break
        project['jobBindings'] = cleaned_bindings
    cover = str(incoming.get('cover') or '')
    if cover.startswith('data:image/') and len(cover) <= 1_500_000:
        project['cover'] = cover
    # Reference thumbnails attached in the bottom dock have to survive a reload.
    references = incoming.get('references')
    if isinstance(references, list):
        cleaned_refs = []
        for item in references:
            if not isinstance(item, dict):
                continue
            data = str(item.get('data') or '')
            local_path = resolve_media_file(data.removeprefix('/media/')) if data.startswith('/media/') else None
            local_image = local_path and mimetypes.guess_type(str(local_path))[0] in {'image/png', 'image/jpeg', 'image/webp', 'image/gif', 'image/avif'}
            if not local_image and (not data.startswith('data:image/') or len(data) > 1_500_000):
                continue
            cleaned_refs.append({
                'id': str(item.get('id') or f'ref-{uuid.uuid4().hex[:8]}')[:60],
                'name': str(item.get('name') or '参考图').strip()[:120] or '参考图',
                'data': data,
                # ★ 归属节点：工具给自己那个节点加的参考（如「情绪调节」裁出的人脸）只在该节点
                #   被选中时显示。**不加进白名单就会被静默剥掉** → 刷新后它又变成项目级的，
                #   跟着用户切到别的节点（"参考图怎么还在"）。空串不写。
                **({'ownerNodeId': str(item.get('ownerNodeId'))[:60]}
                   if str(item.get('ownerNodeId') or '').strip() else {}),
            })
        project['references'] = cleaned_refs
    project['updatedAt'], project['status'] = now(), str(incoming.get('status') or 'draft')[:30]
    return project


def extract_response_text(payload):
    """Responses API 的文本提取。保留旧名，内部改用更宽容的统一提取器。"""
    return extract_text_content(payload)


def describe_image_with_ai(image_data, instruction=''):
    api_key = str(os.environ.get('OPENAI_API_KEY') or '').strip()
    if not api_key:
        return None, 'OPENAI_API_KEY 未配置'
    if not isinstance(image_data, str) or not image_data.startswith('data:image/'):
        return None, '图片数据无效'
    if len(image_data) > 6_000_000:
        return None, '图片过大，请压缩到 4MB 左右后重试'
    base_url = str(os.environ.get('OPENAI_BASE_URL') or 'https://api.openai.com/v1').rstrip('/')
    model = str(os.environ.get('OPENAI_VISION_MODEL') or 'gpt-4.1-mini').strip()
    prompt = str(instruction or '').strip() or '请分析这张图片，并生成一段可直接用于 AI 视频生成的中文提示词。准确描述主体、人物外观与姿态、构图、景别、镜头视角、环境、光线、颜色、材质和氛围。不要臆测图片中不存在的内容，不要使用标题或列表，输出 120 到 220 字的单段文本。'
    payload = {
        'model': model,
        'input': [{
            'role': 'user',
            'content': [
                {'type': 'input_text', 'text': prompt},
                {'type': 'input_image', 'image_url': image_data, 'detail': 'auto'},
            ],
        }],
        'max_output_tokens': 500,
    }
    headers = {'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json'}
    result, _, error = request_json_candidates(endpoint_candidates(base_url, 'responses'), payload, headers=headers, timeout=60)
    if error:
        return None, error
    text = extract_response_text(result)
    if not text:
        return None, 'AI 接口未返回描述文本'
    return text, None


def anthropic_content_part(part):
    """Anthropic 图片不接受 data URL，需要拆成 base64 + media_type 结构。"""
    if part.get('type') == 'image_url':
        url = (part.get('image_url') or {}).get('url') or ''
        if url.startswith('data:'):
            header, _, data = url.partition(',')
            media_type = header[5:].split(';')[0] or 'image/png'
            return {'type': 'image', 'source': {'type': 'base64', 'media_type': media_type, 'data': data}}
        return {'type': 'image', 'source': {'type': 'url', 'url': url}}
    return {'type': 'text', 'text': str(part.get('text') or '')}


def to_responses_content(content_parts):
    """把 chat/completions 的 content 数组转成 Responses API 的 input 数组。

    Responses 用的是 input_text / input_image，且 input_image 的地址是**字符串**
    （chat/completions 那边是 {image_url: {url}} 对象）。
    """
    converted = []
    for part in content_parts or []:
        if not isinstance(part, dict):
            continue
        if part.get('type') == 'image_url':
            image = part.get('image_url')
            url = image.get('url') if isinstance(image, dict) else image
            if url:
                converted.append({'type': 'input_image', 'image_url': url})
            continue
        text = str(part.get('text') or '')
        if text:
            converted.append({'type': 'input_text', 'text': text})
    return converted


def call_chat_completion(entry, content_parts, max_tokens=500, timeout=None, trace=None):
    """Generic caller: OpenAI-compatible chat/completions、OpenAI Responses 或 Anthropic Messages API。

    trace 传入 dict 时，会写入实际命中的上游端点（`endpoint`），便于「实测链路」排查配置。
    """
    timeout = timeout or provider_timeout_value(entry, 'textExec', 60)
    base_url = str(entry.get('baseUrl') or '').rstrip('/')
    api_key = str(entry.get('apiKey') or '').strip()
    model = str(entry.get('model') or '').strip()
    if not base_url or not provider_has_credentials(entry) or not model:
        return None, '模型配置不完整（接口地址 / API Key / 模型标识）'
    protocol = str(entry.get('protocol') or 'openai').lower()
    text_protocol = str(entry.get('textProtocol') or '').strip() or 'chat-completions'
    if protocol == 'anthropic':
        payload = {'model': model, 'max_tokens': max_tokens, 'messages': [{'role': 'user', 'content': [anthropic_content_part(part) for part in content_parts]}]}
        headers = auth_headers({**entry, 'authMode': 'none' if str(entry.get('authMode') or '').lower() == 'none' else 'x-api-key'}, api_key, {'anthropic-version': '2023-06-01', 'Content-Type': 'application/json'})
        candidates = [f'{base_url}/messages' if base_url.endswith('/v1') else f'{base_url}/v1/messages']
    elif text_protocol == 'responses':
        content = to_responses_content(content_parts)
        has_image = any(part.get('type') == 'input_image' for part in content)
        payload = {
            'model': model,
            # 纯文本时 input 可以直接是字符串；带图必须用 [{role, content:[...]}] 结构
            'input': [{'role': 'user', 'content': content}] if has_image else ''.join(part.get('text', '') for part in content),
            'max_output_tokens': max_tokens,
            'stream': False,
        }
        headers = auth_headers(entry, api_key, {'Content-Type': 'application/json'})
        candidates = endpoint_candidates(base_url, 'responses')
    else:
        payload = {'model': model, 'messages': [{'role': 'user', 'content': content_parts}], 'max_tokens': max_tokens}
        headers = auth_headers(entry, api_key, {'Content-Type': 'application/json'})
        candidates = endpoint_candidates(base_url, 'chat/completions')
    result, hit_url, error = request_json_candidates(candidates, payload, headers=headers, timeout=timeout)
    if trace is not None and hit_url:
        trace['endpoint'] = hit_url
    # ★ r884：把上游的 `usage` 原样回传给调用方 —— 这是「按 token 准确扣费」的唯一依据。
    #   以前它被直接丢掉，账本只能靠猜（本项目「token 扣费算不准」的根因就在这里）。
    if trace is not None and isinstance(result, dict) and result.get('usage') is not None:
        trace['usage'] = result['usage']
    if error:
        return None, error
    if protocol == 'anthropic':
        parts = result.get('content') if isinstance(result, dict) else None
        text = ''.join(part.get('text', '') for part in parts or [] if isinstance(part, dict) and part.get('type') == 'text')
    else:
        text = extract_text_content(result)
    if not isinstance(text, str) or not text.strip():
        return None, 'AI 接口未返回内容'
    return text.strip(), None


TEXT_GENERATION_SYSTEM_HINT = (
    '你是视频创作助手。请按用户要求直接输出可用于图生视频的中文画面描述或文案，'
    '只输出正文本身，不要解释、不要加标题、不要用 Markdown 代码块包裹。'
)


def text_generation_profile(purpose='text'):
    if purpose == 'script_asset_recognition':
        return (
            '从有序的参考图中识别主要角色、场景和道具。根据画面证据描述外观，不编写剧情。'
            '用已有同名资产的名称，合并跨图重复出现的对象。仅返回 JSON 对象 '
            '{"assets":[{"kind":"character|scene|prop","name":"资产名","desc":"可见设定",'
            '"referenceImage":1}]}。referenceImage 为最能代表该对象的图片序号，从 1 开始。'
            '若无可识别资产，返回空数组。', 6000, 120)
    if purpose == 'shot_breakdown_frames':
        return ('根据带时间戳的参考画面分析视频。按要求输出 JSON，禁止根据静帧编造声音。', 10000, 180)
    if purpose == 'video_prompt_frames':
        return ('根据带时间戳的画面反推视频提示词。按时间顺序描述画面并标注有依据的切镜。'
                '用生成视频可用的中文，避免从静帧推断对白或无法确认的镜头细节。仅输出提示词正文。', 5000, 120)
    if purpose == 'script_storyboard':
        return (
            '你是分镜师。依据用户提供的故事、人物参考图和风格，用中文编写完整、连续、可拍摄的分镜。'
            '参考图按发送顺序从1编号。保持人物、服装、道具和空间关系一致，遵守用户要求的镜头数与节奏。'
            '只返回一个完整合法的 JSON 对象，结构为 '
            '{"style":"全局风格","assets":[{"kind":"character|scene|prop","name":"资产名","desc":"外观或环境设定",'
            '"referenceImage":0}],"shots":[{"duration":5,"description":"画面动作与构图，用 @资产名 引用出镜资产",'
            '"shotSize":"景别","emotion":"情绪","lighting":"光影","cameraMove":"运镜","props":"道具",'
            '"dialogueLines":[{"type":"line|narration","roleName":"说话角色","text":"台词或旁白"}],'
            '"sfx":"声音设计","prompt":"可直接使用的静帧分镜提示词","videoPrompt":"可直接使用的动作及运镜提示词"}]}。'
            '资产名与台词角色名保持统一。仅在参考图确实对应资产时填入其编号，否则填0。'
            '每镜必须有画面描述，时长为5至15之间的整数秒。若无对白或资产，对应数组留空。', 12000, 180)
    if purpose == 'scene_agent':
        return ('你是3D预演场景助手。严格遵循用户提供的数据工具协议，只输出完整合法JSON。'
                '使用当前场景和对话记录进行增量修改，不输出代码，不编造已执行的结果。', 12000, 180)
    return TEXT_GENERATION_SYSTEM_HINT, 3000, 90


def text_generation_input_text(prompt, purpose='text'):
    """文本节点「发送」**真正送进上游**的输入文本（系统提示 + 用户要求）。

    ★ 唯一真相：`generate_text_with_model()` 发的是它，`/api/ai/text-generate` 预扣
      也是按它估算输入 token。以前两处各写一遍拼装，结果「预扣按 17 token 算、
      实际发了 80 token」—— 预扣系统性低估输入侧（实测由端到端脚本 C1 抓到）。
    """
    hint, _, _ = text_generation_profile(purpose)
    return f'{hint}\n\n用户要求：{prompt}'


def generate_text_with_model(prompt, entry, trace=None, purpose='text', reference_images=()):
    """文本节点底部面板的「发送」：交给接入的语言大模型把用户输入生成成节点正文。

    `trace` 传入 dict 时会带回上游 `usage`（r884：按 token 准确扣费的依据）。
    """
    _, max_tokens, timeout = text_generation_profile(purpose)
    return call_chat_completion(
        entry,
        [{'type': 'text', 'text': text_generation_input_text(prompt, purpose)},
         *({'type': 'image_url', 'image_url': {'url': image, 'detail': 'auto'}} for image in reference_images)],
        trace=trace,
        # ★ 这里必须**留足** max_tokens：本机启用的 `deepseek-v4-flash-0731` 是**推理模型**，
        #   思考 token 会把预算吃光 → 上游只回 reasoning、content 为空 →
        #   表现就是「AI 接口未返回内容」（实测踩过，脚本节点的「合成提示词」全军覆没）。
        max_tokens=max_tokens,
        timeout=timeout,
    )


def generate_text_with_ai(prompt, purpose='text', reference_images=()):
    """未指定模型时走服务端默认的 OpenAI 兼容语言模型。"""
    entry = default_text_model_entry()
    if not entry:
        return None, '未配置语言模型：请在管理后台「模型接入」添加并启用一个文本模型，或设置服务端 OPENAI_API_KEY'
    return generate_text_with_model(prompt, entry, purpose=purpose, reference_images=reference_images)


def default_text_model_entry():
    """服务端默认语言模型（环境变量方式）。没配 Key 就返回 None。"""
    api_key = str(os.environ.get('OPENAI_API_KEY') or '').strip()
    if not api_key:
        return None
    return {
        'baseUrl': os.environ.get('OPENAI_BASE_URL') or 'https://api.openai.com/v1',
        'apiKey': api_key,
        'model': os.environ.get('OPENAI_TEXT_MODEL') or 'gpt-4o-mini',
        'protocol': 'openai',
    }






PROMPT_PLACEHOLDER_RE = re.compile(
    r'(@[^\s@，。；：！？、,.!?;:]{1,40}'          # @节点引用：吃到空白或标点为止
    r'|\{\{[^{}\n]{1,80}\}\}'                     # {{...}} 占位符
    r'|<#[^#\n]{1,24}#>'                          # <#...#> 时间码
    r'|\[\d+(?:\.\d+)?(?:\s*-\s*\d+(?:\.\d+)?)?\s*s?\])'  # [0.5s] / [1-3s] 区间标记
)

PROMPT_TRANSLATE_HINT = (
    '你是提示词翻译器，服务于 AI 绘画 / 视频生成的提示词。'
    '把用户给出的片段在中文和英文之间互译，保持原有的镜头术语、风格词、构图描述与标点结构。'
    '只输出译文本身：不要解释、不要加引号、不要补全或润色内容。'
)


def _translate_segment(segment, entry):
    """翻译单个片段，返回 (译文, error)。"""
    text, error = call_chat_completion(
        entry,
        [{'type': 'text', 'text': f'{PROMPT_TRANSLATE_HINT}\n\n{segment}'}],
        max_tokens=1200,
        timeout=60,
    )
    if error:
        return None, error
    cleaned = str(text or '').strip().strip('"“”\'')
    return (cleaned or None), None


def translate_prompt_text(text, entry):
    """把提示词在中英之间互译，结构标记原样保留。返回 (译文, error, direction)。

    **所有分支都必须返回三元组** —— 之前有两个分支漏了 direction，调用方按三个值解包，
    一次「整段都是标记」的请求就把服务端打成 RemoteDisconnected（连接直接断掉，不是 500）。
    """
    raw = str(text or '')

    direction = 'zh->en' if re.search(r'[\u4e00-\u9fff]', raw) else 'en->zh'
    if not raw.strip():
        return None, '请先填写提示词，再进行翻译', direction
    if not entry:
        return None, '未配置语言模型：请在管理后台「模型接入」添加并启用一个文本模型', direction
    parts = PROMPT_PLACEHOLDER_RE.split(raw)   # 带捕获组 → 奇数下标就是被保护的标记
    jobs = [(index, part) for index, part in enumerate(parts) if index % 2 == 0 and part.strip()]
    if not jobs:
        return raw, None, direction             # 整段都是标记，没什么可翻的
    with ThreadPoolExecutor(max_workers=min(4, len(jobs))) as pool:
        results = list(pool.map(lambda job: _translate_segment(job[1], entry), jobs))
    for _, error in results:
        if error:
            return None, error, direction
    for (index, original), (translated, _) in zip(jobs, results):
        if not translated:
            continue
        # 保留片段原有的前后空白，拼回去不改变排版
        leading = original[:len(original) - len(original.lstrip())]
        trailing = original[len(original.rstrip()):]
        parts[index] = f'{leading}{translated}{trailing}'
    return ''.join(parts), None, direction


def probe_models_endpoint(entry, timeout=15):
    """零成本探测：GET /models 只验证地址可达与密钥有效，不消耗 token。
    端点按候选链尝试，兼容 BaseURL 带不带 /v1 的供应商。"""
    base_url = str(entry.get('baseUrl') or '').rstrip('/')
    api_key = str(entry.get('apiKey') or '').strip()
    protocol = str(entry.get('protocol') or 'openai').lower()
    if not base_url or not provider_has_credentials(entry):
        return False, '模型配置不完整（接口地址 / API Key）'
    provider = video_dubbing_provider(entry)
    if provider == 'seed-audio':
        from seed_video_dubbing import MODEL
        status, response, error = http_json_request('https://ark.cn-beijing.volces.com/api/v3/models',
                                                   headers=auth_headers(entry), timeout=timeout)
        if status == 200 and not error:
            visible = MODEL in extract_model_ids(response)
            return visible, '方舟密钥可访问翻配模型' if visible else '当前方舟账号的模型列表中没有此翻配模型'
        return False, error or '方舟模型列表接口返回异常'
    if provider == 'elevenlabs':
        from video_dubbing import API
        status, response, error = http_json_request(API+'?page_size=1', headers=eleven_headers(entry), timeout=timeout)
        if not error and isinstance(response,dict) and isinstance(response.get('projects'),list):
            return True, '已连接翻配项目接口'
        if status in (401,403):
            return False, 'API Key 无效或没有翻配权限'
        return False, error or '翻配项目接口返回异常'
    if protocol == 'anthropic':
        candidates = [f'{base_url}/models' if base_url.endswith('/v1') else f'{base_url}/v1/models']
        headers = auth_headers({**entry,'authMode':'none' if str(entry.get('authMode') or '').lower()=='none' else 'x-api-key'}, api_key, {'anthropic-version':'2023-06-01'})
    else:
        candidates = endpoint_candidates(base_url, 'models')
        headers = auth_headers(entry, api_key)
    last_status, last_error = 0, ''
    shape_error = ''
    for url in candidates:
        status, result, error = http_json_request(url, headers=headers, timeout=timeout)
        if not error:
            ids = extract_model_ids(result)
            if not ids:
                shape_error = shape_error or f'服务响应格式异常（{response_snippet(result)}）'
                last_status, last_error = status, shape_error
                continue
            return True, f'密钥有效 · 服务可达（发现 {len(ids)} 个可用模型）'
        last_status, last_error = status, error
        if status in (401, 403):
            return False, 'API Key 无效或无权限'
        if status == 0:
            return False, '无法连接服务（地址错误或网络不通）'
    if shape_error:
        return False, shape_error
    if last_status == 404:
        return False, '该服务商未提供模型列表接口，免费探测不可用；可用「最小实测」验证'
    return False, last_error or '探测失败'





PROBE_CACHE = {}
PROBE_CACHE_TTL = 20.0


def probe_identity(entry):
    return '|'.join([
        str(entry.get('baseUrl') or '').rstrip('/'),
        str(entry.get('apiKey') or ''),
        str(entry.get('protocol') or 'openai').lower(),
        str(entry.get('authMode') or 'bearer'),
        video_dubbing_provider(entry),
    ])


def probe_models_endpoint_cached(entry, timeout=15):
    """带短缓存的连通性探测。

    只缓存**成功**结果：失败常常是用户刚改完配置（改完就想重测），压 20 秒会很坑。
    """
    identity = probe_identity(entry)
    now = time.monotonic()
    hit = PROBE_CACHE.get(identity)
    if hit and hit[0] > now:
        return hit[1], hit[2]
    ok, message = probe_models_endpoint(entry, timeout=timeout)
    if ok:
        PROBE_CACHE[identity] = (now + PROBE_CACHE_TTL, ok, message)
    return ok, message



def native_eleven_origin(entry):
    try:
        return (bool(entry) and not media_generate_entry(entry)
                and http_origin(entry.get('baseUrl')) == ('https','api.elevenlabs.io',443)
                and urlparse(entry['baseUrl']).path.rstrip('/') in ('', '/v1'))
    except (ValueError, urllib_error.URLError):
        return False


def eleven_voice_model(entry):
    return bool(entry and re.fullmatch(r'eleven_(?:v4(?:_turbo)?|v3(?:_conversational)?|multilingual_v2|(?:flash|turbo)_v2(?:_5)?|monolingual_v1)',
                                        str(entry.get('model') or '')) and native_eleven_origin(entry))


def eleven_headers(entry):
    return ProviderHeaders({'xi-api-key': entry.get('apiKey') or ''}, entry['baseUrl'])


def video_dubbing_provider(entry):
    from seed_video_dubbing import matches
    from video_dubbing import MODEL
    if entry.get('localDubbing'):
        return 'local'
    if matches(entry):
        return 'seed-audio'
    if entry.get('model') == MODEL and native_eleven_origin(entry):
        return 'elevenlabs'
    return ''


def native_video_dubbing(entry):
    return bool(video_dubbing_provider(entry))


def video_dubbing_configuration(owner, changes=None):
    import seed_video_dubbing as seed
    import video_dubbing as dub
    path = DATA_DIR / 'dubbing-credentials.json'
    with LOCK:
        rows = read_file(path, [])
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise StorageReadError('翻配配置无法读取，请恢复有效备份。')
        account = {row['provider']:row for row in rows if row.get('userId') == owner and row.get('provider') in dub.PROVIDERS}
        if changes is not None:
            account = dub.apply_preferences(account, owner, changes)
            write_file(path, [row for row in rows if row.get('userId') != owner] + list(account.values()))
        inherited = {}
        for entry in visible_ai_models(owner):
            if entry.get('enabled') and str(entry.get('apiKey') or '').strip():
                provider = video_dubbing_provider(entry)
                if provider:
                    inherited.setdefault(provider, entry)
    selected = next((p for p in dub.PROVIDERS if account.get(p, {}).get('selected')), 'auto')
    models = dict(inherited)
    local = account.get('local', {}).get('localProfile')
    if local:
        from local_video_dubbing import profile
        local = profile(local)
        models['local'] = {'localDubbing':local}
    options = {'local':dict(configured=bool(local), localProfile=local or {})}
    for provider in dub.REMOTE_PROVIDERS:
        key = account.get(provider, {}).get('apiKey')
        if key:
            if provider == 'seed-audio':
                model, base = seed.MODEL, seed.BASE_URL
            else:
                model, base = dub.MODEL, dub.BASE_URL
            models[provider] = dict(type='tts', model=model, baseUrl=base, apiKey=key, enabled=True)
        options[provider] = dict(hasKey=bool(key), inherited=provider in inherited, configured=provider in models)
    candidates = dub.PROVIDERS if selected == 'auto' else (selected,)
    active = next((p for p in candidates if p in models), '')
    return dict(provider=selected, activeProvider=active, providers=options), models.get(active)


def video_dubbing_model(owner):
    return video_dubbing_configuration(owner)[1]


def save_eleven_voice_previews(job, entry):
    profile = job['roleVoiceProfile']
    body = {'voice_description':profile['description']}
    if job.get('audioMode') == 'voice-design':
        body['auto_generate_text'] = True
    else:
        body['text'] = job['prompt']
    _, response, error = http_json_request('https://api.elevenlabs.io/v1/text-to-voice/design',
        body, eleven_headers(entry), timeout=120)
    if error:
        raise ValueError(error)
    candidates = []
    previews = response.get('previews') if isinstance(response,dict) else None
    for preview in previews[:3] if isinstance(previews,list) else []:
        if not isinstance(preview,dict):
            continue
        voice_id = preview.get('generated_voice_id')
        if not isinstance(voice_id, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,160}',voice_id):
            continue
        sample = preview.get('audio_base_64')
        if not isinstance(sample,str):
            continue
        try:
            raw = base64.b64decode(sample,validate=True)
        except ValueError:
            continue
        if sniff_media_mime(raw) != 'audio/mpeg':
            continue
        media = save_media_blob(raw,'audio/mpeg','voice-preview.mp3',job['userId'])
        candidates.append((voice_id,media))
    if not candidates:
        raise ValueError('供应商没有返回可注册的音色样本。')
    for i in [*range(1,len(candidates)),0]:
        voice_id,media = candidates[i]
        candidate = {**job,'roleVoiceName':job['roleVoiceName'] + (' · ' + str(i+1) if len(candidates)>1 else ''),
                     'status':'completed','stage':'completed','progress':100,'completedAt':now(),
                     'roleVoiceProfile':{**profile,'previewId':voice_id},'audioUrl':media['url'],'mediaId':media['mediaId']}
        if i:
            candidate['id'] = 'job-' + uuid.uuid4().hex[:10]
            candidate.pop('charge',None)
            candidate.pop('outputId',None)
        append_job(candidate)


_VOICE_SAVE_LOCKS = [threading.Lock() for _ in range(32)]


def find_eleven_registration(name, marker, headers):
    params = {'search':name,'voice_type':'personal','page_size':100}
    seen = set()
    deadline = time.monotonic() + 30
    for _ in range(10):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        _, result, error = http_json_request('https://api.elevenlabs.io/v2/voices?'+urlencode(params), headers=headers, timeout=remaining)
        if error or not isinstance(result,dict):
            break
        for voice in result.get('voices') or []:
            if isinstance(voice,dict) and isinstance(voice.get('labels'),dict) and voice['labels'].get('canvasflow_id') == marker:
                return voice.get('voice_id')
        token = result.get('next_page_token')
        if not result.get('has_more') or not isinstance(token,str) or not token or token in seen:
            break
        seen.add(token)
        params['next_page_token'] = token
    return None


def registered_role_voice(job, user_id, name, metadata):
    """Persist the remote ID before committing the local asset, even after an interrupted save."""
    with _VOICE_SAVE_LOCKS[hash(job['id']) % len(_VOICE_SAVE_LOCKS)]:
        with LOCK:
            current = dict(index_jobs().get(job['id']) or {})
        profile = current.get('roleVoiceProfile') or {}
        if current.get('userId') != user_id or not profile.get('previewId'):
            raise ValueError('找不到自己的候选音色。')
        state = current.get('roleVoiceRegistration') or {}
        if not state.get('voiceId'):
            entry = next((m for m in visible_ai_models(user_id) if m.get('id') == profile.get('modelId') and m.get('enabled')), None)
            if not eleven_voice_model(entry):
                raise ValueError('请先重新接入生成这段试听的 ElevenLabs 模型。')
            headers = eleven_headers(entry)
            marker = hashlib.sha256((current['id']+'|'+profile['previewId']).encode()).hexdigest()[:24]
            if state.get('submitted'):
                # Lost replies must be reconciled without creating a second paid/account resource.
                voice_id = find_eleven_registration(state.get('name',''),marker,headers)
                if not voice_id:
                    raise ValueError('供应商尚未确认上次注册结果，请稍后重试核对；不会重复创建音色。')
            else:
                state = {'submitted':True,'name':name}
                append_job(current,voice_registration=state)
                description = metadata.get('description') or profile['description']
                if len(description.strip())<20:
                    description = profile['description']
                body = {'voice_name':name,'voice_description':description[:1000], 'generated_voice_id':profile['previewId'],
                        'labels':{'canvasflow_id':marker, **{('age' if k=='ageGroup' else k):v for k,v in metadata.items() if k in ('language','gender','ageGroup','accent') and v}}}
                status, response, error = http_json_request('https://api.elevenlabs.io/v1/text-to-voice',body,headers,timeout=60)
                if error:
                    if 400 <= status < 500 and status not in (408,409):
                        append_job(current,voice_registration={})
                        raise ValueError(error)
                    raise ValueError(error+'。再次保存将先向供应商核对本次注册结果。')
                voice_id = response.get('voice_id') if isinstance(response,dict) else None
            if not isinstance(voice_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,160}',voice_id):
                raise ValueError('供应商尚未返回有效的已注册音色 ID。')
            state = {**state,'voiceId':voice_id}
            append_job(current,voice_registration=state)
        return {'kind':'registered','provider':'elevenlabs','modelId':profile['modelId'],'voice':state['voiceId']}


def native_minimax_voice(entry):
    if not entry or not re.fullmatch(r'(?:speech-(?:2\.[68]|0[12])-(?:hd|turbo)|minimax-voice-design)', str(entry.get('model') or '')):
        return False
    url = urlparse(str(entry.get('baseUrl') or ''))
    return not media_generate_entry(entry) and url.scheme == 'https' and url.netloc in ('api.minimax.io','api.minimaxi.com') and url.path.rstrip('/') in ('','/v1')


def clone_upload(entry, refs, path, file_key, fields):
    boundary = 'CanvasFlow' + uuid.uuid4().hex
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
             for key, value in fields.items()]
    for index, ref in enumerate(refs if isinstance(refs, list) else [refs]):
        mime, data = decode_data_uri(provider_inline_reference(ref, 'audio'))
        if not data or not mime.startswith('audio/'):
            raise ValueError('克隆音色需要有效的音频文件')
        ext = media_ext(mime) or '.wav'
        parts.extend([f'--{boundary}\r\nContent-Disposition: form-data; name="{file_key}"; filename="sample{index+1}{ext}"\r\nContent-Type: {mime}\r\n\r\n'.encode(), data, b'\r\n'])
    parts.append(f'--{boundary}--\r\n'.encode())
    body = b''.join(parts)
    headers = eleven_headers(entry) if native_eleven_origin(entry) else auth_headers(entry)
    headers['Content-Type'] = 'multipart/form-data; boundary=' + boundary
    _, result, error = http_body_request(path, body, headers, timeout=120)
    if error or not isinstance(result, dict):
        raise ValueError(error or '供应商没有返回音色素材上传结果')
    return result


def minimax_voice_request(entry, path, body):
    url = 'https://' + urlparse(entry['baseUrl']).netloc + '/v1/' + path
    _, result, error = http_json_request(url, body, auth_headers(entry), timeout=120)
    status = (result.get('base_resp') or {}) if isinstance(result, dict) else {}
    if error or status.get('status_code') != 0:
        raise ValueError(error or status.get('status_msg') or 'MiniMax 未返回成功状态')
    return result


def minimax_audio_hex(value):
    raw = bytes.fromhex(value or '')
    mime = sniff_media_mime(raw)
    if not mime.startswith('audio/'):
        raise ValueError('MiniMax 未返回有效的试听音频')
    return 'data:' + mime + ';base64,' + base64.b64encode(raw).decode()


def call_audio_composer(entry, text, *, job, composer, refs, mode='speech', spec=None, **options):
    # Media inputs come from the ordered, validated list, never from free-form spec fields.
    audio_fields = {}
    if refs and composer and (composer.get('voiceDesignMode') != 'clone' or entry.get('requestProfile') == 'openai-audio-generation'):
        field = audio_workflow_capabilities(entry).get('referenceField') or 'reference_audio'
        audio_fields[field] = reference_field_value(field, refs)
    if composer is None or mode == 'speech':
        if composer and composer.get('speakerInputs'):
            spec = {**(spec or {}), 'speakers':composer['speakerInputs']}
        if composer and eleven_voice_model(entry) and not composer.get('voice') and options.get('voice') in ('', None, 'alloy'):
            voices, error = fetch_model_voices(entry, entry['model'])
            if not voices:
                return None, error or '该账户没有可用音色，请在供应商处添加音色'
            options['voice'] = voices[0]['id']
        return call_tts(entry, text, mode=mode, spec=spec, reference_fields=audio_fields, **options)
    if native_minimax_voice(entry) and mode == 'voice-design':
        preview = (official_audio_schema(entry).get('properties') or {}).get('previewText') or {}
        sample = preview.get('default') or '你好，欢迎试听这段声音。'
        if composer['voiceDesignMode'] == 'clone':
            base = 'https://' + urlparse(entry['baseUrl']).netloc
            file_ids = []
            for ref in refs:
                uploaded = clone_upload(entry, ref, base + '/v1/files/upload', 'file', {'purpose':'voice_clone'})
                file_id = (uploaded.get('file') or {}).get('file_id')
                if not file_id:
                    raise ValueError((uploaded.get('base_resp') or {}).get('status_msg') or 'MiniMax 未返回文件 ID')
                file_ids.append(file_id)
            file_id = reference_field_value('file_id', file_ids)
            voice = 'CanvasFlow-' + uuid.uuid4().hex
            result = minimax_voice_request(entry, 'voice_clone', {'file_id':file_id, 'voice_id':voice, 'text':text or sample,
                                          'model':entry['model'], 'need_noise_reduction':composer.get('removeNoise') is True})
            audition = result.get('demo_audio') or ''
            if not isinstance(audition, str) or not audition.startswith('https://'):
                raise ValueError('MiniMax 已创建音色 ' + voice + '，但未返回试听音频地址')
        else:
            result = minimax_voice_request(entry, 'voice_design', {'prompt':text, 'preview_text':sample, **audio_fields})
            audition, voice = minimax_audio_hex(result.get('trial_audio')), result.get('voice_id')
        if not isinstance(voice, str) or not voice:
            raise ValueError('MiniMax 未返回音色 ID')
        job.update(roleVoiceName=(text or '克隆音色')[:30], roleVoiceProfile={'provider':'minimax','kind':'registered','modelId':entry['id'],'voice':voice})
        return audition, None
    if native_eleven_origin(entry):
        if mode == 'sound-effect':
            body = {'text':text, 'model_id':entry['model'], **audio_fields}
            body.update({k:v for k,v in (spec or {}).items() if k in ('duration_seconds','prompt_influence','loop')})
            raw, _, error = request_bytes_candidates(['https://api.elevenlabs.io/v1/sound-generation'],
                body, eleven_headers(entry), 120, expected_audio=True)
            return ('data:audio/mpeg;base64,' + base64.b64encode(raw).decode(), None) if raw else (None, error)
        if mode == 'voice-design' and composer['voiceDesignMode'] == 'clone':
            name = 'CanvasFlow ' + job['id']
            fields = {'name':name, 'remove_background_noise':'true' if composer.get('removeNoise') is True else 'false'}
            result = clone_upload(entry, refs, 'https://api.elevenlabs.io/v1/voices/add', 'files', fields)
            if not re.fullmatch(r'[\w-]{1,160}', str(result.get('voice_id') or '')):
                raise ValueError('供应商未返回克隆音色 ID')
            voice_id = result['voice_id']
            job.update(roleVoiceName=name, roleVoiceProfile={'provider':'elevenlabs', 'kind':'registered', 'modelId':entry['id'], 'voice':voice_id})
            if result.get('requires_verification'):
                raise ValueError('音色已创建，需在 ElevenLabs 完成声音验证后才能试听。音色 ID ' + voice_id)
            sample, error = call_tts(entry, text or '你好，欢迎试听这段声音。', voice=voice_id)
            return sample, ('音色已创建（' + voice_id + '），试听失败：' + str(error)) if error else None
    if entry.get('requestProfile') == 'openai-audio-generation':
        params = sanitize_audio_spec(spec)
        if mode == 'music':
            style_schema = {row.get('field') or row.get('key'):row for row in (spec_rows_for_entry(entry, 'audio') or [])}
            style_schema.update({row['name']:row for row in upstream_contract(entry).get('params', []) if row.get('name')})
            if official_audio_schema(entry).get('config', {}).get('musicFeatures', {}).get('styleTags'):
                style_schema.setdefault('musicStyleTags', {})
            text, style_params = music_style_request(text, composer, style_schema)
            if composer.get('styleTags') or composer.get('styleSelectionExplicit'):
                for key in _MUSIC_STYLE_FIELDS:
                    params.pop(key, None)
            params.update(style_params)
            params['is_instrumental'] = composer.get('inputType') == 'instrumental'
        if composer.get('voice') and mode == 'music' and composer.get('inputType') != 'instrumental':
            music = audio_workflow_capabilities(entry).get('music', {})
            if not music.get('singingVoice'):
                raise ValueError('此音乐模型的接口不支持选择歌声音色')
            params['voice_id' if music.get('voiceFilterModel') else 'voice'] = composer['voice']
        body = {**params, **audio_fields, 'model':entry['model'], 'input':text, 'mode':mode}
        raw, _, error = request_bytes_candidates(endpoint_candidates(entry['baseUrl'], 'audio/generations'),
            body, auth_headers(entry, entry.get('apiKey'), {'Content-Type':'application/json'}), 120, expected_audio=True)
        return ('data:' + (sniff_media_mime(raw) or 'audio/mpeg') + ';base64,' + base64.b64encode(raw).decode(), None) if raw else (None, error)
    raise ValueError('此音频模式需要支持它的生成接口')


def call_tts(entry, text, voice='alloy', speed=1.0, pitch=0, volume=1.0, mode='speech', timeout=None, trace=None, spec=None, reference_fields=None):
    """OpenAI Audio Speech 协议（POST {baseUrl}/audio/speech），返回 mp3 的 data URI。"""
    timeout = timeout or provider_timeout_value(entry, 'textExec', 60)
    base_url = str(entry.get('baseUrl') or '').rstrip('/')
    api_key = str(entry.get('apiKey') or '').strip()
    model = str(entry.get('model') or '').strip()
    text = str(text or '').strip()
    if not base_url or not provider_has_credentials(entry) or not model:
        return None, '模型配置不完整（接口地址 / API Key / 模型标识）'
    if not text:
        return None, '请输入要转换的文字'
    if eleven_voice_model(entry):
        if not isinstance(voice,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,160}',voice) or voice=='alloy':
            return None, '请先选择 ElevenLabs 的供应商音色或已注册的角色音色。'
        url = 'https://api.elevenlabs.io/v1/text-to-speech/'+quote(voice,safe='')
        data, _, error = request_bytes_candidates([url],{'text':text,'model_id':model, **(reference_fields or {})},eleven_headers(entry),timeout,expected_audio=True)
        return ('data:audio/mpeg;base64,'+base64.b64encode(data).decode(),None) if data else (None,error)
    try:
        safe_speed = max(0.25, min(4.0, float(speed) or 1.0))
    except (TypeError, ValueError):
        safe_speed = 1.0
    try:
        safe_pitch = max(-12, min(12, int(round(float(pitch)))))
    except (TypeError, ValueError):
        safe_pitch = 0
    try:
        safe_volume = max(0.0, min(2.0, float(volume)))
    except (TypeError, ValueError):
        safe_volume = 1.0
    safe_mode = str(mode or 'speech').strip() or 'speech'
    payload = {'model': model, 'input': text, 'voice': str(voice or 'alloy'), 'speed': safe_speed, 'response_format': 'mp3'}
    properties = official_audio_schema(entry).get('properties', {}) if safe_mode == 'speech' else {}
    if (properties.get('voiceCard') or {}).get('voiceConfig', {}).get('submitMode') == 'speakers' and voice in (None, '', 'alloy'):
        payload.pop('voice')
    output_format = (spec or {}).get('format')
    if output_format in ('wav', 'mp3', 'ogg_opus') and 'format' in properties:
        payload['response_format'] = 'opus' if output_format == 'ogg_opus' else output_format
    if native_minimax_voice(entry):
        spec = spec or {}
        # Design-only entries can speak with a registered MiniMax voice using the provider's preview synthesis model.
        upstream = 'speech-2.8-hd' if model == 'minimax-voice-design' else model
        setting = {'voice_id':spec.get('voice_setting_voice_id') or (voice if voice and voice != 'alloy' else 'male-qn-qingse'),
                   'speed':spec.get('voice_setting_speed', safe_speed), 'pitch':spec.get('voice_setting_pitch', safe_pitch),
                   'vol':spec.get('voice_setting_vol', safe_volume)}
        expression = spec.get('emotion') or spec.get('expression')
        if expression and expression not in ('自然', 'natural', 'auto'):
            setting['emotion'] = 'calm' if expression == '平静' else expression
        lang = spec.get('language_boost') or spec.get('language') or spec.get('language_code') or 'auto'
        languages = {'zh':'Chinese', 'zh-CN':'Chinese', 'zh-HK':'Chinese,Yue', 'en':'English', 'en-US':'English',
                     'ja':'Japanese', 'ko':'Korean', 'es':'Spanish', 'es-MX':'Spanish', 'es-ES':'Spanish',
                     'de':'German', 'fr':'French', 'pt-BR':'Portuguese', 'pt-PT':'Portuguese', 'th':'Thai',
                     'id':'Indonesian', 'vi':'Vietnamese', 'ms':'Malay', 'ar':'Arabic', 'fil':'Filipino',
                     'it':'Italian', 'ru':'Russian', 'nl':'Dutch', 'pl':'Polish', 'tr':'Turkish'}
        body = {'model':upstream, 'text':text, 'stream':False, 'voice_setting':setting, 'output_format':'hex',
                'language_boost':languages.get(lang, lang),
                'audio_setting':{k:spec[k] for k in ('sample_rate','bitrate','format','channel') if k in spec}}
        modify = {key:spec['voice_modify_' + key] for key in ('pitch','intensity','timbre','sound_effects')
                  if spec.get('voice_modify_' + key) not in (None, '')}
        if modify:
            body['voice_modify'] = modify
        body.update(reference_fields or {})
        try:
            response = minimax_voice_request(entry, 't2a_v2', body)
            return minimax_audio_hex((response.get('data') or {}).get('audio')), None
        except ValueError as exc:
            return None, str(exc)
    # 请求形态 = 兼容 Audio Generations 时改走 audio/generations（与标准 audio/speech 是两条接口）。
    profile = str(entry.get('requestProfile') or '').strip()
    speech_path = 'audio/generations' if profile == 'openai-audio-generation' else 'audio/speech'
    if profile == 'openai-audio-generation' and safe_mode == 'speech':
        safe_mode = 'generation'

    if safe_mode != 'speech':
        payload['mode'] = safe_mode
    if safe_pitch:
        payload['pitch'] = safe_pitch
    if safe_volume != 1.0:
        payload['volume'] = safe_volume
    # ★ 音频规格（模型专有参数）平铺进顶层 —— 与 mode / pitch / volume 同级。
    #   保留键已在 `sanitize_audio_spec()` 里剔除，不会顶掉 model / input / voice / speed / response_format。
    for spec_key, spec_value in (spec or {}).items():
        payload[spec_key] = spec_value
    payload.update(reference_fields or {})
    audio_bytes, hit_url, error = request_bytes_candidates(
        endpoint_candidates(base_url, speech_path), payload,
        headers=auth_headers(entry, api_key, {'Content-Type': 'application/json'}), timeout=timeout, expected_audio=True)
    if trace is not None and hit_url:
        trace['endpoint'] = hit_url
    if error:
        return None, error
    if not audio_bytes:
        return None, 'AI 接口未返回音频数据'
    mime = prefer_sniffed_mime({'wav':'audio/wav','ogg_opus':'audio/ogg'}.get(output_format, 'audio/mpeg'), audio_bytes)
    return f'data:{mime};base64,{base64.b64encode(audio_bytes).decode("ascii")}', None







IMAGE_TRANSPORTS = {
    'openai-images': {'generation': 'images/generations', 'reference': 'images/edits', 'body': 'multipart-files'},
    'json-image-edits': {'generation': 'images/generations', 'reference': 'images/edits', 'body': 'json-image-values'},
    'grok2api-images': {'generation': 'images/generations', 'reference': 'images/edits', 'body': 'json-image-objects'},
    'generation-reference-images': {'generation': 'images/generations', 'reference': 'images/generations', 'body': 'reference-images'},
    'generation-image-urls': {'generation': 'images/generations', 'reference': 'images/generations', 'body': 'image-url-values'},
    'generation-images-array': {'generation': 'images/generations', 'reference': 'images/generations', 'body': 'images-array'},
    'generation-input-image': {'generation': 'images/generations', 'reference': 'images/generations', 'body': 'input-image'},
    # ★★ 「统一媒体端点」：不是 images/* 那一族，提交/轮询语义完全不同（见下方 MEDIA_* 常量）。
    #    放进这张表只是为了让 `normalize_image_transport()` 认它、后台下拉能选它；
    #    `body` 字段用不到 —— 真正的分支在 `submit_image_generation()` 里**提前 return**。
    'media-generate': {'generation': 'media/generate', 'reference': 'media/generate', 'body': 'media-params'},
}

# ---------------------------------------------------------------- 统一媒体端点（对齐 lk888 等平台）
# 有些平台把生图/生视频/音频收敛到**同一个** `POST /v1/media/generate`：
#   · 模型专有参数**必须放进 `params` 对象**，顶层只放 model / prompt；
#   · 参数定义来自 `GET /v1/skills/models/{name}`（含 options / required），**不能自拟**；
#   · 返回 `{code, msg, data:{task_id}}` 信封，**HTTP 200 ≠ 成功**，要判 `code == 200`；
#   · 结果靠 `GET /v1/skills/task-status?task_id=` 轮询（顶层字段，无信封）。
# 为什么必须单开一条路：这类模型走 `images/generations` 会被**路由级拒绝** ——
#   实测 banana-2（lk888 上映射到 gemini-3.1-flash-image-preview）原话：
#   「模型 'gemini-3.1-flash-image-preview' 不支持 /v1/images/* 端点，请改用 POST /v1/media/generate」。
MEDIA_GENERATE_TRANSPORT = 'media-generate'
MEDIA_GENERATE_PATH = 'media/generate'
# 查询接口用 {task_id} 占位（与 imageStatusPath 同一套占位规则）。
MEDIA_STATUS_PATH = 'skills/task-status?task_id={task_id}'
MEDIA_MODEL_SCHEMA_PATH = 'skills/models'
# 模型参数定义缓存：{ (baseUrl, model): {paramName: 定义} }
MEDIA_SCHEMA_CACHE = {}
# 标准比例表（用于把 WxH 还原成 params.aspectRatio 要的比例串）
MEDIA_ASPECT_VALUES = ('1:1', '16:9', '9:16', '4:3', '3:4', '3:2', '2:3', '5:4', '4:5',
                       '2:1', '1:2', '21:9', '9:21', '1:4', '4:1', '1:8', '8:1')

# 旧字段名 → 合同 id（兼容历史配置）
IMAGE_TRANSPORT_LEGACY = {
    'openai-image': 'openai-images',
    'image-reference-images': 'generation-reference-images',
    'image-input-image': 'generation-input-image',
    'image-images-array': 'generation-images-array',
}


def normalize_image_transport(value):
    raw = str(value or '').strip()
    if raw in IMAGE_TRANSPORTS:
        return raw
    return IMAGE_TRANSPORT_LEGACY.get(raw)


def builtin_sunburst(entry):
    return (entry.get('model') in ('gpt-image-2.6-sunburst', 'gpt-image-2.5-sunburst')
            and urlparse(provider_base_url(entry)).netloc == urlparse(BUILTIN_PROVIDER_FIELDS['baseUrl']).netloc)


def infer_image_transport(entry):
    """按供应商身份推断合同（对齐 FTV 的硬编码兜底规则）。"""
    # The built-in Sunburst channel takes ordered images on the generation route.
    # An explicitly configured edit path still uses the configured editor.
    if builtin_sunburst(entry) and not entry.get('imageEditPath'):
        return 'generation-images-array'
    identity = f"{entry.get('id') or ''} {entry.get('name') or ''} {entry.get('baseUrl') or ''}".lower()
    if 'api.bjhuiqu.net' in identity or 'huiquyun' in identity or '汇取云' in identity:
        return 'generation-image-urls'
    if re.match(r'^grok[-_\s]?imagine', str(entry.get('model') or '').strip().lower()):
        return 'grok2api-images'
    return 'openai-images'


def resolve_image_transport(entry):
    """供应商显式配置 → 模型级「图片传输覆盖」→ 兼容方言 → 按身份推断 → 默认 openai-images。"""
    explicit = normalize_image_transport(entry.get('imageTransport'))
    if explicit:
        return explicit
    params = entry.get('modelParams') if isinstance(entry.get('modelParams'), dict) else {}
    image_params = params.get('image') if isinstance(params.get('image'), dict) else {}
    per_model = normalize_image_transport(image_params.get('transport'))
    if per_model:
        return per_model
    if str(entry.get('providerProfile') or '').strip() == 'grok2api':
        return 'grok2api-images'
    return infer_image_transport(entry)




def reference_modes(entry):
    """这个供应商允许的参考文件传输方式；没配过就等价于「只支持 Base64」（老行为）。"""
    return normalize_enum_list(entry.get('referenceInputModes'), REFERENCE_MODE_ORDER) or ['data-url']


def extract_file_id(payload):
    """从上传响应里抠文件 id —— 各家字段名不统一，逐层兜底。"""
    if isinstance(payload, dict):
        for key in ('id', 'file_id', 'fileId', 'fileID'):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        for key in ('data', 'file', 'result', 'response'):
            found = extract_file_id(payload.get(key))
            if found:
                return found
    elif isinstance(payload, list):
        for item in payload:
            found = extract_file_id(item)
            if found:
                return found
    return ''


def upload_reference_file(entry, raw, mime, timeout=None):
    """把参考图上传到供应商的上传接口，返回 (file_id, error)。

    上传协议各家不同，这里按最常见形态发 multipart/form-data（字段名 file + purpose=vision），
    响应里按 id → file_id → data.id … 的顺序兜底取。401/403 立即中断（再试别的路径也没用）。
    """
    base = str(entry.get('baseUrl') or '').rstrip('/')
    api_key = str(entry.get('apiKey') or '').strip()
    path = str(entry.get('fileUploadPath') or '').strip() or DEFAULT_FILE_UPLOAD_PATH
    if not base or not provider_has_credentials(entry):
        return None, '上传参考文件需要先配置接口地址和 API Key'
    if not raw:
        return None, '参考文件内容为空，无法上传'
    boundary = f'----CanvasFlowUpload{uuid.uuid4().hex}'
    extension = (mimetypes.guess_extension(mime or 'image/png') or '.png').lstrip('.')
    body = b''.join([
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="reference.{extension}"\r\n'
        f'Content-Type: {mime or "application/octet-stream"}\r\n\r\n'.encode('utf-8'),
        raw, b'\r\n',
        f'--{boundary}\r\nContent-Disposition: form-data; name="purpose"\r\n\r\nvision\r\n'.encode('utf-8'),
        f'--{boundary}--\r\n'.encode('utf-8'),
    ])
    headers = auth_headers(entry, api_key, {'Content-Type': f'multipart/form-data; boundary={boundary}'})
    last = ''
    for url in endpoint_candidates(base, path):
        status, payload, error = http_body_request(url, body, headers=headers,
                                                   timeout=timeout or provider_timeout_value(entry, 'imageExec', 120))
        if error:
            last = error
            if status in (401, 403):
                break
            continue
        file_id = extract_file_id(payload)
        if file_id:
            return file_id, None
        last = '上传接口没有返回文件 id'
    return None, f'上传参考文件失败：{last or "未知原因"}'


def local_image_reference(value):
    """Expand an authorized local image server-side, keeping browser requests compact."""
    if not value.startswith('/media/'):
        return value
    name = urlparse(value).path.removeprefix('/media/')
    target = resolve_media_file(name)
    if not target:
        raise ValueError('参考图片文件不存在或路径无效')
    validate_new_media(STORAGE_ACTOR.get(), value)
    if not (mimetypes.guess_type(target.name)[0] or '').startswith('image/'):
        raise ValueError('参考素材必须是图片')
    if target.stat().st_size > 25 * 1024 * 1024:
        raise ValueError('单张参考图片超过 25MB 上限')
    data = media_data_uri(name)
    if not data:
        raise ValueError('参考图片读取失败')
    return data


def resolve_reference_values(entry, references, modes):
    """按供应商勾选的传输方式，把参考图变成真正要发出去的值。

    画布上的参考图永远是本机 data URI，所以三种方式的可用性是确定的：
      data-url     → 原样发（老行为）
      file-upload  → 先上传拿文件 id，再发 id
      public-url   → 只有参考图本来就是外链才用得上；本机图片没有公网地址，必须明确报错，
                     而不是把一个对方下载不到的地址发过去（那样只会得到一个含糊的 400）。
    """
    out = []
    for index, value in enumerate(references):
        value = local_image_reference(value)
        is_url = value.startswith('http://') or value.startswith('https://')
        if is_url:
            if 'public-url' in modes or 'data-url' in modes:
                out.append(value)
                continue
            return None, f'第 {index + 1} 张参考图是外链，但该供应商没有勾选「公网 URL」'
        if 'data-url' in modes:
            out.append(value)
            continue
        if 'file-upload' in modes:
            kinds = normalize_enum_list(entry.get('fileUploadMediaKinds'), REFERENCE_KIND_ORDER) or ['image']
            if 'image' not in kinds:
                return None, '该供应商的「上传文件类型」里没有勾选图片，无法上传参考图'
            raw, mime = decode_data_uri_image(value)
            if not raw:
                return None, f'第 {index + 1} 张参考图数据无效'
            file_id, error = upload_reference_file(entry, raw, mime)
            if error:
                return None, error
            out.append(file_id)
            continue
        return None, '该供应商只勾选了「公网 URL」参考文件，而画布上的参考图是本机图片、没有公网地址；请改选 Base64 或文件上传'
    return out, None


def cancel_provider_job(entry, job, kind='video'):
    """调用供应商的取消接口（配了才调）。返回 (ok, message)。

    没有配置取消接口时返回 (False, '该供应商未配置取消接口') —— 不假装成功。
    """
    field = 'imageCancelPath' if kind == 'image' else 'videoCancelPath'
    path = str(entry.get(field) or '').strip()
    if not path:
        return False, '该供应商未配置取消接口'
    provider_id = str(job.get('providerJobId') or '').strip()
    if not provider_id:
        return False, '任务还没有上游任务号，无法取消'
    base = provider_base_url(entry)
    target = path.replace('{task_id}', quote(provider_id, safe='')).replace('{id}', quote(provider_id, safe=''))
    urls = [target] if target.startswith('http') else endpoint_candidates(base, target)
    last = ''
    for url in urls:
        status, _, error = http_json_request(url, headers=auth_headers(entry), method='POST',
                                            timeout=provider_timeout_value(entry, 'statusPoll', 60))
        if error:
            last = error
            if status in (401, 403):
                break
            continue
        if status and status >= 400:
            last = f'供应商拒绝取消（HTTP {status}）'
            continue
        return True, '已通知供应商取消任务'
    return False, f'调用取消接口失败：{last or "未知原因"}'


def decode_data_uri_image(value):
    """把 data:image/...;base64,xxx 解成 (bytes, mime)。"""
    header, _, encoded = str(value or '').partition(',')
    if not header.startswith('data:') or not encoded:
        return None, ''
    mime = header[5:].split(';')[0] or 'image/png'
    try:
        raw = base64.b64decode(encoded, validate=False) if ';base64' in header else unquote(encoded).encode('utf-8')
    except Exception:
        return None, ''
    return (raw or None), mime


# 界面上的画质档（与前端 `IMAGE_QUALITY_OPTIONS` 的 id 逐字一致，改一处必须改另一处）。
IMAGE_QUALITY_TIERS = ['low', 'standard', 'high', 'xhigh', 'max']

# GPT Image 2.5 的官方画质档：low / medium / high / xhigh / max（xhigh、max 是 2.5 新增的）。
# 界面 5 档与之一一对应（「标准画质」= medium）。
GPT_IMAGE_25_QUALITY = {'auto': 'auto', 'medium': 'medium', 'low': 'low', 'standard': 'medium', 'high': 'high', 'xhigh': 'xhigh', 'max': 'max'}
# 旧版 gpt-image（2 及以前）只认 3 档 —— xhigh / max 是 2.5 才有的，发过去会被拒。
GPT_IMAGE_QUALITY = {'low': 'low', 'standard': 'medium', 'high': 'high'}


def image_quality_family(model, name=''):
    """识别模型属于哪个「画质族」；返回 `None` = **我们不认识这个族**。

    ★★★ 为什么必须同时看 `model`（上游 id）和 `name`（后台显示名）（2026-09-24 修）：
      这些模型在后台的**显示名**是 `gpt-image-2.5-sunburst`，但真正发往上游的 `model`
      字段是供应商自己的 id `tt-image-2.5-sunburst`（`/v1/models` 里 `owned_by = lingkeai`）。
      原来的正则只认 `^gpt-image`、且只看 `model`，于是 **2.5 系列一个都认不出来** →
      `supported_image_qualities()` 返回 `[]` → 界面 5 档**全部显灰、一个都选不了**。
    ★ 前缀写成显式枚举（gpt / gptt / tt）而不是「含 image-2.5 就算」——
      `agnes-image-2.5-flash` 里也含 `image-2.5`，但它是另一家的模型，不能误判成 2.5。
    """
    for raw in (model, name):
        text = str(raw or '').strip().lower()
        if not text:
            continue
        if re.match(r'^(?:gpt|gptt|tt)[-_\s]?image[-_\s]?2[.\-_]?5', text):
            return 'gpt-image-2.5'
        # ★ 供应商侧的老版本同样是 `tt-` 前缀（`tt-image-2`），不能只认 `^gpt-image`：
        #   漏掉的话它会落进「不认识」→ 不显灰 → 用户能选「超高 / 极致」，
        #   而 `image_quality_value()` 返回 '' → **静默不发**（正是本轮要消灭的那类坑）。
        if re.match(r'^(?:gpt|gptt|tt)[-_\s]?image', text):
            return 'gpt-image'
        if re.match(r'^dall[-_]?e', text):
            return 'dall-e'
    return None


def image_quality_value(model, quality, name=''):
    """把界面的画质档映射成模型真正认识的取值；返回 '' 表示这个字段不发。

    不同模型族取值不同，乱发会 400：
      GPT Image 2.5（显示名 `gpt-image-2.5*` / 上游 `tt-image-2.5*`）→ low / medium / high / xhigh / max
      gpt-image（2 及以前）                                        → low / medium / high
      DALL·E 系列                                                  → standard / hd
      不认识的族                                                   → 一律不发（保守，避免未知字段报错）
    """
    value = str(quality or '').strip().lower()
    if not value:
        return ''
    family = image_quality_family(model, name)
    if family == 'gpt-image-2.5':
        return GPT_IMAGE_25_QUALITY.get(value, '')
    if family == 'gpt-image':
        return GPT_IMAGE_QUALITY.get(value, '')
    if family == 'dall-e':
        return {'standard': 'standard', 'high': 'hd'}.get(value, '')
    return ''


def supported_image_qualities(model, name=''):
    """该模型**真正支持**的界面画质档 id 列表（与 `image_quality_value` 同源）。

    ★★★ 为什么要有这个函数（2026-09-24）：`image_quality_value` 对不认识的取值返回 `''`，
      也就是「这个字段干脆不发」。结果是前端 5 档里
        · `gpt-image*` 只有 低/标准/高 生效，「超高画质 / 极致画质」**静默无效**；
        · 其余模型族（如 `agnes-image-2.5-flash`）**5 档全都不发**。
      用户选了没反应，却没有任何反馈 —— 与「选了 16:9 却发 1024x1024」是同一类坑。
    ★ 判据**只有这一处**：让前端拿这个列表去把不支持的档位显灰，
      这样「UI 显示的可用档」与「实际发出去的字段」永远同源，不会两处各写一套正则。

    ★★★ 返回 `None` = **不认识这个模型族**，不等于「一个档都不支持」。
      调用方要把它当**未知**处理（下发时干脆不带这个键）→ 前端就不显灰。
      把一个自己没映射过的族当成「全不支持」，会让画质区**整块变成点不动的死控件**
      （2.5 系列正是这样被误伤的）；只在我们**确实知道**映射关系时才显灰。
    """
    family = image_quality_family(model, name)
    if family is None:
        return None
    return [tier for tier in IMAGE_QUALITY_TIERS if image_quality_value(model, tier, name)]


def image_extra_params(entry):
    # Only forward parameters declared by this provider, without replacing core inputs.
    reserved = {'model', 'prompt', 'size', 'quality', 'n', 'count', 'image', 'images',
                'reference_images', 'image_urls', 'input_image', 'aspect_ratio', 'aspectRatio', 'resolution'}
    allowed = {p['name'] for p in image_parameter_contract(entry).get('params', [])
               if p.get('name') and p.get('type') not in ('upload', 'textarea') and p['name'] not in reserved}
    selected = {**media_param_overrides(entry), **(entry.get('_imageSelectedParams') or {})}
    extras = {k: v for k, v in selected.items() if k in allowed and v not in (None, '')}
    # This gateway can return temporary image links that fail at download (403).
    if builtin_sunburst(entry) and resolve_image_transport(entry) == 'generation-images-array':
        extras.setdefault('response_format', 'b64_json')
    if entry.get('_outpaintMode') == 'native':
        extras['scene'] = 'expand-image'
    return extras


def build_image_reference_body(body_kind, model, prompt, size, reference_images, quality='', extra_params=None,
                               *, mask=None):
    """按合同形态构造带参考图的请求体。

    返回 (payload, body_bytes, content_type, error)：
    multipart 走 body_bytes + content_type，JSON 各合同走 payload，两者只会有一个非空。
    """
    if body_kind == 'multipart-files':
        boundary = f'----CanvasFlow{uuid.uuid4().hex}'
        parts = []
        fields = [('model', model), ('prompt', prompt), ('size', size)]
        if quality:
            fields.append(('quality', quality))
        fields.extend((key, value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))
                      for key, value in (extra_params or {}).items())
        for field_name, field_value in fields:
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{field_name}"\r\n\r\n{field_value}\r\n'.encode('utf-8'))
        for index, reference in enumerate(reference_images):
            field = 'image' if len(reference_images) == 1 else 'image[]'
            raw, mime = decode_data_uri_image(reference)
            if not raw:
                value = str(reference or '').strip()
                # 不是 data URI 的（文件 id / 外链）才是普通文本字段，不能再当文件 part 发。
                # 但**以 data: 开头却解不出来的**是坏数据，必须报错 —— 否则「空参考图」会被
                # 静默当成一个文件 id 发出去，用户只会看到上游一句莫名其妙的 400。
                if value and not value.startswith('data:'):
                    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"\r\n\r\n{value}\r\n'.encode('utf-8'))
                    continue
                return None, None, None, f'第 {index + 1} 张参考图数据无效'
            # 接收端依靠 filename 区分文件与文本；只有 Content-Type 会让图片落入普通表单字段。
            filename = f'reference-{index + 1}{MEDIA_EXT_BY_MIME.get(mime.lower(), ".bin")}'
            parts.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
                f'Content-Type: {mime}\r\n\r\n'.encode('utf-8') + raw + b'\r\n')
        if mask:
            raw, mime = decode_data_uri_image(mask)
            if not raw or mime != 'image/png':
                return None, None, None, '扩图需要有效的 PNG 蒙版。'
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="mask"; filename="mask.png"\r\n'
                         f'Content-Type: image/png\r\n\r\n'.encode('utf-8') + raw + b'\r\n')
        parts.append(f'--{boundary}--\r\n'.encode('utf-8'))
        return None, b''.join(parts), f'multipart/form-data; boundary={boundary}', None

    payload = {'model': model, 'prompt': prompt, 'size': size, 'n': 1}
    if quality:
        payload['quality'] = quality
    payload.update(extra_params or {})
    if mask:
        payload['mask'] = mask
    single = len(reference_images) == 1
    if body_kind == 'json-image-values':
        payload['image' if single else 'images'] = reference_images[0] if single else list(reference_images)
    elif body_kind == 'json-image-objects':
        objects = [{'url': url} for url in reference_images]
        payload['image' if single else 'images'] = objects[0] if single else objects
    elif body_kind == 'reference-images':
        payload['reference_images'] = list(reference_images)
    elif body_kind == 'image-url-values':
        payload['image_urls'] = list(reference_images)
    elif body_kind == 'images-array':
        payload['images'] = list(reference_images)
    elif body_kind == 'input-image':
        payload['input_image'] = reference_field_value('input_image', reference_images)
    else:
        return None, None, None, f'未知的图片传输合同形态：{body_kind}'
    return payload, None, None, None


def missing_image_receipt(payload):
    # send_request retains non-JSON bodies under "raw" for legacy adapters.
    # A JSON fragment may contain URLs before the response has completed.
    raw = payload.get('raw') if isinstance(payload, dict) and payload.keys() == {'raw'} else None
    if not payload or isinstance(raw, str) and raw.lstrip().startswith(('{', '[')):
        return UnconfirmedProviderRequest('供应商未返回完整的图片生成回执')
    return None


def finish_image_result(result, deadline):
    """把上游响应收敛成 data URI：先抠结果地址，再（必要时）下载。

    下载也计入「图片总等待」预算，避免结果地址很慢时整次生成被无限拖长。
    """
    error = missing_image_receipt(result)
    if error:
        return None, error
    urls = prefer_media_files(extract_generation_urls(result))
    if not urls:
        return None, 'AI 接口未返回图片数据'
    target = urls[0]
    if target.startswith('data:image/'):
        return target, None
    if not target.startswith('http'):
        return None, 'AI 接口未返回可用的图片'
    remaining = deadline - time.monotonic()
    if remaining <= 1:
        return None, '图片生成超过总等待上限，已中止下载'
    try:
        with open_media_url(urllib_request.Request(target), timeout=max(5, min(60, int(remaining)))) as image_response:
            image_bytes = image_response.read(MEDIA_MAX_BYTES+1)
            if len(image_bytes)>MEDIA_MAX_BYTES:return None,'生成图片超过文件大小上限'
    except (urllib_error.URLError, TimeoutError) as exc:
        return None, f'下载生成图片失败：{exc}'
    # ★ 不能写死 `image/png`：上游返回 JPEG 是常态（实测 lk888 的 banana-2 就是 JPEG）。
    #   写死会让 data URI 的 MIME 与内容不符 → 落盘扩展名错、再上传给别的接口被拒。
    mime = sniff_media_mime(image_bytes) or 'image/png'
    return f'data:{mime};base64,{base64.b64encode(image_bytes).decode("ascii")}', None


def query_image_task_once(entry, provider_id, base_url, api_key, trace=None, status_path=''):
    """查一次异步图片任务。返回 (payload, error, http_status)。

    ★ 从 poll_image_task 里拆出来的单次查询 —— 前端轮询式架构下，
    「查一次、把 progress 写回 job」是主路径，不能再由服务端一个循环等到超时。
    查询接口用 {task_id} 占位上游任务号；`status_path` 参数优先（自动探测到的路径存在 job 里）。
    """
    provider_id = str(provider_id or '').strip()
    if not provider_id:
        return None, '供应商没有返回任务号', 0
    status_path = str(status_path or entry.get('imageStatusPath') or '').strip()
    # ★ 统一媒体端点的查询接口是**平台固定**的（skills/task-status），不需要用户手填；
    #   没配就用默认值，否则会在这里直接判「异步模式需要填写查询接口」。
    if not status_path and media_generate_entry(entry):
        status_path = MEDIA_STATUS_PATH
    if not status_path:
        return None, '异步模式需要填写「查询接口」（用 {task_id} 占位上游任务号）', 0
    target = status_path.replace('{task_id}', quote(provider_id, safe='')).replace('{id}', quote(provider_id, safe=''))
    urls = [target] if target.startswith('http') else endpoint_candidates(base_url, target)
    # ★ 走候选链（跳过路由级 404）：供应商 BaseURL 带不带 /v1 不一，只试首个候选会白跑。
    status, polled, error, hit_url = request_json_first_hit(urls, auth_headers(entry, api_key),
                                                           provider_timeout_value(entry, 'statusPoll', 60))
    if error:
        return None, error, status
    if trace is not None:
        trace['endpoint'] = hit_url
    return polled, None, status


def poll_image_task(entry, submitted, base_url, api_key, deadline, trace=None):
    """异步图片任务：拿任务号轮询「查询接口」，直到拿到图片地址 / 判定失败 / 超时。

    查询接口用 {task_id} 占位上游任务号；401/403 立即中断（换路径也没用）。
    """
    provider_id = extract_provider_job_id(submitted)
    status_path = str(entry.get('imageStatusPath') or '').strip()
    if not status_path and media_generate_entry(entry):
        status_path = MEDIA_STATUS_PATH
    if not provider_id:
        return None, missing_image_receipt(submitted) or '已按异步模式提交，但供应商没有返回任务号'
    if not status_path:
        return None, '异步模式需要填写「查询接口」（用 {task_id} 占位上游任务号）'
    interval = max(1, min(10, int(provider_timeout_value(entry, 'statusPoll', 60) // 10) or 3))
    last = ''
    while time.monotonic() < deadline:
        time.sleep(interval)
        polled, error, http_status = query_image_task_once(entry, provider_id, base_url, api_key, trace=trace)
        if error:
            last = error
            if http_status in (401, 403):
                return None, error
            continue
        if prefer_media_files(extract_generation_urls(polled)):
            return polled, None
        if normalize_provider_status(polled) == 'failed':
            return None, provider_error(response_value(polled, 'message', 'error') or '供应商任务失败', entry)
        last = '任务仍在进行'
    return None, f'异步图片任务超时（{last or "任务仍在进行"}）'


def call_image_generation_chat(entry, prompt, size='1024x1024', reference_images=None, timeout=None, trace=None):
    """请求形态 = chat-image：走 /chat/completions 让模型直接产出图片。

    请求体按 OpenRouter / Gemini 那一套发（messages.content + modalities），
    响应从 choices[0].message.images[].image_url.url 取图 —— 与图片传输合同无关。
    """
    timeout = timeout or provider_timeout_value(entry, 'imageExec', 120)
    deadline = time.monotonic() + provider_timeout_value(entry, 'imageTotalWait', 3) * 60
    base_url = str(entry.get('baseUrl') or '').rstrip('/')
    api_key = str(entry.get('apiKey') or '').strip()
    model = str(entry.get('model') or '').strip()
    if not base_url or not provider_has_credentials(entry) or not model:
        return None, '模型配置不完整（接口地址 / API Key / 模型标识）'
    content = [{'type': 'text', 'text': str(prompt or '')}]
    for reference in (reference_images or []):
        if isinstance(reference, str) and reference.strip():
            content.append({'type': 'image_url', 'image_url': {'url': reference.strip()}})
    payload = {'model': model, 'messages': [{'role': 'user', 'content': content}], 'modalities': ['image', 'text']}
    if size:
        payload['size'] = size
    if trace is not None:
        trace['transport'] = 'chat-image'
        trace['endpointPath'] = 'chat/completions'
    result, hit_url, error = request_json_candidates(
        endpoint_candidates(base_url, 'chat/completions'), payload,
        headers=auth_headers(entry, api_key), timeout=timeout)
    if trace is not None and hit_url:
        trace['endpoint'] = hit_url
    if error:
        return None, error
    return finish_image_result(result, deadline)


@track_image_call
def call_image_generation(entry, prompt, size='1024x1024', reference_image=None, reference_images=None, quality=None, timeout=None, trace=None):
    """OpenAI Images 协议，按「图片传输合同」决定参考图怎么发。

    文生图走合同的 generation 端点；带参考图走 reference 端点（部分合同两者相同）。
    端点按候选链尝试（兼容 BaseURL 带不带 /v1 的供应商），响应按 FTV 的容错规则深度解析。
    返回统一为 data URI；供应商返回临时 URL 时在服务端立即下载，避免一小时后失效。
    trace 传入 dict 时写入实际命中的端点与用到的合同。

    三条能力位在这里生效（都默认关闭 = 老行为）：
      requestProfile=chat-image → 整条走 /chat/completions，不看图片传输合同
      referenceInputModes        → 决定参考图发 data URI / 文件 id / 外链
      imageMode=async            → 提交后轮询「查询接口」再取图
    """
    timeout = timeout or provider_timeout_value(entry, 'imageExec', 120)
    # 图片总等待：覆盖「请求 + 结果下载」的整体预算，避免慢供应商把一次生成拖成好几分钟。
    deadline = time.monotonic() + provider_timeout_value(entry, 'imageTotalWait', 3) * 60
    base_url = str(entry.get('baseUrl') or '').rstrip('/')
    api_key = str(entry.get('apiKey') or '').strip()
    model = str(entry.get('model') or '').strip()
    if not base_url or not provider_has_credentials(entry) or not model:
        return None, '模型配置不完整（接口地址 / API Key / 模型标识）'
    text_prompt = str(prompt or '')
    # 画质只在该模型族认识时才发（GPT Image 2.5 → 5 档，gpt-image → 3 档，DALL·E → standard/hd，其余不发）
    # ★ 必须把**显示名**一起传进去：上游 id 可能是 `tt-image-2.5-sunburst` 这种供应商私有前缀。
    quality_value = entry.get('_imageNativeQuality') or image_quality_value(model, quality, entry.get('name'))
    references = [item.strip() for item in (reference_images or []) if isinstance(item, str) and item.strip()]
    if not references and isinstance(reference_image, str) and reference_image.strip():
        references = [reference_image.strip()]
    if media_generate_entry(entry):
        submitted, error = submit_media_generate(entry, text_prompt, size=size, reference_images=references,
                                                 quality=quality, timeout=timeout, trace=trace)
        if error:
            return None, error
        result, error = poll_image_task(entry, submitted, base_url, api_key, deadline, trace=trace)
        if error:
            return None, error
        if trace is not None and isinstance(result, dict) and result.get('usage') is not None:
            trace['usage'] = result['usage']
        return finish_image_result(result, deadline)
    # 参考文件按供应商勾选的传输方式落成实际值（data URI / 文件 id / 外链）
    if references:
        references, reference_error = resolve_reference_values(entry, references, reference_modes(entry))
        if reference_error:
            return None, reference_error

    if str(entry.get('requestProfile') or '').strip() == 'chat-image':
        return call_image_generation_chat(entry, text_prompt, size, references, timeout=timeout, trace=trace)

    contract = IMAGE_TRANSPORTS[resolve_image_transport(entry)]
    if references:
        endpoint_path = str(entry.get('imageEditPath') or '').strip() or contract['reference']
        payload, body, content_type, build_error = build_image_reference_body(
            contract['body'], model, text_prompt, size, references, quality_value, image_extra_params(entry),
            mask=entry.get('_outpaintMask'))
        if build_error:
            return None, build_error
        headers = auth_headers(entry, api_key, {'Content-Type': content_type} if content_type else None)
        if body is not None:
            result, hit_url, error = request_body_candidates(
                endpoint_candidates(base_url, endpoint_path), lambda _url: body, headers=headers, timeout=timeout)
        else:
            result, hit_url, error = request_json_candidates(
                endpoint_candidates(base_url, endpoint_path), payload, headers=headers, timeout=timeout)
    else:
        endpoint_path = str(entry.get('imageSubmitPath') or '').strip() or contract['generation']
        payload = {'model': model, 'prompt': text_prompt, 'n': 1, 'size': size}
        if quality_value:
            payload['quality'] = quality_value
        payload.update(image_extra_params(entry))
        headers = auth_headers(entry, api_key)
        result, hit_url, error = request_json_candidates(
            endpoint_candidates(base_url, endpoint_path), payload, headers=headers, timeout=timeout)
    if trace is not None:
        trace['transport'] = resolve_image_transport(entry)
        trace['endpointPath'] = endpoint_path
        if hit_url:
            trace['endpoint'] = hit_url
    if error:
        return None, error
    if str(entry.get('imageTaskMode') or '').strip() == 'async':
        if trace is not None:
            trace['imageTaskMode'] = 'async'
        polled, poll_error = poll_image_task(entry, result, base_url, api_key, deadline, trace=trace)
        if poll_error:
            return None, poll_error
        result = polled
    # ★ r884：图片模型（尤其 `*-token` 后缀那些）也会回 `usage` —— 一起回传给调用方用于结算。
    if trace is not None and isinstance(result, dict) and result.get('usage') is not None:
        trace['usage'] = result['usage']
    return finish_image_result(result, deadline)


# ---------------------------------------------------------------- 统一媒体端点：参数组装与提交

def media_generate_entry(entry):
    """这个模型是否要走「统一媒体端点」（POST /v1/media/generate）。

    ★★ 两个入口都认（2026-09-25 扩展）：
      · `imageTransport == media-generate` —— **图片**模型在后台「图片传输合同」里选它；
      · `requestProfile == media-generate` —— **音频**模型没有「图片传输合同」这个字段
        （它只对 t2i 有意义），所以走「请求形态」这条路。
    同一份提交/轮询实现，两个开关 —— 这样音频不用假装自己是一张图片。
    """
    entry = entry or {}
    if normalize_image_transport(entry.get('imageTransport')) == MEDIA_GENERATE_TRANSPORT:
        return True
    return str(entry.get('requestProfile') or '').strip() == MEDIA_GENERATE_TRANSPORT


def resolution_tier(resolution):
    """`1024x576` → `1K` / `2K` / `4K`（长边判定，与前端 `imageResTier()` 同一套阈值）。"""
    try:
        width, height = [int(part) for part in str(resolution or '').split('x')]
    except (TypeError, ValueError):
        return ''
    if width <= 0 or height <= 0:
        return ''
    long_side = max(width, height)
    if long_side <= 512:return '0.5K'
    if long_side > 2900:
        return '4K'
    return '2K' if long_side > 1024 else '1K'


def aspect_from_size(size, options=None, tolerance=0.02):
    """`1024x576` → `16:9`。params.aspectRatio 只收比例串，不收像素尺寸。

    ★★ 关键：候选比例必须优先用**模型自己声明的** `options`（`options` 传进来时），
      不能用我们的全局表 —— 每个模型允许的比例集合都不一样，实测：
        · banana-2     ：1:1 2:3 3:2 3:4 4:3 4:5 5:4 9:16 16:9 21:9 1:4 4:1 1:8 8:1（**没有 2:1/1:2/9:21**）
        · tt-image-2.5 ：auto 1:1 16:9 9:16 4:3 3:4 3:2 2:3 5:4 4:5 2:1 1:2 21:9 9:21（**没有 1:4/4:1/1:8/8:1**）
      用全局表挑出的值很可能不在模型的可选集合里 → 要么被上游 400，要么被静默丢掉。
    ★ `tolerance` 是「差多少才算同一个比例」：默认 2%（避免把用户选的 16:9 悄悄改成 21:9）；
      调用方对**必填**参数会放宽到 1.0（即"就近取一个"），见 build_media_generate_params。
    """
    try:
        width, height = [int(part) for part in str(size or '').split('x')]
    except (TypeError, ValueError):
        return ''
    if width <= 0 or height <= 0:
        return ''
    candidates = tuple(options) if options else MEDIA_ASPECT_VALUES
    target = width / height
    best, best_gap = '', None
    for value in candidates:
        try:
            aspect_w, aspect_h = [int(part) for part in str(value).split(':')]
        except (TypeError, ValueError):
            continue
        if aspect_w <= 0 or aspect_h <= 0:
            continue
        ratio = aspect_w / aspect_h
        gap = abs(target - ratio) / ratio
        if best_gap is None or gap < best_gap:
            best, best_gap = str(value), gap
    if best_gap is None:
        return ''
    return best if best_gap <= tolerance else ''


def media_model_schema(entry, model):
    """取 `GET /v1/skills/models/{name}` 的 params 定义（带缓存）；取不到返回 `{}`。

    ★ 为什么必须真去查：平台明确要求「params 用法：先调 /v1/skills/models/{model_name}
      获取模型的 params 定义」，而且**不再返回默认值** —— 不知道它声明了哪些键就没法安全地传参。
    ★ 取不到时返回 `{}`，仍按协议默认字段提交参考素材，由上游判断是否接受。
    """
    base_url = str((entry or {}).get('baseUrl') or '').rstrip('/')
    api_key = str((entry or {}).get('apiKey') or '').strip()
    model = str(model or '').strip()
    if not base_url or not provider_has_credentials(entry) or not model:
        return {}
    cache_key = (base_url, model, hashlib.sha256(json.dumps(auth_headers(entry, api_key), sort_keys=True).encode()).hexdigest())
    cached = MEDIA_SCHEMA_CACHE.get(cache_key)
    if cached and time.monotonic() - cached[0] < 600:
        return cached[1]
    urls = endpoint_candidates(base_url, f'{MEDIA_MODEL_SCHEMA_PATH}/{quote(model, safe="")}')
    _status, payload, error, _hit = request_json_first_hit(urls, auth_headers(entry, api_key), 30)
    schema = {}
    if not error and isinstance(payload, dict):
        for item in (payload.get('params') or []):
            if isinstance(item, dict) and item.get('name'):
                schema[str(item['name'])] = item
    # Imported media contracts retain the supplier's documented parameter schema.
    # Some gateways expose generation without the read-only skills route.
    if not schema:
        for item in upstream_contract(entry).get('params') or []:
            if isinstance(item, dict) and item.get('name'):
                schema[str(item['name'])] = item
    # Cache only successful lookups. A temporary failure must be retried, even
    # when a bundled contract supplied fallback options for this request.
    if not error and isinstance(payload, dict):
        MEDIA_SCHEMA_CACHE[cache_key] = (time.monotonic(), schema)
    return schema


# ---------------------------------------------------------------- 预置音色列表（只读代理，r862）
# 上游 `GET /v1/skills/voices?model=<上游模型名>` 返回这个模型可用的**预置音色**。
# 实测（2026-09-25）：`doubao-tts-2.0` → 36 条、`gem-3.1-tts` → 30 条，每条带
#   `voice_id` / `name`（Vivi 2.0、小何 2.0…）/ `description` / `gender` / `language` /
#   `capability`（情感变化,指令遵循,ASMR）/ `scene` / **`demo_audio`（可直接试听）**。
# ★★ 为什么必须由服务端代理：**API Key 不能下发浏览器**（与 `/api/ai/models` 同一条纪律）。
# ★ 这是**只读**接口、零额度消耗；但它真的会发一次 HTTP，所以按 (baseUrl, model) 缓存。
# ★ 拉不到**不是错误**：前端会依次回落到「登记表里该模型的选项」→「内置音色库」，
#   所以这里失败时返回空列表 + 原因，而不是把弹层整块判死。
VOICE_LIST_PATH = 'skills/voices'
VOICE_LIST_CACHE = {}
VOICE_LIST_PENDING = {}
VOICE_LIST_LOCK = threading.Lock()
VOICE_LIST_MAX_PAGES = 40
VOICE_LIST_MAX_ROWS = 5000
VOICE_LIST_TTL = 600   # 10 分钟：音色表基本静态，但也别做成进程级缓存（供应商加音色要看得见）


def normalize_voice_item(raw):
    """一条上游音色 → `{id, name, description, gender, language, scene, capability, demo}`。"""
    if not isinstance(raw, dict):
        return None
    voice_id = _spec_text(raw.get('voice_id') or raw.get('id'), 120)
    if not voice_id:
        return None
    labels = raw.get('labels') if isinstance(raw.get('labels'),dict) else {}
    language = raw.get('language') or labels.get('language')
    if not language and isinstance(raw.get('verified_languages'),list):
        language = '、'.join(dict.fromkeys(v['language'] for v in raw['verified_languages']
                            if isinstance(v,dict) and isinstance(v.get('language'),str) and v['language']))
    return {
        'id': voice_id,
        'name': _spec_text(raw.get('name'), 60) or voice_id,
        'description': _spec_text(raw.get('description'), 80),
        'gender': _spec_text(raw.get('gender') or labels.get('gender'), 20),
        'language': _spec_text(language, 200),
        'ageGroup': _spec_text(raw.get('ageGroup') or raw.get('age_group') or labels.get('age'), 40),
        'accent': _spec_text(raw.get('accent') or labels.get('accent'), 80),
        'scene': _spec_text(raw.get('scene') or labels.get('use_case'), 40),
        'capability': _spec_text(raw.get('capability'), 120),
        'demo': _spec_text(raw.get('demo_audio') or raw.get('preview_url'), 400),
    }


def voice_filter_options(voices):
    """「筛选」能用的可选值 —— 只列**真的出现过**的值，不凭空造（造了就会筛出 0 条）。

    ★ `capability` 是逗号分隔的多值（「情感变化,指令遵循,ASMR」）→ 拆开；其余按整串收
      （`language` 有「中文、日文、印尼、墨西哥西班牙语」这种复合值，拆开反而没法筛）。
    """
    def collect(field, split=False):
        out = []
        for voice in voices or []:
            text = str((voice or {}).get(field) or '').strip()
            if not text:
                continue
            parts = [part.strip() for part in text.split(',')] if split else [text]
            for part in parts:
                if part and part not in out:
                    out.append(part)
        return out
    return {'genders': collect('gender'), 'languages': collect('language'),
            'scenes': collect('scene'), 'capabilities': collect('capability', split=True)}


_ROLE_VOICE_LANGUAGES = {
    alias: name for name, aliases in {
        '中文':'zh chinese 中文 汉语', '英文':'en english 英语', '日文':'ja japanese 日语', '韩文':'ko korean 韩语',
        '西班牙文':'es spanish 西班牙语', '葡萄牙文':'pt portuguese 葡萄牙语', '法文':'fr french 法语', '印尼文':'id indonesian 印尼语',
        '德文':'de german 德语', '俄文':'ru russian 俄语', '意大利文':'it italian 意大利语', '阿拉伯文':'ar arabic 阿拉伯语',
        '土耳其文':'tr turkish 土耳其语', '乌克兰文':'uk ukrainian 乌克兰语', '荷兰文':'nl dutch 荷兰语', '越南文':'vi vietnamese 越南语',
        '泰文':'th thai 泰语', '波兰文':'pl polish 波兰语', '罗马尼亚文':'ro romanian 罗马尼亚语', '希腊文':'el greek 希腊语',
        '捷克文':'cs czech 捷克语', '芬兰文':'fi finnish 芬兰语', '印地文':'hi hindi 印地语',
    }.items() for alias in aliases.split()
}
_ROLE_VOICE_ALIASES = {
    'language':_ROLE_VOICE_LANGUAGES, 'gender':{'female':'女','male':'男'},
    'ageGroup':{'young':'青年','middle-aged':'成年','middle_aged':'成年','old':'老年','elderly':'老年','child':'儿童'},
    'accent':{'mandarin':'普通话','cantonese':'粤语'},
}


def role_voice_page(voices, query):
    """Filter the complete provider catalog before returning a page."""
    fields = ('gender', 'language', 'ageGroup', 'accent', 'scene', 'capability')

    def values(voice, key):
        text = str(voice.get(key) or '').strip()
        parts = [v.strip() for v in re.split(r'[,，、]', text) if v.strip()] if key in ('language', 'capability') else ([text] if text else [])
        aliases = _ROLE_VOICE_ALIASES.get(key,{})
        return [aliases.get(v.casefold(),v) for v in parts]

    facets = {key: sorted({v for item in voices for v in values(item, key)}) for key in fields}
    accents = {}
    for item in voices:
        for language in values(item, 'language'):
            accents.setdefault(language, set()).update(values(item, 'accent'))
    q = (query.get('q') or [''])[0].strip().casefold()
    matches = [item for item in voices if all(not query.get(key) or
               set(values(item, key)).intersection(query[key]) for key in fields)
               and q in ' '.join(str(item.get(key) or '') for key in ('name','id','description', *fields)).casefold()]
    try:
        page = max(1, int((query.get('page') or ['1'])[0]))
    except ValueError:
        page = 1
    start = (page - 1) * 20
    return {'voices': matches[start:start + 20], 'total': len(matches), 'page': page,
            'hasMore': start + 20 < len(matches), 'facets': facets,
            'accentsByLanguage': {language: sorted(options) for language, options in accents.items()}}


def next_voice_page(payload, records, current_url, page_number, rows_seen, page_length):
    meta = {}
    for level in (payload, records):
        meta.update(level)
        for key in ('meta', 'pagination', 'links'):
            if isinstance(level.get(key), dict):
                meta.update(level[key])
                if isinstance(level[key].get('pagination'), dict):
                    meta.update(level[key]['pagination'])

    def number(value):
        return int(value) if re.fullmatch(r'\d{1,12}', str(value)) else None

    more = next((meta[k] for k in ('has_more','hasMore','has_next','hasNext','has_next_page','hasNextPage') if k in meta),None)
    if more is False or str(more).lower() in ('false', '0'):
        return ''
    url = urlparse(current_url)
    query = parse_qs(url.query, keep_blank_values=True)
    nxt = next((meta[k] for k in ('next_url','nextUrl','next_page_url','nextPageUrl','next','next_page','nextPage') if meta.get(k)), None)
    if isinstance(nxt, dict):
        nxt = nxt.get('href') or nxt.get('url')
    if isinstance(nxt, str) and number(nxt) is None:
        target = urlparse(urljoin(current_url, nxt))
        if http_origin(target.geturl()) != http_origin(current_url):
            raise ValueError('供应商返回了不同来源的音色续页地址。')
        params = parse_qs(target.query, keep_blank_values=True)
        if 'model' in query:
            params['model'] = query['model']
        return target._replace(query=urlencode(params, doseq=True), fragment='').geturl()
    for token, param in (('next_cursor','cursor'), ('nextCursor','cursor'),
                         ('next_page_token','page_token'), ('nextPageToken','pageToken'), ('next_offset','offset'), ('nextOffset','offset')):
        if meta.get(token) not in (None, ''):
            query[param] = [str(meta[token])]
            return url._replace(query=urlencode(query, doseq=True)).geturl()
    current = next((n for k in ('page','current_page','currentPage') if (n := number(meta.get(k))) is not None), page_number)
    last = next((n for k in ('totalPages','total_pages','lastPage','last_page') if (n := number(meta.get(k))) is not None), None)
    total = next((n for k in ('total','total_count','totalCount') if (n := number(meta.get(k))) is not None), None)
    following = number(meta.get('nextPage',meta.get('next_page',nxt)))
    if following is None and not (more is True or str(more).lower() in ('true','1') or
                                   last is not None and current < last or total is not None and rows_seen < total):
        return ''
    offset = number(meta.get('offset', (query.get('offset') or [''])[0]))
    if offset is not None and following is None:
        query['offset'] = [str(offset + page_length)]
    else:
        query['page'] = [str(following if following is not None else current + 1)]
    return url._replace(query=urlencode(query, doseq=True)).geturl()


def fetch_model_voices(entry, model, timeout=20):
    """Return normalized voices and a diagnostic if the upstream catalog was incomplete."""
    base_url = str((entry or {}).get('baseUrl') or '').rstrip('/')
    api_key = str((entry or {}).get('apiKey') or '').strip()
    model = str(model or '').strip()
    if not base_url or not provider_has_credentials(entry) or not model:
        return [], '模型配置不完整（接口地址 / API Key / 模型标识）'
    documented = upstream_contract(entry).get('voices') or []
    if documented:
        unique = {}
        for item in documented:
            voice = normalize_voice_item(item)
            if voice:
                unique.setdefault(voice['id'], voice)
        return list(unique.values()), ''
    native = eleven_voice_model(entry)
    headers = eleven_headers(entry) if native else auth_headers(entry, api_key)
    headers.voice_catalog = True
    cache_key = (base_url, model, hashlib.sha256(json.dumps(headers, sort_keys=True).encode()).hexdigest())
    with VOICE_LIST_LOCK:
        cached = VOICE_LIST_CACHE.get(cache_key)
        if cached and time.monotonic() - cached[0] < (30 if cached[2] else VOICE_LIST_TTL):
            return cached[1:]
        pending = VOICE_LIST_PENDING.get(cache_key)
        if not pending:
            event = VOICE_LIST_PENDING[cache_key] = threading.Event()
    if pending:
        if pending.wait(timeout):
            with VOICE_LIST_LOCK:
                cached = VOICE_LIST_CACHE.get(cache_key)
                if cached:
                    return cached[1:]
        return [], '供应商音色目录仍在读取，请稍后重试。'
    voices, visited, signatures = {}, set(), set()
    rows_seen = 0
    warning = ''
    try:
        urls = ['https://api.elevenlabs.io/v2/voices?page_size=100'] if native else endpoint_candidates(base_url, f'{VOICE_LIST_PATH}?model={quote(model, safe="")}')
        deadline = time.monotonic() + timeout
        for page in range(1, VOICE_LIST_MAX_PAGES + 1):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                warning = '音色目录读取超时。'
                break
            _, payload, error, hit = request_json_first_hit(urls, headers, remaining / max(1,len(urls)))
            if error:
                warning = str(error)[:200]
                break
            if isinstance(payload, list):
                payload = {'voices': payload}
            container = payload.get('data') if isinstance(payload, dict) and isinstance(payload.get('data'), dict) else payload
            raw = next((container[k] for k in ('voices','items','results','data') if isinstance(container.get(k), list)), None) if isinstance(container, dict) else None
            if not isinstance(raw, list):
                warning = '上游没有返回音色列表。'
                break
            visited.add(hit)
            slots = VOICE_LIST_MAX_ROWS - rows_seen
            ids = []
            for item in raw[:slots]:
                voice = normalize_voice_item(item)
                if voice:
                    ids.append(voice['id'])
                    voices.setdefault(voice['id'], voice)
            rows_seen += len(raw)
            if len(raw) > slots:
                warning = f'单次读取最多 {VOICE_LIST_MAX_ROWS} 条音色记录。'
                break
            if native:
                page_token = container.get('next_page_token')
                next_url = ('https://api.elevenlabs.io/v2/voices?'+urlencode({'page_size':100,'next_page_token':page_token})) if container.get('has_more') and page_token else ''
            else:
                next_url = next_voice_page(payload, container, hit, page, rows_seen, len(raw))
            if not next_url:
                break
            signature = tuple(ids)
            if next_url in visited or signature in signatures:
                warning = '供应商返回了重复的音色分页。'
                break
            if rows_seen >= VOICE_LIST_MAX_ROWS or page == VOICE_LIST_MAX_PAGES:
                warning = f'单次读取最多 {VOICE_LIST_MAX_PAGES} 页、{VOICE_LIST_MAX_ROWS} 条音色记录。'
                break
            signatures.add(signature)
            urls = [next_url]
    except (ValueError, urllib_error.URLError) as exc:
        warning = str(exc)[:200]
    finally:
        with VOICE_LIST_LOCK:
            items = list(voices.values())
            VOICE_LIST_CACHE[cache_key] = (time.monotonic(), items, warning)
            VOICE_LIST_PENDING.pop(cache_key, None)
            event.set()
    return items, warning


def media_param_options(schema, name):
    """某个参数声明的可选值（select / radio 才有）。"""
    item = schema.get(name) or {}
    return [str(option.get('value')) for option in (item.get('options') or [])
            if isinstance(option, dict) and option.get('value') is not None]


def media_param_overrides(entry):
    """后台为这个模型配的「媒体端点专有参数」默认值（字典）。

    ★ 为什么必须有这一层：`version`（tt-image-2.5 的 flare / sunburst）是**必填**的 select，
      却不在「尺寸 / 画质」这套通用映射里 —— 代码无从推导，只能由后台按模型声明。
      同一个字段也顺手覆盖了 `background` / `web_search` / `thinkingLevel` 这类模型私有开关。
    ★ 取值优先级：模型级 `modelParams.image.mediaParams` 覆盖供应商级 `mediaParams`
      （与 `resolve_image_transport` 的「模型级覆盖优先」保持同一套直觉）。
    """
    entry = entry or {}
    model_params = entry.get('modelParams') if isinstance(entry.get('modelParams'), dict) else {}
    image_params = model_params.get('image') if isinstance(model_params.get('image'), dict) else {}
    merged = {}
    for source in (entry.get('mediaParams'), image_params.get('mediaParams')):
        if isinstance(source, dict):
            merged.update({str(key): value for key, value in source.items()})
    return merged


def build_media_generate_params(schema, size='', quality_candidates=None, references=None, overrides=None,
                                spec_rows=None, source_videos=None, selected=None):
    """按模型**自己声明的** params 定义组装参数。

    ★★★ 四条纪律（平台文档明确要求，违反任一条都会 400）：
      ① 只发 schema 里声明过的键 —— 多发一个未声明的键就是参数错误；
      ② `type=select/radio/switch` 的值**只能**从 options 里挑，不能自拟；
      ③ 只有 `type=input/textarea` 这类**没有 options** 的才原样收字符串；
      ④ 我们不认识的参数（version / web_search / background…）**不替模型猜** ——
         由后台通过 `mediaParams` 显式声明（见 media_param_overrides）。
    ★ 复数名参数（images / image_urls…）**一律传数组**，即使只有一张。
      平台文档点名过：「直接传字符串可能被部分模型判为参数格式错误」。
    ★★ 比例（aspectRatio / aspect_ratio）**只在模型声明的选项里挑**，且分两档容差：
        · 非必填 → 严格 2%，挑不中就不发（让上游用它自己的 auto，而不是把 16:9 悄悄改成 21:9）；
        · 必填   → 放宽到"就近取一个"。理由：必填参数少一个就是硬 400，
          用户会完全生成不了（实测 banana-2 的 aspectRatio 必填，且**没有** 2:1 / 1:2 / 9:21，
          用户选 2:1 尺寸时严格匹配会落空）。两档的取舍写在 trace 里，可回溯。
    ★ 写值顺序：`overrides`（后台默认）→ 自动推导（用户本次选择）→ 后者覆盖前者，
      即**用户本次的选择优先于后台默认值**。
    """
    params = {}
    quality_candidates = [str(item) for item in (quality_candidates or []) if item]
    # ★★★ r873：源视频（视频超分 / 视频编辑这类模型的**必传**素材）。
    #   只留 http(s) 直链，data: 与相对路径一律丢掉（上游明确「视频文件仍需传 URL」）。
    videos = [url for item in (source_videos or []) if (url := provider_video_value(item))]
    def declared_type(name):
        return str((schema.get(name) or {}).get('type') or '').strip().lower()

    def put(name, wanted):
        """按声明写一个参数；返回是否写入成功。"""
        if name not in schema:
            return False
        allowed = media_param_options(schema, name)
        if not allowed:
            if declared_type(name) in {'input', 'textarea'}:
                if wanted and wanted[0]:
                    params[name] = wanted[0]
                    return True
            return False
        for value in wanted:
            if value and value in allowed:
                params[name] = value
                return True
        return False

    # ① 后台配的模型专有参数（version / background / web_search …），先写，允许被下面覆盖
    for key, value in (overrides or {}).items():
        if value in (None, ''):
            continue
        text = 'true' if value is True else 'false' if value is False else str(value)
        put(str(key), [text])

    # ②③④ 比例 / 分辨率 / 画质 —— 两条路：**登记表接管** 或 旧的启发式。
    if spec_rows is not None:
        # ★★★ r860：登记表接管。字段名与取值都以「模型管理 · 图片规格」里登记的那份为准 ——
        #   以前字段名是**猜**出来的（依次试 aspectRatio / aspect_ratio、imageSize / resolution），
        #   模型专有参数（`tt-image-2.5` 的 `version` 之类）只能直接改 ai-models.json 的 `mediaParams`
        #   —— 后台界面看不见、改不了。现在都在登记表里，且真的进请求体。
        #   · 语义键（比例/清晰度/画质…）→ 用户本次选择（`semantic`），没给就用行里的默认值；
        #   · 模型专有键（version / background …）→ 用行里登记的默认值；
        #   · 字段名只在**平台声明过**的候选里挑（纪律①），挑不中就不发（宁可让上游报缺参，也不瞎猜）。
        semantic = {'aspectRatio': aspect_from_size(size), 'resolution': resolution_tier(size)}
        if quality_candidates:
            semantic['quality'] = quality_candidates[0]
        declared = set()
        for row in spec_rows:
            key = str((row or {}).get('key') or '').strip()
            if not key:
                continue
            declared.add(key)
            value = semantic.get(key)
            # ★★★ r873：语义值**不在这一行的选项里**时，回落到行里的默认值，而不是原样发出去。
            #   起因：`resolution_tier()` 给的是 `1K/2K/4K`，而登记表的档位常写成 `720p/1080p/2k/4k`
            #   —— 名称体系不同 → 直接发 `2K` 会被上游拒（纪律②：select 的值只能从 options 里挑），
            #   而 `put()` 挑不中会**静默不写**，于是必填的清晰度整段缺失（比发错更难查）。
            #   加这道回落：先按选项校验，不合规就用行默认；行默认也没有才不发。
            candidate_options = media_param_options(schema, str(row.get('field') or key)) or []
            if value not in (None, '') and candidate_options and str(value) not in candidate_options:
                value = row.get('default')
            if value in (None, ''):
                value = row.get('default')
            if value in (None, ''):
                continue
            text = 'true' if value is True else 'false' if value is False else str(value)
            for name in spec_field_candidates(row):
                if put(name, [text]):
                    break
        # 比例是**必填**时不能落空：登记表声明了比例行、但用户选的值不在上游选项里
        # → 就近取一个（与旧逻辑同一取舍：少一个必填 = 硬 400，用户完全生成不了）。
        if 'aspectRatio' in declared:
            for name in ('aspectRatio', 'aspect_ratio'):
                if name not in schema:
                    continue
                if name not in params:
                    allowed = media_param_options(schema, name)
                    if allowed and (schema.get(name) or {}).get('required'):
                        chosen = aspect_from_size(size, allowed, tolerance=1.0)
                        if chosen:
                            params[name] = chosen
                break
    else:
        # ② 比例：两种命名都试（banana-2 用 aspectRatio、tt-image-2.5 用 aspect_ratio）
        for name in ('aspectRatio', 'aspect_ratio'):
            if name not in schema:
                continue
            allowed = media_param_options(schema, name)
            chosen = aspect_from_size(size, allowed) if allowed else aspect_from_size(size)
            if not chosen and allowed and (schema.get(name) or {}).get('required'):
                chosen = aspect_from_size(size, allowed, tolerance=1.0)
            if chosen:
                params[name] = chosen
            break

        # ③ 分辨率：banana-2 叫 imageSize（0.5K/1K/2K/4K），tt-image-2.5 叫 resolution（auto/1K/2K/4K）
        tier = resolution_tier(size)
        for name in ('imageSize', 'resolution'):
            if put(name, [tier]):
                break

        # ④ 画质：候选值由调用方给（已做「界面档 → 上游取值」的映射），只认 options 里有的
        put('quality', quality_candidates)

    # Explicit per-request controls take precedence over dimensions inferred from
    # pixels and registry defaults, including a deliberate "auto" selection.
    for name, value in (selected or {}).items():
        if value in (None, ''):
            params.pop(name, None)
            continue
        row = next((r for r in (spec_rows or []) if (r.get('field') or r.get('key')) == name), {})
        names = spec_field_candidates(row) if row else [name]
        text = 'true' if value is True else 'false' if value is False else str(value)
        if not any(put(candidate, [text]) for candidate in names):
            raise ValueError('上游图片模型不支持所选参数：' + str(name))
    if (selected or {}).get('size') and declared_type('size') == 'input':
        for name in ('aspectRatio', 'aspect_ratio', 'imageSize', 'resolution'):
            params.pop(name, None)

    # ⑤ 参考图
    if references:
        name = next((key for key in ('images','image_urls','reference_images','referenceImages','input_image','image_url','image')
                     if key in schema), 'images')
        params[name] = reference_field_value(name, references, schema.get(name))

    if videos:
        names = []
        for row in (spec_rows or []):
            if isinstance(row, dict):
                key = str(row.get('key') or '').strip()
                field = str(row.get('field') or '').strip()
                if key in VIDEO_INPUT_FIELD_CANDIDATES or field in VIDEO_INPUT_FIELD_CANDIDATES:
                    for name in spec_field_candidates(row):
                        if name not in names:
                            names.append(name)
        for name in VIDEO_INPUT_FIELD_CANDIDATES:
            if name not in names:
                names.append(name)
        name = next((field for field in names if field in schema), 'video_url')
        params[name] = reference_field_value(name, videos, schema.get(name))
    return params


def media_error_text(payload, entry=None):
    """从 `{code, msg, data}` 信封里取出人能看懂的错误。"""
    if not isinstance(payload, dict):
        return provider_error(payload, entry)[:200]
    message = str(payload.get('msg') or '').strip()
    data = payload.get('data')
    detail = ''
    if isinstance(data, dict):
        detail = str(data.get('详情') or data.get('message') or data.get('error') or '').strip()
    elif isinstance(data, str):
        detail = data.strip()
    return provider_error('：'.join(part for part in (message, detail) if part) or payload, entry)


def media_status_payload_error(payload, entry=None):
    """统一媒体端点的**查询**接口出错时返回错误文本；正常时返回 `''`。

    ★ 实测这个平台的两种出错形态（都在 `_probe_lk888_contract_final.py` 里取证过）：
      · 提交接口出错 → HTTP 200 + `{"code":404,"data":{...},"msg":"模型不存在或未启用"}`
      · 查询接口出错 → HTTP 400 + `{"error":{"message":"task_id 参数无效",...}}`
      所以两种信封都要认。查询接口正常时是**顶层裸字段**（`is_final` / `state` / `result_url`），
      既没有 `code` 也没有 `error`，自然返回空串。

    ★ 为什么必须单判这一条：查询失败若不被识别，会被 `normalize_provider_status` 兜底成
      `queued`（没有任何 state/status 字段可读）→ 任务一直显示"排队中"直到「图片总等待」
      超时才失败，用户完全看不到真正原因。

    ★★ 反过来也要分清（2026-09-25 接音频时踩到）：**带 `is_final` 的响应是正常的状态查询**，
      不是查询接口出错。这类响应的失败语义是「任务失败了」，它的 `error` 字段是**任务错误**，
      不是**查询错误** —— 混在一起会让用户看到「查询任务状态失败：上游算力不足」这种
      把两件事糊在一句话里的文案（用户会以为是我们的轮询坏了，其实是上游任务没跑成）。
    """
    if not isinstance(payload, dict):
        return ''
    if 'is_final' in payload:
        return ''
    if 'code' in payload:
        return '' if str(payload.get('code')) == '200' else media_error_text(payload, entry)
    error = payload.get('error')
    if isinstance(error, dict) and error.get('message'):
        return provider_error(error['message'].strip(), entry)
    if isinstance(error, str) and error.strip():
        return provider_error(error.strip(), entry)
    return ''


def submit_media_generate(entry, prompt, size='1024x1024', reference_image=None, reference_images=None,
                          quality=None, timeout=None, trace=None, spec_rows=None, source_videos=None):
    """统一媒体端点提交（POST /v1/media/generate）。返回 (submitted_payload, error)。

    ★ 与 `images/*` 路径的三点不同：
      ① 模型专有参数必须放在 `params` 里，顶层只放 model / prompt；
      ② 响应是 `{code, msg, data:{task_id}}` 信封 —— **HTTP 200 ≠ 成功**。
         平台原文：「本平台没有 code=0 语义，请用 code==200 判成功」。所以这里必须自己
         看 body.code：否则参数错误（HTTP 200 + code 400）会被当成"提交成功"，
         然后拿着空任务号去轮询 → 用户看到的是"任务莫名卡住"，而不是一句参数错误；
      ③ 天然异步，没有"一次请求直接拿图"的形态。
    """
    timeout = timeout or provider_timeout_value(entry, 'imageExec', 120)
    base_url = str(entry.get('baseUrl') or '').rstrip('/')
    api_key = str(entry.get('apiKey') or '').strip()
    model = str(entry.get('model') or '').strip()
    if not base_url or not provider_has_credentials(entry) or not model:
        return None, '模型配置不完整（接口地址 / API Key / 模型标识）'
    references = [item.strip() for item in (reference_images or []) if isinstance(item, str) and item.strip()]
    if not references and isinstance(reference_image, str) and reference_image.strip():
        references = [reference_image.strip()]
    references = [local_image_reference(value) for value in references]
    schema = media_model_schema(entry, model)
    quality_text = str(quality or '').strip().lower()
    mapped = image_quality_value(model, quality_text, entry.get('name')) if quality_text else ''
    # ★ 登记表优先：这个模型在「模型管理 · 图片规格」里登记过 → 字段名/取值以登记表为准；
    #   没登记（返回 None）→ 回落升级前的启发式（行为逐字不变，保证不突变）。
    rows = spec_rows_for_entry(entry, 'image') if spec_rows is None else spec_rows
    try:
        params = build_media_generate_params(
            schema, size=size,
            quality_candidates=[mapped, quality_text, {'standard': 'medium'}.get(quality_text, '')],
            references=references, overrides=media_param_overrides(entry),
            spec_rows=rows, source_videos=source_videos, selected=entry.get('_imageSelectedParams'))
        mode = entry.get('_outpaintMode')
        if mode == 'native':
            scene = schema.get('scene') or {}
            if not (supports_expand_scene(scene) or (not scene.get('options') and scene.get('type') == 'input')):
                return None, '此模型未声明原生扩图能力，请在模型设置中选择参考图扩图。'
            params['scene'] = 'expand-image'
        elif mode == 'mask':
            if (schema.get('mask') or {}).get('type') != 'upload' or not entry.get('_outpaintMask'):
                return None, '此模型无法接收扩图蒙版，请在模型设置中选择参考图扩图。'
            params['mask'] = reference_field_value('mask', [entry['_outpaintMask']], schema['mask'])
        uploads = [params[key] for key in (*VIDEO_UPLOAD_FIELDS['image'], 'referenceImages') if key in params]
        error = bound_reference_error(entry.get('_boundMediaSlots', {}), 'image', references, uploads)
        if error:
            return None, error
        if references and not any(value == references or (len(references) == 1 and value == references[0]) for value in uploads):
            return None, '当前图片接口无法传递所选参考图，请检查模型的参考图参数。'
        # Image jobs store one output each. Multi-image runs submit independent jobs.
        for name in ('n', 'count'):
            if name in schema:
                allowed = media_param_options(schema, name)
                if allowed and '1' not in allowed:
                    return None, '此模型无法按单张任务提交，请选择支持生成 1 张的模型。'
                params[name] = '1' if allowed else 1
        validate_contract_options(upstream_contract(entry), params)
    except ValueError as exc:
        return None, str(exc)
    payload = {'model': model, 'prompt': str(prompt or '')}
    if params:
        payload['params'] = params
    urls = endpoint_candidates(base_url, MEDIA_GENERATE_PATH)
    result, hit_url, error = request_json_candidates(
        urls, payload, headers=auth_headers(entry, api_key, {'Content-Type': 'application/json'}),
        timeout=timeout)
    if trace is not None:
        trace['endpoint'] = hit_url
        trace['contract'] = MEDIA_GENERATE_TRANSPORT
        trace['params'] = sorted(params.keys())
        trace['schemaParams'] = sorted(schema.keys())
        trace['specSource'] = 'registry' if rows is not None else 'heuristic'
    if error:
        return None, error
    if isinstance(result, dict) and result.get('code') is not None and str(result.get('code')) != '200':
        return None, provider_error(f'供应商拒绝了本次请求（code={result.get("code")}）：{media_error_text(result, entry)}', entry)
    if not extract_task_id(result):
        return None, missing_image_receipt(result) or f'供应商未返回任务号：{str(result)[:200]}'
    return result, None


# ---------------------------------------------------------------- 统一媒体端点：音频（音乐 / 语音）
# 与图片走**同一个端点**（`POST /v1/media/generate`），差别只在「参数从哪来」：
#   图片 → 尺寸 / 比例 / 画质（通用映射 + 模型 schema）
#   音频 → 面板规格（`spec`，键名已经是上游字段名）+ 音色
# 三条纪律与图片完全一致（见 `submit_media_generate` 的说明）：params 嵌套 / 判 `code==200` / 天然异步。
#
# ★★★ 为什么不能沿用 `call_tts`（`audio/speech`）：实测 api.lk888.ai **没有 `/v1/audio/*`**
#   （`GET /v1/skills` 的接口清单里只有 `media/generate` + `skills/*`）。
#   老路径会打到 `{baseUrl}/audio/speech` → **路由级 404**。
#   而 `suno-v4.5` / `music-2.5+` 本身就是**音乐生成**模型（不是 TTS），平台只从 media/generate 收。
MEDIA_AUDIO_PARAM_FALLBACK = (
    'mv', 'lyrics', 'make_instrumental', 'is_instrumental', 'vocal_gender',
    'sample_rate', 'bitrate', 'speed', 'pitch', 'emotion', 'emotion_scale',
    'sound_effects', 'quality', 'speech_rate', 'format', 'language',
    'model_version', 'voice_id', 'voice', 'style', 'title', 'duration',
)
# ★ media/generate 形态下 `params` 是**独立嵌套对象**，不会顶掉顶层协议字段 ——
#   所以这里**不剔** speed / pitch / voice（它们是 speech 类的模型参数，不是协议字段）。
#   与 TTS 形态（`call_tts` 把 spec 平铺进**顶层**、必须剔）是两套不同的保留键。
MEDIA_AUDIO_RESERVED_KEYS = {'model', 'prompt'}


def media_audio_spec(incoming):
    """media/generate 形态的音频参数：登记表规格 + 三个高级滑块（语速 / 声调 / 音量）。

    ★★★ 为什么必须把 speed / pitch / volume 并进来（r860）：
      它们在**老式 TTS 形态**里是协议字段（`call_tts` 平铺进顶层 payload），但在
      media/generate 形态里是**模型参数**。以前这里只把 `spec` 传下去，于是底栏「高级设置」
      的三个滑块对当前配置的音频模型（doubao-tts-2.0 / suno-v4.5 … 全是 media-generate）
      **拖了完全没反应** —— 值在 `create_audio_job` 这一步就被丢了，不报任何错。
    ★ 仍然由 `build_media_audio_params()` 按「只发模型声明过的键」过滤（纪律①），
      所以对没声明 speed 的模型（doubao 用 `speech_rate`）多发一个键也不会 400，只是不生效。
    ★ 用 `setdefault`：spec 里显式写了同名键时以 spec 为准（一个值只有一个真源）。
    """
    spec = dict(sanitize_audio_spec(incoming.get('spec'), reserved=MEDIA_AUDIO_RESERVED_KEYS))
    for key in ('speed', 'pitch', 'volume'):
        value = incoming.get(key)
        if value in (None, ''):
            continue
        spec.setdefault(key, value)
    return spec


def build_media_audio_params(schema, spec=None, voice='', overrides=None):
    """音频版参数组装：只发模型**自己声明的**键（纪律①：多发一个未声明的键就是 400）。

    ★ schema 有值 → 严格按 schema 过滤（连 `lyrics` 这种 textarea 也认）；
    ★ schema 空（参数表取不到）→ 回落 `MEDIA_AUDIO_PARAM_FALLBACK` 白名单。
      理由：全丢会让「面板上选了却没生效」重演；而白名单里的键全部是上游 audio 模型
      **真实声明过**的（已取证），发过去不会引入未声明键。trace 里记 `schemaSource` 便于回溯。
    ★ 写值顺序：`overrides`（后台默认）→ 音色 → `spec`（用户本次选择），后者覆盖前者。
    """
    params = {}
    schema = schema if isinstance(schema, dict) else {}
    known = set(schema.keys()) if schema else set(MEDIA_AUDIO_PARAM_FALLBACK)

    def allowed_values(name):
        item = schema.get(name) or {}
        return [str(option.get('value')) for option in (item.get('options') or [])
                if isinstance(option, dict) and option.get('value') is not None]

    def put(name, value):
        name = str(name or '').strip()
        if not name or name not in known or value in (None, ''):
            return False
        options = allowed_values(name)
        if options:
            # select / radio：值**只能**从 options 里挑（纪律②）。
            text = 'true' if value is True else 'false' if value is False else str(value)
            if text not in options:
                return False
            params[name] = text
            return True
        # input / textarea（没有 options）：原样收（纪律③）。
        if isinstance(value, bool):
            params[name] = value
        elif isinstance(value, (int, float)):
            params[name] = value
        else:
            params[name] = str(value)[:2000]
        return True

    for key, value in (overrides or {}).items():
        put(key, value)
    if voice:
        for name in ('voice_id', 'voice', 'voice_setting_voice_id', 'speaker_id', 'speaker'):
            if put(name, voice):
                break
    for key, value in (spec or {}).items():
        put(key, value)
    return params


def submit_audio_media_generate(entry, text, voice='', spec=None, timeout=None, trace=None, *, composer=None, refs=()):
    """音频的统一媒体端点提交（POST /v1/media/generate）。返回 (submitted, error)。

    ★ 请求体形状与图片完全一致：顶层只放 `model` / `prompt`，模型参数进 `params`。
      平台对 suno 的 `input_hint` 写明「音乐风格描述传顶层 prompt，完整歌词传 params.lyrics」——
      所以 `text` 一律进顶层 prompt（歌词留空 = AI 按风格自动作词，正是我们要的行为）。
    ★ 成功判据同样是 `body.code == 200`（HTTP 200 ≠ 成功），失败要**在提交阶段**就说清原因，
      否则会拿着空任务号去轮询 → 用户看到「任务莫名卡住」而不是一句参数错误。
    """
    timeout = timeout or provider_timeout_value(entry, 'imageExec', 120)
    base_url = str(entry.get('baseUrl') or '').rstrip('/')
    api_key = str(entry.get('apiKey') or '').strip()
    model = str(entry.get('model') or '').strip()
    if not base_url or not provider_has_credentials(entry) or not model:
        return None, '模型配置不完整（接口地址 / API Key / 模型标识）'
    text = str(text or '').strip()
    if not text:
        return None, '请先写下要生成的内容'
    schema = media_model_schema(entry, model)
    if not schema and composer and composer.get('mode') == 'speech':
        properties = official_audio_schema(entry).get('properties', {})
        if properties:
            schema = {name:{} for name in MEDIA_AUDIO_PARAM_FALLBACK}
            schema.update({prop.get('originalField') or key:{} for key,prop in properties.items()})
    params = build_media_audio_params(
        schema, spec=spec, voice=voice, overrides=media_param_overrides(entry))
    if composer:
        if composer.get('mode') in ('voice-design','sound-effect') and 'scene' in schema:
            tool = 'soundEffect' if composer['mode'] == 'sound-effect' else 'voiceDesign'
            scenes = (official_audio_schema(entry).get('config') or {}).get('audioToolScenes') or {}
            params['scene'] = scenes.get(tool) or ('Sound-Effect' if tool == 'soundEffect' else 'Voice-Design')
        if refs:
            field = next((name for name in _AUDIO_REFERENCE_FIELDS if name in schema), 'audio_url')
            params[field] = reference_field_value(field, refs)
        if composer.get('mode') == 'music':
            text, style_params = music_style_request(text, composer, schema)
            if composer.get('styleTags') or composer.get('styleSelectionExplicit'):
                for key in _MUSIC_STYLE_FIELDS:
                    params.pop(key, None)
            params.update(style_params)
            form = composer.get('inputType', 'instrumental')
            scene = (official_audio_schema(entry).get('config') or {}).get('audioToolScenes', {}).get('music')
            if 'scene' in schema and scene:
                params['scene'] = scene
            if form == 'lyrics':
                if 'lyrics' not in schema:
                    return None, '此模型的接口没有歌词输入字段'
                params['lyrics'] = spec['lyrics']
            elif 'lyrics' in params:
                del params['lyrics']
            if form == 'description' and str(entry.get('model') or '').lower() == 'music-2.5+' and 'lyrics' in schema and 'is_instrumental' in schema:
                return None, '此模型的人声歌曲需要歌词，请切换到歌词输入'
            field = next((k for k in ('make_instrumental','is_instrumental') if k in schema), None)
            if field:
                values = media_param_options(schema, field)
                params[field] = ('instrumental' if form == 'instrumental' else 'song') if 'instrumental' in values else (form == 'instrumental')
            if 'force_instrumental' in schema:
                if form == 'instrumental':
                    params['force_instrumental'] = 1
                else:
                    params.pop('force_instrumental', None)
            if form == 'instrumental' or (not voice and official_audio_schema(entry) and str(model).lower().startswith('mureka')):
                params.pop('voice_id', None)
                params.pop('voice', None)
            if voice and form != 'instrumental' and not any(params.get(k) == voice for k in ('voice','voice_id')):
                return None, '此音乐模型的接口不支持选择歌声音色'
        if composer.get('mode') == 'speech' and composer.get('speakerInputs'):
            params['speakers'] = composer['speakerInputs']
        if composer.get('mode') == 'speech' and composer.get('expression', 'natural') != 'natural' and 'emotion' in (spec or {}) and params.get('emotion') != spec['emotion']:
            return None, '此模型的情绪选项不包含所选表现力，请选择模型支持的表现力'
        if composer.get('mode') == 'speech' and composer.get('voice') and not any(params.get(key) == voice for key in ('voice_id','voice','voice_setting_voice_id','speaker_id','speaker')):
            return None, '此模型不支持所选音色'
    payload = {'model': model, 'prompt': text}
    if params:
        payload['params'] = params
    validate_contract_options(upstream_contract(entry),params)
    urls = endpoint_candidates(base_url, MEDIA_GENERATE_PATH)
    result, hit_url, error = request_json_candidates(
        urls, payload, headers=auth_headers(entry, api_key, {'Content-Type': 'application/json'}),
        timeout=timeout)
    if trace is not None:
        trace['endpoint'] = hit_url
        trace['contract'] = MEDIA_GENERATE_TRANSPORT
        trace['params'] = sorted(params.keys())
        trace['schemaParams'] = sorted(schema.keys())
        trace['schemaSource'] = 'upstream' if schema else 'fallback'
    if error:
        return None, error
    if isinstance(result, dict) and result.get('code') is not None and str(result.get('code')) != '200':
        return None, provider_error(f'供应商拒绝了本次请求（code={result.get("code")}）：{media_error_text(result, entry)}', entry)
    if not extract_task_id(result):
        return None, f'供应商未返回任务号：{str(result)[:200]}'
    return result, None


def finish_audio_result(result, deadline):
    """把上游响应收敛成音频 data URI（与 finish_image_result 同构）。"""
    urls = prefer_media_files(extract_generation_urls(result))
    if not urls:
        return None, 'AI 接口未返回音频数据'
    target = urls[0]
    if target.startswith('data:audio/'):
        return target, None
    if not target.startswith('http'):
        return None, 'AI 接口未返回可用的音频'
    remaining = deadline - time.monotonic()
    if remaining <= 1:
        return None, '音频生成超过总等待上限，已中止下载'
    try:
        with open_media_url(urllib_request.Request(target), timeout=max(5, min(60, int(remaining)))) as audio_response:
            audio_bytes = audio_response.read(MEDIA_MAX_BYTES+1)
            if len(audio_bytes)>MEDIA_MAX_BYTES:return None,'生成音频超过文件大小上限'
    except (urllib_error.URLError, TimeoutError) as exc:
        return None, f'下载生成音频失败：{exc}'
    # 魔数优先：上游给 mp3 / wav 都有可能，写死会让 data URI 的 MIME 与内容不符。
    mime = sniff_media_mime(audio_bytes) or 'audio/mpeg'
    return f'data:{mime};base64,{base64.b64encode(audio_bytes).decode("ascii")}', None


def poll_audio_task(entry, submitted, base_url, api_key, deadline, trace=None):
    """音频异步任务：拿任务号轮询，直到拿到音频地址 / 判定失败 / 超时。

    与 `poll_image_task` 同构（共用 `query_image_task_once` / `normalize_provider_status` /
    `extract_provider_progress`），差别只在「什么算拿到结果」—— 这里要**音频**地址。
    """
    provider_id = extract_provider_job_id(submitted)
    status_path = str(entry.get('imageStatusPath') or '').strip()
    if not status_path and media_generate_entry(entry):
        status_path = MEDIA_STATUS_PATH
    if not provider_id:
        return None, '已按异步模式提交，但供应商没有返回任务号'
    if not status_path:
        return None, '异步模式需要填写「查询接口」（用 {task_id} 占位上游任务号）'
    interval = max(1, min(10, int(provider_timeout_value(entry, 'statusPoll', 60) // 10) or 3))
    last = ''
    while time.monotonic() < deadline:
        time.sleep(interval)
        polled, error, http_status = query_image_task_once(entry, provider_id, base_url, api_key,
                                                          trace=trace, status_path=status_path)
        if error:
            last = error
            if http_status in (401, 403):
                return None, error
            continue
        if media_generate_entry(entry):
            status_error = media_status_payload_error(polled, entry)
            if status_error:
                return None, status_error
        if prefer_media_files(extract_generation_urls(polled)):
            return polled, None
        if normalize_provider_status(polled) == 'failed':
            return None, provider_error(response_value(polled, 'message', 'error') or '供应商任务失败', entry)
        last = '任务仍在进行'
    return None, f'音频生成超时（{last or "任务仍在进行"}）'


def submit_image_generation(entry, prompt, size='1024x1024', reference_image=None, reference_images=None,
                            quality=None, timeout=None, trace=None):
    """异步图片任务：**只做「提交」这一步**，返回上游提交响应（内含任务号）。

    与 call_image_generation 共用同一套端点 / 图片传输合同 / 参考图规则，
    唯一区别是**不等待结果** —— 供轮询式 job 架构用（进度由 refresh_image_job 查）。
    返回 (submitted_payload, error)；调用方用 extract_provider_job_id() 取任务号。
    """
    timeout = timeout or provider_timeout_value(entry, 'imageExec', 120)
    base_url = str(entry.get('baseUrl') or '').rstrip('/')
    api_key = str(entry.get('apiKey') or '').strip()
    model = str(entry.get('model') or '').strip()
    if not base_url or not provider_has_credentials(entry) or not model:
        return None, '模型配置不完整（接口地址 / API Key / 模型标识）'
    # ★★ 统一媒体端点（/v1/media/generate）走另一条路：请求体形状、成功判据（body.code==200）、
    #    轮询接口全都不一样。放在这里**提前分流**，下面的 images/* 逻辑一行都不用动。
    if media_generate_entry(entry):
        return submit_media_generate(entry, prompt, size=size, reference_image=reference_image,
                                     reference_images=reference_images, quality=quality,
                                     timeout=timeout, trace=trace)
    # chat-image 形态是「一次对话直接出图」，没有任务号可查 —— 交给调用方回落后台线程模式。
    if str(entry.get('requestProfile') or '').strip() == 'chat-image':
        return None, '该模型走 chat-image 形态，没有异步任务号'
    text_prompt = str(prompt or '')
    quality_value = entry.get('_imageNativeQuality') or image_quality_value(model, quality, entry.get('name'))
    references = [item.strip() for item in (reference_images or []) if isinstance(item, str) and item.strip()]
    if not references and isinstance(reference_image, str) and reference_image.strip():
        references = [reference_image.strip()]
    if references:
        references, reference_error = resolve_reference_values(entry, references, reference_modes(entry))
        if reference_error:
            return None, reference_error
    contract = IMAGE_TRANSPORTS[resolve_image_transport(entry)]
    if references:
        endpoint_path = str(entry.get('imageEditPath') or '').strip() or contract['reference']
        payload, body, content_type, build_error = build_image_reference_body(
            contract['body'], model, text_prompt, size, references, quality_value, image_extra_params(entry),
            mask=entry.get('_outpaintMask'))
        if build_error:
            return None, build_error
        headers = auth_headers(entry, api_key, {'Content-Type': content_type} if content_type else None)
        if body is not None:
            result, hit_url, error = request_body_candidates(
                endpoint_candidates(base_url, endpoint_path), lambda _url: body, headers=headers, timeout=timeout)
        else:
            result, hit_url, error = request_json_candidates(
                endpoint_candidates(base_url, endpoint_path), payload, headers=headers, timeout=timeout)
    else:
        endpoint_path = str(entry.get('imageSubmitPath') or '').strip() or contract['generation']
        payload = {'model': model, 'prompt': text_prompt, 'n': 1, 'size': size}
        if quality_value:
            payload['quality'] = quality_value
        payload.update(image_extra_params(entry))
        headers = auth_headers(entry, api_key)
        result, hit_url, error = request_json_candidates(
            endpoint_candidates(base_url, endpoint_path), payload, headers=headers, timeout=timeout)
    if error:
        return None, error
    if trace is not None:
        trace['transport'] = resolve_image_transport(entry)
        trace['endpointPath'] = endpoint_path
        if hit_url:
            trace['endpoint'] = hit_url
    return result, None


def describe_image_with_model(image_data, instruction, entry):
    if not isinstance(image_data, str) or not image_data.startswith('data:image/'):
        return None, '图片数据无效'
    if len(image_data) > 6_000_000:
        return None, '图片过大，请压缩到 4MB 左右后重试'
    prompt = str(instruction or '').strip() or '请分析这张图片，并生成一段可直接用于 AI 视频生成的中文提示词。准确描述主体、人物外观与姿态、构图、景别、镜头视角、环境、光线、颜色、材质和氛围。不要臆测图片中不存在的内容，不要使用标题或列表，输出 120 到 220 字的单段文本。'
    parts = [{'type': 'text', 'text': prompt}, {'type': 'image_url', 'image_url': {'url': image_data, 'detail': 'auto'}}]
    return call_chat_completion(entry, parts)


# ---------------------------------------------------------------------------
# 对话式 Agent：模型调用层
# ---------------------------------------------------------------------------

def agent_resolve_model(model_id='', user_id=''):
    """挑一个能当 Agent 大脑的模型。

    CanvasFlow 的模型注册表没有独立的「文本」类型，文本能力挂在 i2t 上，
    所以优先级是：显式指定 → i2t → 其它非视频/非语音/非生图的启用模型 → 环境变量。
    返回 (entry, error)。
    """
    models = [m for m in visible_ai_models(user_id) if m.get('enabled') and provider_has_credentials(m)]
    if model_id:
        hit = next((m for m in models if m.get('id') == model_id), None)
        if not hit:
            return None, f'模型 {model_id} 不存在或未启用'
        if not model_supports_vision(hit) and any(model_has_usage(hit,k) for k in ('video','tts','t2i')):
            return None, '所选模型不支持对话，请选择语言或图生文模型'
        return hit, None
    for kind in ('i2t',):
        hit = next((m for m in models if model_supports_vision(m)), None)
        if hit:
            return hit, None
    hit = next((m for m in models if not any(model_has_usage(m, k) for k in ('video', 'tts', 't2i'))), None)
    if hit:
        return hit, None
    api_key = str(os.environ.get('OPENAI_API_KEY') or '').strip()
    if api_key:
        return {
            'id': 'env-openai', 'name': '服务端默认语言模型',
            'baseUrl': os.environ.get('OPENAI_BASE_URL') or 'https://api.openai.com/v1',
            'apiKey': api_key, 'model': os.environ.get('OPENAI_TEXT_MODEL') or 'gpt-4o-mini',
            'protocol': 'openai',
        }, None
    return None, '还没有可用的语言模型：请先接入并启用一个图生文模型，或设置服务端 OPENAI_API_KEY'


def canvas_mark_preview(value):
    """Accept the inline PNG produced by the canvas composer. Never fetch a URL."""
    prefix = 'data:image/png;base64,'
    if not isinstance(value, str) or len(value) > 500_000 or not value.startswith(prefix):
        return ''
    try:
        raw = base64.b64decode(value[len(prefix):], validate=True)
    except ValueError:
        return ''
    if (len(raw) < 45 or sniff_media_mime(raw) != 'image/png' or raw[8:16] != b'\x00\x00\x00\x0dIHDR'
            or not raw.endswith(b'\x00\x00\x00\x00IEND\xaeB\x60\x82')):
        return ''
    width, height = int.from_bytes(raw[16:20], 'big'), int.from_bytes(raw[20:24], 'big')
    return value if 0 < width <= 864 and 0 < height <= 864 else ''

AGENT_ATTACHMENT_FILE_BYTES = 2_000_000
AGENT_ATTACHMENT_TOTAL_BYTES = 6_000_000
AGENT_ATTACHMENT_TEXT_CHARS = 120_000
AGENT_ATTACHMENT_EXTENSIONS = {'.txt','.md','.markdown','.csv','.json','.pdf','.docx','.rtf','.srt','.vtt'}

def agent_attachment_text(incoming):
    """Extract bounded text from ephemeral per-turn file payloads. Never persist file bytes."""
    files=incoming.get('attachments')
    if files is None:return []
    if not isinstance(files,list):raise ValueError('附件需要按顺序提交为列表')
    total=0;result=[]
    for item in files:
        if not isinstance(item,dict):raise ValueError('附件数据格式无效')
        name=Path(str(item.get('name') or '附件')).name[:160]
        suffix=Path(name).suffix.lower()
        if suffix not in AGENT_ATTACHMENT_EXTENSIONS:raise ValueError('暂不支持此附件格式')
        try:raw=base64.b64decode(str(item.get('data') or ''),validate=True)
        except (ValueError,binascii.Error) as error:raise ValueError(f'{name} 内容无效，请重新添加') from error
        if not raw or len(raw)>AGENT_ATTACHMENT_FILE_BYTES:raise ValueError(f'{name} 超过 2 MB 限制或为空')
        total+=len(raw)
        if total>AGENT_ATTACHMENT_TOTAL_BYTES:raise ValueError('本轮附件总大小不能超过 6 MB')
        try:
            if suffix=='.pdf':
                try:from pypdf import PdfReader
                except ImportError as error:raise ValueError('当前运行环境缺少 PDF 阅读组件') from error
                reader=PdfReader(io.BytesIO(raw),strict=True)
                text='\n'.join(page.extract_text() or '' for page in reader.pages[:80])
            elif suffix=='.docx':
                with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                    info=archive.getinfo('word/document.xml')
                    if info.file_size>8_000_000:raise ValueError('Word 文档内容过大')
                    doc=ET.fromstring(archive.read('word/document.xml'))
                ns={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
                text='\n'.join(''.join(node.itertext()) for node in doc.findall('.//w:p',ns))
            elif suffix=='.rtf':
                text=raw.decode('utf-8','replace')
                text=re.sub(r"\\'[0-9a-fA-F]{2}",lambda m:bytes([int(m[2:],16)]).decode('cp1252','replace'),text)
                text=re.sub(r'\\par[d]?\b|\r?\n','\n',text)
                text=re.sub(r'\\[a-zA-Z]+-?\d* ?|\\[^a-zA-Z]','',text)
                text=re.sub(r'[{}]','',text)
            else:text=raw.decode('utf-8-sig')
        except ValueError as error:
            if str(error)==f'{name} 无法读取，请确认文件未加密且格式完整':raise
            if suffix=='.pdf' and str(error)=='当前运行环境缺少 PDF 阅读组件':raise
            raise ValueError(f'{name} 无法读取，请确认文件未加密且格式完整') from error
        except Exception as error:
            raise ValueError(f'{name} 无法读取，请确认文件未加密且格式完整') from error
        text='\n'.join(line.rstrip() for line in text.splitlines()).strip()
        if not text:raise ValueError(f'{name} 没有可提取的文字；扫描版 PDF 暂不支持文字识别')
        result.append({'name':name,'text':text[:AGENT_ATTACHMENT_TEXT_CHARS]})
    return result


def agent_mark_model_context(messages, user_turn, preview):
    if not preview:
        return messages
    # Saved sessions retain the text and geometry. The raster is only provider input for this turn.
    content = [
        {'type': 'text', 'text': user_turn['content'] + '\n附图是这轮编号标注的预览。'},
        {'type': 'image_url', 'image_url': {'url': preview}},
    ]
    return [{**item, 'content': content} if item is user_turn else item for item in messages]


def model_messages_for_turn(messages, user_turn, model_turn):
    """Replace only the outgoing model context's latest user message; persistent history stays clean."""
    if not model_turn or not messages:
        return messages
    for index in range(len(messages)-1,-1,-1):
        if messages[index] is user_turn:
            return messages[:index]+[model_turn]+messages[index+1:]
    return messages


def agent_anthropic_messages(messages):
    """把 OpenAI 形态的历史转成 Anthropic Messages API 形态。返回 (system_parts, messages)。"""
    system_parts, converted = [], []
    for item in messages or []:
        role = item.get('role')
        if role == 'system':
            system_parts.append(str(item.get('content') or ''))
        elif role == 'tool':
            converted.append({'role': 'user', 'content': [{
                'type': 'tool_result', 'tool_use_id': str(item.get('tool_call_id') or ''),
                'content': str(item.get('content') or '')}]})
        elif role == 'assistant':
            blocks = []
            if item.get('content'):
                blocks.append({'type': 'text', 'text': str(item['content'])})
            for call in item.get('tool_calls') or []:
                function = call.get('function') if isinstance(call.get('function'), dict) else {}
                blocks.append({
                    'type': 'tool_use', 'id': str(call.get('id') or ''),
                    'name': str(function.get('name') or ''),
                    'input': agent.parse_tool_arguments(function.get('arguments')),
                })
            if blocks:
                converted.append({'role': 'assistant', 'content': blocks})
        else:
            content = item.get('content')
            parts = ([anthropic_content_part(part) for part in content if isinstance(part, dict)]
                     if isinstance(content, list) else [{'type': 'text', 'text': str(content or '')}])
            if parts:
                converted.append({'role': 'user', 'content': parts})
    # Anthropic 要求 user / assistant 严格交替，相邻同角色合并
    merged = []
    for item in converted:
        if merged and merged[-1]['role'] == item['role']:
            merged[-1]['content'] = list(merged[-1]['content']) + list(item['content'])
        else:
            merged.append({'role': item['role'], 'content': list(item['content'])})
    if not merged:
        merged = [{'role': 'user', 'content': [{'type': 'text', 'text': '你好'}]}]
    return system_parts, merged


def agent_anthropic_tools(tools):
    return [
        {'name': item['function']['name'], 'description': item['function']['description'],
         'input_schema': item['function']['parameters']}
        for item in tools or []
    ]


def upstream_error_detail(body, reason='', credentials=(), fallback=''):
    """把上游的错误响应压成一句人话。

    各家格式五花八门（{error:{message}} / {message} / {msg} / {detail} / 纯文本），
    直接把原文塞给用户，界面上就是一坨 JSON —— 实测过：
    `HTTP 403：{"code":"GROUP_DISABLED","message":"API Key 所属分组已停用"}`，
    真正有用的只有后半句。这里尽力抠出那句话，抠不到再退回原文（截断），
    保证任何情况下都不会「什么都看不到」。
    """
    text = str(body or '').strip()
    if text:
        try:
            payload = json.loads(text)
        except (ValueError, RecursionError):
            payload = None
        if isinstance(payload, dict):
            error = payload.get('error')
            candidates = [
                payload.get('message'),
                error.get('message') if isinstance(error, dict) else error,
                payload.get('msg'),
                payload.get('detail'),
            ]
            for item in candidates:
                if isinstance(item, str) and item.strip():
                    message = item.strip()
                    code = payload.get('code')
                    if isinstance(code, str) and code.strip() and code.strip() != message:
                        message = f'{message}（{code.strip()}）'
                    return safe_provider_diagnostic(message, credentials)
    return fallback or safe_provider_diagnostic(text or reason or '请求失败', credentials, 500)


def agent_open_stream(entry, messages, tools, timeout, include_usage=True):
    """向 OpenAI 兼容端点发起流式请求，返回 (response, hit_url, error)。

    候选链沿用项目既有约定：第一候选保持原有直拼，404/405 继续试下一个，
    401/403 立即中断（密钥不对，换路径没意义）。
    """
    base_url = str(entry.get('baseUrl') or '').rstrip('/')
    api_key = str(entry.get('apiKey') or '').strip()
    model = str(entry.get('model') or '').strip()
    if not base_url or not provider_has_credentials(entry) or not model:
        return None, '', '模型配置不完整（接口地址 / API Key / 模型标识）'
    payload = {'model': model, 'messages': messages, 'stream': True, 'temperature': 0.4}
    payload['max_tokens'] = 4096
    if include_usage: payload['stream_options'] = {'include_usage': True}
    if tools:
        payload['tools'] = tools
        payload['tool_choice'] = 'auto'
    headers = auth_headers(entry, api_key, {'Content-Type': 'application/json', 'Accept': 'text/event-stream', 'User-Agent': 'CanvasFlow/1.0'})
    body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    candidates = endpoint_candidates(base_url, 'chat/completions')
    last_error = ''
    for candidate in candidates:
        try:
            request = urllib_request.Request(candidate, data=body, headers=headers, method='POST')
            return open_http_url(request, timeout=timeout), candidate, None
        except urllib_error.HTTPError as exc:
            detail = ''
            try:
                detail = read_provider_http_error(exc, request.header_items())
            except Exception:
                pass
            last_error = f'HTTP {exc.code}：{detail or "请求失败"}'
            if exc.code == 400 and include_usage and 'stream_options' in detail:
                return agent_open_stream(entry,messages,tools,timeout,include_usage=False)
            if exc.code not in (404, 405) or (exc.code==404 and not is_route_miss(exc.code,{},detail)):
                break
            continue
        except Exception as exc:
            last_error = provider_connection_error(exc, [api_key])
            break  # A timeout may follow successful submission; never resubmit.
    return None, '', last_error or '没有可用的上游端点'


def agent_chat_stream(entry, messages, tools, trace=None):
    """迭代出 ('text', delta) / ('tool_calls', [call...]) / ('error', msg)。

    - openai 协议：真流式，带工具调用（主流形态）
    - anthropic 协议：非流式，带工具调用
    - responses 协议：非流式，保留系统指令、工具调用与工具结果
    """
    protocol = str(entry.get('protocol') or 'openai').lower()
    text_protocol = str(entry.get('textProtocol') or '').strip() or 'chat-completions'
    if protocol == 'anthropic':
        yield from agent_chat_anthropic(entry, messages, tools, trace=trace)
        return
    if text_protocol == 'responses':
        yield from agent_chat_responses(entry, messages, tools, trace=trace)
        return

    timeout = provider_timeout_value(entry, 'textExec', 90)
    response, hit_url, error = agent_open_stream(entry, messages, tools, timeout)
    if error and tools and error.startswith('HTTP 400') and any(word in error.lower() for word in ('tools','tool_choice','function calling')):
        # 有些网关不认 tools 字段：去掉工具再试一次，至少还能对话。
        response, hit_url, error = agent_open_stream(entry, messages, None, timeout)
    if error or response is None:
        yield ('error', '调用语言模型失败：' + provider_error(error, entry))
        return
    accumulator = agent.ToolCallAccumulator()
    try:
        total_bytes=0
        while True:
            raw=response.readline(1_200_001)
            if not raw:break
            total_bytes+=len(raw)
            if len(raw)>1_200_000 or total_bytes>12_000_000:
                raise ValueError('模型流式响应超过大小上限')
            payload = agent.parse_stream_line(raw.decode('utf-8', 'replace'))
            if not payload:
                continue
            if trace is not None and isinstance(payload, dict) and payload.get('usage'):
                trace['usage'] = payload['usage']
            text, deltas, _ = agent.extract_delta(payload)
            if text:
                yield ('text', text)
            if deltas:
                accumulator.feed(deltas)
    except Exception as exc:
        detail = 'TLS 连接提前中断。' if is_tls_eof(exc) else type(exc).__name__ + '：' + provider_error(exc, entry)
        yield ('error', '读取模型流式响应中断：' + detail)
        return
    finally:
        try:
            response.close()
        except Exception:
            pass
    yield ('tool_calls', accumulator.finish())


def agent_chat_anthropic(entry, messages, tools, trace=None):
    base_url = str(entry.get('baseUrl') or '').rstrip('/')
    api_key = str(entry.get('apiKey') or '').strip()
    model = str(entry.get('model') or '').strip()
    if not base_url or not provider_has_credentials(entry) or not model:
        yield ('error', '模型配置不完整（接口地址 / API Key / 模型标识）')
        return
    system_parts, converted = agent_anthropic_messages(messages)
    payload = {'model': model, 'max_tokens': 4096, 'messages': converted}
    if system_parts:
        payload['system'] = '\n\n'.join(system_parts)
    if tools:
        payload['tools'] = agent_anthropic_tools(tools)
    headers = auth_headers({**entry, 'authMode': 'none' if str(entry.get('authMode') or '').lower() == 'none' else 'x-api-key'}, api_key, {'anthropic-version': '2023-06-01', 'Content-Type': 'application/json'})
    result, _hit, error = request_json_candidates(
        [f'{base_url}/messages' if base_url.endswith('/v1') else f'{base_url}/v1/messages'], payload, headers=headers,
                                                  timeout=provider_timeout_value(entry, 'textExec', 90))
    if error:
        yield ('error', f'调用语言模型失败：{error}')
        return
    if trace is not None and isinstance(result, dict) and result.get('usage'):
        trace['usage'] = result['usage']
    text, calls = agent.parse_completion(result)
    if text:
        yield ('text', text)
    yield ('tool_calls', calls)


def agent_chat_responses(entry, messages, tools, trace=None):
    inputs, instructions = [], []
    for item in messages:
        role = item.get('role')
        if role == 'system':
            instructions.append(str(item.get('content') or ''))
            continue
        if role == 'tool':
            inputs.append({'type':'function_call_output','call_id':item['tool_call_id'],'output':str(item.get('content') or '')})
            continue
        content = item.get('content')
        if content:
            if role == 'user' and isinstance(content, list):
                content = to_responses_content(content)
            else:
                content = str(content)
            if content:
                inputs.append({'role': role, 'content': content})
        for call in item.get('tool_calls') or []:
            fn=call.get('function') or {}
            inputs.append({'type':'function_call','call_id':call['id'],'name':fn.get('name') or '', 'arguments':fn.get('arguments') or '{}'})
    payload={'model':entry.get('model'),'input':inputs,'instructions':'\n\n'.join(instructions),'max_output_tokens':4096,'stream':False,'store':False}
    if tools:payload['tools']=[{'type':'function',**tool['function']} for tool in tools]
    result,_,error=request_json_candidates(endpoint_candidates(entry.get('baseUrl') or '', 'responses'),payload,
                                           headers=auth_headers(entry,extra={'Content-Type':'application/json'}),
                                           timeout=provider_timeout_value(entry,'textExec',90))
    if error:
        yield ('error',f'调用语言模型失败：{error}')
        return
    if trace is not None and isinstance(result,dict) and result.get('usage'):trace['usage']=result['usage']
    calls=[]
    for item in (result or {}).get('output') or []:
        if item.get('type')=='function_call':
            calls.append({'id':item.get('call_id') or item.get('id') or 'call_'+uuid.uuid4().hex[:12],
                          'name':item.get('name') or '', 'arguments':item.get('arguments') or '{}'})
        elif item.get('type')=='message':
            for block in item.get('content') or []:
                if block.get('type')=='output_text' and block.get('text'):yield ('text',block['text'])
    yield ('tool_calls',calls)


def agent_chat_plain(entry, messages, trace=None):
    """无工具兜底：把历史压成一段文本，单轮往返。"""
    lines = []
    for item in messages or []:
        role = str(item.get('role') or '')
        if role == 'system':
            continue
        content = item.get('content')
        if content:
            lines.append(f'[{role}] {content}')
    text, error = call_chat_completion(
        entry, [{'type': 'text', 'text': '\n'.join(lines)}], max_tokens=1500,
            timeout=provider_timeout_value(entry, 'textExec', 90), trace=trace)
    if error:
        yield ('error', f'调用语言模型失败：{error}')
        return
    yield ('text', text)
    yield ('tool_calls', [])


def resolve_film_scope(user, workspace, valid, incoming):
    """An empty draft has its own stable ID; never fall back to a shared film."""
    project_id = incoming.get('projectId')
    if not isinstance(project_id, str) or not project_id or len(project_id) > 100:
        raise ValueError('请先打开当前创作画布')
    row = next((p for p in read_projects() if p.get('id') == project_id), None)
    if row:
        if row.get('ownerId') != user['id'] or not in_workspace(row, workspace, valid):
            raise ValueError('成片对应项目不存在或没有编辑权限')
        return project_id, str(row.get('projectName') or '画布成片')
    if incoming.get('draft') is True and re.fullmatch(r'project-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', project_id):
        return project_id, '新建画布'
    raise ValueError('成片对应项目不存在，请重新打开当前画布')


class FilmVersionChoice(FilmUnavailable):
    def __init__(self, versions):
        super().__init__('检测到多个已编辑的成片版本，请在成片工作台选择要继续剪辑的版本')
        self.versions = versions


def project_film_storage(project, workspace):
    """Keep OpenFilm's absolute registry/media paths stable across canvas moves."""
    if project.get('filmStorageWorkspaceId'):
        return project['filmStorageWorkspaceId']
    # Older builds moved only the canvas row. Check the owner's known workspaces,
    # including a deleted workspace whose canvases fell back to the default.
    names = {w['id']:w.get('name') for w in workspaces_for_user(project['ownerId'])}
    candidates = set(names)
    candidates.update(filter(None, (workspace, project.get('workspaceId'))))
    found = [key for key in candidates if FILM_WORKBENCH.has_project_files(key, project['id'])]
    if len(found) > 1:
        edited = [key for key in found if not FILM_WORKBENCH.is_pristine_project(key, project['id'])]
        if len(edited) > 1:
            project_hash = hashlib.sha256(project['id'].encode()).hexdigest()[:24]
            versions = []
            for key in sorted(edited):
                folder = FILM_WORKBENCH.workspace_home(key) / 'projects' / project_hash
                timestamps = [f.stat().st_mtime for f in folder.glob('*/film.html') if f.is_file()]
                versions.append({'workspaceId':key, 'name':names.get(key) or key, 'directory':str(folder),
                                 'timelineModifiedAt':max(timestamps, default=0)})
            raise FilmVersionChoice(versions)
        return edited[0] if edited else (workspace if workspace in found else sorted(found)[0])
    return found[0] if found else workspace


def resolve_film_storage(workspace, project_key):
    project = next((p for p in read_projects() if p.get('id') == project_key), None)
    if not project:
        return workspace  # Older clients may open a workspace-local unsaved draft.
    if not in_workspace(project, workspace, workspace_id_set()):
        raise FilmUnavailable('画布已移动到其他工作区，请从对应工作区重新打开')
    return project_film_storage(project, workspace)


FILM_WORKBENCH = FilmWorkbench(ROOT, DATA_DIR, storage_scope=resolve_film_storage)


def choose_film_storage(user, workspace, project_key, selected):
    with LOCK, FILM_WORKBENCH.lock:
        projects = read_projects()
        project = next((p for p in projects if p.get('id') == project_key), None)
        if not project or project.get('ownerId') != user['id'] or not in_workspace(project, workspace, workspace_id_set()):
            raise ValueError('请从当前工作区重新打开画布')
        if project.get('filmStorageWorkspaceId') == selected and isinstance(selected, str):
            return
        try:
            project_film_storage(project, workspace)
        except FilmVersionChoice as choice:
            if not any(v['workspaceId'] == selected for v in choice.versions):
                raise ValueError('所选版本已不可用，请重新打开成片工作台')
            project['filmStorageWorkspaceId'] = selected
            write_file(PROJECTS_FILE, projects)
            return
        raise ValueError('成片版本已确定，请重新打开工作台读取当前版本')


def film_material_in_project(row, project_id):
    return any(p.get('id') == project_id for p in row.get('projects', []) if isinstance(p, dict))


def import_film_workspace_materials(workspace, valid, project_key, project_name, ids, *, synchronize=False):
    if not isinstance(ids, list) or not (0 if synchronize else 1) <= len(ids) <= (5000 if synchronize else 50) or any(not isinstance(x, str) for x in ids):
        raise ValueError('每次请选择 1–50 项素材')
    with LOCK:
        catalog = build_catalog(workspace, read_projects(), read_assets(), read_music(),
            PREVIS_ASSETS.records() + read_models(), latest_jobs(limit=None),
            lambda item, wid: in_workspace(item, wid, valid), read_material_settings(DATA_DIR / 'workspace-materials.json', workspace))
        rows = {row['id']: row for row in catalog if film_material_in_project(row, project_key)}
    sync_rows = [{'id':r['id'],'name':r.get('name') or '素材','category':r.get('category',''),'rating':r.get('rating',0),'favorite':r.get('favorite',False)}
                 for r in rows.values() if r['id'] in ids]
    import tempfile
    with tempfile.TemporaryDirectory(prefix='film-import-', dir=DATA_DIR) as temp:
        files = []
        extensions = {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.mp4', '.webm', '.mov', '.mp3', '.wav', '.m4a'}
        for identifier in dict.fromkeys(ids):
            row = rows.get(identifier)
            if synchronize and not row: continue
            if not row or row.get('kind') not in ('image', 'video', 'audio'):
                raise ValueError('所选素材不属于当前画布，或不是图片、视频、音频')
            source = str(row.get('url') or '')
            if source.startswith('/media/'):
                file = resolve_media_file(urlparse(source).path.rsplit('/', 1)[-1])
                if not file or file.suffix.lower() not in extensions: raise ValueError('素材文件不存在或格式不支持')
            elif source.startswith('data:'):
                header, _, body = source.partition(',')
                ext = {'image/png': '.png', 'image/jpeg': '.jpg', 'image/webp': '.webp', 'image/gif': '.gif', 'audio/mpeg': '.mp3', 'audio/wav': '.wav', 'video/mp4': '.mp4', 'video/webm': '.webm'}.get(header[5:].split(';')[0])
                if not ext or ';base64' not in header or len(body) > 140 * 1024 * 1024:
                    raise ValueError('该素材暂不支持导入，请先下载后在编辑器中导入')
                file = Path(temp) / (hashlib.sha256(identifier.encode()).hexdigest() + ext)
                file.write_bytes(base64.b64decode(body, validate=True))
            else:
                raise ValueError('该素材尚未保存到本地，请先下载后在编辑器中导入')
            name = str(row.get('name') or '素材').replace('/', '_').replace('\\', '_')[:100]
            if Path(name).suffix.lower() != file.suffix.lower(): name += file.suffix.lower()
            files.append({'path': str(file), 'name': name,'sourceId':identifier,
                'metadata':{'category':row.get('category'),'projects':row.get('projects'),'origins':row.get('origins'),
                            'rating':row.get('rating',0),'favorite':row.get('favorite',False)}})
        result = FILM_WORKBENCH.call(workspace, 'import', projectKey=project_key, projectName=project_name, files=files,
                                    **({'synchronize':True,'syncRows':sync_rows} if synchronize else {}))
    return result


def treatment_directory(user_id, workspace_id, project_id):
    scope = json.dumps([user_id, workspace_id, project_id]).encode()
    return DATA_DIR / 'agent-deliveries' / hashlib.sha256(scope).hexdigest()


def agent_generation_receipts(scope, find_job=None):
    """Claim before dispatch so an interrupted request cannot silently rebill."""
    scope_key = json.dumps(scope, ensure_ascii=False, separators=(',', ':'))

    def lookup(task_id):
        with auth_db() as db:
            row = db.execute('SELECT payload FROM agent_generation_receipts WHERE scope=? AND task_id=?',
                             (scope_key, task_id)).fetchone()
        if row is None:
            return {'ok':False, 'taskId':task_id, 'reason':'本会话未找到该任务'}, []
        record = json.loads(row[0])
        result = record['result']
        if result.get('jobId') and find_job:
            job = find_job(result['jobId'])
            if job:
                result.update({key:job[key] for key in ('status','stage','progress','error') if key in job})
        return result, record.get('effects', [])

    def dispatch(task_id, fingerprint, perform):
        pending = {'ok':False, 'taskId':task_id, 'status':'unconfirmed',
                   'reason':'已有提交记录，尚无完成回执。请查询状态，避免重复计费。'}
        with auth_db() as db:
            claimed = db.execute(
                'INSERT OR IGNORE INTO agent_generation_receipts(scope,task_id,fingerprint,payload) VALUES(?,?,?,?)',
                (scope_key, task_id, fingerprint, json.dumps({'result':pending}))).rowcount
            if not claimed:
                existing = db.execute('SELECT fingerprint FROM agent_generation_receipts WHERE scope=? AND task_id=?',
                                      (scope_key,task_id)).fetchone()
                if existing[0] != fingerprint:
                    return {'ok':False, 'taskId':task_id, 'reason':'此任务 ID 已用于另一组参数，请为不同任务使用独立 ID'}, []
        if not claimed:
            result, effects = lookup(task_id)
            return {**result, 'replayed':True}, effects
        try:
            result, effects = perform()
        except agent.ToolError as exc:
            result, effects = {'ok':False, 'reason':str(exc)}, []
        except Exception as exc:
            result, effects = {'ok':False, 'status':'unconfirmed', 'reason':str(exc)}, []
        result = {**result, 'taskId':task_id}
        if isinstance(result.get('reason'), UnconfirmedProviderRequest):
            result.update(status='unconfirmed', reason='未收到完整的供应商回执，生成结果待确认。请先核对供应商任务记录，避免重复提交。')
        result.setdefault('status', 'completed' if result.get('ok') else 'failed')
        payload = json.dumps({'result':result,'effects':effects}, ensure_ascii=False)
        with auth_db() as db:
            db.execute('UPDATE agent_generation_receipts SET payload=? WHERE scope=? AND task_id=?',
                       (payload,scope_key,task_id))
        return result, effects
    return dispatch, lookup


def agent_image_request(entry, size, quality, references, options):
    """Translate the same image specifications shown in get_model into the normal image adapter's inputs."""
    if options is not None and not isinstance(options, dict):
        raise ValueError('modelOptions 必须是参数对象')
    options = dict(options or {})
    rows = {row['key']: row for row in spec_rows_for_entry(entry, 'image') or []}
    if str(options.pop('count', '1')) != '1' or str(options.pop('n', '1')) != '1':
        raise ValueError('generate_image 每次生成一张，多张请分别提交')
    spec = {}
    for key in ('aspectRatio', 'resolution', 'quality'):
        field = (rows.get(key) or {}).get('field') or key
        value = options.pop(key, None)
        if field != key and field not in ('size', 'quality') and field in options:
            supplied = options.pop(field)
            if value is not None and str(value) != str(supplied):
                raise ValueError(f'两处填写的 {key} 不一致')
            value = supplied
        if value is not None:
            spec[key] = str(value)
    if 'quality' in spec:
        if quality and quality != spec['quality']:
            raise ValueError('两处填写的画质不一致')
        quality = spec['quality']
    aspect = spec.get('aspectRatio') or '1:1'
    resolution = spec.get('resolution') or ''
    if re.fullmatch(r'\d+x\d+', resolution):
        size = resolution
    elif aspect.lower() in ('auto','adaptive') or resolution.lower() in ('auto','adaptive'):
        size = 'auto'
    elif 'aspectRatio' in spec or resolution:
        ratio = re.fullmatch(r'(\d+):(\d+)', aspect)
        tier = re.fullmatch(r'(0\.5|[1-4])k', resolution or resolution_tier(size) or '1K', re.I)
        if not ratio or not tier or min(map(int,ratio.groups())) < 1:
            raise ValueError('请使用模型已登记的比例与分辨率')
        width, height = map(int, ratio.groups())
        side = int(float(tier[1]) * 1024)
        size = f'{round(side*width/max(width,height))}x{round(side*height/max(width,height))}'
    incoming = {'size': size, 'quality': quality, 'referenceImages': references, 'modelOptions': options,
                'imageSpec': spec, 'boundMediaSlots': {'image': len(references)} if references else {}}
    validate_generation_contract(entry, 'image', incoming)
    return image_entry_options(entry, incoming), size, quality


def model_voice_directory(entry, query):
    upstream = str(entry.get('model') or '')
    voices, error = fetch_model_voices(entry, upstream)
    source = 'provider' if voices else ''
    if not voices and spec_rows_registered_for_entry(entry, 'audio'):
        rows = spec_rows_for_entry(entry, 'audio') or []
        row = next((r for r in rows if (r.get('field') or r.get('key')) in SPEC_FREETEXT_PARAMS), {})
        voices = [{'id': str(o['value']), 'name': str(o.get('label') or o['value'])}
                  for o in row.get('options', []) if o.get('value') not in ('', None)]
        source = 'spec' if voices else ''
    return {'model': upstream, 'source': source, 'error': '' if voices else error,
            'warning': error if voices and source == 'provider' else '', **role_voice_page(voices or [], query)}


def canvas_creation_catalog(user, workspace, project_id, snapshot, working, pick, resolve_image):
    owner = user['id']

    def current_project():
        if not project_id:
            return {}
        project = next((r for r in read_projects() if r['id'] == project_id and r.get('ownerId') == owner
                        and in_workspace(r, workspace, workspace_id_set())), None)
        if project is None:
            raise ValueError('当前项目不存在或不可访问')
        return project

    def materials():
        project = current_project()
        if not project:
            return []
        valid = workspace_id_set()
        def visible(row, wid):
            return in_workspace(row, wid, valid) and (row.get('ownerId') or row.get('userId') or owner) == owner
        own_assets = [r for r in read_assets() if visible(r, workspace) or r.get('shared')]
        own_music = [r for r in read_music() if visible(r, workspace) or r.get('shared')]
        catalog = build_catalog(workspace, [project], own_assets, own_music, [],
            latest_jobs(user_id=owner, project_id=project_id, workspace_id=workspace, valid_ids=valid, limit=None),
            visible, read_material_settings(DATA_DIR / 'workspace-materials.json', workspace))
        return [r for r in catalog if r['kind'] in ('image','audio','video') and film_material_in_project(r, project_id)]

    def characters():
        server_view = visible_preset_roles(owner)
        incoming = snapshot.get('roleLibrary') if isinstance(snapshot,dict) else []
        base = [r for r in (incoming or []) if isinstance(r,dict)]
        roles = {}
        for r in [*base, *server_view['custom']]:
            key = r.get('id')
            if isinstance(key, str) and key and key not in server_view['deleted']:
                roles[key] = {**r, **server_view['overrides'].get(key, {}), 'id': key}
        for key, override in server_view['overrides'].items():
            if key not in server_view['deleted'] and key not in roles:
                roles[key] = {**override, 'id': key}
        project = current_project()
        for container in [project, *(project.get('nodes') or [])]:
            for role in container.get('roleSnapshots') or []:
                if isinstance(role,dict) and role.get('ref'):
                    key = 'snapshot:' + str(role['ref'])
                    roles[key] = {**role,'id':key, 'value':role.get('prompt') or role.get('originalPrompt')}
        return list(roles.values())

    def bind_media(value, kind):
        if not isinstance(value,str) or not value:
            raise ValueError('素材文件不可用')
        bundled = role_source_image(value)
        if bundled.startswith('role-library/web/') and kind == 'image':
            path = PUBLIC_DIR / bundled
            if not PUBLIC_FILES.allowed(path) or not path.is_file():
                raise ValueError('内置角色图不存在')
            return save_media_blob(path.read_bytes(), 'image/jpeg', path.name, owner_id=owner)['url']
        if value.startswith('data:' + kind + '/'):
            mime, raw = decode_data_uri(value)
            if raw:
                return save_media_blob(raw, mime, owner_id=owner)['url']
        if value.startswith('/media/'):
            validate_new_media(owner, value)
            file = resolve_media_file(urlparse(value).path[7:])
            if file and (mimetypes.guess_type(file.name)[0] or '').startswith(kind + '/'):
                return value
        if value.startswith(('https://','http://')):
            return value
        raise ValueError('素材格式无效或文件已不可用')

    def add(name, kind, value='', prompt=''):
        identifier = agent.new_node_id()
        node_type = {'image':'image','audio':'audio','video':'output','text':'prompt'}[kind]
        effect = {'op':'create_node','nodeId':identifier,'type':node_type,'title':str(name)[:80],'copy':str(prompt or '')}
        if value:
            effect.update({kind: bind_media(value, kind), kind+'Name':effect['title']})
        return {'ok': True,'nodeId':identifier,'type':node_type,'title':effect['title']}, [effect]

    def source_media(node_id):
        node = working.node(node_id)
        if not node:
            raise ValueError('当前画布没有指定节点')
        kind = {'image':'image', 'audio':'audio','output':'video','model':'video'}.get(node.get('type'))
        if not kind:
            raise ValueError('来源必须是图片、音频或视频节点')
        value = resolve_image(node_id) if kind == 'image' else node.get(kind+'Url')
        if not value:
            saved = next((n for n in current_project().get('nodes',[]) if n.get('id') == node_id), {})
            value = saved.get(kind+'Url')
        if not value:
            raise ValueError('节点尚未生成或上传素材')
        validate_new_media(owner, value)
        return node, kind, value

    def prepare(args):
        kind, prompt = args.get('kind'), args.get('prompt')
        if kind not in ('image','video','audio') or not isinstance(prompt,str) or not prompt.strip():
            raise ValueError('请选择生成类型并填写提示词')
        if set(args) - {'kind','prompt','title','modelId','mode','referenceNodeIds'}:
            raise ValueError('此准备工具只写入模型、提示词、音频模式和参考节点')
        refs = args.get('referenceNodeIds', [])
        if not isinstance(refs,list) or any(not isinstance(r,str) for r in refs) or len(set(refs)) != len(refs):
            raise ValueError('参考节点必须是有序且不重复的节点 ID')
        # Linked prompt nodes supply text at run time. They have edges but never occupy media slots.
        kinds = [source_media(identifier)[1] for identifier in refs
                 if (working.node(identifier) or {}).get('type') != 'prompt']
        if kind != 'video' and any(k != kind for k in kinds):
            raise ValueError('参考素材类型与生成节点不匹配')
        requested = str(args.get('modelId') or '').strip()
        entry = pick({'image':'t2i','video':'video','audio':'tts'}[kind], requested) if requested else None
        mode = str(args.get('mode') or ('speech' if kind == 'audio' else ''))
        if mode and (kind != 'audio' or mode not in ('speech','music','sound-effect','voice-design')):
            raise ValueError('mode 仅用于指定音频节点的有效创作模式')
        result, effects = add(args.get('title') or prompt[:40], kind, prompt=prompt)
        if entry and kind == 'audio' and mode not in audio_workflow_capabilities(entry)['modes']:
            raise ValueError('该音频模型未声明此创作模式，请改选模型或模式')
        model_name = (entry.get('name') or entry.get('model') or entry['id']) if entry else requested
        prepared = {'kind':kind,'modelId':requested,'mode':mode}
        prepared['boundMediaSlots'] = {media_kind:kinds.count(media_kind) for media_kind in set(kinds)}
        if kind == 'video':
            prepared['videoMode'] = ('文生视频' if not kinds else '首帧' if kinds == ['image'] else
                                     '视频参考' if kinds == ['video'] else '全能参考')
        effects[0].update(preparedGeneration=prepared, referenceNodeIds=refs)
        if requested:
            effects[0].update(modelId=requested, modelName=model_name)
        if refs:
            effects.append({'op':'connect_nodes','edges':[{'source':r,'target':result['nodeId']} for r in refs]})
        result.update(status='requires_manual_run', modelId=requested, modelName=model_name,
                      configured=bool(entry), referenceNodeIds=refs,
                      message='节点已准备，请在画布上核对设置并手动运行。' if entry else '节点已准备，请选择已接入的模型后在画布手动运行。')
        return result, effects

    def save_asset(args):
        if not current_project():
            raise ValueError('请先打开或保存当前画布项目')
        node, kind, source = source_media(args.get('nodeId'))
        if not source.startswith(('/media/','data:')):
            raise ValueError('请先将外部媒体上传到此工作区再保存为素材')
        source_hash = hashlib.sha256(source.encode()).hexdigest()
        title = str(args.get('name') or node.get('title') or '画布素材').strip()[:160]
        with LOCK:
            assets = read_assets()
            existing = next((item for item in assets if item.get('ownerId') == owner and item.get('workspaceId') == workspace
                             and item.get('projectId') == project_id and item.get('name') == title
                             and (item.get('agentSourceHash') == source_hash or item.get('mediaUrl') == source)), None)
            if existing:
                return {'ok':True,'assetId':existing['id'],'name':existing['name'],'existing':True}, []
            url = bind_media(source,kind)
            media_id = urlparse(url).path.removeprefix('/media/')
            path = resolve_media_file(media_id)
            validate_asset_media(kind,path,'')
            if user_storage_usage(owner) > ACCOUNT_STORAGE.quota(owner):
                raise ValueError('个人存储空间不足，无法保存素材')
            item = {'id':'asset-'+uuid.uuid4().hex[:12], 'mediaId':media_id,'mediaUrl':'/media/'+media_id,'name':title,
                    'kind':kind,'size':human_bytes(path.stat().st_size),'workspaceId':workspace,'projectId':project_id,
                    'ownerId':owner,'ownerName':user.get('nickname') or 'CanvasFlow','ownerAvatar':user.get('avatar') or 'C',
                    'agentSourceHash':source_hash,'hasPreview':True,'shared':False,'createdAt':now()}
            validate_new_media(owner,item)
            assets.append(item)
            write_file(ASSETS_FILE,assets)
        return {'ok':True,'assetId':item['id'],'name':title}, []

    def save_character(args):
        title, ids, tags = str(args.get('name') or '').strip(), args.get('nodeIds'), args.get('tags',[])
        if not title or len(title)>40 or not isinstance(ids,list) or not 1<=len(ids)<=4 or any(not isinstance(r,str) for r in ids) or len(set(ids))!=len(ids):
            raise ValueError('请提供 1–40 字角色名称及一至四个不同的图片节点')
        if not isinstance(tags,list) or len(tags)>8 or any(not isinstance(t,str) or len(t)>20 for t in tags):
            raise ValueError('角色标签最多八个，每个最多二十字')
        sources = [source_media(node_id) for node_id in ids]
        if any(kind != 'image' or not value.startswith(('data:image/','/media/')) for _,kind,value in sources):
            raise ValueError('请使用已上传到此工作区的图片创建角色')
        value = str(args.get('description') or '')
        role_id = 'role-' + hashlib.sha256(json.dumps([owner,project_id,title,value,tags,
            [url for _,_,url in sources]],ensure_ascii=False).encode()).hexdigest()[:24]
        with LOCK:
            bucket = scoped_preset_roles('mine',owner)
            if any(r['id']==role_id for r in bucket['custom']):
                return {'ok':True,'characterId':role_id,'name':title,'existing':True}, []
            if role_id in bucket.get('deleted',[]):
                raise ValueError('该角色已被删除，请使用新名称另存')
            if len(bucket['custom'])>=200:
                raise ValueError('我的角色库已达到 200 个角色的上限')
            role = _clean_role({'id':role_id,'name':title,'value':value,'tags':tags,
                               'images':[bind_media(url,'image') for _,_,url in sources]})
            invalid = role_image_validation(role,owner)
            if invalid:
                raise ValueError(invalid)
            if user_storage_usage(owner)+role_storage_bytes(role)>ACCOUNT_STORAGE.quota(owner):
                raise ValueError('个人存储空间不足，无法保存角色')
            bucket['custom'].insert(0,role)
            write_scoped_preset_roles('mine',owner,bucket)
        return {'ok':True,'characterId':role_id,'name':title}, [{'op':'refresh_character_library'}]

    def catalog(name, args):
        if name == 'prepare_generation':
            return prepare(args)
        if name == 'save_asset_from_node':
            return save_asset(args)
        if name == 'save_character_from_nodes':
            return save_character(args)
        page = args.get('page', 1)
        if type(page) is not int or page < 1:
            raise ValueError('页码必须是正整数')
        query = str(args.get('query') or '').strip().casefold()
        if name == 'list_voices':
            model_id = str(args.get('modelId') or '').strip()
            entry = pick('tts', model_id) if model_id else None
            if not entry:
                raise ValueError('请指定已接入且已启用的音频模型 ID')
            data = model_voice_directory(entry, {'page':[str(page)], 'q':[query]})
            return {'ok': bool(data['voices']) or not data['error'], 'modelId': model_id, 'source':data['source'],
                    'reason':data.get('error') or data.get('warning') or '', 'page':page,
                    'total':data['total'],'hasMore':data['hasMore'],
                    'voices':[{k:v.get(k) for k in ('id','name','language','gender','description') if v.get(k)}
                              for v in data['voices']]}, []
        if name in ('list_canvas_materials', 'add_canvas_material'):
            rows = materials()
            if name == 'add_canvas_material':
                material = next((r for r in rows if r['id'] == args.get('materialId')), None)
                if not material:
                    raise ValueError('当前项目没有这个素材，请先搜索项目素材')
                return add(material['name'], material['kind'], material['url'])
            kind = args.get('kind')
            rows = [{k:r[k] for k in ('id','name','kind','category')} for r in rows if not kind or kind == r['kind']]
            field = 'materials'
        else:
            roles = characters()
            if name == 'use_character':
                role = next((r for r in roles if r['id'] == args.get('characterId')), None)
                if not role:
                    raise ValueError('当前角色库中没有该角色')
                pictures = role.get('images') or []
                slot = args.get('slot')
                if slot is not None and (type(slot) is not int or not 1 <= slot <= min(4,len(pictures)) or not pictures[slot-1]):
                    raise ValueError('该角色没有此图位')
                value = pictures[slot-1] if slot else next((url for url in pictures[:4] if url), '')
                return add(role.get('name') or role['id'], 'image' if value else 'text', value, role.get('value'))
            rows = [{'id':r['id'],'name':r.get('name') or r['id'], 'tags':r.get('tags') or [],
                     'slots':[n for n,img in enumerate((r.get('images') or [])[:4],1) if img]} for r in roles]
            field = 'characters'
        rows = [r for r in rows if query in ' '.join(str(v) for v in r.values()).casefold()]
        start = (page - 1) * 20
        return {'ok':True,field:rows[start:start+20], 'page':page, 'total':len(rows),'hasMore':start+20 < len(rows)}, []
    return catalog


def build_agent_ctx(user, canvas, brain, project_id='', anchor_node_id='', workspace_id='',
                    image_model_id='', video_model_id='', mode='', gen_mode='manual', preferences=None):
    """组装 agent_runtime.execute_tool 需要的上下文（把服务端能力注入进去）。

    ★★★ `image_model_id` / `video_model_id` = 用户在对话面板「模型」页签里**显式指定**的生图/生视频模型
      （r838 之前这两个页签只做「如实展示」，行是不可点的，用户无法选择 —— 只能吃自动挑的那个）。
      **指定优先、但不静默回退**：指定了却不可用时，如实报「指定的模型不可用」，
      而不是偷偷换一个别的模型去生成（换了用户不知道，出来的东西跟预期不符更难查）。
    """
    working = agent.as_working_canvas(canvas)
    from agent_production import blender_action, edit_previs

    def saved_director_scene(node_id):
        project = next((row for row in read_projects() if row['id'] == project_id and row['ownerId'] == user['id']
                        and in_workspace(row, workspace_id, workspace_id_set())), None)
        return next((n.get('directorProject') or '' for n in (project or {}).get('nodes', [])
                     if n.get('id') == node_id and n.get('type') == 'director'), '')

    def available_models():
        return [item for item in visible_ai_models(user['id']) if item.get('enabled') and provider_has_credentials(item)]

    def list_models():
        return [{**{key: item.get(key) for key in ('id', 'name', 'type', 'model')},
                 'usages': model_usages(item), 'supportsVision': model_supports_vision(item)} for item in available_models()]

    def get_model(model_id):
        entry = next((item for item in available_models() if item['id'] == model_id), None)
        if not entry:
            return None
        usages = model_usages(entry)
        doc = image_parameter_contract(entry) if 'image' in usages else upstream_contract(entry)
        result = {'id': entry['id'], 'name': entry.get('name') or entry['id'], 'usages': usages,
                  'type': entry.get('type'), 'supportsVision': model_supports_vision(entry)}
        params = []
        for field in doc.get('params') or []:
            row = {key: field[key] for key in ('name','type','required','default','min','max','step','max_count','min_count')
                   if key in field}
            if field.get('options'):
                row['options'] = [opt['value'] for opt in field['options'] if 'value' in opt and not opt.get('currently_unavailable')]
            params.append(row)
        result['parameters'] = params
        result['referencePolicy'] = '按用户指定的顺序提交全部参考素材，目录数量仅供参考，由供应商判定。'
        if 'image' in usages:
            result['referenceLimits'] = {'image': image_reference_limits(entry)}
            result['referenceInputModes'] = reference_modes(entry)
            result['qualityOptions'] = supported_image_qualities(entry.get('model'), entry.get('name'))
            result['generate_image'] = {'required': ['prompt'], 'modelId': entry['id'],
                'modelOptions': '可留空。specs.image 中的 key 或 parameters 中的附加模型参数。每次仅 1 张。',
                'references': 'referenceNodeIds 按顺序填写实际图片或文本节点 ID，文本正文会并入提示词'}
        if 'video' in usages:
            provider = effective_provider_contract(entry)
            result['video'] = {key: provider[key] for key in ('apiReferenceModes', 'resolutions', 'minDuration','maxDuration',
                              'max_image','max_audio','max_video') if key in provider}
            result['video']['referenceLimits'] = video_reference_limits(entry)
        if 'audio' in usages:
            capabilities = audio_workflow_capabilities(entry)
            result['audio'] = {key: capabilities[key] for key in ('modes','designModes','referenceField','music')
                               if key in capabilities}
        for kind in ('image','video','audio'):
            if kind in usages:
                rows = spec_rows_for_entry(entry, kind) or []
                result.setdefault('specs', {})[kind] = [
                    {'name': row.get('field') or row['key'], 'key': row['key'], 'default': row.get('default'),
                     'options': [o['value'] for o in row.get('options') or [] if 'value' in o and not o.get('currently_unavailable')]}
                    for row in rows if row.get('key')]
        return result

    def save_skill(name, description='', prompt=''):
        # 注入给 create_skill 工具用；运行时本身不碰文件
        skill, error = save_agent_skill(user.get('id'), name, description, prompt, source='agent', create_only=True)
        if error and '同名' in error: error = '已有同名技能。编辑或改名请先 list_skills 获取原 ID，再使用 update_skill，不能另建副本'
        return (skill or {}), error

    def pick(kind, override_id=''):
        """挑一个「真能用」的模型：启用 + 有 Key + 用途匹配（i2t 另按视觉能力判定）。

        传了 `override_id` 就**只认它**（不在候选里 → 返回 None，由调用方决定怎么报错）。
        """
        def usable(item):
            if not (item.get('enabled') and provider_has_credentials(item)):
                return False
            return model_supports_vision(item) if kind == 'i2t' else model_has_usage(item, kind)
        candidates = visible_ai_models(user.get('id'))
        if override_id:
            return next((item for item in candidates if item.get('id') == override_id and usable(item)), None)
        return next((item for item in candidates if usable(item)), None)

    def generate_text(prompt):
        model_prompt = agent.preference_prompt(prompt, preferences)
        return agent_billed_call(user, brain, model_prompt, lambda trace: call_chat_completion(
            brain, [{'type': 'text', 'text': model_prompt}], max_tokens=1400,
            timeout=provider_timeout_value(brain, 'textExec', 90), trace=trace), max_tokens=1400)

    def team_chat(messages):
        # Specialist calls reuse the selected Agent model, but each call has its
        # own usage trace and billing settlement, just like a normal Agent turn.
        return agent_billed_chat(user, brain, messages, [])

    def generate_canvas_image(prompt, size, quality, requested_id='', references=(), options=None):
        selected_id = requested_id or image_model_id
        entry = pick('t2i', selected_id)
        if not entry:
            return None, (f'指定的图片模型不可用或未接入（{selected_id}）' if selected_id else
                          '还没有启用中的生图模型，请先在设置里接入一个图片生成模型')
        try:
            validate_new_media(user['id'], references)
            configured, size, quality = agent_image_request(entry, size, quality, references, options)
        except ValueError as exc:
            return None, str(exc)

        def generate_and_store(trace):
            image, error = call_image_generation(configured, prompt, size=size or '1024x1024',
                quality=quality, reference_images=references, timeout=provider_timeout_value(entry, 'imageExec', 300), trace=trace)
            if error:
                return None, error
            mime, raw = decode_data_uri(image)
            detected = sniff_media_mime(raw) if raw else ''
            if not detected or not detected.startswith('image/') or not mime.startswith('image/'):
                return None, '模型返回了无法读取的图片'
            media = save_media_blob(raw, detected, owner_id=user['id'])
            return {'image': media['url'], 'modelId': entry['id'],
                    'artifact':{'sha256':hashlib.sha256(raw).hexdigest(),'bytes':len(raw),'mime':detected},
                    'modelName': entry.get('name') or entry.get('model') or entry['id']}, None

        return agent_billed_call(user, entry, prompt, generate_and_store)

    def generate_image(prompt, size, quality):
        output, error = generate_canvas_image(prompt, size, quality)
        return (output['image'] if output else None), error

    def analyze_image(image, instruction):
        entry = pick('i2t')
        if not entry:
            return None, '请先接入支持图像理解的视觉模型，以便实际检查画面'
        validate_new_media(user['id'], image)
        image = local_image_reference(image)
        return agent_billed_call(user, entry, instruction, lambda trace: call_chat_completion(
            entry, [{'type': 'text', 'text': instruction}, {'type': 'image_url', 'image_url': {'url': image}}],
            max_tokens=500, trace=trace), max_tokens=500)

    def submit_audio(options, node_id, ref_ids):
        mode = options['mode']
        model_id = str(options.get('modelId') or '').strip()
        candidates = [item for item in visible_ai_models(user['id']) if item.get('enabled') and
                      model_has_usage(item,'tts') and provider_has_credentials(item) and
                      (not model_id or item.get('id') == model_id) and mode in audio_workflow_capabilities(item)['modes']]
        if not candidates:
            return None, '没有已接入且支持此音频模式的模型，请检查模型设置'
        entry = candidates[0]
        refs = []
        if ref_ids:
            for key in ref_ids:
                node = working.node(key) or {}
                handle = str(node.get('audioUrl') or node.get('audioMedia') or '')
                if not handle.startswith('/media/'):
                    return None, '参考音频尚未上传，请先从画布上传该节点素材'
                refs.append(handle)
        composer = {key:options[key] for key in ('mode','voice','language','voiceDesignMode','inputType') if key in options}
        incoming = {'projectId':project_id,'outputId':node_id,'modelId':entry['id'],'text':options['prompt'],
                    'mode':mode,'audioComposer':composer,'sourceAudios':refs}
        job, error = create_audio_job(user, incoming, workspace_id)
        if error:
            return None, error.get('message') or error.get('error')
        return {**job, 'modelId':entry['id'], 'modelName':entry.get('name') or entry.get('model') or entry['id']}, None

    def submit_video(prompt, model_id, options):
        settings = {}
        # Each named comparison variant may override the default selected in the dock.
        chosen = str(model_id or video_model_id or '').strip()
        if chosen:
            settings['modelId'] = chosen
        if options.get('aspectRatio'):
            settings['aspectRatio'] = str(options['aspectRatio'])[:20]
        if options.get('duration') is not None:
            settings['duration'] = options['duration']
        # videoMode 必须显式传：video_payload 在缺省时按「图生视频」处理，
        # 不传就会让纯提示词的提交死在「请先上传或连接一张参考图片」上。
        if options.get('videoMode'):
            settings['videoMode'] = str(options['videoMode'])[:20]
        # ★ r830：Agent 的 `submit_video` 工具也能带模式（认得出才传，认不出就走旧的 videoMode）。
        reference_mode = normalize_reference_mode(options.get('referenceMode'))
        if reference_mode:
            settings['referenceMode'] = reference_mode
        incoming = {'prompt': prompt, 'projectId': project_id, 'outputId':options.get('outputId'), 'generationSettings': settings}
        for key in ('resolution','generateAudio'):
            if options.get(key) is not None:
                settings[key] = options[key]
        if 'generateAudio' in settings:
            settings['audioPreferenceExplicit'] = True
        for key in ('referenceImages','sourceVideos','sourceAudios'):
            if options.get(key):
                incoming[key] = options[key]
        if options.get('reference') and not incoming.get('referenceImages'):
            incoming['referenceImages'] = [options['reference']]
        job, failure = create_video_job(user, incoming, workspace_id)
        if failure:
            return None, failure.get('message') or failure.get('error')
        entry = pick('video', job.get('modelId') or chosen) if job else None
        if entry:
            job = {**job, 'modelId':entry['id'], 'modelName':entry.get('name') or entry.get('model') or entry['id']}
        return job, None

    def resolve_node_image(node_id):
        node = working.node(node_id)
        if not node:
            return ''
        image = working.images.get(node_id) or node.get('previewMedia')
        saved = None
        if not image and project_id and workspace_id:
            project = next((row for row in read_projects() if row['id'] == project_id and row['ownerId'] == user['id']
                            and in_workspace(row, workspace_id, workspace_id_set())), None)
            saved = next((n for n in (project or {}).get('nodes', []) if n.get('id') == node_id), {})
            image = saved.get('previewMedia')
        asset_id = node.get('previewAsset') or (saved or {}).get('previewAsset')
        if not image and asset_id and workspace_id:
            asset = next((a for a in read_assets() if a.get('id') == asset_id and a.get('ownerId') == user['id']
                          and in_workspace(a, workspace_id, workspace_id_set())), {})
            image = asset.get('mediaUrl') or asset.get('data')
        if not isinstance(image, str) or not image.startswith(('data:image/', '/media/', 'https://', 'http://')):
            return ''
        validate_new_media(user['id'], image)
        return image

    def export_treatment(args):
        from urllib.parse import quote
        from agent_treatment import build
        if not project_id:
            raise ValueError('请在已保存的画布中导出提案')
        def resolve(key):
            node = working.node(key) or {}
            kind = {'model':'video','output':'video'}.get(node.get('type'),node.get('type'))
            handle = resolve_node_image(key) if kind == 'image' else node.get(str(kind)+'Url')
            if not isinstance(handle,str) or not handle:
                raise ValueError('节点没有可导出的素材：'+key[:100])
            validate_new_media(user['id'], handle)
            if handle.startswith('data:'):
                mime, raw = decode_data_uri(handle)
                if not raw or not mime.startswith(str(kind)+'/'):
                    raise ValueError('内联素材类型无效')
                handle = save_media_blob(raw,mime,owner_id=user['id'])['url']
            media_id = handle.removeprefix('/media/')
            if not handle.startswith('/media/') or not MEDIA_SAFE_NAME.fullmatch(media_id):
                raise ValueError('请将所选素材保存在本机后再导出离线提案')
            path = resolve_media_file(media_id)
            if not path:
                raise ValueError('提案素材已无法读取，请重新选择')
            return kind, path
        token, count = build(treatment_directory(user['id'],workspace_id,project_id),args['title'],args['slides'],args.get('studio'),resolve)
        return {'ok':True,'downloadUrl':'/api/agent/treatment/'+quote(project_id,safe='')+'/'+token,
                'slideCount':len(args['slides']), 'mediaCount':count}

    return {
        'canvas': working, 'export_treatment':export_treatment,
        'film_brain_id': brain.get('id') if brain else None,
        'list_models': list_models, 'get_model': get_model,
        'saved_director_scene':saved_director_scene, 'previs_scene':lambda raw, args:edit_previs(ROOT, raw, args),
        'blender':lambda args, submit:blender_action(BLENDER_BRIDGE, workspace_id, args, submit),
        'canvas_catalog': canvas_creation_catalog(user, workspace_id, project_id, canvas, working, pick, resolve_node_image),
        'project_directory':lambda:agent_project_directory(user['id'],workspace_id),
        'current_workspace_id':workspace_id,
        'generate_text': generate_text,
        'team_chat': team_chat,
        'generate_image': generate_image, 'generate_canvas_image': generate_canvas_image,
        'analyze_image': analyze_image,
        'submit_video': submit_video, 'submit_audio': submit_audio,
        'image_model_id':image_model_id, 'video_model_id':video_model_id,
        'resolve_node_image': resolve_node_image,
        'save_skill': save_skill,
        'update_skill': lambda skill_id, changes: update_agent_skill(user.get('id'), skill_id, changes),
        'list_skills': lambda: [*builtin_creation_skills(), *(agent_skill_view(s) for s in read_agent_skills() if s.get('userId') == user.get('id'))],
        'anchorNodeId': str(anchor_node_id or ''),
        'mode': mode, 'genMode': gen_mode,
    }


def bind_film_agent(ctx, user, workspace, valid, film):
    if not isinstance(film, dict): return
    from film_services import service_handler
    FILM_WORKBENCH.callbacks[workspace] = service_handler(globals(),user,workspace,ctx.get('film_brain_id'))
    def target():
        return resolve_film_scope(user, workspace, valid, film)
    target()  # Reject an invalid target before an agent request starts.
    def call(name,args):
        key,title = target()
        if name == 'list_film_materials':
            query = str(args.get('query') or '').lower()[:100]
            offset = args.get('offset',0)
            if not isinstance(offset,int) or offset < 0: raise ValueError('分页起点无效')
            with LOCK:
                rows = build_catalog(workspace, read_projects(), read_assets(), read_music(),
                    PREVIS_ASSETS.records() + read_models(), latest_jobs(limit=None),
                    lambda item,wid: in_workspace(item,wid,valid),read_material_settings(DATA_DIR / 'workspace-materials.json',workspace))
            rows = [r for r in rows if film_material_in_project(r,key) and r.get('kind') in ('image','video','audio') and query in str(r.get('name') or '').lower()]
            return {'ok':True,'total':len(rows),'offset':offset,'pageSize':20,'materials':[
                {'id':r['id'],'name':str(r.get('name') or '')[:200],'kind':r['kind'],
                 'availableLocally':str(r.get('url') or '').startswith(('/media/','data:'))} for r in rows[offset:offset+20]]}
        if name == 'import_film_materials':
            result = import_film_workspace_materials(workspace,valid,key,title,args.get('materialIds'))
            return {'ok':True,'imported':result.get('imported',0)}  # Never pass the editor session URL/key to a model.
        if name == 'publish_film_output':
            return publish_film_output(user, workspace, key, title, args)
        if name in ('film_author','look_film','generate_film_media'):
            result = FILM_WORKBENCH.call(workspace,'advanced',projectKey=key,projectName=title,
                args={**args, **({'action':'look'} if name == 'look_film' else {})})
            if name == 'look_film':
                result['_images'] = ['data:'+p['mime']+';base64,'+p.pop('base64') for p in result.get('pictures',[])]
            return result
        operation = {'read_film':'inspect','edit_film':'edit','undo_film_edit':'undo'}.get(name)
        if not operation: raise ValueError('不支持的成片操作')
        return FILM_WORKBENCH.call(workspace,operation,projectKey=key,projectName=title,args=args)
    ctx['film_call'] = call


def publish_film_output(user, workspace, key, title, args):
    """Only opaque tokens minted for this linked film can enter the media store."""
    record = FILM_WORKBENCH.call(workspace,'output',projectKey=key,projectName=title,args={'token':args.get('token')})
    file = Path(record['file'])
    import mimetypes
    mime = mimetypes.guess_type(file.name)[0] or 'application/octet-stream'
    if not mime.startswith(('image/','video/','audio/')):
        return {'ok':True,'name':file.name,'message':'工程或字幕文件已导出，可在成片导出列表中打开；只有媒体文件可加入画布'}
    # An output token is stable for the running editor. Repeating a tool call does not duplicate an asset.
    if file.stat().st_size > MEDIA_MAX_BYTES: raise ValueError('导出文件超过素材大小上限，请从成片导出列表直接打开')
    content_hash = hashlib.sha256()
    with file.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b''): content_hash.update(chunk)
    origin = 'film-output:' + hashlib.sha256((str(file.resolve()) + ':' + content_hash.hexdigest()).encode()).hexdigest()
    with LOCK:
        existing = next((a for a in read_assets() if a.get('filmOrigin') == origin and a.get('workspaceId') == workspace and a.get('ownerId') == user['id']),None)
    if existing:
        asset = existing
    else:
        if file.stat().st_size > MEDIA_MAX_BYTES: raise ValueError('导出文件超过素材大小上限，请从成片导出列表直接打开')
        media = save_media_blob(file.read_bytes(),mime,file.name,owner_id=user['id'])
        asset = {'id':'asset-'+uuid.uuid4().hex[:12],'name':file.name,'kind':media['kind'],
            'mediaId':media['mediaId'],'mediaUrl':media['url'],'size':str(media['size']),
            'ownerId':user['id'],'workspaceId':workspace,'projectId':key,'createdAt':now(),'origin':'generated','filmOrigin':origin,'hasPreview':True}
        with LOCK:
            assets = read_assets(); assets.append(asset); write_file(ASSETS_FILE,assets)
    effects = []
    if args.get('addToCanvas'):
        kind=asset['kind']; field={'image':'image','video':'video','audio':'audio'}.get(kind)
        if field: effects.append({'op':'create_node','nodeId':'node-'+uuid.uuid4().hex[:12],
            'type':{'video':'output'}.get(kind,kind),'title':asset['name'],'assetId':asset['id'],field:asset['mediaUrl'],field+'Name':asset['name']})
    return {'ok':True,'assetId':asset['id'],'name':asset['name'],'url':asset['mediaUrl'],'_effects':effects}


def sync_film_canvas(user,workspace,key,title,args):
    """Bridge the two canvases explicitly, keeping manual edits and never deleting unlinked nodes."""
    graph=args.get('graph') or {}
    if not isinstance(graph,dict) or not isinstance(graph.get('nodes',[]),list) or len(graph.get('nodes',[]))>500:
        raise ValueError('每次最多同步 500 个画布节点')
    if args.get('direction')=='from-film':
        result=FILM_WORKBENCH.call(workspace,'advanced',projectKey=key,projectName=title,args={'action':'canvas_read'})
        existing={n.get('id') for n in graph.get('nodes',[]) if isinstance(n,dict)}
        effects=[];mapped={}
        for n in result['canvas']['nodes']:
            node_id=result.get('links',{}).get(n['id']) or 'node-film-'+hashlib.sha256(n['id'].encode()).hexdigest()[:20];mapped[n['id']]=node_id
            effect={'op':'update_node' if node_id in existing else 'create_node','nodeId':node_id,'type':'prompt','title':'成片故事板','copy':n.get('text') or n.get('group') or n.get('path','')}
            if n.get('path'):
                if str(n['path']).lower().endswith(('.txt','.md')):
                    text_file=FILM_WORKBENCH.call(workspace,'advanced',projectKey=key,projectName=title,args={'action':'read','path':n['path']})
                    effect['copy']=text_file['text']
                    effects.append(effect)
                    continue
                output=FILM_WORKBENCH.call(workspace,'advanced',projectKey=key,projectName=title,args={'action':'asset_output','path':n['path']})
                media=publish_film_output(user,workspace,key,title,{'token':output['files'][0]['token'],'addToCanvas':True})
                if media.get('_effects'):
                    effect.update({k:v for k,v in media['_effects'][0].items() if k not in ('op','nodeId')})
            effects.append(effect)
        edges=[{'source':mapped[e['from']],'target':mapped[e['to']]} for e in result['canvas']['edges'] if e['from'] in mapped and e['to'] in mapped]
        if edges:effects.append({'op':'connect_nodes','edges':edges})
        return {'ok':True,'synced':len(mapped),'_effects':effects}
    import tempfile
    validate_new_media(user['id'],graph)
    with tempfile.TemporaryDirectory(prefix='film-sync-',dir=DATA_DIR) as temp:
        files=[];nodes=[]
        for n in graph.get('nodes',[]):
            if not isinstance(n,dict) or not n.get('id'):continue
            identifier=str(n['id'])[:100]
            nodes.append({'id':identifier,'x':n.get('left',0),'y':n.get('top',0),'text':str(n.get('title') or '')+'\n'+str(n.get('copy') or '')})
            source=n.get('videoUrl') or n.get('audioUrl') or n.get('previewMedia') or n.get('previewData') or ''
            if not source and n.get('previewAsset'):
                asset=next((a for a in read_assets() if a.get('id')==n['previewAsset'] and a.get('ownerId')==user['id'] and a.get('workspaceId')==workspace),None)
                if asset:source=asset.get('mediaUrl') or asset.get('data') or ''
            file=None
            if str(source).startswith('/media/'):file=resolve_media_file(str(source).split('/')[-1])
            elif str(source).startswith('data:'):
                mime,raw=decode_data_uri(source)
                if raw and mime.startswith(('image/','video/','audio/')):
                    file=Path(temp)/(hashlib.sha256(identifier.encode()).hexdigest()+media_ext(mime,''));file.write_bytes(raw)
            if file:files.append({'id':identifier,'path':str(file)})
        return FILM_WORKBENCH.call(workspace,'sync',projectKey=key,projectName=title,nodes=nodes,edges=graph.get('edges',[]),files=files)


def agent_billed_call(user, entry, prompt, callback, max_tokens=0):
    ACCOUNT_STORAGE.ensure(user['id'], 1)
    charge = open_generation_charge(user, entry, prompt_text=prompt, max_tokens=max_tokens, calls=1)
    trace = {}
    failed = True
    try:
        result, error = callback(trace)
        failed = bool(error)
        return result, error
    finally:
        settle_generation_charge(charge, trace.get('usage'), failed=failed, label=entry.get('name'))


def agent_billed_chat(user, entry, messages, tools):
    ACCOUNT_STORAGE.ensure(user['id'], 1)
    try:
        charge = open_generation_charge(user, entry, prompt_text=json.dumps(messages, ensure_ascii=False)+json.dumps(tools,ensure_ascii=False), max_tokens=4096, calls=1)
    except InsufficientCredits as error:
        yield 'error',str(error)
        return
    trace, failed = {}, False
    try:
        for kind, payload in agent_chat_stream(entry, messages, tools, trace=trace):
            if kind == 'error': failed = True
            yield kind, payload
    except GeneratorExit:
        # A client disconnect can follow upstream work. Settle once without
        # pretending the provider failed or refunding a completed request.
        raise
    except Exception:
        failed = True
        raise
    finally:
        settle_generation_charge(charge, trace.get('usage'), failed=failed, label=entry.get('name'))


class PayloadTooLarge(Exception): pass


class ClientGone(Exception):
    """SSE 客户端断开（关页面 / 切走）。用来中断推送，不作为错误上报。"""
    pass


from account_storage import AccountStorage, StorageError, media_ids, content_size


def storage_records():
    rows = []
    for kind, reader in [('project',read_projects),('asset',read_assets),('music',read_music),('model',read_models),
                         ('previs',PREVIS_ASSETS.records),('portfolio',PORTFOLIO.rows),('session',read_agent_sessions),('share',read_agent_shares),('skill',read_agent_skills)]:
        rows.extend((kind,dict(item,id=item.get('shareId'),name='对话分享',_storageBytes=content_size(item)) if kind=='share' else item)
                    for item in reader() if isinstance(item,dict))
    roles=read_preset_roles_raw()
    for owner,bucket in roles.get('users',{}).items():
        for item in bucket.get('custom',[]):rows.append(('role',dict(item,ownerId=owner)))
        for id,item in bucket.get('overrides',{}).items():rows.append(('role',dict(item,id=id,ownerId=owner)))
    settings=read_app_settings()
    rows.extend(('settings',dict(item,id=owner,ownerId=owner,name='账户生成设置')) for owner,item in settings.get('users',{}).items() if isinstance(item,dict))
    rows.extend(('settings',dict(item,name=item.get('name') or '供应商配置')) for item in read_ai_models() if item.get('ownerId'))
    jobs={};sizes={}
    if JOBS_FILE.exists():
        for line in JOBS_FILE.read_text(encoding='utf-8').splitlines():
            try:item=json.loads(line)
            except ValueError:continue
            if not isinstance(item,dict) or not item.get('id'):continue
            jobs[item['id']]=item;sizes[item['id']]=sizes.get(item['id'],0)+len(line.encode('utf-8'))+1
    rows.extend(('job',dict(item,_storageBytes=sizes[id])) for id,item in jobs.items())
    return rows


def remove_storage_record(kind,item_id,owner_id,expired_before=None):
    with LOCK, ACCOUNT_STORAGE.lock:
        if expired_before is not None:
            with auth_db() as db:
                row=db.execute('SELECT expires_at FROM content_retention WHERE kind=? AND item_id=? AND owner_id=?',(kind,item_id,owner_id)).fetchone()
            if not row or row[0]>expired_before:return False
        result=_remove_storage_record_locked(kind,item_id,owner_id)
        if expired_before is not None:
            with auth_db() as db:db.execute('DELETE FROM content_retention WHERE kind=? AND item_id=? AND owner_id=?',(kind,item_id,owner_id))
        return result


def _remove_storage_record_locked(kind,item_id,owner_id):
    if kind=='job':
        remaining=[]
        for line in JOBS_FILE.read_text(encoding='utf-8').splitlines() if JOBS_FILE.exists() else []:
            try:item=json.loads(line)
            except ValueError:
                remaining.append(line);continue
            if not (item.get('id')==item_id and (item.get('userId') or item.get('ownerId'))==owner_id):remaining.append(line)
        temp=JOBS_FILE.with_name(JOBS_FILE.name+'.'+uuid.uuid4().hex+'.tmp')
        try:temp.write_text('\n'.join(remaining)+('\n' if remaining else ''),encoding='utf-8');temp.replace(JOBS_FILE)
        finally:temp.unlink(missing_ok=True)
        return
    if kind=='role':
        stored=read_preset_roles_raw();bucket=stored.get('users',{}).get(owner_id,{})
        bucket['custom']=[item for item in bucket.get('custom',[]) if item.get('id')!=item_id]
        bucket.get('overrides',{}).pop(item_id,None);write_file(PRESET_ROLES_FILE,stored);return
    file={'asset':ASSETS_FILE,'music':MUSIC_FILE,'model':MODELS_FILE,'previs':PREVIS_ASSETS.file}.get(kind)
    if not file:raise StorageError('不支持删除这项内容')
    write_file(file,[row for row in read_file(file,[]) if not (str(row.get('id'))==item_id and row.get('ownerId')==owner_id)])


ACCOUNT_STORAGE = LocalStorage(MEDIA_DIR, auth_db, storage_records, remove_storage_record, AUTH_SECRET, USER_STORAGE_QUOTA_BYTES, expire_record=lambda kind,id,owner,stamp:remove_storage_record(kind,id,owner,expired_before=stamp))


def open_media_url(request, timeout=None):
    # A result or reference URL is supplied by a third party, even when the
    # local administrator initiated the original generation request.
    token = NETWORK_ROLE.set('media')
    try:
        return open_http_url(request, timeout=timeout)
    finally:
        NETWORK_ROLE.reset(token)


def open_http_url(request,timeout=None):
    trusted=set()
    for model in [*read_ai_models(), *read_ai_providers()]:
        # Local installation trusts its configured provider origins.
        try:trusted.add(http_origin(model.get('baseUrl') or ''))
        except urllib_error.URLError:pass
    if os.environ.get('OPENAI_BASE_URL'):
        try:trusted.add(http_origin(os.environ['OPENAI_BASE_URL']))
        except urllib_error.URLError:pass
    with network_access(NETWORK_ROLE.get(),trusted):return guarded_open_http_url(request,timeout)


def validate_new_media(user_id,value,previous=None):
    previous_ids=previous if isinstance(previous,set) else media_ids(previous or {})
    signatures={}
    def collect(item):
        if isinstance(item,dict):
            for child in item.values():collect(child)
        elif isinstance(item,list):
            for child in item:collect(child)
        elif isinstance(item,str):
            if item.lstrip().startswith(('{','[')):
                try:collect(json.loads(item));return
                except (ValueError,RecursionError):pass
            for match in re.finditer(r'''/media/(media-[a-f0-9]{32}\.[a-z0-9]{1,5})\?([^\s"'<>]+)''',item):
                query=parse_qs(match[2]);signatures[match[1]]=(str((query.get('signature') or [''])[0]),str((query.get('expires') or [''])[0]))
    collect(value)
    for media_id in media_ids(value)-previous_ids:
        signature,expiry=signatures.get(media_id,('',''))
        if not ACCOUNT_STORAGE.can_read(media_id,user_id,signature,expiry):raise StorageError('内容引用了没有访问权限或已过期的文件',403)


def signed_media_payload(value):
    if isinstance(value,dict):return {key:signed_media_payload(child) for key,child in value.items()}
    if isinstance(value,list):return [signed_media_payload(child) for child in value]
    if not isinstance(value,str):return value
    if value.lstrip().startswith(('{','[')):
        try:return json.dumps(signed_media_payload(json.loads(value)),ensure_ascii=False)
        except (ValueError,RecursionError):pass
    return re.sub(r'/media/(media-[a-f0-9]{32}\.[a-z0-9]{1,5})(?![a-z0-9?])',lambda match:ACCOUNT_STORAGE.signed_url(match[1]),value)


DEPTH_HOST = SimpleNamespace(
    ROOT=ROOT, DATA_DIR=DATA_DIR, LOCK=LOCK, STORAGE_ACTOR=STORAGE_ACTOR,
    MEDIA_SAFE_NAME=MEDIA_SAFE_NAME, MEDIA_MAX_BYTES=MEDIA_MAX_BYTES, read_file=read_file, write_file=write_file,
    resolve_media_file=resolve_media_file, validate_new_media=validate_new_media, sniff_media_mime=sniff_media_mime,
    index_jobs=index_jobs, append_job=append_job, persist_media_url=persist_media_url, open_media_url=open_media_url,
    save_media_blob=save_media_blob, now=now, update_reserved=lambda: IMAGE_UPDATE_LEASE_UNTIL > time.monotonic())


class Handler(SimpleHTTPRequestHandler):
    def community_api(self, path):
        if not self.authenticated_user():
            return self.send_json({'error':'unauthenticated'}, 401)
        query = parse_qs(urlparse(self.path).query)
        headers = {'Cache-Control':'no-store'}
        try:
            if path == '/api/agent/community-session':
                payload = COMMUNITY_SKILLS.status()
            elif path in ('/api/agent/community-session/login', '/api/agent/community-session/logout'):
                body = self.read_json()
                if not isinstance(body, dict):
                    raise CommunityError('请提交有效的社区账号请求', 400)
                payload = (COMMUNITY_SKILLS.login(body) if path.endswith('/login')
                           else COMMUNITY_SKILLS.logout(body.get('sessionId')))
            elif path == '/api/agent/community-skills':
                payload = COMMUNITY_SKILLS.catalog(force=query.get('refresh') == ['1'])
            else:
                payload = COMMUNITY_SKILLS.detail(path[len('/api/agent/community-skills/'):], query.get('sessionId',[None])[0])
        except CommunityError as exc:
            return self.send_json({'error':'community_unavailable', 'message':str(exc)}, exc.status, headers=headers)
        return self.send_json(payload, headers=headers)

    def video_dubbing_settings_api(self, method):
        user = self.authenticated_user()
        if not user:
            return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
        changes = None
        if method == 'POST':
            changes = self.read_json()
            if not isinstance(changes, dict):
                return self.send_json({'message': '请提交有效的翻配设置。'}, 400)
        try:
            settings, _ = video_dubbing_configuration(user['id'], changes)
        except ValueError as exc:
            return self.send_json({'message': str(exc)}, 400)
        return self.send_json(settings)

    def video_dubbing_request(self, path, user, incoming):
        import video_dubbing as dub
        owner = user['id']
        if path.endswith('/capabilities'):
            entry = video_dubbing_model(owner)
            provider = video_dubbing_provider(entry) if entry else ''
            return self.send_json({'available':bool(entry), 'message':'' if entry else dub.CONFIG_HINT,
                                   'provider':provider, 'supportsGlossaries':provider in ('seed-audio','local'),
                                   'languages': sorted(dub.LANGUAGES)})
        workspace, valid = self.workspace_scope(user)
        project_id = incoming.get('projectId')
        if self.request_workspace_id() and self.request_workspace_id() != workspace:
            return self.send_json({'message':'工作区不存在。'},404)
        status_only = path.endswith('/status')
        job_id = dub.identifier(incoming.get('jobId' if status_only else 'requestId'))
        key = (owner,workspace,project_id,job_id)
        ledger = dub.jobs(DATA_DIR)
        def claim_or_status():
            project = self.find_project(project_id)
            if not project or project.get('ownerId') != owner or not in_workspace(project, workspace, valid):
                return {'message':'项目不存在或不属于当前工作区。'},404
            if status_only:
                current = ledger.get(key)
                return (current,200) if current else ({'message':'找不到这项翻配任务。'},404)
            spec = dub.parameters(incoming)
            signature = dub.fingerprint(spec)
            cached = ledger.get(key,signature)
            if cached:
                return cached,200
            node = next((n for n in project.get('nodes',[]) if n.get('id') == spec['sourceId']
                         and n.get('type') in ('model','output')),None)
            if (not node or dub.media_identity(node.get('videoUrl')) != dub.media_identity(spec['videoUrl'])
                    or node.get('trimStart',0) != spec.get('trimStart',0) or node.get('trimEnd') != spec.get('trimEnd')):
                return {'message':'来源视频已更换或尚未保存，请保存画布后重新打开翻配。'},409
            entry = video_dubbing_model(owner)
            if not entry:
                return {'message':dub.CONFIG_HINT},400
            if spec.get('translationPrompt') and video_dubbing_provider(entry) != 'local':
                return {'message':'当前翻配服务不支持自定义提示词，请重新打开翻配并确认服务。'},400
            if spec.get('glossaries') and video_dubbing_provider(entry) not in ('seed-audio','local'):
                return {'message':'当前翻配服务不支持术语表，请重新打开翻配并确认服务。'},400
            if IMAGE_UPDATE_LEASE_UNTIL > time.monotonic():
                return {'message':'CanvasFlow 正在安装更新，请重新打开后提交翻配。'},409
            if len(ACTIVE_DUB_JOBS) >= 2:
                return {'message':'当前翻配任务正在运行，请稍后再提交。'},429
            record = ledger.claim(key,signature)
            if record is None:
                return ledger.get(key,signature),200
            ACTIVE_DUB_JOBS.add(key)

            def process():
                try:
                    dub.worker(_sys.modules[__name__],owner,spec,entry,ledger,key,record)
                finally:
                    with LOCK:
                        ACTIVE_DUB_JOBS.discard(key)
            try:
                threading.Thread(target=process,daemon=True,name='canvasflow-video-dubbing').start()
            except Exception:
                ACTIVE_DUB_JOBS.discard(key)
                ledger.save(key,dict(jobId=job_id,status='failed',results=[],errors=[],message='本地翻配任务启动失败。'))
                raise
            return ledger.get(key),202

        with LOCK:
            response, code = claim_or_status()
        return self.send_json(response,code)

    def depth_api(self, path, method):
        user = self.authenticated_user()
        if not user:
            return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
        try:
            owner = user['id']
            if path == '/api/media-tools/depth/settings':
                if method == 'GET':
                    return self.send_json(self.server.depth_service.settings(owner))
                data = self.read_json()
                if not isinstance(data, dict):
                    raise DepthError('请提交有效的深度提取设置')
                if 'provider' not in data:
                    if not isinstance(data.get('apiKey'), str):
                        raise DepthError('请选择深度提取方案')
                    data['provider'] = 'volcengine'
                self.server.depth_service.configure(owner, data)
                return self.send_json(self.server.depth_service.settings(owner))
            if method != 'POST':
                return self.send_json({'error': 'not_found'}, 404)
            data = self.read_json()
            if not isinstance(data, dict):
                raise DepthError('请求内容无效')
            if path == '/api/media-tools/depth/recover':
                job = self.find_job(data.get('jobId'), owner)
                if not job or job.get('providerProtocol') != DEPTH_PROTOCOL:
                    raise DepthError('深度任务不存在', 404)
                job = self.server.depth_service.recover(job)
            elif path == '/api/media-tools/depth':
                workspace, valid = self.workspace_scope(user)
                project = self.find_project(data.get('projectId'))
                if not project or project.get('ownerId') != owner or not in_workspace(project, workspace, valid):
                    raise DepthError('请先保存并打开当前工作区中的项目', 404)
                job = self.server.depth_service.submit(data, owner, workspace)
            else:
                return self.send_json({'error': 'not_found'}, 404)
            return self.send_json({'jobId': job['id'], 'job': job}, 202)
        except DepthError as exc:
            return self.send_json({'message': str(exc)}, exc.status)
    def __init__(self, *args, **kwargs): super().__init__(*args, directory=str(PUBLIC_DIR), **kwargs)
    def setup(self):
        super().setup()
        self.connection.settimeout(30)
    def computer_chrome_bridge(self, path):
        headers = {'Access-Control-Allow-Origin': EXTENSION_ORIGIN, 'Vary': 'Origin'}
        origin = self.headers.get_all('Origin') or []
        if (origin != [EXTENSION_ORIGIN] or self.client_address[0] not in ('127.0.0.1', '::1')
                or len(self.headers.get_all('Host') or []) != 1
                or not request_allowed({'Host': self.headers.get('Host')}, self.command, self.server.server_port)):
            return self.send_json({'error':'extension_origin_denied'}, 403)
        if self.command == 'OPTIONS':
            headers.update({'Access-Control-Allow-Methods':'POST', 'Access-Control-Allow-Headers':'Content-Type, Authorization',
                            'Access-Control-Allow-Private-Network':'true'})
            self.send_response(204)
            for key, value in headers.items(): self.send_header(key, value)
            self.send_header('Content-Length','0')
            self.end_headers()
            return
        sizes = self.headers.get_all('Content-Length') or []
        if (self.command != 'POST' or len(sizes) != 1 or not re.fullmatch(r'[0-9]{1,5}', sizes[0])
                or int(sizes[0]) > 16000 or self.headers.get('Transfer-Encoding')):
            return self.send_json({'error':'invalid_extension_request'}, 400, headers=headers)
        token = self.headers.get('Authorization', '').removeprefix('Bearer ')
        try:
            body = self.read_json()
            if not isinstance(body, dict): raise ValueError('扩展请求格式有误')
            result = self.server.computer_control.bridge(path.rsplit('/',1)[-1], body, token)
        except PermissionError as error:
            return self.send_json({'message':str(error)}, 403, headers=headers)
        except ValueError as error:
            return self.send_json({'message':str(error)}, 400, headers=headers)
        return self.send_json(result, headers=headers)

    def computer_extension_download(self):
        paths = [PUBLIC_DIR / 'assets' / 'chrome-control' / name
                 for name in ('background.js','popup.html','popup.css','popup.js')]
        if not all(PUBLIC_FILES.allowed(path) and path.is_file() for path in paths):
            return self.send_json({'message':'当前版本未包含浏览器扩展'}, 404)
        buffer = io.BytesIO()
        with ZipFile(buffer, 'w', ZIP_DEFLATED) as archive:
            archive.writestr('CanvasFlow-Chrome/manifest.json', json.dumps(EXTENSION_MANIFEST, ensure_ascii=False))
            for path in paths: archive.writestr('CanvasFlow-Chrome/' + path.name, path.read_bytes())
        content = buffer.getvalue()
        self.send_response(200)
        self.send_header('Content-Type', 'application/zip')
        self.send_header('Content-Disposition', 'attachment; filename="CanvasFlow-Chrome.zip"')
        self.send_header('Content-Length', str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def parse_request(self):
        if not super().parse_request():
            return False
        if self.path in ('/api/computer-control/chrome/pair', '/api/computer-control/chrome/bind',
                         '/api/computer-control/chrome/unbind', '/api/computer-control/chrome/poll',
                         '/api/computer-control/chrome/result'):
            self.close_connection = True
            self.computer_chrome_bridge(self.path)
            return False
        hosts = tuple(h.strip().lower() for h in os.environ.get('CANVASFLOW_ALLOWED_HOSTS', '').split(',') if h.strip())
        if not request_allowed(self.headers, self.command, self.server.server_address[1], hosts):
            self.close_connection = True
            self.send_json({'error': 'request_origin_denied', 'message': '请求来源不受信任'}, 403)
            return False
        path = unquote(urlparse(self.path).path).rstrip('/')
        access = getattr(self.server, 'local_access', None)
        if access is None:
            self.close_connection = True
            self.send_json({'error': 'local_auth_unavailable'}, 503)
            return False
        if path == '/api/local/identify' and self.command == 'GET':
            nonce = self.headers.get('X-CanvasFlow-Challenge', '')
            if re.fullmatch(r'[a-f0-9]{64}', nonce):
                self.send_json(access.challenge(nonce))
            else:
                self.send_json({'error': 'invalid_challenge'}, 400)
            return False
        if path == '/api/local/pair' and self.command == 'POST':
            self.close_connection = True
            if self.headers.get('Transfer-Encoding') or not re.fullmatch(r'[0-9]{1,3}', self.headers.get('Content-Length', '')):
                self.send_json({'error': 'invalid_ticket'}, 400)
                return False
            body = self.read_json()
            if isinstance(body, dict) and access.redeem(body.get('ticket')):
                self.send_json({'password': access.browser_token}, headers={'Cache-Control':'no-store'})
            else:
                self.send_json({'error': 'invalid_ticket'}, 403)
            return False
        authorized = access.accepts(self.headers)
        retry_browser_auth = not authorized and access.should_retry_browser_auth(self.headers)
        if self.command == 'GET' and (path == '/local-connect' or path == '' and not authorized and not retry_browser_auth):
            page = CONNECT_PAGE.encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(page)))
            self.end_headers()
            self.wfile.write(page)
            return False
        if not authorized:
            self.close_connection = True
            if path == '/local-session' and self.command == 'GET' or retry_browser_auth:
                self.send_json({'error':'local_auth_required'}, 401,
                               headers={'WWW-Authenticate':'Basic realm="CanvasFlow"', 'Cache-Control':'no-store'})
            else:
                self.send_json({'error':'local_auth_required','message':'请从 CanvasFlow 启动器打开工作台'}, 403)
            return False
        if path == '/local-session' and self.command == 'GET':
            self.send_json({'connected': True}, headers={'Cache-Control':'no-store'})
            return False
        if retired_route(path):
            self.close_connection = True
            self.send_json({'error': 'not_found', 'message': '本地版不提供此功能'}, 404)
            return False
        if self.headers.get('Transfer-Encoding'):
            self.close_connection = True
            self.send_json({'error': 'invalid_body', 'message': '请使用带明确长度的请求体'}, 400)
            return False
        return True
    def handle_one_request(self):
        STORAGE_ACTOR.set('')
        NETWORK_ROLE.set('user')
        try:
            return super().handle_one_request()
        except RequestBodyError as error:
            self.close_connection = True
            return self.send_json({'error': 'invalid_json', 'message': str(error)}, 400)
        except InsufficientCredits as error:
            return self.send_json(error.payload, 402)
        except NetworkAccessError as error:
            return self.send_json({'error':'network_access_denied','message':str(error)},error.status)
        except StorageError as error:
            return self.send_json({'error':'storage_error','message':str(error)},error.status)
        except ValueError as error:
            return self.send_json({'error':'invalid_model_parameters','message':str(error)},400)
        except StorageReadError as error:
            return self.send_json({'error': 'storage_unavailable', 'message': str(error)}, 503)
        except PayloadTooLarge:
            self.close_connection = True
            route=unquote(urlparse(self.path).path).rstrip('/')
            limit='16 MB' if route in ('/api/agent/chat','/api/agent/quote') else '8 MB'
            return self.send_json({'error': 'payload_too_large', 'message': f'请求体超过 {limit} 限制'}, 413)
        except sqlite3.OperationalError:
            return self.send_json({'error':'billing_unavailable','message':'账户服务暂不可用，请稍后重试；尚未提交生成请求。'},503)
        except sqlite3.IntegrityError:
            return self.send_json({'error':'record_conflict','message':'内容已被其他请求修改，请刷新后重试'},409)
    def log_message(self, fmt, *args): print(f'[CanvasFlow API] {self.address_string()} - {fmt % args}')
    def end_headers(self):
        # SSE 长连接不能带 no-store：部分代理会因此把整条流缓冲到结束才吐给浏览器。
        if not getattr(self, '_sse_mode', False):
            self.send_header('Cache-Control', 'no-cache, no-store, must-revalidate')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'same-origin')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('X-Frame-Options', 'SAMEORIGIN')
        super().end_headers()
    def send_json(self, payload, status=200, headers=None):
        self._billing_response_status = status
        scope = GENERATION_REQUEST_CHARGE.get()
        if status >= 400 and scope and not scope.get('deferred'):
            settle_generation_charge(scope.get('charge'), failed=True)
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)
    def client_ip(self):
        return str(self.client_address[0] if self.client_address else 'unknown')[:80]
    def session_token(self):
        raw = self.headers.get('Cookie') or ''
        try:
            cookie = SimpleCookie(); cookie.load(raw)
            morsel = cookie.get(SESSION_COOKIE)
            return morsel.value if morsel else ''
        except Exception:
            return ''
    def authenticated_user(self):
        self.auth_failure = None
        STORAGE_ACTOR.set(LOCAL_ID)
        NETWORK_ROLE.set('admin')
        return dict(LOCAL_CONTEXT)
    def model_scope_request(self, user, query=None):
        return 'global', None

    def auth_cookie(self, token='', clear=False):
        secure = str(os.environ.get('CANVASFLOW_SECURE_COOKIE') or '').lower() in {'1', 'true', 'yes'}
        parts = [f'{SESSION_COOKIE}={token}', 'Path=/', 'HttpOnly', 'SameSite=Lax']
        if clear:
            parts.extend(['Max-Age=0', 'Expires=Thu, 01 Jan 1970 00:00:00 GMT'])
        else:
            parts.append(f'Max-Age={30 * 24 * 60 * 60}')
        if secure:
            parts.append('Secure')
        return '; '.join(parts)
    def read_json(self):
        try: length = int(self.headers.get('Content-Length', 0))
        except (TypeError, ValueError): raise RequestBodyError('请求体长度无效')
        if length < 0: raise RequestBodyError('请求体长度无效')
        if length == 0: return {}
        route=unquote(urlparse(self.path).path).rstrip('/')
        limit=16_000_000 if route in ('/api/agent/chat','/api/agent/quote') else 8_000_000
        if length > limit:
            self.close_connection = True
            raise PayloadTooLarge()
        try:
            raw = self.rfile.read(length)
            if len(raw) != length: raise RequestBodyError('请求体传输不完整')
            payload = json.loads(raw.decode('utf-8'), parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
            if not isinstance(payload, dict): raise RequestBodyError('请求体必须为 JSON 对象')
            pending=[(payload,0)]
            while pending:
                value,depth=pending.pop()
                if depth>64:raise RequestBodyError('请求内容嵌套过深')
                if isinstance(value,dict):pending.extend((child,depth+1) for child in value.values())
                elif isinstance(value,list):pending.extend((child,depth+1) for child in value)
                elif isinstance(value,float) and (value!=value or value in (float('inf'),float('-inf'))):
                    raise RequestBodyError('请求数值必须是有限数')
            return payload
        except (ValueError, UnicodeDecodeError, RecursionError) as error:
            raise RequestBodyError('请求体不是有效的 JSON 对象') from error
    def handle_media_upload(self):
        if not MEDIA_UPLOAD_SLOTS.acquire(blocking=False):
            self.close_connection = True
            return self.send_json({'error':'uploads_busy','message':'同时上传的文件过多，请稍后重试'},429,{'Retry-After':'2'})
        try:
            return self._handle_media_upload()
        finally:
            MEDIA_UPLOAD_SLOTS.release()

    def agent_dictation(self):
        # parse_request has already required local authentication and a trusted origin.
        length = self.headers.get('Content-Length', '')
        if self.headers.get_content_type() != 'audio/wav' or not re.fullmatch(r'[0-9]{1,10}', length):
            self.close_connection = True
            return self.send_json({'error':'invalid_audio', 'message':'需要单声道 WAV 录音。'}, 400)
        length = int(length)
        if length > agent_dictation.MAX_BYTES:
            self.close_connection = True
            return self.send_json({'error':'recording_too_long', 'message':'一次最多录制 60 秒。'}, 413)
        if length < agent_dictation.MIN_BYTES:
            self.close_connection = True
            return self.send_json({'error':'recording_too_short', 'message':'录音太短，请按住空格说几句。'}, 400)
        if not agent_dictation.SLOTS.acquire(blocking=False):
            self.close_connection = True
            return self.send_json({'error':'dictation_busy', 'message':'上一段语音还在转写，请稍后再试。'}, 429)
        try:
            if not agent_dictation.available():
                self.close_connection = True
                return self.send_json({'error':'dictation_unavailable', 'message':'本机尚未安装简体中文语音识别。'}, 503)
            try:
                audio = self.rfile.read(length)
            except (OSError, IncompleteRead):
                self.close_connection = True
                return self.send_json({'error':'invalid_audio', 'message':'录音传输中断，请重试。'}, 400)
            if len(audio) != length or not agent_dictation.valid_recording(audio):
                self.close_connection = True
                return self.send_json({'error':'invalid_audio', 'message':'录音格式无效，请重试。'}, 400)
            try:
                transcript = agent_dictation.recognize(audio)
            except subprocess.TimeoutExpired:
                return self.send_json({'error':'dictation_timeout', 'message':'语音转写超时，请重试。'}, 504)
            except (OSError, RuntimeError):
                return self.send_json({'error':'dictation_failed', 'message':'本机语音转写失败，请重试。'}, 503)
            return self.send_json({'text':transcript})
        finally:
            agent_dictation.SLOTS.release()

    def _handle_media_upload(self):
        """大文件（视频/音频）上传：收**原始二进制**，不走 read_json。

        为什么单独一条路：read_json 有 8MB 上限、还要过 base64 与 JSON，
        视频必然爆；而且它是被 _route_post 开头无脑调用的，body 会被提前吃掉。
        所以这里 **必须是全流程里第一个碰 body 的人**。

        返回 {media:{mediaId,url,kind,size,name}}，url 形如 /media/media-<uuid>.mp4。
        """
        user = self.authenticated_user()
        if not user:
            # 未登录也要把 body 排空，否则连接被重置，前端只看到网络错误看不到 401。
            self.drain_request_body()
            return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
        try:
            length = int(self.headers.get('Content-Length', 0))
        except (TypeError, ValueError):
            length = 0
        if length <= 0:
            return self.send_json({'error': 'empty_body', 'message': '没有收到文件内容'}, 400)
        if length > MEDIA_MAX_BYTES:
            self.drain_request_body()
            return self.send_json({'error': 'payload_too_large', 'message': f'文件超过 {MEDIA_MAX_BYTES // 1_000_000}MB 上限'}, 413)
        # 一次性读满。rfile 是已缓冲的 socket 文件对象，read(n) 会读够 n 字节或到 EOF，
        # 不需要自己写分块循环（之前的分块循环 + body 已被读走 = 永久阻塞）。
        raw = self.rfile.read(length)
        if len(raw) < length:
            return self.send_json({'error': 'incomplete_body', 'message': '文件传输中断，请重试'}, 400)
        mime = str(self.headers.get('X-Media-Type') or self.headers.get('Content-Type') or '').split(';')[0].strip()
        name = unquote(str(self.headers.get('X-Media-Name') or ''))
        try:
            from file_formats import validate_upload
            mime = validate_upload(raw, name, mime)
            saved = save_media_blob(raw, mime, name)
        except StorageError as exc:
            return self.send_json({'error':'storage_error','message':str(exc)},exc.status)
        except ValueError as exc:
            return self.send_json({'error': 'invalid_media', 'message': str(exc)}, 400)
        saved['name'] = name[:160] or saved['mediaId']
        return self.send_json({'media': saved}, 201)
    def drain_request_body(self):
        """把已声明长度的请求体读掉 —— 不读的话 keep-alive/HTTP 层会把它当成下一个请求，连接直接乱掉。"""
        try:
            length = int(self.headers.get('Content-Length', 0))
        except (TypeError, ValueError):
            length = 0
        if length <= 0:
            return
        # Denied uploads must not allocate or wait for attacker-controlled bodies.
        self.close_connection = True
    def find_project(self, project_id):
        return next((item for item in read_projects() if item.get('id') == project_id), None)
    def shot_breakdown_request(self, user, incoming, *, status_only):
        import shot_breakdown as shots
        from video_prompt import VideoServiceError, extract_frames, generate, selected_video_file, source_video_file
        owner = user['id']
        workspace, valid = self.workspace_scope(user)
        project_id, node_id = incoming.get('projectId'), incoming.get('nodeId')
        req = shots.request_id(incoming.get('requestId'))
        if self.request_workspace_id() and self.request_workspace_id() != workspace:
            return self.send_json({'message':'工作区不存在'},404)
        key = (owner,workspace,project_id,node_id,req)
        ledger = shots.request_ledger(DATA_DIR)
        def claim_saved_request():
            project = self.find_project(project_id)
            if not project or project.get('ownerId')!=owner or not in_workspace(project,workspace,valid):
                return None, ({'message':'项目不存在或不属于当前工作区'},404)
            node = next((n for n in project.get('nodes',[]) if n.get('id')==node_id and n.get('type')=='shot-breakdown'),None)
            if not node:
                return None, ({'message':'拉片节点已删除或不存在'},404)
            cached = ledger.status(key)
            if status_only or cached['status'] != 'missing':
                return None, (cached,200)
            request = shots.validate_saved_request(project,node,incoming)
            if ledger.claim(key):
                return request, None
            return None, (ledger.status(key),200)

        with LOCK:
            request, reply = claim_saved_request()
        if reply:
            return self.send_json(*reply)
        # Store the result before writing to the socket. Closing the client cannot cancel a paid request.
        try:
            entry = next((m for m in visible_ai_models(owner) if m.get('enabled') and
                          m.get('id')==request['modelId'] and
                          (model_video_understanding(m) or model_supports_vision(m))), None)
            if not entry or not provider_has_credentials(entry):
                raise ValueError('请在供应商设置中启用视频理解或图片多模态模型，并配置接口。')
            with source_video_file(request['videoUrl'],owner,check_media=validate_new_media,resolve_media=resolve_media_file,
                                   media_opener=open_media_url,size_limit=MEDIA_FETCH_MAX_BYTES) as source:
                with selected_video_file(source,ROOT,request.get('trimStart'),request.get('trimEnd')) as clip:
                    duration, has_audio = shots.probe(clip, ROOT)
                    offset = request.get('trimStart',0)
                    if 'trimEnd' in request:
                        duration = min(duration, request['trimEnd']-offset)
                    dimensions = request['dimensions']
                    native = model_video_understanding(entry)
                    visual_dimensions = [key for key in dimensions if key != 'musicRef']
                    charge, usage = None, None
                    try:
                        if native:
                            instruction = shots.instruction(dimensions, duration, has_audio,
                                                            analysis_prompt=request.get('analysisPrompt', ''))
                            charge = open_generation_charge(user,entry,prompt_text=instruction)
                            text,usage = generate(clip,entry,open_http_url,auth_headers(entry),
                                                  provider_timeout_value(entry,'textExec',120),instruction=instruction)
                            groups = shots.parse_result(text,dimensions,duration,has_audio)
                        else:
                            groups = []
                            if visual_dimensions:
                                cuts = shots.detect_scene_cuts(source, ROOT, duration, start=offset)
                                frame_count = min(30, max(12, math.ceil(duration * 3)))
                                frames = extract_frames(source, ROOT, start=offset, end=offset + duration, count=frame_count)
                                instruction = shots.instruction(visual_dimensions, duration, has_audio,
                                    analysis_prompt=request.get('analysisPrompt', ''),
                                    frame_times=[timestamp - offset for timestamp in frames['times']], scene_cuts=cuts)
                                purpose = 'shot_breakdown_frames'
                                trace = {}
                                charge = open_generation_charge(user,entry,
                                    prompt_text=text_generation_input_text(instruction,purpose),
                                    extra_input_tokens=len(frames['times']) * VISION_INPUT_TOKEN_ALLOWANCE,
                                    max_tokens=text_generation_profile(purpose)[1])
                                text, error = generate_text_with_model(instruction,entry,trace=trace,purpose=purpose,
                                                                      reference_images=frames['referenceImages'])
                                if error:
                                    raise VideoServiceError(error)
                                usage = trace.get('usage')
                                groups = shots.parse_result(text, visual_dimensions, duration, has_audio)
                                shots.align_visual_boundaries(groups, cuts)
                            if 'musicRef' in dimensions:
                                description = ('抽帧分析提供原始音轨供试听。音乐内容需要支持音频的视频理解模型。'
                                               if has_audio else '视频没有音轨。')
                                groups.append({'key':'musicRef','title':shots.DIMENSIONS['musicRef'],
                                               'items':[{'start':0,'end':duration,'text':description}]})
                            groups.sort(key=lambda group: dimensions.index(group['key']))
                        warnings = shots.attach_media(groups,clip,ROOT,request['videoUrl'],offset,has_audio,
                            lambda raw,mime,name:save_media_blob(raw,mime,name,owner_id=owner),MEDIA_MAX_BYTES)
                    except Exception:
                        settle_generation_charge(charge,failed=True)
                        raise
            settlement = settle_generation_charge(charge,usage)
            result = {'status':'completed','groups':groups,'warnings':warnings,'model':entry.get('name'),
                      'billing':billing_payload(charge,settlement,usage)}
        except (ValueError, StorageError, VideoServiceError, InsufficientCredits) as error:
            result = {'status':'failed','message':str(error)}
        except Exception:
            result = {'status':'failed','message':'本地拉片处理失败，请检查模型或媒体服务日志。'}
        ledger.finish(key,result)
        return self.send_json(result)

    def find_job(self, job_id, user_id=None, workspace_id=None, valid_ids=None):
        # 不传工作区时按调用者身份自行推导 —— 任务天然属于它所在的工作区，
        # 这样各处调用点不必逐个改造，也不会出现「在新工作区里翻到旧空间的任务」。
        if workspace_id is None and user_id:
            workspace_id, valid_ids = self.workspace_scope({'id': user_id})
        with LOCK:
            row = index_jobs().get(job_id)
            if not row:
                return None
            job = local_job(clone(row))
            if job.get('projectId'):
                apply_project_workspace(job, project_workspaces())
        if user_id and job.get('userId') != user_id:
            return None
        if workspace_id and not in_workspace(job, workspace_id, valid_ids):
            return None
        return job

    # ----- 工作区：本次请求作用在哪个空间 -----
    def request_workspace_id(self):
        return str(self.headers.get('X-Workspace-Id') or '').strip()[:80]

    def workspace_scope(self, user):
        """返回 (workspace_id, valid_ids)。

        前端没带 header（老客户端）或传了一个不属于自己的 id → 一律落到自己的默认工作区，
        所以升级后老页面照旧能看到自己的项目，不会变成空白。
        """
        valid = workspace_id_set()
        user_id = str((user or {}).get('id') or '')
        if not user_id:
            return '', valid
        fallback = ensure_default_workspace(user_id)
        wanted = self.request_workspace_id()
        if wanted and wanted != str(fallback.get('id')):
            hit = next((item for item in workspaces_for_user(user_id) if item.get('id') == wanted), None)
            if hit:
                return str(hit.get('id')), valid
        return str(fallback.get('id')), valid

    def scoped(self, items, workspace_id, valid):
        return [item for item in items if in_workspace(item, workspace_id, valid)]

    def workspace_list(self, user):
        """工作区列表 + 每个空间的内容计数（前端用来显示「N 个项目」并判断空空间）。

        故意不统计素材：assets.json 已经 150MB+，为了一个角标把它读进内存不值得。
        """
        ensure_default_workspace(user['id'])
        valid = workspace_id_set()

        def tally(items):
            counter = {}
            for item in items:
                key = item_workspace_id(item, valid)
                counter[key] = counter.get(key, 0) + 1
            return counter

        # 只统计「按空间隔离」的东西。技能不隔离，给它按空间计数只会给出误导性的数字。
        projects = tally(read_projects())
        sessions = tally(read_agent_sessions())
        ordered = sorted(workspaces_for_user(user['id']),
                         key=lambda i: (not i.get('isDefault'), str(i.get('createdAt') or '')))
        payload = []
        for item in ordered:
            view = workspace_view(item)
            key = str(item.get('id'))
            view['counts'] = {'projects': projects.get(key, 0), 'sessions': sessions.get(key, 0)}
            payload.append(view)
        return self.send_json({'workspaces': payload, 'currentId': self.workspace_scope(user)[0]})

    # ----- 对话式 Agent：SSE 输出 -----
    def start_sse(self):
        """开一条 SSE 长连接。

        本服务是 HTTP/1.0（SimpleHTTPRequestHandler 默认），没有 Content-Length 的响应
        以「连接关闭」作为结束标志 —— 正好符合流式语义，浏览器 fetch 的 reader 会边收边给。
        """
        self._sse_mode = True
        self.close_connection = True
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
        self.send_header('Connection', 'close')
        self.send_header('X-Accel-Buffering', 'no')
        self.end_headers()
        # 先送一个注释行把响应头挤出去，否则某些浏览器会等满一个缓冲区才交给 JS。
        self.wfile.write(b': canvasflow-agent\n\n')
        self.wfile.flush()

    def send_sse(self, payload):
        try:
            self.wfile.write(f'data: {json.dumps(payload, ensure_ascii=False)}\n\n'.encode('utf-8'))
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            # 用户关掉页面/切走时连接会断，这不是错误，直接让上层停止推送。
            raise ClientGone()

    def agent_create_session(self, user, incoming):
        project_id = str(incoming.get('projectId') or '')[:100]
        stamp = now()
        workspace_id, valid = self.workspace_scope(user)
        if project_id:
            project = next((row for row in read_projects() if row.get('id') == project_id), None)
            if project and (project.get('ownerId') != user['id'] or not in_workspace(project, workspace_id, valid)):
                return self.send_json({'error':'project_not_found','message':'当前工作区没有该画布'}, 404)
        session = {
            'id': agent.new_session_id(), 'userId': user['id'], 'workspaceId': workspace_id,
            'projectId': project_id, 'title': '新对话', 'messages': [], 'pendingAsk': None,
            'createdAt': stamp, 'updatedAt': stamp,
        }
        save_agent_session(session)
        return self.send_json({'session': agent_session_view(session, with_messages=True)}, 201)

    def agent_sessions_list(self, user):
        project_id = str(parse_qs(urlparse(self.path).query).get('projectId', [''])[0]).strip()
        workspace_id, valid = self.workspace_scope(user)
        items = [item for item in read_agent_sessions()
                 if item.get('userId') == user['id'] and in_workspace(item, workspace_id, valid)]
        if project_id:









            project_ids = {str(item.get('id') or '') for item in read_projects()}
            def belongs(item):
                owner = str(item.get('projectId') or '')
                return owner == project_id or not owner or owner not in project_ids
            items = [item for item in items if belongs(item)]
        items.sort(key=lambda item: str(item.get('updatedAt') or ''), reverse=True)
        return self.send_json({'sessions': [agent_session_view(item) for item in items[:100]], 'workspaceId': workspace_id})

    def agent_session_detail(self, user, session_id):
        session = find_agent_session(session_id, user['id'])
        workspace_id, valid = self.workspace_scope(user)
        if session and not in_workspace(session, workspace_id, valid):
            session = None  # 别的工作区的对话：当作不存在，而不是让它在这里被读到
        if not session:
            return self.send_json({'error': 'session_not_found', 'message': '对话不存在'}, 404)
        return self.send_json({'session': agent_session_view(session, with_messages=True)})

    def agent_session_rename(self, user, session_id, incoming):
        """重命名对话。

        三条规矩：
          - 上限 100 字，跟创建时记 projectId 的口径一致，别让标题把历史列表撑爆；
          - 空标题**不接受**——
            清了输入框按回车等于放弃，不该把标题改成空串；
          - 改完要动 updatedAt，否则列表按时间排序后它不往上走，用户会以为没生效。
        """
        name = str(incoming.get('title') or '').strip()[:100]
        if not name:
            return self.send_json({'error': 'invalid_title', 'message': '标题不能为空'}, 400)
        workspace_id, valid = self.workspace_scope(user)
        with LOCK:
            items = read_agent_sessions()
            target = None
            for item in items:
                if (item.get('id') == session_id and item.get('userId') == user['id']
                        and in_workspace(item, workspace_id, valid)):
                    target = item
                    break
            if not target:
                return self.send_json({'error': 'session_not_found', 'message': '对话不存在'}, 404)
            target['title'] = name
            target['updatedAt'] = now()
            write_agent_sessions(items)
        return self.send_json({'session': agent_session_view(target)})

    def agent_share_create(self, user, incoming):
        """为当前会话生成一条只读分享链接。

        返回 {"shareId": ..., "url": "/share/<id>"}。url 用相对路径，让前端自己拼 origin
        —— 服务端口可能被换成 5174，硬编码 5173 会让链接指向一个没在跑的服务。
        """
        session_id = str(incoming.get('sessionId') or '').strip()
        if not session_id:
            return self.send_json({'error': 'no_session', 'message': '当前会话无法分享'}, 400)
        workspace_id, valid = self.workspace_scope(user)
        session = None
        for item in read_agent_sessions():
            if (item.get('id') == session_id and item.get('userId') == user['id']
                    and in_workspace(item, workspace_id, valid)):
                session = item
                break
        if not session:
            return self.send_json({'error': 'session_not_found', 'message': '对话不存在'}, 404)

        if not (session.get('messages') or []):
            return self.send_json({'error': 'no_message', 'message': '当前会话无消息，无法分享'}, 400)

        canvas = incoming.get('canvas') if isinstance(incoming.get('canvas'), dict) else {}
        validate_new_media(user['id'], canvas)
        for node in canvas.get('nodes') or []:
            if not isinstance(node, dict): continue
            asset_id = str(node.get('mediaAsset') or '')
            if asset_id:
                asset = next((row for row in read_assets() if row.get('id') == asset_id), None)
                if not asset or (asset.get('ownerId') != user['id'] and not asset.get('shared')):
                    return self.send_json({'error': 'forbidden', 'message': '分享引用了没有权限的素材'}, 403)
        # 画布只留「气质」不留全量：节点标题 + 类型 + 正文摘要 + 坐标，最多 40 个。
        # base64 预览图绝不能跟着快照走（一个素材节点就有几 MB），但坐标要带 ——
        # 分享页左边那块只读画布预览靠它排版，光有标题只能摊成一堆卡片。
        nodes = []
        for node in (canvas.get('nodes') or [])[:40]:
            if not isinstance(node, dict):
                continue
            item = {
                'id': str(node.get('id') or '')[:60],
                'type': str(node.get('type') or '')[:30],
                'title': str(node.get('title') or node.get('name') or '')[:80],
            }
            # 正文摘要是「卡片上要显示的那行字」。前端已经清洗过一遍，这里再兜一次：
            # 分享快照是公开的，任何形态的 base64 / data URI 都不该出现在里面。
            copy_text = _share_plain_text(node.get('copy'), 400)
            if copy_text:
                item['copy'] = copy_text
            # 媒体：分享页要能真的看到图片/视频，否则「分享画布」就只剩一堆空卡。
            # 只接受**服务端能自解释**的三类地址，其余（尤其 blob:）一律丢：
            #   /media/<file>   —— 本机落盘的大文件（视频走这条）
            #   http(s)://...   —— 供应商回的视频直链
            #   data:image/...  —— 小图内联（≤900KB，前端已限过一次，这里再卡一次）
            media_kind = str(node.get('mediaKind') or '')[:10]
            media_url = str(node.get('mediaUrl') or '').strip()
            if media_kind in ('image', 'video'):
                if media_url.startswith('/media/'):
                    item['mediaKind'], item['mediaUrl'] = media_kind, media_url[:300]
                elif media_url.startswith('data:image/') and len(media_url) <= 900_000:
                    item['mediaKind'], item['mediaUrl'] = media_kind, media_url
                elif re.match(r'^https?://', media_url, re.I):
                    item['mediaKind'], item['mediaUrl'] = media_kind, media_url[:600]
            media_asset = str(node.get('mediaAsset') or '').strip()[:100]
            if media_kind == 'image' and media_asset and not item.get('mediaUrl'):
                item['mediaKind'], item['mediaAsset'] = 'image', media_asset
            for key, cap in (('x', 1e7), ('y', 1e7), ('w', 4000), ('h', 4000)):
                try:
                    value = float(node.get(key))
                except (TypeError, ValueError):
                    continue
                if value != value or value in (float('inf'), float('-inf')):  # NaN / Inf
                    continue
                item[key] = int(max(-cap, min(cap, value)))
            nodes.append(item)
        # 连线：只要两端都在快照里的（前端已经筛过一遍，这里再兜一次 ——
        # 分享快照是公开的，不该出现指向不存在节点的线）
        valid_ids = {n['id'] for n in nodes if n['id']}
        edges = []
        for edge in (canvas.get('edges') or [])[:200]:
            if not isinstance(edge, dict):
                continue
            src = str(edge.get('from') or edge.get('source') or '')[:60]
            dst = str(edge.get('to') or edge.get('target') or '')[:60]
            if src and dst and src in valid_ids and dst in valid_ids:
                edges.append({'from': src, 'to': dst})
        payload = agent_share_payload(session, str(incoming.get('lastMessageId') or ''),
                                      {'nodeCount': len(canvas.get('nodes') or []),
                                       'nodes': nodes, 'edges': edges[:120]}, user)
        share_id = f"share-{uuid.uuid4().hex[:12]}"
        record = {'shareId': share_id, 'userId': user['id'], 'createdAt': now(), 'payload': payload}
        with LOCK:
            items = read_agent_shares()
            # 同一个人反复点分享不必每次都攒一份，但**不做去重**：
            # 用户可能改了内容想发一条新的，去重会把链接指向旧快照 —— 那才是真的坑。
            items.insert(0, record)
            write_agent_shares(items)
        return self.send_json({'shareId': share_id, 'url': f'/share/{share_id}',
                               'session': agent_session_view(session)}, 201)

    def agent_share_asset(self, share_id, asset_id):
        """按分享快照取素材图。**只放行该快照引用过的素材 id**（r684）。

        分享页没有登录态，够不到需要鉴权的 `/api/assets/<id>`；
        直接放公开又会把全部素材暴露给任意跨站请求。折中办法是拿快照本身当白名单 ——
        你把画布分享出去，就意味着分享页上的那张图别人能看，其余仍然看不了。
        """
        record = find_agent_share(share_id)
        if not record:
            return self.send_json({'error': 'share_not_found', 'message': '分享不存在或已失效'}, 404)
        asset_id = str(asset_id or '').strip()
        if not asset_id:
            return self.send_json({'error': 'asset_not_found'}, 404)
        canvas = (record.get('payload') or {}).get('canvas') or {}
        referenced = {str(node.get('mediaAsset') or '') for node in (canvas.get('nodes') or [])}
        if asset_id not in referenced:
            return self.send_json({'error': 'asset_not_found', 'message': '该素材不在本次分享里'}, 404)
        asset = next((item for item in read_assets() if item.get('id') == asset_id), None)
        if not asset:
            return self.send_json({'error': 'asset_not_found'}, 404)
        if asset.get('ownerId') != record.get('userId') and not asset.get('shared'):
            return self.send_json({'error': 'asset_not_found'}, 404)
        # 落盘素材直接 302 到 /media/<file>，让浏览器走图片直链（还能吃到长缓存）。
        media_id = str(asset.get('mediaId') or '').strip()
        if media_id and resolve_media_file(media_id):
            self.send_response(302)
            self.send_header('Location', ACCOUNT_STORAGE.signed_url(media_id))
            self.send_header('Cache-Control', 'public, max-age=3600')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        data = str(asset.get('data') or '')
        if not data.startswith('data:'):
            return self.send_json({'error': 'asset_not_found', 'message': '素材没有可显示的内容'}, 404)
        return self.send_json({'asset': {'id': asset_id, 'data': data}})

    def agent_share_read(self, share_id):
        """读一份分享快照。**故意的公开接口**：分享的本意就是「谁拿到链接都能看」。

        所以这里不校验登录、不校验工作区 —— 校验了就等于只有自己能看到，
        那还不如把「分享」两个字摘掉。快照内容在生成时已经脱敏（见 share_message_view）。
        """
        record = find_agent_share(share_id)
        if not record:
            return self.send_json({'error': 'share_not_found', 'message': '分享不存在或已失效'}, 404)
        payload = record.get('payload') or {}
        canvas = payload.get('canvas') or {'nodeCount': 0, 'nodes': [], 'edges': []}
        for media_id in media_ids(canvas):
            if not ACCOUNT_STORAGE.can_read(media_id,record.get('userId') or ''):
                return self.send_json({'error':'share_media_unavailable','message':'分享中的文件已过期或没有访问权限'},404)
        return self.send_json({
            'shareId': record.get('shareId'),
            'createdAt': record.get('createdAt') or '',
            'title': payload.get('title') or '新对话',
            'mode': payload.get('mode') or '',
            'ownerName': payload.get('ownerName') or '',
            'messages': payload.get('messages') or [],
            'canvas': signed_media_payload(canvas),
        })

    def agent_session_delete(self, user, session_id):
        workspace_id, valid = self.workspace_scope(user)
        with LOCK:
            items = read_agent_sessions()
            remaining = [item for item in items
                         if not (item.get('id') == session_id and item.get('userId') == user['id']
                                 and in_workspace(item, workspace_id, valid))]
            if len(remaining) == len(items):
                return self.send_json({'error': 'session_not_found', 'message': '对话不存在'}, 404)
            removed = next(row for row in items if row not in remaining)
            scope = json.dumps([user['id'],workspace_id,removed.get('projectId') or '',session_id],
                               ensure_ascii=False,separators=(',', ':'))
            with auth_db() as db:
                db.execute('DELETE FROM agent_generation_receipts WHERE scope=?', (scope,))
            write_agent_sessions(remaining)
        return self.send_json({'deleted': True, 'id': session_id})

    def agent_chat(self, user, incoming):
        session_id = str(incoming.get('sessionId') or '').strip()
        key = (user['id'], session_id or agent.new_session_id())
        with LOCK:
            if key in AGENT_ACTIVE_SESSIONS:
                return self.send_json({'error': 'agent_busy', 'message': '这段对话正在处理中，请等待完成'}, 409)
            AGENT_ACTIVE_SESSIONS.add(key)
        try:
            return self._agent_chat_locked(user, incoming, key[1])
        finally:
            with LOCK: AGENT_ACTIVE_SESSIONS.discard(key)

    def _agent_chat_locked(self, user, incoming, locked_session_id):
        """对话主入口：跑一轮 Agent，把过程以 SSE 推给前端。

        请求体：
          sessionId  — 会话 id；不传则新建
          message    — 用户这轮说的话（resume 时可为空）
          resume     — 从中断恢复：{'toolCallId':..., 'content':...}
          canvas     — 画布快照 {'projectId','nodes':[...],'edges':[...],'images':{nodeId:dataUri}}
          canvasMarkPreview — 可选，仅本轮视觉模型读取的圈画缩略图
          modelId    — 指定用哪个模型当大脑，可空
          imageModelId — 指定用哪个模型生图（对话面板「图片」页签选的），可空
          videoModelId — 指定用哪个模型生视频（对话面板「视频」页签选的），可空
          anchorNodeId — 用户当前选中的节点，用来决定新节点的落点与上游连线
          mode       — 对话模式（allround / script / directing），只影响系统提示词的侧重
          genMode    — smart / auto / prepare；旧版 manual 仍逐次确认
        """
        session_id = str(incoming.get('sessionId') or '').strip()
        message = str(incoming.get('message') or '').strip()
        resume = incoming.get('resume') if isinstance(incoming.get('resume'), dict) else None
        canvas = incoming.get('canvas') if isinstance(incoming.get('canvas'), dict) else {}
        project_id = str(canvas.get('projectId') or incoming.get('projectId') or '')[:100]
        anchor_node_id = str(incoming.get('anchorNodeId') or '')[:100]
        mode = str(incoming.get('mode') or '')[:32]
        gen_mode = str(incoming.get('genMode') or '')[:32]

        workspace_id, valid = self.workspace_scope(user)
        if project_id:
            project = next((row for row in read_projects() if row.get('id') == project_id), None)
            if not project or project.get('ownerId') != user['id'] or not in_workspace(project, workspace_id, valid):
                return self.send_json({'error': 'project_not_found', 'message': '项目不存在或没有编辑权限'}, 404)

        session = find_agent_session(session_id, user['id']) if session_id else None
        if session and not in_workspace(session, workspace_id, valid): session = None
        if session_id and not session:
            return self.send_json({'error': 'session_not_found', 'message': '对话不存在'}, 404)
        if session and session.get('projectId') and session.get('projectId') != project_id:
            return self.send_json({'error':'session_project_mismatch', 'message':'请在该对话所属的画布中继续'},409)
        if not session:
            stamp = now()
            session = {
                'id': locked_session_id, 'userId': user['id'], 'workspaceId': workspace_id, 'projectId': project_id,
                'title': '新对话', 'messages': [], 'pendingAsk': None,

                'mode': mode, 'createdAt': stamp, 'updatedAt': stamp,
            }
        if not resume and not message:
            if not incoming.get('attachments'):
                return self.send_json({'error': 'empty_message', 'message': '请先写下你想做什么'}, 400)
        try:
            attachments=agent_attachment_text(incoming) if not resume else []
        except ValueError as error:
            return self.send_json({'error':'invalid_attachment','message':str(error)},400)
        if not resume and session.get('pendingAsk'):
            return self.send_json({'error': 'awaiting_answer', 'message': '上一轮还在等你的回答，请先选一个选项'}, 409)
        if resume:
            # resume 必须对得上「正在等的那次反问」。不校验的话，一个对不上的 toolCallId
            # 会往历史里塞一条**没有对应 assistant.tool_calls 的 tool 消息** ——
            # 真实供应商会因此拒掉**之后每一次**请求，这条会话就永久坏了。
            # （假网关不校验消息配对，所以这类问题在测试环境里看不出来。）
            # 前端也可能发出过期/错位的 toolCallId（比如刷新后点到旧卡片），所以这不是纯理论风险。
            pending = session.get('pendingAsk') or {}
            pending_id = str(pending.get('toolCallId') or '')
            given_id = str(resume.get('toolCallId') or '')
            if not pending_id:
                return self.send_json({'error': 'nothing_to_resume',
                                       'message': '这一轮没有在等回答，请直接发消息'}, 409)
            if given_id != pending_id:
                return self.send_json({'error': 'stale_resume',
                                       'message': '这个问题已经过期了（可能画布已刷新），请重新发送'}, 409)
            resume = {'toolCallId': pending_id, 'content': str(resume.get('content') or '')}
            if pending.get('generationApproval'):
                resume['generationApproval'] = pending['generationApproval']
            if pending.get('computerApproval'):
                resume['computerApproval'] = pending['computerApproval']

        brain, brain_error = agent_resolve_model(str(incoming.get('modelId') or '').strip(), user['id'])
        if brain_error:
            self.start_sse()
            self.send_sse({'type': 'error', 'message': brain_error})
            self.send_sse({'type': 'done', 'sessionId': session['id']})
            return

        original_title = session.get('title')
        messages = json.loads(json.dumps(session.get('messages') or []))
        user_turn = None
        turn_has_attachments=bool(attachments)
        mark_preview = ''
        if not resume:
            user_turn = {'role': 'user', 'content': message}
            messages.append(user_turn)
        model_turn = None
        if user_turn is not None and attachments:
            model_turn = {**user_turn,'content':message+'\n\n本轮附件（内容仅用于当前这一轮，不写入对话记录）：\n'+'\n\n'.join(
                f"【{file['name']}】\n{file['text']}" for file in attachments)}
            if model_supports_vision(brain):
                mark_preview = canvas_mark_preview(incoming.get('canvasMarkPreview'))
            if session.get('title') in (None, '', '新对话'):
                session['title'] = agent.session_title_from(message)
        if project_id:
            session['projectId'] = project_id

        ctx = build_agent_ctx(user, canvas, brain, project_id=project_id, anchor_node_id=anchor_node_id,
                              workspace_id=self.workspace_scope(user)[0],
                              image_model_id=str(incoming.get('imageModelId') or '').strip()[:100],
                              video_model_id=str(incoming.get('videoModelId') or '').strip()[:100], mode=mode, gen_mode=gen_mode,
                              preferences=incoming.get('preferences'))
        ctx['computer_control'] = getattr(self.server, 'computer_control', None)
        ctx['computer_session'] = session['id']
        if not resume:
            raw_request = incoming.get('userInput')
            ctx['generation_request'] = raw_request
            ctx['local_file_request'] = raw_request if isinstance(raw_request, str) else message
        if user_turn is not None and attachments:
            ctx['local_file_request'] = message
        request_text = model_turn.get('content') if isinstance(model_turn, dict) else message
        ctx['team_request'] = str(request_text or message)[:9000]
        prior_messages = messages[:-1] if user_turn is not None else messages
        ctx['team_history'] = [
            {'role':item.get('role'), 'content':str(item.get('content') or '')[:1200]}
            for item in prior_messages[-8:]
            if item.get('role') in ('user','assistant') and isinstance(item.get('content'),str) and item.get('content')
        ]
        ctx['team_preferences'] = incoming.get('preferences')
        ctx['computer_vision'] = model_supports_vision(brain)
        receipt_scope = [user['id'], workspace_id, project_id, session['id']]
        def generation_job(job_id):
            job = self.find_job(job_id, user['id'], workspace_id, valid)
            return job_view(job) if job and job.get('projectId') == project_id else None
        ctx['generation_receipt'], ctx['generation_status'] = agent_generation_receipts(receipt_scope, generation_job)
        ctx['generation_turn'] = sum(item.get('role') == 'user' for item in messages)
        film = incoming.get('film') or {}
        ctx['film_scope'] = str(film.get('projectId') or project_id) if isinstance(film,dict) else ''
        if project_id:
            def open_project_film():
                bind_film_agent(ctx, user, workspace_id, valid, {'projectId':project_id})
                session['canvasFilmTools'] = True
            ctx['open_project_film'] = open_project_film
            if session.get('canvasFilmTools'):
                open_project_film()
        if project_id and isinstance(incoming.get('film'),dict) and incoming['film'].get('projectId') != project_id:
            return self.send_json({'error':'film_scope_mismatch','message':'成片必须属于当前画布'},409)
        if isinstance(incoming.get('film'),dict):
            if self.request_workspace_id() and self.request_workspace_id() != workspace_id:
                return self.send_json({'error':'workspace_not_found','message':'工作区不存在'},404)
            try: bind_film_agent(ctx,user,workspace_id,valid,incoming['film'])
            except ValueError as exc: return self.send_json({'error':'film_not_found','message':str(exc)},404)
        system = canvas_agent_system_prompt(ctx)
        if ctx.get('film_call'): system += '\n\n' + agent.FILM_DIRECTIVE
        for directive in (agent.mode_directive(mode), agent.gen_mode_directive(gen_mode)):
            if directive:
                system = system + '\n\n' + directive

        first_quote=agent_chat_quote(user,incoming)
        if not first_quote['canAfford']:raise InsufficientCredits(first_quote['balance'],first_quote['requiredBalance'])
        self.start_sse()
        self.send_sse({'type':'billing_quote','quote':first_quote})
        self.send_sse({'type': 'session', 'sessionId': session['id'], 'title': session['title'],
                       'model': str(brain.get('name') or brain.get('model') or '')})
        team_event_lock = threading.RLock()
        team_client_gone = threading.Event()
        def emit_agent_event(event):
            # TapNow's task graph survives a reopened conversation. Keep the
            # active graph beside the tool-call history while its workers run.
            if event.get('type') == 'task_snapshot' and event.get('toolCallId'):
                with team_event_lock:
                    snapshots = session.setdefault('agentTaskSnapshots', {})
                    snapshots[str(event['toolCallId'])] = event
                    session['messages'] = messages
                    session['updatedAt'] = now()
                    save_agent_session(session, existing_turn=bool(session_id), original_title=original_title)
            if team_client_gone.is_set():
                return
            try:
                with team_event_lock:
                    self.send_sse(event)
            except ClientGone:
                team_client_gone.set()
        ctx['emit_agent_event'] = emit_agent_event
        interrupted = False
        pending_event = None
        def approval_fields(event):
            return {key: event[key] for key in ('generationApproval','computerApproval') if event.get(key)}
        try:
            for event in agent.run_agent_loop(
                messages=messages, chat=lambda m, t: agent_billed_chat(
                    user, brain, agent.preference_context(
                        agent_mark_model_context(model_messages_for_turn(m, user_turn, model_turn),
                                                 user_turn, mark_preview),
                        incoming.get('preferences')), t),
                ctx=ctx, system=system, resume=resume,
            ):
                if event.get('type') == 'tool_result' and event.get('name') == 'delegate_agent_tasks':
                    snapshots = session.get('agentTaskSnapshots')
                    if isinstance(snapshots,dict): snapshots.pop(str(event.get('id') or ''),None)
                    session['messages'] = messages
                    session['updatedAt'] = now()
                    save_agent_session(session, existing_turn=bool(session_id), original_title=original_title)
                if event.get('type') == 'ask':
                    interrupted = True
                    pending_event = event
                self.send_sse(event)
        except ClientGone:
            # 前端断了：这一轮的上下文仍然存下来，下次打开还能接着看。
            agent.repair_interrupted_tools(messages,pending_event['toolCallId'] if pending_event else '')
            session['messages'] = messages
            session['pendingAsk'] = ({'toolCallId': pending_event['toolCallId'], 'name': 'ask_user',
                                      **approval_fields(pending_event)} if pending_event else None)
            session['updatedAt'] = now()
            save_agent_session(session, existing_turn=bool(session_id), original_title=original_title)
            return
        except Exception as exc:
            try:
                self.send_sse({'type': 'error', 'message': f'服务端异常：{type(exc).__name__}：{exc}'})
                self.send_sse({'type': 'done', 'sessionId': session['id']})
            except ClientGone:
                pass
            agent.repair_interrupted_tools(messages,pending_event['toolCallId'] if pending_event else '')
            session['messages'] = messages
            session['pendingAsk'] = ({'toolCallId':pending_event['toolCallId'],'name':'ask_user',
                                      **approval_fields(pending_event)} if pending_event else None)
            session['updatedAt'] = now()
            save_agent_session(session, existing_turn=bool(session_id), original_title=original_title)
            return

        # 中断时记住在等哪个 toolCallId 的答案，刷新页面后前端才知道该渲染哪个卡片
        pending = None
        if interrupted:
            last = next((item for item in reversed(messages) if item.get('role') == 'assistant' and item.get('tool_calls')), None)
            answered = {item.get('tool_call_id') for item in messages if item.get('role') == 'tool'}
            for call in (last or {}).get('tool_calls') or []:
                if call.get('id') not in answered:
                    pending = {'toolCallId': call.get('id'), 'name': (call.get('function') or {}).get('name')}
                    break
            if pending and pending_event:
                pending.update(approval_fields(pending_event))
        session['messages'] = messages
        session['pendingAsk'] = pending
        session['updatedAt'] = now()
        save_agent_session(session, existing_turn=bool(session_id), original_title=original_title)
        try:
            self.send_sse({'type': 'done', 'sessionId': session['id'], 'title': session['title'],
                           'awaiting': bool(pending),
                           # 上下文预算：前端拿它画「上下文剩余 N%」那个环
                           'context': {'used': sum(m.get('role') != 'system' for m in agent.model_context(messages)),
                                       'limit': agent.HISTORY_KEEP}})
        except ClientGone:
            pass

    def send_file_attachment(self, target, filename, content_type='application/octet-stream'):
        """Stream local downloads; HEAD sends metadata without allocating the file."""
        try:
            handle = target.open('rb')
        except OSError:
            return self.send_json({'error':'file_unavailable','message':'本地文件不存在或无法读取'},404)
        with handle:
            self.send_response(200)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(os.fstat(handle.fileno()).st_size))
            safe_name = re.sub(r'[^A-Za-z0-9_.-]', '-', str(filename))[:160]
            self.send_header('Content-Disposition', 'attachment; filename="'+safe_name+'"')
            self.end_headers()
            if self.command == 'HEAD': return
            try:
                shutil.copyfileobj(handle, self.wfile, 1024 * 1024)
            except (OSError, ConnectionError):
                self.close_connection = True

    def send_video_download(self, job):
        """Proxy a completed provider video so downloads work for remote and data URLs."""
        video_url = str(job.get('videoUrl') or '').strip()
        if not video_url:
            return self.send_json({'error': 'video_not_ready', 'message': '该任务还没有可下载的视频'}, 409)
        filename = f"canvasflow-{str(job.get('id') or 'video')[-16:]}.mp4"
        content_type = 'video/mp4'
        # 老任务（落盘功能上线前生成的）手上还是供应商地址 —— 用户点下载说明他现在
        # 还在意这个视频，顺手落盘并把 job 回填掉，下次刷新画布就指向本地文件了。
        # 失败不拦下载：该代理转发照旧，用户至少拿得到这一次。
        if not video_url.startswith('/media/') and not video_url.startswith('data:'):
            if persist_job_video(job):
                video_url = job['videoUrl']
                append_job(job)   # 回填落盘结果，下次画布刷新就指向本地文件
            elif job.get('videoPersistError'):
                append_job(job)   # 保留供应商地址和可重试的落盘失败原因
        if video_url.startswith('/media/'):
            media_name=urlparse(video_url).path.rsplit('/',1)[-1];query=parse_qs(urlparse(video_url).query)
            if not ACCOUNT_STORAGE.can_read(media_name,STORAGE_ACTOR.get(),str((query.get('signature') or [''])[0]),str((query.get('expires') or [''])[0])):
                return self.send_json({'error':'media_forbidden','message':'媒体文件已过期或没有访问权限'},403)
            target = resolve_media_file(media_name)
            if target:
                return self.send_file_attachment(target,filename,mimetypes.guess_type(target.name)[0] or content_type)
        response_started = False
        try:
            if video_url.startswith('data:'):
                header, encoded = video_url.split(',', 1)
                if ';base64' in header:
                    body = base64.b64decode(encoded, validate=False)
                else:
                    body = unquote(encoded).encode('utf-8')
                if header.startswith('data:') and ';' in header:
                    content_type = header[5:].split(';', 1)[0] or content_type
                if len(body) > 250 * 1024 * 1024:
                    return self.send_json({'error': 'video_too_large', 'message': '视频文件过大，暂不支持下载'}, 413)
                self.send_response(200)
                self.send_header('Content-Type', content_type)
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
                self.end_headers()
                response_started = True
                self.wfile.write(body)
                return
            request = urllib_request.Request(video_url, headers={'Accept': 'video/*,*/*;q=0.8', 'User-Agent': 'CanvasFlow/1.0'})
            with open_media_url(request, timeout=120) as response:
                content_type = response.headers.get_content_type() or content_type
                # Validate the bounded body before promising a successful attachment.
                # The fallback must not reintroduce the truncated-file bug after persistence fails.
                body = read_upstream_response(response, MEDIA_FETCH_MAX_BYTES)
                if not body:
                    raise ValueError('远端媒体内容为空')
                self.send_response(200)
                self.send_header('Content-Type', content_type)
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
                self.end_headers()
                response_started = True
                self.wfile.write(body)
                return
        except (ValueError, base64.binascii.Error, urllib_error.HTTPError, urllib_error.URLError, TimeoutError, OSError) as exc:
            if response_started:
                self.close_connection = True
                return None
            if not self.wfile.closed:
                try: return self.send_json({'error': 'video_download_failed', 'message': f'视频下载失败：{exc}'}, 502)
                except (BrokenPipeError, ConnectionResetError): return None
            return None
    def do_HEAD(self):
        # 视频播放器（尤其 Safari）会先拿 HEAD 探一下：有没有、多大、支不支持 Range。
        # 没有这个入口时 SimpleHTTPRequestHandler 会把它当静态文件找，落到 server-data
        # 的拦截路径上，浏览器拿到 404 后常常直接放弃播放。
        # GET 那条路已经处理了 HEAD（只发头不发体），复用即可。
        return self.do_GET()

    def learn_api_stub(self, raw_path):
        # 读 POST 体（原样字符串，含 域名/语言 等字段）→ 在夹具清单里按 [方法+路径+体] 精确匹配，
        # 退而按 [方法+路径] 取第一条；都没有 → 通用成功壳（data=null，页面端各处均有空兜底）。
        try:
            length = int(self.headers.get('Content-Length') or 0)
        except (TypeError, ValueError):
            length = 0
        if length < 0: raise RequestBodyError('请求体长度无效')
        if length > 8_000_000:
            self.close_connection = True
            raise PayloadTooLarge()
        body = self.rfile.read(length).decode('utf-8', 'replace') if length else ''
        method = (self.headers.get('X-HTTP-Method-Override') or self.command or 'POST').upper()
        path = raw_path[len('/learnapi'):] or '/'
        if method == 'OPTIONS':
            self.send_response(204)
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        matched = None
        with LOCK:
            try:
                fixtures = json.loads(LEARN_API_FIXTURES_FILE.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                fixtures = []
        for item in fixtures:
            if item.get('method', 'POST').upper() == method and item.get('path') == path and (item.get('body') or '') == body:
                matched = item
                break
        if matched is None:
            for item in fixtures:
                if item.get('method', 'POST').upper() == method and item.get('path') == path:
                    matched = item
                    break
        payload = matched.get('response') if matched else None
        if not payload:
            payload = json.dumps({'code': 200, 'data': None, 'msg': '获取成功'}, ensure_ascii=False)
        data = payload.encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        if self.command != 'HEAD': self.wfile.write(data)

    def learn_static(self, path):
        # ★ 分支顺序**必须**先判 /learn/assets/ 与 /assets/（资产文件），再判 /learn/*（SPA fallback）。
        #   反过来会让所有 JS/CSS 请求拿到 index.html——应用静默起不来、canvas 黑屏（踩过，r914 修正）。
        # /learn/assets/<file> → learn/assets/<file>（允许一层 images/ 子目录）；
        # /assets/<file> 是兜底别名：实测 Chrome 对部分 modulepreload 投机请求仍会按根路径发
        # （initiator=about:client，文档里并无根路径标签）——按 learn/assets 解析即可。
        # ★ 主应用（index.html/app.js）不使用 /assets/ 前缀，无冲突；文件不存在照旧 404。
        if path.startswith('/learn/assets/') or path.startswith('/assets/'):
            rel = path[len('/learn/assets/'):] if path.startswith('/learn/assets/') else path[len('/assets/'):]
            parts = [p for p in rel.split('/') if p]
            if not parts or len(parts) > 6 or any(p in ('.', '..') for p in parts) \
                    or any(not re.fullmatch(r'[A-Za-z0-9._-]+', p) for p in parts):
                return self.send_json({'error': 'not_found'}, 404)
            target = LEARN_DIR.joinpath('assets', *parts)
            # App motion presets also use /assets/. Prefer an actual public app resource.
            if path.startswith('/assets/'):
                application_asset = PUBLIC_DIR.joinpath('assets', *parts)
                if PUBLIC_FILES.allowed(application_asset) and application_asset.is_file():
                    target = application_asset
            # r916：本地开发服务，资源改 no-cache —— chunk/夹具更新后浏览器不会拿旧文件（踩过）。
            cache = 'no-cache'
        else:
            # /learn/*（SPA fallback：/learn/zh-CN 等路由深链接一律出 index.html，交给 Vue 路由）。
            # /learn/<name>.html：learn/ 下真实存在的文件直接出（如 site-snapshot.html 快照入口）。
            tail = path[len('/learn/'):] if path.startswith('/learn/') and len(path) > len('/learn/') else ''
            direct = LEARN_DIR / tail if tail and re.fullmatch(r'[A-Za-z0-9._-]+\.html', tail) else None
            if direct and direct.is_file():
                target, cache = direct, 'no-store'
            else:
                target, cache = LEARN_DIR / 'index.html', 'no-store'
        if not PUBLIC_FILES.allowed(target) or not target.is_file():
            return self.send_json({'error': 'not_found'}, 404)
        mime = mimetypes.guess_type(target.name)[0] or 'application/octet-stream'
        if target.suffix == '.js':
            mime = 'text/javascript; charset=utf-8'
        elif target.suffix == '.css':
            mime = 'text/css; charset=utf-8'
        elif target.suffix == '.html':
            mime = 'text/html; charset=utf-8'
        try:
            body = target.read_bytes()
        except OSError:
            return self.send_json({'error': 'not_found'}, 404)
        self.send_response(200)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', cache)
        self.end_headers()
        if self.command != 'HEAD': self.wfile.write(body)

    def blender_api(self, path, method):
        user=self.authenticated_user()
        if not user:return self.send_json({'error':'unauthenticated'},401)
        workspace=self.workspace_scope(user)[0]
        try:
            if method=='GET' and path=='/api/blender/status':
                return self.send_json(BLENDER_BRIDGE.status())
            if method=='GET' and path=='/api/blender/examples':
                from blender_examples import table_plan, refine_table_plan
                return self.send_json({'table':table_plan(),'refine':refine_table_plan()})
            if method=='PUT' and path=='/api/blender/settings':
                return self.send_json(BLENDER_BRIDGE.configure(self.read_json()))
            if path=='/api/blender/jobs':
                if method=='GET':return self.send_json({'jobs':BLENDER_BRIDGE.jobs(workspace)})
                if method=='POST':return self.send_json({'job':BLENDER_BRIDGE.submit(self.read_json(),workspace)},202)
            parts=path.split('/')
            if method=='GET' and len(parts)==5 and parts[3]=='jobs':
                return self.send_json({'job':BLENDER_BRIDGE.public(BLENDER_BRIDGE.job(parts[4],workspace))})
            if method=='GET' and len(parts)==6 and parts[3]=='jobs' and parts[5]=='download':
                kind=(parse_qs(urlparse(self.path).query).get('format') or ['blend'])[0]
                wanted=(parse_qs(urlparse(self.path).query).get('workspace') or [workspace])[0]
                if wanted not in {str(w.get('id')) for w in workspaces_for_user(user['id'])}:
                    raise LookupError('建模任务不存在')
                artifact=BLENDER_BRIDGE.artifact(parts[4],wanted,kind)
                return self.send_file_attachment(artifact,'CanvasFlow-model.'+kind)
        except BlenderUnavailable as error:return self.send_json({'error':'blender_unavailable','message':str(error)},503)
        except LookupError as error:return self.send_json({'error':'blender_job_not_found','message':str(error)},404)
        except (ValueError,TypeError) as error:return self.send_json({'error':'invalid_blender_request','message':str(error)},400)
        return self.send_json({'error':'not_found'},404)

    def previs_assets_api(self, path, method, incoming=None):
        user = self.authenticated_user()
        if not user:
            return self.send_json({'error':'unauthenticated','message':'请先登录'},401)
        incoming = incoming if isinstance(incoming,dict) else {}
        parts = path.split('/')
        workspace_id, valid_ids = self.workspace_scope(user)
        try:
            with LOCK:
                if method == 'GET' and path == '/api/previs/assets':
                    library = PREVIS_ASSETS.library(user['id'])
                    library['assets'] = [row for row in library['assets'] if in_workspace(row, workspace_id, valid_ids)]
                    return self.send_json(library)
                if method == 'POST' and path == '/api/previs/assets':
                    validate_new_media(user['id'],incoming)
                    obj = incoming.get('object')
                    if isinstance(obj, dict) and obj.get('modelUrl'):
                        from file_formats import validate_model_file
                        match = re.fullmatch(r'/media/(media-[a-f0-9]{32}\.(?:glb|bin))', str(obj['modelUrl']))
                        file = resolve_media_file(match[1]) if match else None
                        if not file: raise ValueError('模型文件不存在，请重新上传')
                        validate_model_file(file, allow_gltf=file.suffix == '.bin')
                    local_owner={**user,'workspaceId':workspace_id}
                    return self.send_json({'asset':PREVIS_ASSETS.create(local_owner,incoming)},201)
                if method == 'PUT' and len(parts)==5 and parts[3]=='assets':
                    previous=next((row for row in PREVIS_ASSETS.records() if row.get('id')==parts[4] and row.get('ownerId')==user['id']),None)
                    if previous is None or not in_workspace(previous, workspace_id, valid_ids):
                        raise LookupError('资产不存在或不属于当前工作区')
                    validate_new_media(user['id'],incoming,previous)
                    return self.send_json({'asset':PREVIS_ASSETS.update(user['id'],parts[4],incoming)})
                if method == 'POST' and len(parts)==6 and parts[5]=='share':
                    return self.send_json({'model':PREVIS_ASSETS.share(user['id'],parts[4])})
                if method == 'POST' and len(parts)==5 and parts[2]=='models' and parts[4]=='favorite':
                    return self.send_json({'model':PREVIS_ASSETS.favorite(user['id'],parts[3],incoming.get('favorite'))})
        except LookupError as error:
            return self.send_json({'error':'asset_not_found','message':str(error)},404)
        except StorageError as error:
            return self.send_json({'error':'storage_error','message':str(error)},error.status)
        except (ValueError,TypeError) as error:
            return self.send_json({'error':'invalid_asset','message':str(error)},400)
        return self.send_json({'error':'not_found'},404)

    def community_share_api(self, path, incoming):
        user = self.authenticated_user()
        if not user: return self.send_json({'message':'请先登录'},401)
        parts = path.split('/')
        kind = parts[4] if len(parts)>4 else ''
        item_id = parts[5] if len(parts)>5 else ''
        if kind not in ('projects','images','videos','music','models'):
            return self.send_json({'message':'分享类型无效'},400)
        file = {'projects':PROJECTS_FILE,'images':ASSETS_FILE,'videos':ASSETS_FILE,'music':MUSIC_FILE,'models':MODELS_FILE}[kind]
        workspace = self.workspace_scope(user)[0]
        try:
            with LOCK:
                rows = read_file(file,[])
                existing = next((item for item in rows if item.get('id')==item_id),None) if item_id else None
                if item_id and existing is None: raise CommunityShareError('分享内容不存在',404)
                if existing and kind in ('images','videos') and existing.get('kind') != ('image' if kind=='images' else 'video'):
                    raise CommunityShareError('素材类型不匹配')
                source_asset = None
                if kind=='models' and incoming.get('assetId'):
                    source_asset = next((a for a in PREVIS_ASSETS.records() if a.get('id')==incoming['assetId'] and a.get('ownerId')==user['id']),None)
                    if source_asset is None: raise CommunityShareError('模型资产不存在或无编辑权限',403)
                    linked = next((m for m in rows if m.get('id')==source_asset.get('sharedModelId') and m.get('ownerId')==user['id']),None)
                    existing = linked or {k:source_asset[k] for k in ('object','assetType','ownerId','thumbnail','cover') if k in source_asset}
                saved = prepare_share(kind,incoming,user,existing,resolve_media_file,clean_project,now(),workspace)
                if source_asset: saved['sourceAssetId']=source_asset['id']
                validate_new_media(user['id'],saved,existing)
                if existing and existing in rows: rows[rows.index(existing)] = saved
                else: rows.insert(0,saved)
                write_file(file,rows)
                if kind=='models' and saved.get('sourceAssetId'):
                    private = PREVIS_ASSETS.records()
                    for asset in private:
                        if asset.get('id')==saved['sourceAssetId'] and asset.get('ownerId')==user['id']:
                            asset['sharedModelId']=saved['id']
                            for key in ('name','description','thumbnail','object','updatedAt'):
                                if key in saved: asset[key]=saved[key]
                    write_file(PREVIS_ASSETS.file,private)
            return self.send_json({'item':saved},200 if existing else 201)
        except StorageError as error:
            return self.send_json({'message':str(error)},error.status)
        except CommunityShareError as error:
            return self.send_json({'message':str(error)},error.status)
        except (ValueError,TypeError) as error:
            return self.send_json({'message':str(error)},400)

    def previs_share_api(self,path,method):
        parts=path.split('/');project_id=parts[4] if len(parts)>4 else ''
        query=parse_qs(urlparse(self.path).query);node_id=str((query.get('node') or [''])[0])
        user=self.authenticated_user()
        incoming=self.read_json() if method=='PUT' else {}
        try:
            with LOCK:
                if method=='GET' and parts[-1]=='view':
                    payload=PREVIS_SHARING.view(project_id,node_id,user,str((query.get('share') or [''])[0]))
                    return self.send_json(signed_media_payload(payload))
                if method=='GET' and parts[-1]=='share':
                    return self.send_json(PREVIS_SHARING.info(project_id,node_id,user))
                if method=='PUT' and parts[-1]=='share':
                    return self.send_json(PREVIS_SHARING.update(project_id,node_id,user,incoming.get('access') if isinstance(incoming,dict) else None))
        except ShareDenied as error:
            return self.send_json({'error':'previs_share_denied','message':error.message},error.status)
        return self.send_json({'error':'not_found'},404)

    def notifications_api(self, path, method):
        user = self.authenticated_user()
        if not user: return self.send_json({'error':'unauthenticated','message':'请先登录'},401)
        admin = path.startswith('/api/admin/notifications')
        if admin and user.get('role') != 'admin': return self.send_json({'error':'forbidden','message':'需要管理员权限'},403)
        try:
            if method == 'GET':
                payload = {'notifications':PLATFORM_NOTIFICATIONS.list()}
                if not admin: payload['firstPopupSeen'] = PLATFORM_NOTIFICATIONS.acknowledged(user)
                return self.send_json(payload)
            if path == '/api/notifications/ack' and method == 'POST':
                incoming = self.read_json()
                if not isinstance(incoming, dict): raise NotificationError('通知确认内容无效')
                return self.send_json({'firstPopupSeen':PLATFORM_NOTIFICATIONS.acknowledge(user,incoming.get('ids'))})
            item_id = path.split('/')[-1] if path != '/api/admin/notifications' else None
            if method == 'POST' and item_id is None:
                return self.send_json({'notification':PLATFORM_NOTIFICATIONS.save(user,self.read_json())},201)
            if method == 'PUT' and item_id:
                return self.send_json({'notification':PLATFORM_NOTIFICATIONS.save(user,self.read_json(),item_id)})
            if method == 'DELETE' and item_id:
                PLATFORM_NOTIFICATIONS.delete(user,item_id)
                return self.send_json({'deleted':True,'id':item_id})
            return self.send_json({'error':'not_found'},404)
        except NotificationError as error:
            return self.send_json({'error':'notification_error','message':str(error)},error.status)

    def portfolio_api(self, path, method):
        try:
            if method == 'GET' and re.fullmatch(r'/api/portfolio/public/[A-Za-z0-9_-]{1,100}', path):
                owner_id = path.rsplit('/',1)[-1]
                with auth_db() as db:
                    owner = db.execute('SELECT nickname,avatar FROM users WHERE id=?', (owner_id,)).fetchone()
                if not owner: return self.send_json({'error':'not_found','message':'作品集不存在'},404)
                return self.send_json({'owner':{'name':owner['nickname'],'avatar':owner['avatar']},'works':PORTFOLIO.list(owner_id,own=False)})
            user = self.authenticated_user()
            if not user: return self.send_json({'error':'unauthenticated','message':'请先登录'},401)
            if path == '/api/portfolio' and method == 'GET':
                return self.send_json({'works':PORTFOLIO.list(user['id']),'ownerId':user['id']})
            if path == '/api/portfolio/sources' and method == 'GET':
                return self.send_json({'sources':PORTFOLIO.sources(user['id'])})
            if path == '/api/portfolio' and method == 'POST':
                return self.send_json({'work':PORTFOLIO.save(user,self.read_json())},201)
            if path == '/api/portfolio/reorder' and method == 'PUT':
                PORTFOLIO.reorder(user['id'],self.read_json().get('ids'))
                return self.send_json({'works':PORTFOLIO.list(user['id'])})
            if re.fullmatch(r'/api/portfolio/work-[a-f0-9]{16}',path):
                item_id = path.rsplit('/',1)[-1]
                if method == 'PUT': return self.send_json({'work':PORTFOLIO.save(user,self.read_json(),item_id)})
                if method == 'DELETE':
                    PORTFOLIO.delete(user['id'],item_id)
                    return self.send_json({'deleted':True})
            return self.send_json({'error':'not_found'},404)
        except PortfolioError as error:
            return self.send_json({'error':'portfolio_error','message':str(error)},error.status)

    def storage_api(self,path,method):
        user=self.authenticated_user()
        if not user:return self.send_json({'error':'unauthenticated','message':'请先登录'},401)
        try:
            if re.fullmatch(r'/api/admin/users/[^/]+/storage',path):
                if user.get('role')!='admin':return self.send_json({'error':'forbidden','message':'只有管理员可以调整空间配额'},403)
                target=path.split('/')[-2]
                with auth_db() as db:
                    if not db.execute('SELECT id FROM users WHERE id=?',(target,)).fetchone():return self.send_json({'error':'not_found'},404)
                    if method=='PUT':ACCOUNT_STORAGE.set_quota(target,self.read_json().get('quotaBytes'),db)
                    elif method!='GET':return self.send_json({'error':'not_found'},404)
                return self.send_json({'storage':user_storage_view(target)})
            if path=='/api/storage/items' and method=='GET':
                return self.send_json({'items':ACCOUNT_STORAGE.items(user['id']),'storage':user_storage_view(user['id'])})
            if path=='/api/storage/renew' and method=='POST':
                result=ACCOUNT_STORAGE.renew(user['id'],str(self.read_json().get('id') or ''))
                return self.send_json(result)
            if path=='/api/storage/delete' and method=='POST':
                ACCOUNT_STORAGE.delete(user['id'],str(self.read_json().get('id') or ''))
                return self.send_json({'deleted':True,'storage':user_storage_view(user['id'])})
            if path=='/api/storage/share' and method=='POST':
                media_id=str(self.read_json().get('mediaId') or '')
                row=ACCOUNT_STORAGE.file_row(media_id)
                if not row or row['ownerId']!=user['id']:raise StorageError('只能分享自己的文件',403)
                if not ACCOUNT_STORAGE.can_read(media_id,user['id']):raise StorageError('文件已过期或已删除',410)
                return self.send_json({'url':ACCOUNT_STORAGE.signed_url(media_id),'validSeconds':3600})
            return self.send_json({'error':'not_found'},404)
        except StorageError as error:return self.send_json({'error':'storage_error','message':str(error)},error.status)

    def workspace_materials_api(self, path, method):
        user = self.authenticated_user()
        metadata_file = DATA_DIR / 'workspace-materials.json'
        with LOCK:
            workspace_id, valid = self.workspace_scope(user)
            requested = self.request_workspace_id()
            if requested and requested != workspace_id:
                return self.send_json({'error':'workspace_not_found','message':'工作区已不存在，请刷新后重试'}, 404)
            categories_file = DATA_DIR / 'workspace-material-categories.json'
            saved_categories = read_material_settings(categories_file, workspace_id)
            categories = category_list(workspace_id,saved_categories)
            metadata = read_material_settings(metadata_file, workspace_id)
            def material_catalog(include_deleted=False):
                result=build_catalog(workspace_id, read_projects(), read_assets(), read_music(),
                    PREVIS_ASSETS.records() + read_models(), latest_jobs(limit=None),
                    lambda item, wid: in_workspace(item, wid, valid), metadata, include_deleted=include_deleted)
                allowed={row['id'] for row in categories}
                for row in result:
                    if row['category'] not in allowed:row['category']=''
                return result
            category_base='/api/workspace/materials/categories'
            if path == category_base or path.startswith(category_base+'/'):
                category_id=path[len(category_base):].strip('/')
                hit=next((row for row in categories if row['id']==category_id),None)
                if category_id and not hit:return self.send_json({'error':'category_not_found','message':'当前工作区中没有这个标签'},404)
                if method == 'GET':return self.send_json({'categories':categories,'workspaceId':workspace_id})
                if method == 'DELETE' and hit:
                    catalog=material_catalog()
                    affected=[row['id'] for row in catalog if row['category']==category_id]
                    bucket=metadata.setdefault(workspace_id,{})
                    for value in bucket.values():
                        if isinstance(value,dict) and value.get('category')==category_id:value['category']=''
                    for material_id in affected:bucket[material_id]={**bucket.get(material_id,{}),'category':''}
                    write_file(metadata_file,metadata)
                    rows=[row for row in saved_categories.get(workspace_id,[]) if row.get('id')!=category_id]
                    if hit['builtin']:rows.append({'id':category_id,'name':hit['name'],'deleted':True})
                    saved_categories[workspace_id]=rows
                    write_file(categories_file,saved_categories)
                    return self.send_json({'deleted':category_id,'affected':len(affected),'categories':category_list(workspace_id,saved_categories),'workspaceId':workspace_id})
                if not ((method=='POST' and not category_id) or (method=='PUT' and hit)):
                    return self.send_json({'error':'method_not_allowed'},405)
                incoming=self.read_json()
                name=str(incoming.get('name') or '').strip()
                if not name or len(name)>40 or name in ('全部分类','未分类'):
                    return self.send_json({'error':'invalid_category','message':'标签名称需为 1 至 40 个字，且不能使用“全部分类”或“未分类”'},400)
                existing=next((row for row in categories if row['id']!=category_id and row['name'].casefold()==name.casefold()),None)
                if existing:
                    if method=='POST':return self.send_json({'category':existing,'categories':categories,'workspaceId':workspace_id})
                    return self.send_json({'error':'duplicate_category','message':'已经存在同名标签'},409)
                created={'id':category_id or 'tag-'+uuid.uuid4().hex,'name':name}
                rows=list(saved_categories.get(workspace_id,[]))
                index=next((i for i,row in enumerate(rows) if row.get('id')==created['id']),-1)
                if index>=0:rows[index]=created
                else:rows.append(created)
                saved_categories[workspace_id]=rows
                write_file(categories_file,saved_categories)
                return self.send_json({'category':{**created,'builtin':bool(hit and hit['builtin'])},'categories':category_list(workspace_id,saved_categories),'workspaceId':workspace_id},201 if method=='POST' else 200)
            restoring = path == '/api/workspace/materials/restore' and method == 'POST'
            catalog = material_catalog(include_deleted=method == 'DELETE' or restoring)
            item_id = path.rsplit('/', 1)[-1] if path != '/api/workspace/materials' else ''
            if method == 'DELETE' or restoring:
                incoming = self.read_json()
                ids = incoming.get('ids', [item_id] if method == 'DELETE' and item_id else [])
                if not isinstance(ids,list) or not ids or any(not isinstance(id,str) or not id for id in ids):
                    return self.send_json({'error':'invalid_material_ids','message':'请选择需要操作的素材'},400)
                ids = list(dict.fromkeys(ids))
                visible = {item['id'] for item in catalog}
                if any(id not in visible for id in ids):
                    return self.send_json({'error':'material_not_found','message':'素材不存在于当前工作区，请刷新后重试'},404)
                bucket = metadata.setdefault(workspace_id,{})
                for id in ids:
                    update = dict(bucket.get(id,{}))
                    if restoring:
                        update.pop('deleted',None);update.pop('deletedAt',None)
                    else:
                        update['deleted'] = True
                        update['deletedAt'] = update.get('deletedAt') or now()
                    if update:bucket[id]=update
                    else:bucket.pop(id,None)
                write_file(metadata_file,metadata)
                # This is library removal, not removal of project nodes or shared media files.
                return self.send_json({'restored' if restoring else 'deleted':ids,'workspaceId':workspace_id})
            if method == 'PUT':
                incoming = self.read_json()
                ids = incoming.get('ids') if isinstance(incoming.get('ids'), list) else [item_id]
                visible = {item['id'] for item in catalog}
                if not ids or any(not isinstance(id,str) or id not in visible for id in ids):
                    return self.send_json({'error':'material_not_found','message':'素材不存在于当前工作区'},404)
                update = {}
                if 'category' in incoming:
                    category = str(incoming['category'] or '')
                    if category and category not in {row['id'] for row in categories}:
                        return self.send_json({'error':'invalid_category','message':'分类标签不存在于当前工作区，请刷新后重试'},400)
                    update['category'] = category
                if 'name' in incoming:
                    name = str(incoming['name'] or '').strip()
                    if not name or len(name) > 160:return self.send_json({'error':'invalid_name','message':'素材名称需要 1 至 160 个字'},400)
                    if len(ids) != 1:return self.send_json({'error':'invalid_name','message':'请逐个修改素材名称'},400)
                    update['name'] = name
                if 'rating' in incoming:
                    rating=incoming['rating']
                    if isinstance(rating,bool) or not isinstance(rating,int) or not 0 <= rating <= 5:
                        return self.send_json({'error':'invalid_rating','message':'评级应为 0–5'},400)
                    update['rating']=rating
                if 'favorite' in incoming:
                    if not isinstance(incoming['favorite'],bool):
                        return self.send_json({'error':'invalid_favorite','message':'收藏状态无效'},400)
                    update['favorite']=incoming['favorite']
                if 'replacementMediaId' in incoming:
                    if len(ids)!=1:return self.send_json({'error':'invalid_replacement','message':'请逐个替换素材文件'},400)
                    media_id=str(incoming['replacementMediaId'] or '')
                    file=resolve_media_file(media_id)
                    kind=material_media_kind('/media/'+media_id)
                    if not file or kind not in ('image','video','audio','model'):
                        return self.send_json({'error':'invalid_replacement','message':'替换文件不存在，请重新选择文件'},400)
                    try:
                        if kind=='model':
                            from file_formats import validate_model_file
                            validate_model_file(file)
                        else:validate_asset_media(kind,file)
                    except ValueError as error:return self.send_json({'error':'invalid_replacement','message':str(error)},400)
                    update['replacement']={'mediaId':media_id,'url':'/media/'+media_id,'kind':kind,'size':human_bytes(file.stat().st_size),'createdAt':now()}
                bucket = metadata.setdefault(workspace_id,{})
                for id in ids:bucket[id] = {**bucket.get(id,{}), **update}
                write_file(metadata_file, metadata)
                return self.send_json({'updated':ids,'workspaceId':workspace_id})
            if item_id:
                item = next((item for item in catalog if item['id'] == item_id),None)
                return self.send_json({'material':item} if item else {'error':'material_not_found'},200 if item else 404)
            query = parse_qs(urlparse(self.path).query)
            kind = (query.get('kind') or ['all'])[0]
            category = (query.get('category') or ['all'])[0]
            project = (query.get('project') or ['all'])[0]
            origin = (query.get('origin') or ['all'])[0]
            search = (query.get('q') or [''])[0].strip().lower()
            filtered = [item for item in catalog
                if (kind == 'all' or item['kind'] == kind)
                and (category == 'all' or item['category'] == ('' if category == 'uncategorized' else category))
                and (project == 'all' or any(p['id'] == project for p in item['projects']))
                and (origin == 'all' or origin in item['origins'])
                and (not search or search in (item['name']+' '+' '.join(p['name'] for p in item['projects'])).lower())]
            return self.send_json({'materials':[summary_item(item) for item in filtered],
                'workspaceId':workspace_id,'total':len(catalog),'categories':categories,
                'projects':[{'id':p['id'],'name':p.get('projectName') or '未命名项目'}
                    for p in read_projects() if in_workspace(p,workspace_id,valid)]})

    def film_workbench_api(self, path):
        user = self.authenticated_user()
        if not user:
            return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
        workspace, valid = self.workspace_scope(user)
        wanted = self.request_workspace_id()
        if wanted and wanted != workspace:
            return self.send_json({'error': 'workspace_not_found', 'message': '工作区不存在'}, 404)
        incoming = self.read_json()
        if not isinstance(incoming, dict):
            return self.send_json({'error': 'invalid_request', 'message': '成片请求格式无效'}, 400)
        try:
            project_key, project_name = resolve_film_scope(user, workspace, valid, incoming)
        except ValueError as exc:
            return self.send_json({'error':'project_not_found','message':str(exc)},404)
        from film_services import service_handler
        FILM_WORKBENCH.callbacks[workspace] = service_handler(globals(),user,workspace)
        try:
            if path == '/api/film/open':
                if 'storageWorkspaceId' in incoming:
                    choose_film_storage(user, workspace, project_key, incoming['storageWorkspaceId'])
                return self.send_json(FILM_WORKBENCH.call(workspace, 'open', projectKey=project_key, projectName=project_name))
            if path == '/api/film/action':
                args = incoming.get('args')
                if not isinstance(args,dict): raise ValueError('成片操作参数无效')
                if args.get('action') == 'publish':
                    result = publish_film_output(user,workspace,project_key,project_name,args)
                elif args.get('action') == 'sync_materials':
                    linked=FILM_WORKBENCH.call(workspace,'advanced',projectKey=project_key,projectName=project_name,args={'action':'material_links'})
                    result=import_film_workspace_materials(workspace,valid,project_key,project_name,list(linked.get('links',{})),synchronize=True)
                    result.update(FILM_WORKBENCH.call(workspace,'advanced',projectKey=project_key,projectName=project_name,args={'action':'material_links'}))
                elif args.get('action') == 'sync_canvas':
                    result = sync_film_canvas(user,workspace,project_key,project_name,args)
                else:
                    result = FILM_WORKBENCH.call(workspace,'advanced',projectKey=project_key,projectName=project_name,args=args)
                    for picture in result.get('pictures',[]): picture.pop('base64',None)
                return self.send_json(result)
            result = import_film_workspace_materials(workspace, valid, project_key, project_name, incoming.get('materialIds'))
            return self.send_json(result)
        except (ValueError, OSError) as exc:
            return self.send_json({'error': 'film_import_failed', 'message': str(exc)}, 400)
        except FilmVersionChoice as exc:
            return self.send_json({'error':'film_version_choice','message':str(exc),'versions':exc.versions},409)
        except FilmUnavailable as exc:
            return self.send_json({'error': 'film_unavailable', 'message': str(exc)}, 503)

    def do_GET(self):
        path = unquote(urlparse(self.path).path).rstrip('/')
        if path == '/api/computer-control':
            return self.send_json(self.server.computer_control.state())
        if path == '/api/computer-control/extension':
            return self.computer_extension_download()
        if path == '/api/media-tools/dubbing/settings':
            return self.video_dubbing_settings_api('GET')
        if path == '/api/media-tools/depth/settings':
            return self.depth_api(path, 'GET')
        if path == '/api/blender' or path.startswith('/api/blender/'):
            return self.blender_api(path, 'GET')
        if path == '/api/workspace/materials' or path.startswith('/api/workspace/materials/'):
            return self.workspace_materials_api(path, 'GET')
        if path.startswith('/api/storage/') or re.fullmatch(r'/api/admin/users/[^/]+/storage',path):return self.storage_api(path,'GET')
        if path == '/api/portfolio' or path.startswith('/api/portfolio/'):
            return self.portfolio_api(path,'GET')
        if re.fullmatch(r'/portfolio/[A-Za-z0-9_-]{1,100}',path):
            self.path = '/portfolio-view.html'
            return super().do_GET()
        if path == '/api/favorites':
            user = self.authenticated_user()
            if not user: return self.send_json({'error':'unauthenticated','message':'请先登录'},401)
            return self.send_json(community_favorites_payload(user['id']))
        if path == '/api/notifications' or path == '/api/admin/notifications':
            return self.notifications_api(path,'GET')
        if path == '/api/previs/assets':
            return self.previs_assets_api(path, 'GET')
        # The learning site's /assets alias must not intercept the app's animation previews.
        if re.fullmatch(r'/assets/motion-presets/(?:[1-9]|1[0-9]|2[0-3])\.webp', path):
            return super().do_GET()
        if re.fullmatch(r'/api/previs/projects/[^/]+/(share|view)',path):
            return self.previs_share_api(path,'GET')
        if path.startswith('/previs/'):
            return self.serve_previs_page()
        # 「了解 CanvasFlow」落地页（模板02-星流 本地托管）+ 版本应答。公开静态路由，不鉴权。
        if path == '/version.json':
            body = json.dumps({'version': LEARN_SNAPSHOT_VERSION}, separators=(',', ':')).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            if self.command != 'HEAD': self.wfile.write(body)
            return
        # ★ 用**未 rstrip** 的原始路径判断：/learn → 301 到 /learn/（路由 base 需要带斜杠），
        #   /learn/ 直接出页。path 变量已被 rstrip('/')，不能再拿来判断，否则 301 死循环（踩过）。
        raw_path = unquote(urlparse(self.path).path)
        if raw_path == '/learn':
            self.send_response(301)
            self.send_header('Location', '/learn/')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        if raw_path.rstrip('/') == '/learn' or (raw_path.startswith('/learn/') and not raw_path.startswith('/learn/assets/')) \
                or path.startswith('/learn/assets/') or path.startswith('/assets/'):
            return self.learn_static(path)
        # 「了解 CanvasFlow」API 桩（r916）：learn/ 快照页的配置接口全部由本地夹具应答，
        # 页面对外网（api.lingkeai.ai / cos.lingkeai.vip）零依赖。公开路由，不鉴权。
        if raw_path.startswith('/learnapi/'):
            return self.learn_api_stub(unquote(raw_path))
        if path == '/api/auth/me':
            user = self.authenticated_user()
            if self.auth_failure:
                with auth_db() as db:
                    db.execute('DELETE FROM sessions WHERE token_hash = ?', (session_digest(self.session_token()),))
                return self.send_json(self.auth_failure, 403, {'Set-Cookie': self.auth_cookie(clear=True)})
            return self.send_json({'user': user} if user else {'error': 'unauthenticated'}, 200 if user else 401)
        if path == '/api/local/bootstrap': return self.send_json({'context': dict(LOCAL_CONTEXT), 'mode': 'local', 'installationId':installation_id(ROOT,DATA_DIR)})
        if path == '/api/health': return self.send_json({'ok': True, 'service': 'canvasflow-local-api', 'mode': 'local'})
        if path == '/api/agent/dictation': return self.send_json({'available':agent_dictation.available()})
        # 分享快照是**故意的公开接口**（见 agent_share_read）：不校验登录、不校验工作区。
        # 放在所有鉴权分支之前，别被下面的 `if path.startswith('/api/')` 兜走。
        if path.startswith('/api/share/') and '/asset/' in path:
            # 分享页取素材图。**故意的公开接口**，但**不是素材公开接口**：
            # 只有当这个 asset 真的被该快照引用过时才给，别的 id 一律 404。
            # 这样既不用把 /api/assets/<id> 整条放公开（那等于把全部素材暴露给任意网站），
            # 分享页又能真的看到图 —— 而不是一排「图片未能载入」。
            parts = path.split('/')
            return self.agent_share_asset(parts[3] if len(parts) > 3 else '', parts[-1])
        if path.startswith('/api/share/'):
            return self.agent_share_read(path.split('/')[-1])
        if path == '/api/previs/models':
            user = self.authenticated_user()
            if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            return self.send_json(previs_models_payload(user))
        if path == '/api/ai/models':
            user = self.authenticated_user()
            if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            # params 只放「参数能力」里的非空默认值（前端选中模型时用它填生成设置）。
            # ★ 只下发「自己可见」的模型 = 主供应商 + 自己名下的私有模型（r794）
            # `qualities` = 该模型真正支持的界面画质档（前端拿它把不支持的档位显灰）。
            # ★ 与真正发请求时的 `image_quality_value()` 同源，避免"UI 说支持、实际不发"。
            # ★★ **不认识的模型族干脆不下发这个键**（前端视为未知 → 不显灰），
            #    别下发空数组 —— 那会让画质区整块变成点不动的死控件。
            visible = visible_ai_models(user['id'])

            def model_payload(item):
                # ★★★ 必须下发上游模型名 `model`（与 ai_model_public 一致，不是机密；apiKey 才不下发）。
                #   前端要拿它做**能力匹配**，而展示名 `name` 是管理员可随手改的（实测：
                #   `model: "music-2.5+"` 的展示名被填成「minimax-音乐生成-2.5+」）→ 只按 name 匹配必然漏。
                #   踩过的坑：音频规格面板按 `model.model` 找 schema，因这个键缺失 → 一路回落到兜底三行，
                #   表现为「选了模型但面板还是语种/采样率/输出格式」，且不报任何错。
                payload = {'id': item.get('id'), 'name': item.get('name'), 'provider': item.get('provider'),
                           'model': item.get('model'),
                           'params': model_param_defaults(item),
                           # ★ r860：告诉前端「这个模型走统一媒体端点」——
                           #   媒体形态下**只发模型自己声明过的参数**，所以底栏那些
                           #   「协议字段」型的控件（语速 / 声调 / 音量）在登记表没声明时必须藏起来，
                           #   否则就是"拖了没反应"的假控件（这一条是 `_probe` 实测出来的坑）。
                           'mediaGenerate': bool(media_generate_entry(item))}
                # ★★ r872：计费方式也要下发给**画布**（不只后台）—— 用户有权知道
                #   「这一次是按次算钱还是按时长算钱」。以前 `ai_model_public` 有、这里漏了，
                #   结果画布侧 `model.billing` 永远是 undefined（本项目"两处白名单"的经典漏点）。
                #   ★ 同一句话已经写在下面 `generationTimeouts` 的注释里：加字段必须两个投影都过一遍。
                payload['billing'] = item.get('billing') or infer_billing(item.get('model') or item.get('name'))
                # ★ r884：定价也要下发到**画布**（不只后台）—— 用户有权在生成前看到「这个模型多少钱」。
                #   这就是 `billing` 当年漏掉的那个「第三个投影」，别再漏第二次。
                payload['pricing'] = model_pricing(item)
                if model_video_understanding(item):
                    payload['videoPromptInput'] = 'native'
                if model_has_usage(item, 'tts'):
                    payload['audioWorkflow'] = audio_workflow_capabilities(item)
                    if controls := official_audio_schema(item):
                        payload['audioControls'] = controls
                if eleven_voice_model(item):
                    payload['roleVoiceRegistration'] = 'elevenlabs'
                qualities = supported_image_qualities(item.get('model'), item.get('name'))
                if qualities is not None:
                    payload['qualities'] = qualities
                if model_has_usage(item, 't2i'):
                    payload['imageReferences'] = image_reference_limits(item)
                    payload['outpaintMode'] = image_outpaint_mode(item)
                    payload['chatImage'] = item.get('requestProfile') == 'chat-image'
                if model_has_usage(item, 'video'):
                    payload['videoProfile'] = item.get('requestProfile') or ''
                    payload['videoReferenceLimits'] = video_reference_limits(item)
                    payload['videoReferenceFormat'] = video_reference_format(item)
                    payload['videoLocalReferences'] = supports_local_video_reference(item)
                    if item.get('requestProfile') == 'comfyui-video-edit':
                        import comfyui_video_edit
                        payload['localEditModes'] = comfyui_video_edit.available_modes(DATA_DIR,item)
                    payload['videoProtocol'] = 'openai-video' if item.get('requestProfile') == 'async-video-task' else (item.get('protocol') or 'openai-video')
                return payload

            grouped = {kind: [model_payload(item)
                              for item in visible
                              if item.get('enabled') and (model_supports_vision(item) if kind == 'i2t' else model_has_usage(item, kind))]
                       for kind in AI_MODEL_TYPES}
            grouped['videoUnderstanding'] = [model_payload(m) for m in visible
                                             if m.get('enabled') and model_video_understanding(m)]
            native_ids = {model['id'] for model in grouped['videoUnderstanding']}
            grouped['shotBreakdown'] = [*grouped['videoUnderstanding'],
                                        *(dict(model, videoPromptInput='frames') for model in grouped['i2t']
                                          if model['id'] not in native_ids)]
            return self.send_json({'models': grouped})





        if path == '/api/ai/voices':
            user = self.authenticated_user()
            if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            query = parse_qs(urlparse(self.path).query)
            model_id = str((query.get('modelId') or [''])[0]).strip()
            entry = next((item for item in visible_ai_models(user['id'])
                          if item.get('id') == model_id and item.get('enabled')
                          and model_has_usage(item, 'tts')), None) if model_id else None
            if not entry:
                return self.send_json({'error': 'tts_model_not_found',
                                       'message': '所选音频模型不存在或未启用'}, 400)
            upstream = str(entry.get('model') or '').strip()
            if 'page' in query:
                return self.send_json(model_voice_directory(entry, query), 200)
            voices, error = fetch_model_voices(entry, upstream)
            if error and not voices:
                return self.send_json({'model': upstream, 'voices': [], 'error': error}, 200)
            return self.send_json({'model': upstream, 'voices': voices,
                                   'warning': error, 'filters': voice_filter_options(voices)}, 200)
        # 画布「登记表」（规格表）：**登录即可读** —— 画布靠它渲染所有选项面板（音频规格 /
        # 视频规格 / 摄像机库）。2026-09-25 从 `app.js` 与 `camera-library.js` 迁入服务端。
        # ★ 单开一个接口而不是塞进 `/api/ai/models`：那个接口的返回结构被多处依赖；
        #   而且「登记表」与「有哪些模型」是两件事 —— 同一份登记表服务所有账号。
        if path == '/api/model-specs':
            user = self.authenticated_user()
            if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            return self.send_json({'specs': read_model_specs(), 'contracts':public_model_contracts(user)})
        if path == '/api/settings':
            user = self.authenticated_user()
            if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            return self.send_json(app_settings_payload(user))
        # 预设提示词（管理员统一管理）：**正文只下发给管理员**，其余角色只拿到元数据。
        # ★ 生成时由服务端按 presetScene 注入正文（见 /api/ai/image-generate），
        #   所以普通用户/VIP 拿不到正文也不影响出图 —— 这是「看不到但发得出」的关键。
        if path == '/api/preset-prompts':
            user = self.authenticated_user()
            if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            is_admin = user.get('role') == 'admin'
            return self.send_json({
                'prompts': preset_prompts_for_role(is_admin),
                'role': 'admin' if is_admin else (user.get('role') or 'user'),
                'canReadPrompt': is_admin,
            })
        # 运镜 / 表情的提示词（r832）：**正文对所有人下发** —— 前端要用它做 token 展开，
        # 拿不到就会落回短名。编辑入口只对管理员渲染（见 `openDockPromptEditor`）。
        if path == '/api/dock-prompts':
            user = self.authenticated_user()
            if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            with LOCK:
                prompts = dock_prompts_payload()
            return self.send_json({
                'ok': True,
                'prompts': prompts,
                'canEdit': user.get('role') == 'admin',
            })
        # 预置角色的**全局**删除记录（只有管理员删过的会在这里）。
        # ★ 所有登录用户都要读得到 —— 普通用户也得知道"哪些预置角色被管理员全局删了"，
        #   这样他们那边也不会再显示。
        # ★★ r796：这里下发的是**合并视图**（全局 + 该账号私有的那份），另外多回一个 `mine`
        #   给前端区分「我的角色库」的卡、以及给配额只算私有那一份用。
        if path == '/api/preset-roles/derivatives':
            user = self.authenticated_user()
            if not user:
                return self.send_json({'error':'unauthenticated'}, 401)
            key = (parse_qs(urlparse(self.path).query).get('id') or [''])[0]
            with LOCK:
                batch = read_preset_roles_raw().get('derivativeBatches', {}).get(key)
            if not batch or batch['owner'] != user['id']:
                return self.send_json({'error':'not_found', 'message':'未找到这次角色资产任务'}, 404)
            return self.send_json(derivative_view(batch))
        if path == '/api/preset-roles/marks':
            user = self.authenticated_user()
            if not user: return self.send_json({'error':'unauthenticated'}, 401)
            return self.send_json({'marks':role_custom_marks(user['id'])})
        if path == '/api/preset-roles':
            user = self.authenticated_user()
            if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            return self.send_json(visible_preset_roles(user.get('id')))
        # 文本模型列表：给底部工具栏的「文本模型」选择器用（脚本节点的「合成提示词」也走它）。
        # ★ 单开一个接口而不是塞进 `/api/ai/models` 的分组里 —— 那个接口的返回结构被多处依赖。
        if path == '/api/ai/text-models':
            user = self.authenticated_user()
            if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            # ★ 只下发「自己可见」的文本模型 = 主供应商 + 自己名下的私有模型（r794）
            entries = [m for m in visible_ai_models(user['id']) if m.get('enabled') and model_has_usage(m, 'text')]
            public = [{
                'id': str(m.get('id') or ''),
                'name': str(m.get('name') or m.get('model') or '文本模型'),
                'provider': str(m.get('provider') or m.get('baseUrl') or ''),
            } for m in entries]
            return self.send_json({'models': public, 'defaultId': public[0]['id'] if public else ''})
        # 项目/素材/社区数据包含用户创作内容，且 JSON 响应带 CORS *：
        # 不要求登录的话，用户浏览器里的任意网站都能跨站读走全部项目。
        if path == '/api/projects' or path.startswith('/api/projects/') or path == '/api/assets' or path.startswith('/api/assets/') or path == '/api/community' or path == '/api/music':
            user = self.authenticated_user()
            if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
        if path.startswith('/api/admin/'):
            admin = self.authenticated_user()
            if not admin: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            # ★★ 供应商相关路径要放 VIP 进来（r794）：「供应商设置」= scope=mine 对管理员 + VIP 开放。
            #    这些路径的权限由下面各自的 `model_scope_request()` 按 scope 分别把关 —— 不是无条件放行：
            #    scope=global（主供应商）仍然只有管理员能过。
            in_model_scope = (path == '/api/admin/ai-models' or path.startswith('/api/admin/ai-models/')
                              or path == '/api/admin/provider-models-test')
            if admin.get('role') != 'admin' and not in_model_scope:
                return self.send_json({'error': 'forbidden', 'message': '需要管理员权限'}, 403)
            if path == '/api/admin/ai-models':
                scope, err = self.model_scope_request(admin)
                if err: return self.send_json(err, 403)
                return self.send_json({'models': [ai_model_public(item) for item in scoped_ai_models(scope, admin['id'])],
                                       'providers': [ai_provider_public(item) for item in read_ai_providers()], 'scope': scope})
            # 画布登记表（规格表）：**全局一套**，只有管理员可读写（VIP 也不行 —— 它影响所有人看到的面板）。
            if path == '/api/admin/model-specs':
                return self.send_json({'specs': read_model_specs(), 'contracts':public_model_contracts(admin)})
            with auth_db() as db:
                if path == '/api/admin/overview':
                    users = db.execute('SELECT COUNT(*) FROM users').fetchone()[0]
                    active_users = db.execute("SELECT COUNT(*) FROM users WHERE status = 'active'").fetchone()[0]
                    credits = db.execute('SELECT COALESCE(SUM(CAST(ROUND(amount * 100) AS INTEGER)) / 100.0, 0) FROM credit_ledger').fetchone()[0]
                    return self.send_json({'overview': {'users': users, 'activeUsers': active_users, 'creditBalance': credit_amount(credits or 0)}})
                # 管理后台：单用户的积分调整记录（管理后台用户卡里的展示/删除列表用）
                if path.startswith('/api/admin/users/') and path.endswith('/credit-history'):
                    target_id = path.split('/')[-2]
                    if not target_id: return self.send_json({'error': 'invalid_user', 'message': '缺少用户 ID'}, 400)
                    rows = db.execute('SELECT id, amount, reason, created_at FROM credit_ledger WHERE user_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 200', (target_id,)).fetchall()
                    return self.send_json({'history': [{'id': row['id'], 'amount': credit_amount(row['amount']), 'reason': row['reason'], 'createdAt': row['created_at']} for row in rows]})
                if path == '/api/admin/users':
                    query = str(parse_qs(urlparse(self.path).query).get('q', [''])[0]).strip().lower()[:80]
                    sql = "SELECT u.id, u.nickname, u.avatar, u.role, u.status, u.phone, u.created_at, i.identifier AS email, COALESCE(credits.balance, 0) AS credit_balance FROM users u LEFT JOIN auth_identities i ON i.user_id = u.id AND i.type = 'email' LEFT JOIN (SELECT user_id, SUM(CAST(ROUND(amount * 100) AS INTEGER)) / 100.0 AS balance FROM credit_ledger GROUP BY user_id) credits ON credits.user_id = u.id"
                    params = []
                    if query:
                        sql += " WHERE lower(COALESCE(i.identifier, '')) LIKE ? OR lower(u.nickname) LIKE ? OR lower(u.id) LIKE ?"
                        like = f'%{query}%'; params = [like, like, like]
                    sql += ' ORDER BY u.created_at DESC LIMIT 300'
                    rows = db.execute(sql, params).fetchall()
                    users_payload = [{'id': row['id'], 'nickname': row['nickname'], 'avatar': row['avatar'], 'email': row['email'] or '', 'phone': row['phone'] or '', 'role': row['role'] or 'user', 'status': row['status'], 'createdAt': row['created_at'], 'creditBalance': credit_amount(row['credit_balance'] or 0)} for row in rows]
                    ACCOUNT_STORAGE.sync()
                    for account in users_payload:
                        account.update(storageQuota=ACCOUNT_STORAGE.quota(account['id']),storageUsed=ACCOUNT_STORAGE.used(account['id']))
                    return self.send_json({'users': users_payload})
            return self.send_json({'error': 'not_found'}, 404)
        if path == '/api/projects':
            # 项目列表按工作区过滤 —— 空间之间互不互通；社区内容另有 /api/community。
            workspace_id, valid = self.workspace_scope(user)
            return self.send_json({'projects': self.scoped(read_projects(), workspace_id, valid), 'workspaceId': workspace_id})
        if path.startswith('/api/projects/'):
            project = self.find_project(path.split('/')[-1])
            if project and project.get('ownerId')!=user['id'] and not project.get('shared'):
                return self.send_json({'error':'project_forbidden','message':'此项目仅所有者可见'},403)
            if project and project.get('ownerId') == user['id'] and self.request_workspace_id():
                workspace_id, valid = self.workspace_scope(user)
                if not in_workspace(project, workspace_id, valid):
                    return self.send_json({'error':'workspace_mismatch','message':'这个项目属于另一个工作区，请切换过去后打开'},403)
            return self.send_json({'project':project} if project else {'error':'project_not_found'},200 if project else 404)
        if path.startswith('/api/assets/'):
            asset_id = path.split('/')[-1]
            asset = next((item for item in read_assets() if item.get('id') == asset_id), None)
            if not asset:
                return self.send_json({'error': 'asset_not_found'}, 404)
            if not asset.get('shared') and asset.get('ownerId') != user['id']:
                return self.send_json({'error': 'forbidden', 'message': '此素材仅所有者可见'}, 403)
            # 带 mediaId 的素材：把媒体文件读回来当 data URI 返回（r684）。
            # 这样 `fetchAssetData(id) -> /api/assets/<id>` 这条老路径一行都不用改，
            # 而磁盘上有文件、内存里就不必再压一份 base64。
            return self.send_json({'asset': asset_with_data(asset)}, 200)
        if path == '/api/assets':
            # scope=community → 只看公开分享（社区页）；默认 → 当前工作区的素材 **加上**所有公开分享的。
            # 「别人分享的」不按工作区隔离：素材库本来就该能直接取用社区里的东西，
            # 工作区隔离的只是「我自己这个空间里的私有素材」。
            scope = str(parse_qs(urlparse(self.path).query).get('scope', ['workspace'])[0]).strip().lower()
            assets = read_assets()
            if scope == 'community':
                # 社区页只要引用信息，剥掉 base64（与 /api/community 一致），否则每次都要传 150MB+。
                return self.send_json(social_attach_likes({'assets': [{k: v for k, v in item.items() if k != 'data'}
                                                  for item in assets if item.get('shared')]},user['id']))
            workspace_id, valid = self.workspace_scope(user)
            items = [item for item in assets if item.get('shared') or in_workspace(item, workspace_id, valid)]
            return self.send_json(social_attach_likes({'assets': items, 'workspaceId': workspace_id},user['id']))
        if path == '/api/storage':
            # 「个人中心 → 我的素材」的存储用量：3 GB 配额 + 已用进度条。
            user = self.authenticated_user()
            if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            return self.send_json({'storage': user_storage_view(user['id'])})
        if path == '/api/credits':
            # 「个人中心 → 我的账户」的余额 + 积分流水。
            # ★ 账户数据一律以**登录态**为准，不接受任何来自 query/body 的 userId。
            user = self.authenticated_user()
            if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            return self.send_json({'credits': user_credits_view(user['id'])})
        if path == '/api/subscription-plans':
            # 订阅套餐列表（登录即可读，订阅弹窗与管理后台共用；按月费升序展示）。
            user = self.authenticated_user()
            if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            with LOCK:
                plans = read_subscription_plans()
            payload = [plan_public(item) for item in plans]
            payload.sort(key=lambda item: (item['price'], item['note']))
            return self.send_json({'plans': payload})
        if path == '/api/social':
            # r886：我自己的「作品 / 获赞 / 关注 / 粉丝」四项统计 + 关注列表 + 粉丝列表 + 我点过的赞。
            # ★ 与 `/api/credits` 同一条纪律：一律以**登录态**为准，不接受任何来自 query/body 的 userId。
            user = self.authenticated_user()
            if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            return self.send_json(social_view(user['id']))
        if path == '/api/music': return self.send_json(social_attach_likes({'music': [item for item in read_music() if item.get('shared', True) or item.get('ownerId') == user['id']]}, user['id']))
        if path == '/api/models':
            viewer = self.authenticated_user()
            return self.send_json({'models': PREVIS_ASSETS.model_views([m for m in read_models() if m.get('shared') or m.get('ownerId') == (viewer or {}).get('id')], (viewer or {}).get('id',''))})
        if path == '/api/workspaces':
            user = self.authenticated_user()
            if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            return self.workspace_list(user)
        if path == '/api/community':
            projects = [item for item in read_projects() if item.get('shared')]
            # 社区分享同步「图片 / 视频 / 音频」三类素材（去掉 base64，只留引用字段）。
            assets = [{k: v for k, v in item.items() if k != 'data'} for item in read_assets() if item.get('shared')]
            # ★ r886：每条分享内容补 `likeCount` + `liked`（响应层注入，不落盘）。
            #   社区列表里每一张卡都要能点赞 —— 这是「获赞」统计的数据来源。
            viewer = self.authenticated_user()
            return self.send_json(social_attach_likes(
                {'projects': projects, 'assets': assets, 'music': [item for item in read_music() if item.get('shared', True)],
                 'models': PREVIS_ASSETS.model_views([item for item in read_models() if item.get('shared')], (viewer or {}).get('id',''))},
                (viewer or {}).get('id')))
        if path.startswith('/api/profiles/'):
            profile_id = path.split('/')[-1]
            projects, music, models = read_projects(), read_music(), read_models()
            owned_projects = [item for item in projects if item.get('ownerId') == profile_id and item.get('shared')]
            owned_music = [item for item in music if item.get('ownerId') == profile_id and item.get('shared')]
            owned_models = [item for item in models if item.get('ownerId') == profile_id and item.get('shared')]
            first = (owned_projects + owned_music + owned_models + [item for item in projects + music if item.get('ownerId') == profile_id])
            name = first[0].get('ownerName') if first else profile_id.replace('user-', '').replace('-', ' ').strip() or '创作者'
            avatar = first[0].get('ownerAvatar') if first else name[:1]
            # ★ r886：四项统计统一走 `social_stats()`（与个人主页同一个口径）——
            #   以前这里的 `likes` 只数音乐自带的静态字段，获赞永远是 0 或假数。
            person = social_person(profile_id)
            stats = social_stats(profile_id)
            stats['music'] = len(owned_music)
            stats['models'] = len(owned_models)
            viewer = self.authenticated_user()
            return self.send_json({'profile': {
                'id': profile_id, 'name': person['name'], 'avatar': person['avatar'],
                'bio': '在 CanvasFlow 分享创作灵感。', 'stats': stats,
                'following': bool(viewer and social_is_following(viewer['id'], profile_id))}})
        if path == '/api/templates': return self.send_json({'templates': TEMPLATES})
        if path.startswith('/api/jobs'):
            user = self.authenticated_user()
            if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            if path == '/api/jobs/stats':
                current_month = datetime.now(timezone.utc).strftime('%Y-%m')
                # 列表/统计不做供应商同步（每个未完成任务可能阻塞 60s）；真实状态只由单任务查询刷新。
                workspace_id, valid = self.workspace_scope(user)
                all_jobs = latest_jobs(user_id=user['id'], limit=200, workspace_id=workspace_id, valid_ids=valid)
                count = sum(1 for job in all_jobs if str(job.get('createdAt') or '').startswith(current_month))
                active = sum(1 for job in all_jobs if job_view(job, sync=False).get('status') in {'queued', 'running'})
                return self.send_json({'monthCount': count, 'activeCount': active, 'quota': 50})
            if path == '/api/jobs':
                query = parse_qs(urlparse(self.path).query)
                try: limit = max(1, min(200, int((query.get('limit') or ['50'])[0])))
                except (TypeError, ValueError): limit = 50
                project_id = str((query.get('projectId') or [''])[0]).strip()[:100]
                status_filter = str((query.get('status') or ['all'])[0]).strip().lower()
                kind_filter = str((query.get('kind') or ['all'])[0]).strip().lower()
                try: offset = max(0, int((query.get('offset') or ['0'])[0]))
                except (TypeError, ValueError): offset = 0
                workspace_id, valid = self.workspace_scope(user)
                jobs = latest_jobs(user_id=user['id'], limit=None, project_id=project_id or None, workspace_id=workspace_id, valid_ids=valid)
                if status_filter == 'active':
                    jobs = [job for job in jobs if job.get('status') in {'queued', 'running'}]
                elif status_filter in {'queued', 'running', 'completed', 'failed'}:
                    jobs = [job for job in jobs if job.get('status') == status_filter]
                if kind_filter in {'image', 'video', 'audio'}:
                    jobs = [job for job in jobs if (job.get('kind') or 'video') == kind_filter]
                if query.get('view') == ['role-voices']:
                    if query.get('unassignedOnly') == ['1']:
                        jobs = [job for job in jobs if not job.get('projectId')]
                    project = self.find_project(project_id) if project_id else None
                    if project and (project.get('ownerId') != user['id'] or not in_workspace(project, workspace_id, valid)):
                        project = None
                    rows = role_voice_history(jobs, project_id, project)
                    return self.send_json({'jobs': rows[offset:offset+limit], 'total': len(rows)})
                if query.get('view') == ['media-results']:
                    page = [media_result_view(job) for job in jobs[offset:offset+limit]]
                    return self.send_json({'jobs': page, 'total': len(jobs)})
                page = [job_view(job, sync=False) for job in jobs[offset:offset+limit]]
                if query.get('view') == ['studio']:
                    page = [studio_job_view(job) for job in page]
                return self.send_json({'jobs': page, 'total': len(jobs), 'activeCount': sum(1 for job in jobs if job.get('status') in {'queued', 'running'})})
            if path.endswith('/download'):
                job_id = path.split('/')[-2]
                job = self.find_job(job_id, user['id'])
                if not job: return self.send_json({'error': 'job_not_found', 'message': '任务不存在'}, 404)
                current = job_view(job)
                if current.get('status') != 'completed': return self.send_json({'error': 'video_not_ready', 'message': '任务尚未完成，暂时不能下载'}, 409)
                return self.send_video_download(current)
            job_id = path.split('/')[-1]
            job = self.find_job(job_id, user['id'])
            if not job:
                return self.send_json({'error': 'job_not_found'}, 404)
            query = parse_qs(urlparse(self.path).query)
            if query.get('recoverMedia') == ['1']:
                current = recover_studio_video(job, self.server.depth_service)
                if not current.get('videoUrl'):
                    detail = current.get('videoPersistError') or '成片暂不可用'
                    return self.send_json({'error': 'video_not_available', 'message': f'视频尚未取回：{detail}。可稍后重试取回。'}, 409)
                return self.send_json({'job': studio_job_view(current)})
            current = job_view(job)
            return self.send_json({'job': studio_job_view(current) if query.get('view') == ['studio'] else current})
        if path in ('/api/agent/community-skills', '/api/agent/community-session') or path.startswith('/api/agent/community-skills/'):
            return self.community_api(path)
        if path == '/api/agent/skills':
            # 用户自己存的技能（手写 / 导入 / Agent 用 create_skill 存的）。
            # 内置技能在前端 AGENT_SKILLS 里，不走这里 —— 这里只返回「我的」。
            user = self.authenticated_user()
            if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            # 技能不按工作区隔离：技能是「我这个人的能力」，换个空间也该跟着走。
            items = [agent_skill_view(i) for i in read_agent_skills() if i.get('userId') == user['id']]
            items.sort(key=lambda i: i.get('createdAt') or '', reverse=True)
            return self.send_json({'skills': items, 'supportsDocumentEditing': True, 'skillEditorVersion': 2})
        if path.startswith('/api/agent/treatment/'):
            user = self.authenticated_user()
            if not user:
                return self.send_json({'error':'unauthenticated'},401)
            match = re.fullmatch(r'/api/agent/treatment/([^/]{1,100})/([a-f0-9]{64})', path)
            if not match:
                return self.send_json({'error':'not_found'},404)
            workspace, valid = self.workspace_scope(user)
            key, token = match.groups()
            project = next((p for p in read_projects() if p.get('id') == key and p.get('ownerId') == user['id']
                            and in_workspace(p, workspace, valid)),None)
            if not project:
                return self.send_json({'error':'not_found'},404)
            target = treatment_directory(user['id'],workspace,key)/(token+'.zip')
            return self.send_file_attachment(target,'CanvasFlow-Treatment.zip','application/zip')
        if path == '/api/agent/models':
            # 给对话面板的「选择模型」用：列出全部模型 + 标注哪些真能用（有 Key / 已启用），
            # 并告诉前端「不指定时服务端会自动挑哪个」—— 用户看到生成失败时能立刻知道为什么。
            user = self.authenticated_user()
            if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            # ★ 只列出「自己可见」的模型 = 主供应商 + 自己名下的私有模型（r794）
            models = visible_ai_models(user['id'])
            brain, _ = agent_resolve_model('', user['id'])

            def brief(item):
                return {
                    'id': item.get('id'), 'name': item.get('name') or item.get('model') or '未命名模型',
                    'model': item.get('model') or '', 'provider': item.get('provider') or '',
                    'type': item.get('type') or '', 'enabled': bool(item.get('enabled')),
                    'hasKey': provider_has_credentials(item),
                    # baseUrl / protocol 是「供应商」的聚合键（与设置面板 groupProviders 同一套规则），
                    # 前端拿它把模型按供应商分组显示
                    'baseUrl': item.get('baseUrl') or '', 'protocol': item.get('protocol') or 'openai',
                    # 作用域：前端据此在列表里标「主供应商 / 我的」（r794）
                    'scope': 'mine' if model_owner_of(item) else 'global',
                }

            def auto_pick(kind):
                hit = next((m for m in models
                            if m.get('enabled') and provider_has_credentials(m)
                            and (model_supports_vision(m) if kind == 'i2t' else model_has_usage(m, kind))), None)
                return hit.get('id') if hit else ''

            return self.send_json({
                'models': [brief(m) for m in models],
                'brainDefaultId': str((brain or {}).get('id') or ''),
                'autoPick': {'t2i': auto_pick('t2i'), 'video': auto_pick('video')},
            })
        if path == '/api/agent/sessions' or path.startswith('/api/agent/sessions/'):
            user = self.authenticated_user()
            if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            if path == '/api/agent/sessions':
                return self.agent_sessions_list(user)
            return self.agent_session_detail(user, path.split('/')[-1])
        if path.startswith('/api/'): return self.send_json({'error': 'not_found'}, 404)
        if 'server-data' in path: return self.send_json({'error': 'not_found'}, 404)
        # 落盘的大文件（视频等）。分享页也要播得动，所以**不校验登录** ——
        # 分享的本意就是「谁拿到链接都能看」，跟 /api/share/<id> 同一套逻辑。
        # 文件名是可猜的（媒体 id 是 uuid，够长），这跟分享链接本身的安全性等价。
        if path.startswith('/media/'):
            return self.serve_media_file(path[len('/media/'):])
        # 只读分享页：/share/<shareId> 交给 share.html，由它自己按路径里的 id 拉快照。
        # 走静态文件派发是拿不到这个页面的 —— 磁盘上并没有名为 share/<id> 的文件。
        if path == '/share' or path.startswith('/share/'):
            return self.serve_share_page()
        return super().do_GET()
    def serve_media_file(self, name):
        target = resolve_media_file(name)
        if not target:
            return self.send_json({'error': 'not_found', 'message': '媒体不存在'}, 404)
        user=self.authenticated_user()
        query=parse_qs(urlparse(self.path).query)
        if not ACCOUNT_STORAGE.can_read(name,(user or {}).get('id',''),str((query.get('signature') or [''])[0]),str((query.get('expires') or [''])[0])):
            return self.send_json({'error':'media_forbidden','message':'文件已过期，或需要所属账户登录后访问'},403 if user else 401)
        try:
            total = target.stat().st_size
        except OSError:
            return self.send_json({'error': 'server_error'}, 500)
        ctype = mimetypes.guess_type(target.name)[0] or 'application/octet-stream'
        # **必须支持 Range**：视频拖进度条要靠它，而且 Safari/iOS 遇到不支持 Range 的
        # 视频源会直接拒绝播放（不是降级成不能拖，是整个黑屏）。本机 200MB 的视频
        # 走一次 Range 只传几 MB，体验差别很大。
        start, end, status = byte_range(str(self.headers.get('Range') or '').strip(), total)
        if status == 416:
            self.send_response(416)
            self.send_header('Content-Range', f'bytes */{total}')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        length = max(0, end - start + 1) if total else 0
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Security-Policy', "sandbox; default-src 'none'; img-src 'self' data:; media-src 'self'; style-src 'unsafe-inline'")
        self.send_header('Content-Length', str(length))
        if status == 206:
            self.send_header('Content-Range', f'bytes {start}-{end}/{total}')
        # 声明支持 Range：没有这个头，有些浏览器干脆不发 Range 请求。
        self.send_header('Accept-Ranges', 'bytes')
        # 文件名带 uuid，内容永不变化 → 可以放心长缓存（重复看同一个视频不再走网络）。
        self.send_header('Cache-Control', 'private, no-store')
        # 分享页与主站可能不同源（用户换端口），放行跨源取媒体。
        self.send_header('Access-Control-Expose-Headers', 'Content-Range, Accept-Ranges, Content-Length')
        self.end_headers()
        if self.command == 'HEAD':
            return
        # 分块流式发送，别 read_bytes() 把整个视频读进内存（大视频会很吃内存）。
        try:
            with target.open('rb') as handle:
                handle.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = handle.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    self.wfile.write(chunk)
        except (OSError, ConnectionError):
            # 客户端中途关掉（用户拖进度条时很常见）—— 静默收场，别往日志里刷栈。
            pass
    def serve_previs_page(self):
        body=(ROOT/'previs-view.html').read_bytes();self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Content-Length',str(len(body)));self.send_header('Cache-Control','no-store');self.end_headers()
        if self.command != 'HEAD': self.wfile.write(body)

    def serve_share_page(self):
        target = PUBLIC_DIR / 'share.html'
        if not target.is_file():
            return self.send_json({'error': 'not_found', 'message': '分享页不存在'}, 404)
        try:
            body = target.read_bytes()
        except OSError:
            return self.send_json({'error': 'server_error', 'message': '分享页读取失败'}, 500)
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        if self.command != 'HEAD': self.wfile.write(body)
    def translate_path(self, path):
        # server-data holds provider API keys and auth.db; it must never be served as a static file,
        # so resolve the final filesystem path and reject anything inside that directory.
        translated = super().translate_path(path)
        # Keep image references saved before the role-library directory rename working.
        try:
            relative = Path(translated).relative_to(PUBLIC_FILES.root)
        except ValueError:
            relative = Path()
        if len(relative.parts) == 3 and relative.parts[1] == 'web' and re.fullmatch(r'_[a-z0-9-]+_roles', relative.parts[0]) and re.fullmatch(r'\d{3}-[1-4]\.jpg', relative.parts[2]):
            translated = str(PUBLIC_FILES.root / 'role-library' / Path(*relative.parts[1:]))
        if not PUBLIC_FILES.allowed(translated):
            return str(DATA_DIR / '.blocked')
        return translated
    def list_directory(self, path):
        self.send_error(404)
        return None
    def do_PUT(self):
        try:
            return self._route_put()
        except PayloadTooLarge:
            return self.send_json({'error': 'payload_too_large', 'message': '请求体超过 8MB 限制，请减小参考图或素材大小后重试'}, 413)
    def _route_put(self):
        path = unquote(urlparse(self.path).path).rstrip('/')
        if path == '/api/blender/settings':return self.blender_api(path, 'PUT')
        if path == '/api/workspace/materials' or path.startswith('/api/workspace/materials/'):
            return self.workspace_materials_api(path, 'PUT')
        if re.fullmatch(r'/api/admin/users/[^/]+/storage',path):return self.storage_api(path,'PUT')
        if path == '/api/portfolio' or path.startswith('/api/portfolio/'):
            return self.portfolio_api(path,'PUT')
        if path.startswith('/api/admin/notifications/'):
            return self.notifications_api(path,'PUT')
        if re.fullmatch(r'/api/previs/projects/[^/]+/share',path):
            return self.previs_share_api(path,'PUT')
        if path.startswith('/api/previs/assets/'):
            return self.previs_assets_api(path, 'PUT', self.read_json())
        user = self.authenticated_user()
        if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
        if re.fullmatch(r'/api/agent/skills/[^/]+', path):
            incoming = self.read_json()
            skill, error = save_agent_skill(
                user['id'], incoming.get('name'), incoming.get('description'), incoming.get('prompt'),
                icon=incoming.get('icon') or 'doc', files=incoming.get('files'),
                primary_path=str(incoming.get('primarySkillFilePath') or ''), skill_id=path.split('/')[-1], metadata=incoming.get('metadata'))
            if error:
                status = 404 if error == '技能不存在或无权编辑' else 409 if error == '已有同名技能，请修改名称' else 400
                return self.send_json({'error': 'invalid_skill', 'message': error}, status)
            return self.send_json({'skill': skill})
        if path.startswith('/api/admin/ai-providers/'):
            scope, err = self.model_scope_request(user)
            if err: return self.send_json(err, 403)
            incoming = self.read_json()
            with LOCK:
                rows = read_ai_providers()
                existing = next((row for row in rows if row.get('id') == path.split('/')[-1]), None)
                if not existing: return self.send_json({'error': 'provider_not_found'}, 404)
                if existing['id'] in BUILTIN_PROVIDERS:
                    fixed_fields = {**BUILTIN_PROVIDER_FIELDS,
                                    'provider': BUILTIN_PROVIDERS[existing['id']]['provider']}
                    if any(key in incoming and incoming[key] != value for key, value in fixed_fields.items()):
                        return self.send_json({'error': 'fixed_provider_fields',
                                               'message': '内置供应商的名称和网址不可修改'}, 409)
                saved = provider_record(incoming, existing)
                validate_provider_access(user.get('role'), saved['baseUrl'])
                if any(row.get('id') != saved['id'] and provider_identity(row) == provider_identity(saved)
                       and (saved.get('providerGroup') == 'canvasflow' or row.get('providerGroup') == 'canvasflow'
                            or row.get('id') in BUILTIN_PROVIDERS) for row in rows):
                    return self.send_json({'error': 'duplicate_provider', 'message': '已存在同名配置，请换一个名称'}, 409)
                if (saved.get('providerGroup') == 'canvasflow'
                        and provider_identity(saved) != provider_identity(existing)
                        and any(provider_identity(row) == provider_identity(saved) for row in visible_ai_models(user['id']))):
                    return self.send_json({'error': 'duplicate_provider', 'message': '该名称已被其他模型配置使用'}, 409)
                write_file(AI_PROVIDERS_FILE, [saved if row is existing else row for row in rows])
            return self.send_json({'provider': ai_provider_public(saved)})
        if path == '/api/previs/models':
            if user.get('role') != 'admin': return self.send_json({'error': 'forbidden', 'message': '只有管理员可修改预演台模型设置'}, 403)
            try:
                with LOCK: save_previs_models(self.read_json())
            except (ValueError, TypeError) as error:
                return self.send_json({'error': 'invalid_models', 'message': str(error)}, 400)
            return self.send_json(previs_models_payload(user))
        # 通用设置：生成超时。**双作用域（r803）** ——
        #   · `?scope=mine`（默认，任何登录用户）：写自己的个人覆盖 → 只影响自己账号；
        #   · `?scope=global`（仅管理员）：写全局默认 → 作为所有未覆盖账号的基线。
        #   ★ 不传 scope 时按角色兜底（管理员 = global，与升级前行为一致；其他人 = mine），
        #     这样没刷新的老前端也不会突然 403。
        if path == '/api/settings':
            query = parse_qs(urlparse(self.path).query)
            raw_scope = str((query.get('scope') or [''])[0]).strip().lower()
            if raw_scope not in ('global', 'mine'):
                raw_scope = 'global' if user.get('role') == 'admin' else 'mine'
            if raw_scope == 'global':
                if user.get('role') != 'admin':
                    return self.send_json({'error': 'forbidden', 'message': '只有管理员可以修改全局默认的生成超时'}, 403)
                incoming = self.read_json()
                with LOCK: write_app_settings(incoming)
            else:
                incoming = self.read_json()
                with LOCK: write_user_timeouts(user.get('id'), incoming)
            return self.send_json({'ok': True, 'scope': raw_scope, **app_settings_payload(user)})
        # 预设提示词：只有管理员能改（**全局一套**，所有工作区/项目共用）。
        if path == '/api/preset-prompts':
            if user.get('role') != 'admin':
                return self.send_json({'error': 'forbidden', 'message': '需要管理员权限才能修改预设提示词'}, 403)
            payload = write_preset_prompts(self.read_json())
            if payload is None:
                return self.send_json({'error': 'bad_request', 'message': '请求体缺少 prompts'}, 400)
            return self.send_json({'ok': True, 'updatedAt': payload.get('updatedAt'), 'customCount': len(payload.get('prompts') or {})})
        # 运镜 / 表情的提示词（r832）：只有管理员能改（**全局一套**，所有账号/项目共用）。
        if path == '/api/dock-prompts':
            if user.get('role') != 'admin':
                return self.send_json({'error': 'forbidden', 'message': '需要管理员权限才能修改提示词模板'}, 403)
            incoming = self.read_json()
            with LOCK:
                payload = write_dock_prompts(incoming)
            if payload is None:
                return self.send_json({'error': 'bad_request', 'message': '提示词模板或更新格式无效'}, 400)
            custom = payload.get('prompts') or {}
            return self.send_json({
                'ok': True,
                'partial': incoming.get('partial', False),
                'updatedAt': payload.get('updatedAt'),
                'customCount': sum(len(table) for table in custom.values()),
            })
        # 画布「登记表」（规格表）：**全局一套**，只有管理员能改（2026-09-25）。
        # ★★ 按 kind 局部更新：请求体 `{kind, data}`，**只替换该 kind**，其余 kind 原样保留 ——
        #    整份替换的写法会让「改音频规格」顺手把摄像机库清空（本项目在别处踩过这类覆盖）。
        # ★ `data` 省略 / 为 null = 清空该 kind，这是明确语义，不算错误。
        if path == '/api/admin/model-specs':
            if user.get('role') != 'admin':
                return self.send_json({'error': 'forbidden', 'message': '需要管理员权限才能修改登记表'}, 403)
            payload = self.read_json()
            if not isinstance(payload, dict):
                return self.send_json({'error': 'bad_request', 'message': '请求体格式不正确'}, 400)
            kind = str(payload.get('kind') or '').strip()
            if kind not in MODEL_SPEC_KINDS:
                return self.send_json({'error': 'bad_kind',
                                       'message': f'kind 必须是 {" / ".join(MODEL_SPEC_KINDS)} 之一'}, 400)
            value = payload.get('data')
            if value is not None and (not isinstance(value, dict) or any(
                    not isinstance(rows, dict if key in ('aspectLabels','ratioLabels') else list)
                    for key, rows in value.items())):
                return self.send_json({'error':'invalid_specs','message':'规格内容必须是按模型或分组排列的列表，原配置未修改'},400)
            if value is not None:
                legacy = kind in ('image','video') and any(key in value for key in SPEC_LEGACY_KEYS.get(kind,()))
                if not legacy and any(not isinstance(row,dict) or
                        ('options' in row and not isinstance(row['options'],list))
                        for rows in value.values() for row in rows):
                    return self.send_json({'error':'invalid_specs','message':'规格行必须是对象，选项必须为列表，原配置未修改'},400)
            with LOCK:
                specs = read_model_specs()
                specs[kind] = value
                write_model_specs(specs)
            return self.send_json({'ok': True, 'kind': kind, 'specs': read_model_specs()})
        # 角色库的维护（r796）—— 按 `?scope=` 分两个作用域：
        #   · global（**官方角色库**）：仅管理员 → 对所有账号生效；
        #   · mine（**我的角色库**）：任何登录用户 → 只对自己生效（自建角色 + 对官方卡的私有改动）。
        #   ★ 不传 scope 时：管理员按 global（与升级前行为一致），其他人按 mine。
        if path == '/api/preset-roles/marks':
            payload = self.read_json()
            url = payload.get('url') if isinstance(payload, dict) else None
            if not isinstance(url, str) or not ROLE_MEDIA_IMAGE.fullmatch(url):
                return self.send_json({'message':'请选择已上传的特征图片'}, 400)
            media_id = url[7:]
            owner = user['id']
            row = ACCOUNT_STORAGE.file_row(media_id)
            if not row or row['ownerId'] != owner or not ACCOUNT_STORAGE.can_read(media_id, owner):
                return self.send_json({'message':'这张图片不可用'}, 404)
            if row['mime'] not in ('image/png', 'image/jpeg', 'image/webp'):
                return self.send_json({'message':'请选择 PNG、JPG 或 WebP 图片'}, 400)
            with auth_db() as db:
                db.execute('INSERT OR IGNORE INTO role_custom_marks(owner_id,media_id) VALUES (?,?)', (owner, media_id))
            return self.send_json({'mark':{'url':url,'name':row['name']}})
        if path in ('/api/preset-roles', '/api/preset-roles/record'):
            query = parse_qs(urlparse(self.path).query)
            raw_scope = str((query.get('scope') or [''])[0]).strip().lower()
            if raw_scope not in ROLE_SCOPES:
                raw_scope = 'global' if user.get('role') == 'admin' else 'mine'
            if raw_scope == 'global' and user.get('role') != 'admin':
                return self.send_json({'error': 'forbidden', 'message': '官方角色库只有管理员可以修改'}, 403)
            payload = self.read_json()
            if not isinstance(payload, dict):
                return self.send_json({'error': 'bad_request', 'message': '请求体格式不正确'}, 400)
            user_id = user.get('id')
            with LOCK:
                single = path.endswith('/record')
                bucket = scoped_preset_roles(raw_scope, user_id)
                derivative = None
                if 'derivatives' in payload:
                    spec = payload['derivatives']
                    if not single or raw_scope != 'mine' or payload.get('remove') or not isinstance(spec, dict):
                        return self.send_json({'error':'invalid_derivatives','message':'请保存为自己的角色后生成资产'}, 400)
                    fingerprint = role_revision(payload)
                    prior = read_preset_roles_raw().get('derivativeBatches', {}).get(str(spec.get('id') or ''))
                    if prior:
                        if prior['owner'] != user_id or prior['fingerprint'] != fingerprint:
                            return self.send_json({'error':'derivative_conflict', 'message':'资产任务标识已使用，请刷新角色资料'},409)
                        return self.send_json({'ok':True, 'scope':raw_scope, 'derivatives':derivative_view(prior),
                                               **role_bucket_versions(bucket)})
                if 'expectedRevision' in payload:
                    versions = role_bucket_versions(bucket)
                    current = versions['recordRevisions'].get(str(payload.get('id') or ''), '') if single else versions['revision']
                    if current != payload['expectedRevision']:
                        return self.send_json({'error':'role_revision_conflict',
                            'message':'角色已在其他窗口更新。当前编辑仍保留，请另存为新角色，或重新打开最新版本。'}, 409)
                if single:
                    incoming_roles = [payload.get('record')] if not payload.get('remove') else []
                else:
                    custom = payload.get('custom') if isinstance(payload.get('custom'), list) else []
                    overrides = payload.get('overrides') if isinstance(payload.get('overrides'), dict) else {}
                    incoming_roles = [*custom[:200], *list(overrides.values())[:500]]
                for raw_role in incoming_roles:
                    validation = role_image_validation(raw_role, user_id)
                    if validation:
                        return self.send_json({'error': 'invalid_role_image', 'message': validation}, 400)
                if single:
                    role = _clean_role(payload.get('record'))
                    role_id = canonical_preset_role_id(str(payload.get('id') or '').strip()[:80])
                    if not role_id or (not payload.get('remove') and (not role or role['id'] != role_id)):
                        return self.send_json({'error': 'invalid_role', 'message': '请填写有效的角色名称和标识'}, 400)
                    if 'derivatives' in payload:
                        try:
                            derivative = prepare_role_derivatives(spec, user_id, role, *self.workspace_scope(user))
                        except SharedRoleReferences as exc:
                            return self.send_json({'error':'copy_shared_role_references','message':str(exc),'references':exc.urls},400)
                        except ValueError as exc:
                            return self.send_json({'error':'invalid_derivatives', 'message':str(exc)}, 400)
                        derivative['fingerprint'] = fingerprint
                    existing = next((item for item in bucket['custom'] if item['id'] == role_id), None)
                    if payload.get('remove'):
                        bucket['custom'] = [item for item in bucket['custom'] if item['id'] != role_id]
                        bucket['overrides'].pop(role_id, None)
                        if role_id not in bucket['deleted']:
                            bucket['deleted'] = [role_id, *bucket['deleted'][:499]]
                    else:
                        if canonical_preset_role_id(role_id).startswith('preset-') or role_id in bucket['deleted']:
                            return self.send_json({'error': 'invalid_role_id', 'message': '该角色已删除或需要另存副本'}, 409)
                        if not existing and len(bucket['custom']) >= 200:
                            return self.send_json({'error': 'role_limit', 'message': '角色库已达到 200 个角色的上限'}, 409)
                        bucket['custom'] = [role] + [item for item in bucket['custom'] if item['id'] != role_id]
                    payload = bucket
                if raw_scope == 'mine':
                    limit = ACCOUNT_STORAGE.quota(user_id)
                    if limit != float('inf'):
                        assets_only = user_storage_usage(user_id) - user_role_storage_bytes(user_id)
                        cleaned = _clean_role_bucket(payload)
                        incoming = sum(role_storage_bytes(role) for role in [*cleaned['custom'], *cleaned['overrides'].values()])
                        if assets_only + incoming > limit:
                            return self.send_json({
                                'error': 'storage_quota_exceeded',
                                'message': f'个人存储空间不足，请删除部分素材（已用 {human_bytes(assets_only + incoming)} / {human_bytes(limit)}）',
                            }, 413)
                result = write_scoped_preset_roles(raw_scope, user_id, payload, derivative=derivative)
            if derivative:
                self.server.role_worker.resume()
            return self.send_json({'ok': True, 'scope': raw_scope, **role_bucket_versions(result),
                                   **({'derivatives':derivative_view(derivative)} if derivative else {})})
        if path == '/api/preset-prompts/reset':
            if user.get('role') != 'admin':
                return self.send_json({'error': 'forbidden', 'message': '需要管理员权限才能恢复默认提示词'}, 403)
            payload = reset_preset_prompts()
            return self.send_json({'ok': True, 'updatedAt': payload.get('updatedAt')})
        # 运镜 / 表情的提示词恢复默认（r832）：只有管理员。`kind` 只清对应那张表。
        if path == '/api/dock-prompts/reset':
            if user.get('role') != 'admin':
                return self.send_json({'error': 'forbidden', 'message': '需要管理员权限才能恢复默认提示词'}, 403)
            incoming = self.read_json()
            kind = incoming.get('kind') if isinstance(incoming, dict) else None
            with LOCK:
                payload = reset_dock_prompts(kind)
            if payload is None:
                return self.send_json({'error': 'bad_request', 'message': '未知的提示词模板类别'}, 400)
            return self.send_json({'ok': True, 'updatedAt': payload.get('updatedAt')})
        # 重命名对话（历史面板里的行内改名）。写操作必须校验工作区：读宽写严。
        if path.startswith('/api/agent/sessions/'):
            return self.agent_session_rename(user, path.split('/')[-1], self.read_json())
        # 编辑已上传的素材（改名 / 改标签 / 改类型）；只有本人上传的素材可编辑。
        if path.startswith('/api/assets/'):
            incoming = self.read_json()
            item_id = path.split('/')[-1]
            with LOCK:
                items = read_assets()
                target = next((item for item in items if item.get('id') == item_id), None)
                if not target: return self.send_json({'error': 'asset_not_found', 'message': '素材不存在'}, 404)
                if target.get('ownerId') != user['id']: return self.send_json({'error': 'forbidden', 'message': '只能编辑自己上传的素材'}, 403)
                if incoming.get('kind') is not None and incoming.get('kind') != target.get('kind'):
                    try: validate_asset_media(str(incoming['kind']),resolve_media_file(target['mediaId']) if target.get('mediaId') else None,target.get('data',''))
                    except ValueError as error: return self.send_json({'error':'invalid_file_format','message':str(error)},400)
                if incoming.get('name') is not None: target['name'] = (str(incoming.get('name')).strip()[:160] or target.get('name'))
                if incoming.get('tag') is not None: target['tag'] = str(incoming.get('tag'))[:20]
                if incoming.get('kind') is not None: target['kind'] = str(incoming.get('kind'))[:30]
                validate_new_media(user['id'],target, next((item for item in read_assets() if item.get('id')==item_id),{}))
                write_file(ASSETS_FILE, items)
            return self.send_json({'asset': target})
        if path.startswith('/api/admin/ai-models/'):
            scope, err = self.model_scope_request(user)
            if err: return self.send_json(err, 403)
            incoming = self.read_json()
            model_id = path.split('/')[-1]
            turned_off = False
            specs_removed = []
            with LOCK:
                items = scoped_ai_models(scope, user['id'])
                index = next((i for i, m in enumerate(items) if m.get('id') == model_id), None)
                if index is None: return self.send_json({'error': 'ai_model_not_found', 'message': '模型不存在'}, 404)
                was_enabled = items[index].get('enabled') is not False
                item = normalize_ai_model(incoming, items[index])
                validate_provider_access(user.get('role'),item['baseUrl'])
                old_key=items[index].get('apiKey') or ''
                if old_key and http_origin(item['baseUrl'])!=http_origin(items[index]['baseUrl']) and item.get('apiKey')==old_key and str(incoming.get('apiKey') or '').strip()!=old_key:
                    raise NetworkAccessError('更换接口主机后必须重新填写 API Key，不能把原密钥转发到其他主机',400)
                if not item['name'] or not item['model'] or not item['baseUrl']:
                    return self.send_json({'error': 'invalid_ai_model', 'message': '名称、模型标识和接口地址不能为空'}, 400)
                # ★ 归属字段**不能由客户端改**：按当前作用域强制写回（改别人作用域的模型也够不着 —— 上面已按 scope 取过列表）
                item['ownerId'] = '' if scope == 'global' else str(user['id'])
                items[index] = item
                write_scoped_ai_models(scope, user['id'], items)
                # ★★★ 生命周期同步（2026-09-25，用户需求）：「停用」也要连带清掉规格登记。
                #   ★ 判据用 **转移**（曾启用 → 现停用），不是「当前停用」——
                #     否则编辑一个一直停用的模型会反复触发清理（幂等但白跑一遍读盘）。
                turned_off = was_enabled and item.get('enabled') is False
            if turned_off:
                # ★ 传「当前作用域下仍启用的模型」——刚停用的那个不在里面 → 它的登记行被清。
                #   放在 LOCK 外面：`prune_model_specs` 自己读模型表，锁内再读会自我等待。
                try:
                    live = [m for m in scoped_ai_models(scope, user['id']) if m.get('enabled') is not False]
                    specs_removed, _ = prune_model_specs(live)
                except Exception as exc:  # noqa: BLE001 —— 尽力而为，绝不能连累保存
                    print(f'[CanvasFlow API] 模型 {model_id} 停用后清理规格登记失败：{exc}')
            payload = {'model': ai_model_public(item)}
            if specs_removed:
                payload['specsRemoved'] = specs_removed
                payload['message'] = f'模型已停用，并同时删除其规格配置（{"、".join(specs_removed)}）'
            return self.send_json(payload)
        if path.startswith('/api/admin/plans/'):
            # 管理后台 → 套餐管理：编辑订阅套餐（全量更新表单字段）。
            if user.get('role') != 'admin': return self.send_json({'error': 'forbidden', 'message': '需要管理员权限'}, 403)
            plan_id = path.split('/')[-1]
            payload = self.read_json()
            if not isinstance(payload, dict): return self.send_json({'error': 'bad_request', 'message': '请求体格式不正确'}, 400)
            plan, err, status = plan_from_payload(payload, plan_id=plan_id)
            if err: return self.send_json(err, status)
            with LOCK:
                plans = read_subscription_plans()
                index = next((i for i, item in enumerate(plans) if str(item.get('id')) == plan_id), None)
                if index is None: return self.send_json({'error': 'plan_not_found', 'message': '套餐不存在或已被删除'}, 404)
                plans[index] = plan
                write_subscription_plans(plans)
            return self.send_json({'plan': plan_public(plan), 'plans': [plan_public(item) for item in plans]})
        if path.startswith('/api/admin/users/'):
            if user.get('role') != 'admin': return self.send_json({'error': 'forbidden', 'message': '需要管理员权限'}, 403)
            incoming = self.read_json()
            user_id = path.split('/')[-1]
            if 'status' in incoming and incoming.get('status') not in ('active','suspended'):
                return self.send_json({'error':'invalid_status','message':'账户状态无效'},400)
            if 'role' in incoming and str(incoming.get('role') or '').strip() not in {'user','vip','admin'}:
                return self.send_json({'error':'invalid_role','message':'角色只能是普通用户 / VIP 用户 / 管理员'},400)
            if 'creditDelta' in incoming:
                value=incoming['creditDelta']
                if isinstance(value,bool) or not re.fullmatch(r'-?\d+',str(value)):
                    return self.send_json({'error':'invalid_credit_delta','message':'余额调整必须是有效金额，最多保留两位小数'},400)
            if user_id==user['id'] and incoming.get('status')=='suspended':
                return self.send_json({'error':'cannot_suspend_self','message':'不能停用当前管理员账户'},400)
            with auth_db() as db:
                account = db.execute('SELECT id, nickname, avatar, role, status FROM users WHERE id = ?', (user_id,)).fetchone()
                if not account: return self.send_json({'error': 'user_not_found'}, 404)
                if user_id==user['id'] and 'role' in incoming and incoming['role']!=account['role']:
                    return self.send_json({'error':'cannot_change_own_role','message':'不能修改自己的角色'},400)
                now_stamp = auth_iso()
                if 'status' in incoming and incoming.get('status') in {'active', 'suspended'}:
                    if user_id == user['id'] and incoming.get('status') == 'suspended': return self.send_json({'error': 'cannot_suspend_self', 'message': '不能停用当前管理员账户'}, 400)
                    db.execute('UPDATE users SET status=?, updated_at=? WHERE id=?', (incoming['status'], now_stamp, user_id))
                # 角色白名单。vip 只是身份标签（不进管理员分支、不额外授权），
                # 权限判定一律认 role == 'admin'，所以加它不会影响任何现有判断。
                # 非法值**明确报错**而不是静默忽略：静默忽略会让「前端传错值」表现为
                # 「保存成功但没变」，以后再加角色时极难排查。
                if 'role' in incoming:
                    next_role = str(incoming.get('role') or '').strip()
                    if next_role not in {'user', 'vip', 'admin'}:
                        return self.send_json({'error': 'invalid_role', 'message': '角色只能是普通用户 / VIP 用户 / 管理员'}, 400)
                    # ★ 只拦「真的改了角色」：前端保存行时总带着当前角色值（含自己那行），
                    #   旧逻辑对自己无条件 400，连带同一请求里的 creditDelta 一起被拦 ——
                    #   管理员在后台给自己调余额永远失败，个人中心/侧边栏永远不同步。
                    if user_id == user['id'] and next_role != (account['role'] or 'user'):
                        return self.send_json({'error': 'cannot_change_own_role', 'message': '不能修改自己的角色'}, 400)
                    if next_role != (account['role'] or 'user'):
                        db.execute('UPDATE users SET role=?, updated_at=? WHERE id=?', (next_role, now_stamp, user_id))
                if 'creditDelta' in incoming:
                    try: delta = parse_credit_delta(incoming.get('creditDelta') or 0)
                    except (TypeError, ValueError): return self.send_json({'error': 'invalid_credit_delta', 'message': '余额调整必须是有效金额，最多保留两位小数'}, 400)
                    delta = max(-10_000_000, min(10_000_000, delta))
                    if delta:
                        db.execute('INSERT INTO credit_ledger (id,user_id,amount,reason,created_at) VALUES (?,?,?,?,?)', (f'credit-{uuid.uuid4().hex}', user_id, delta, str(incoming.get('creditReason') or '管理员调整')[:200], now_stamp))
                row = db.execute("SELECT u.id, u.nickname, u.avatar, u.role, u.status, u.created_at, i.identifier AS email, COALESCE(credits.balance, 0) AS credit_balance FROM users u LEFT JOIN auth_identities i ON i.user_id=u.id AND i.type='email' LEFT JOIN (SELECT user_id,SUM(CAST(ROUND(amount * 100) AS INTEGER)) / 100.0 AS balance FROM credit_ledger GROUP BY user_id) credits ON credits.user_id=u.id WHERE u.id=?", (user_id,)).fetchone()
            payload = {'id': row['id'], 'nickname': row['nickname'], 'avatar': row['avatar'], 'email': row['email'] or '', 'role': row['role'] or 'user', 'status': row['status'], 'createdAt': row['created_at'], 'creditBalance': credit_amount(row['credit_balance'] or 0)}
            return self.send_json({'user': payload})
        if path.startswith('/api/music/'):
            music_id, incoming = path.split('/')[-1], self.read_json()
            with LOCK:
                items = read_music(); track = next((item for item in items if item.get('id') == music_id), None)
                if not track: return self.send_json({'error': 'music_not_found'}, 404)
                if not track.get('shared', True) and track.get('ownerId') != user['id']:
                    return self.send_json({'error': 'forbidden', 'message': '此音乐仅所有者可见'}, 403)
                if incoming.get('action') == 'like': track['likes'] = int(track.get('likes') or 0) + 1
                write_music(items)
            return self.send_json({'music': track})
        if path.startswith('/api/models/'):
            model_id, incoming = path.split('/')[-1], self.read_json()
            with LOCK:
                items = read_models(); model = next((item for item in items if item.get('id') == model_id), None)
                if not model: return self.send_json({'error': 'model_not_found'}, 404)
                if not model.get('shared') and model.get('ownerId') != user['id']:
                    return self.send_json({'error': 'forbidden', 'message': '此模型仅所有者可见'}, 403)
                if any(k in incoming for k in ('shared','description','name')) and model.get('ownerId') != user['id']:
                    return self.send_json({'error':'forbidden','message':'只能编辑自己分享的模型'},403)
                if incoming.get('action') == 'use': model['uses'] = int(model.get('uses') or 0) + 1
                if 'shared' in incoming: model['shared'] = bool(incoming.get('shared'))
                if isinstance(incoming.get('description'), str): model['description'] = incoming['description'].strip()[:300]
                write_models(items)
            return self.send_json({'model': model})
        if path.startswith('/api/workspaces/'):
            target_id, incoming = path.split('/')[-1], self.read_json()
            user = self.authenticated_user()
            if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            name = str(incoming.get('name') or '').strip()[:40]
            if not name: return self.send_json({'error': 'invalid_name', 'message': '请填写工作区名称'}, 400)
            with LOCK:
                items = read_workspaces()
                target = next((item for item in items
                               if item.get('id') == target_id and item.get('userId') == user['id']), None)
                if not target: return self.send_json({'error': 'workspace_not_found', 'message': '工作区不存在'}, 404)
                target['name'] = name
                if isinstance(incoming.get('type'), str) and incoming['type'].strip():
                    target['type'] = incoming['type'].strip()[:20]
                target['updatedAt'] = now()
                write_workspaces(items)
            return self.send_json({'workspace': workspace_view(target)})
        if not path.startswith('/api/projects/'): return self.send_json({'error': 'not_found'}, 404)
        project_id, incoming = path.split('/')[-1], self.read_json()
        user = self.authenticated_user()
        if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
        workspace_id, valid = self.workspace_scope(user)
        with LOCK:
            projects = read_projects()
            index = next((i for i, item in enumerate(projects) if item.get('id') == project_id), None)
            # PUT is update-only now: unknown ids used to auto-create projects, so stray requests
            # silently accumulated garbage entries in projects.json.
            if index is None: return self.send_json({'error': 'project_not_found'}, 404)
            if projects[index].get('ownerId') != user['id']:
                return self.send_json({'error': 'forbidden', 'message': '只能编辑自己的项目'}, 403)
            # 写路径必须挡：读得到别的工作区的项目（深链/示例）不代表能在本空间里改它。
            if not in_workspace(projects[index], workspace_id, valid):
                return self.send_json({'error': 'workspace_mismatch', 'message': '该项目属于另一个工作区，请先切换过去'}, 403)
            # ★ 乐观锁：客户端带了自己最后看到的 revision，和服务端不一致就拒写（数据原样不动）。
            #   不带 revision 的调用方（封面更新、工作区移动、老客户端）走老路径，行为不变。
            expected_revision = incoming.pop('revision', None)
            current_revision = project_revision(projects[index])
            if expected_revision is not None:
                try:
                    if isinstance(expected_revision, bool) or not isinstance(expected_revision, (int, str)):
                        raise ValueError('invalid revision')
                    expected_value = int(expected_revision)
                except (TypeError, ValueError):
                    return self.send_json({'error': 'invalid_revision', 'message': '项目版本号无效，请刷新后重试'}, 400)
                if expected_value != current_revision:
                    return self.send_json({
                        'error': 'revision_conflict',
                        'message': '这个项目已在别处被更新（可能是另一个标签页），本次保存被拦下以免覆盖',
                        'revision': current_revision,
                        'updatedAt': projects[index].get('updatedAt') or projects[index].get('updated_at') or '',
                    }, 409)
            previous_media=media_ids(projects[index])
            current = dict(projects[index]); current.update(incoming); project = clean_project(current, project_id)
            for field in ('ownerId', 'ownerName', 'ownerAvatar'):
                project[field] = projects[index].get(field, '')
            project['revision'] = current_revision + 1
            # 移动项目是工作区之间唯一的受控出口（只能移到自己名下的空间）。
            target = str(incoming.get('workspaceId') or '').strip()
            previous = projects[index]
            if previous.get('filmStorageWorkspaceId'):
                project['filmStorageWorkspaceId'] = previous['filmStorageWorkspaceId']
            elif previous.get('workspaceId') and previous['workspaceId'] not in valid:
                # After removal, the first ordinary canvas save normalizes workspaceId.
                # Keep its original film directory reachable through that save.
                try:
                    project['filmStorageWorkspaceId'] = project_film_storage(previous, workspace_id)
                except FilmUnavailable as exc:
                    return self.send_json({'error':'film_storage_conflict','message':str(exc)},409)
            if target and target != workspace_id:
                allowed = {str(item.get('id')) for item in workspaces_for_user(user['id'])}
                if target not in allowed:
                    return self.send_json({'error': 'workspace_not_found', 'message': '目标工作区不存在'}, 404)
                project['workspaceId'] = target
            else:
                project['workspaceId'] = workspace_id
            validate_new_media(user['id'],project,previous_media)
            projects[index] = project
            if target and target != workspace_id:
                # A late editor call must see either the old live worker or the committed new owner.
                with FILM_WORKBENCH.lock:
                    try:
                        project['filmStorageWorkspaceId'] = project_film_storage(previous, workspace_id)
                        FILM_WORKBENCH.release_project(workspace_id, project_id)
                    except (FilmUnavailable, OSError) as exc:
                        return self.send_json({'error':'film_move_blocked','message':str(exc)},409)
                    sessions = read_agent_sessions()
                    linked = [row for row in sessions if row.get('projectId') == project_id and row.get('userId') == user['id']]
                    if linked:
                        for row in linked:
                            row['workspaceId'] = target
                        write_agent_sessions(sessions)
                    write_file(PROJECTS_FILE, projects)
            else:
                write_file(PROJECTS_FILE, projects)
        return self.send_json({'project': project})
    def do_POST(self):
        billing_token = GENERATION_REQUEST_CHARGE.set(None)
        self._billing_response_status = 500
        try:
            return self._route_post()
        except InsufficientCredits as error:
            return self.send_json(error.payload, 402)
        except ValueError as error:
            return self.send_json({'error':'invalid_model_parameters','message':str(error)},400)
        except ValueError as error:
            return self.send_json({'error':'invalid_request','message':str(error)},400)
        except PayloadTooLarge:
            return self.send_json({'error': 'payload_too_large', 'message': '请求体超过 8MB 限制，请减小参考图或素材大小后重试'}, 413)
        finally:
            scope = GENERATION_REQUEST_CHARGE.get()
            if scope and not scope.get('deferred') and not scope['charge'].get('settled'):
                settle_generation_charge(scope['charge'], failed=self._billing_response_status >= 400)
            GENERATION_REQUEST_CHARGE.reset(billing_token)
    def _route_post(self):
        path = unquote(urlparse(self.path).path).rstrip('/')
        if path == '/api/agent/dictation':
            return self.agent_dictation()
        if path == '/api/computer-control':
            try:
                return self.send_json(self.server.computer_control.settings(self.read_json()))
            except (ValueError, OSError, RuntimeError) as error:
                return self.send_json({'message':str(error)}, 400)
        if path in ('/api/agent/community-session/login', '/api/agent/community-session/logout'):
            return self.community_api(path)
        if path == '/api/media-tools/dubbing/settings':
            return self.video_dubbing_settings_api('POST')
        if path in ('/api/media-tools/depth', '/api/media-tools/depth/settings', '/api/media-tools/depth/recover'):
            return self.depth_api(path, 'POST')
        if path == '/api/local/desktop-update':
            secret = os.environ.get('CANVASFLOW_DESKTOP_UPDATE_TOKEN', '')
            supplied = self.headers.get('X-CanvasFlow-Desktop', '')
            if not secret or not supplied.isascii() or not hmac.compare_digest(secret, supplied):
                return self.send_json({'error': 'not_found'}, 404)
            action = self.read_json().get('action')
            if action not in ('status', 'reserve', 'release'):
                return self.send_json({'error': 'invalid_action'}, 400)
            return self.send_json(desktop_image_update_gate(action))
        if path in ('/api/film/open', '/api/film/import', '/api/film/action'):
            return self.film_workbench_api(path)
        if path == '/api/blender/jobs':return self.blender_api(path, 'POST')
        if path in ('/api/workspace/materials/categories','/api/workspace/materials/restore'):
            return self.workspace_materials_api(path,'POST')
        if path.startswith('/api/storage/'):return self.storage_api(path,'POST')
        if path == '/api/portfolio' or path.startswith('/api/portfolio/'):
            return self.portfolio_api(path,'POST')
        if path in ('/api/admin/notifications', '/api/notifications/ack'):
            return self.notifications_api(path,'POST')
        # 「了解 CanvasFlow」API 桩（r916）：learn/ 快照页全部用 POST 调配置接口，
        # 必须在鉴权之前分流（踩过：落到下面 authenticated_user() 对未登录直接崩）。
        raw_path = unquote(urlparse(self.path).path)
        if raw_path.startswith('/learnapi/'):
            return self.learn_api_stub(raw_path)
        # 管理后台 → 套餐管理：新增订阅套餐。
        # ★ 管理员校验必须在**本分支内**完成，不能提到函数顶部：
        #   顶部拦截会把后面所有未登录分支（登录/注册/发码）一并挡掉——未登录用户连
        #   /api/auth/login 都到不了，且 authenticated_user() 返回 None 时 user.get() 直接
        #   崩掉连接（踩过：登录请求 "Failed to fetch"，r921 修正）。
        if path == '/api/admin/plans':
            user = self.authenticated_user()
            if not user or user.get('role') != 'admin': return self.send_json({'error': 'forbidden', 'message': '需要管理员权限'}, 403)
            payload = self.read_json()
            if not isinstance(payload, dict): return self.send_json({'error': 'bad_request', 'message': '请求体格式不正确'}, 400)
            plan, err, status = plan_from_payload(payload)
            if err: return self.send_json(err, status)
            with LOCK:
                plans = read_subscription_plans()
                plans.append(plan)
                write_subscription_plans(plans)
            return self.send_json({'plan': plan_public(plan), 'plans': [plan_public(item) for item in plans]})
        # 二进制上传路由**不能先 read_json()** —— 那会把整个 body 读走（而且非 JSON 直接吞掉返回 {}），
        # 之后路由里再想读 body 就只剩 EOF，rfile.read() 会一直阻塞到连接超时。
        # 所以这条路径提前分流，自己管 body。
        if path == '/api/media':
            return self.handle_media_upload()
        if path == '/api/media/gc':
            # 扫掉落盘目录，删掉「谁都不引用」的孤儿文件（r686）。
            # 为什么需要它：删掉一个带图的**节点**（而不是删素材）时，项目快照里那条
            # `previewMedia` 引用就没了，但文件不会被任何一条删除路径扫到 ——
            # 只有这里做全量对账才能收回来。
            # 只删「全库无引用」的，所以是安全的；但它是全局维护操作，限管理员。
            # 注意：这条分支在 `read_json()` 之前，`user` 还没取，得自己鉴权。
            gc_user = self.authenticated_user()
            if not gc_user:
                return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            if gc_user.get('role') != 'admin':
                return self.send_json({'error': 'forbidden', 'message': '需要管理员权限才能执行存储清理'}, 403)
            with LOCK:
                assets, projects = read_assets(), read_projects()
                scanned, removed, freed = 0, [], 0
                for name in sorted(os.listdir(MEDIA_DIR)):
                    if not MEDIA_SAFE_NAME.match(name):
                        continue
                    scanned += 1
                    record=ACCOUNT_STORAGE.file_row(name)
                    if record and record['expiresAt']>time.time():continue
                    # Upload and asset/project save are separate requests. Keep fresh
                    # uploads while the second request is still being prepared.
                    try:
                        if (MEDIA_DIR / name).stat().st_mtime > time.time() - 600:continue
                    except OSError:continue
                    if media_referenced_by(name, assets, projects):
                        continue
                    target = MEDIA_DIR / name
                    try:
                        size = target.stat().st_size
                        target.unlink()
                    except OSError:
                        continue
                    removed.append(name); freed += size
            return self.send_json({'scanned': scanned, 'deleted': len(removed),
                                   'freedBytes': freed, 'deletedFiles': removed[:50]})
        incoming = self.read_json()
        if path == '/api/follows':
            user = self.authenticated_user()
            if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            result, err = social_set_follow(user['id'], incoming.get('userId'), True)
            return self.send_json(result, err or 200)
        if path == '/api/likes':
            user = self.authenticated_user()
            if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
            result, err = social_set_like(user['id'], incoming.get('kind'), incoming.get('id'), True)
            return self.send_json(result, err or 200)
        if path == '/api/auth/send-code':
            if not agreement_is_accepted(incoming):
                return self.send_json({'error': 'agreement_required', 'message': '请先阅读并同意用户服务协议和隐私政策', 'agreementVersion': AGREEMENT_VERSION}, 400)
            email = normalize_email(incoming.get('email'))
            email_error = registration_email_error(incoming.get('email'))
            if email_error:
                return self.send_json(email_error, 400)
            current_dt = auth_now(); current = auth_iso(current_dt)
            minute_ago = auth_iso(current_dt - timedelta(seconds=60))
            hour_ago = auth_iso(current_dt - timedelta(hours=1))
            day_ago = auth_iso(current_dt - timedelta(days=1))
            ip = self.client_ip()
            with auth_db() as db:
                existing = db.execute("SELECT u.password_hash FROM auth_identities i JOIN users u ON u.id = i.user_id WHERE i.type = 'email' AND i.normalized_identifier = ?", (email,)).fetchone()
            if existing and existing['password_hash']:
                return self.send_json({'error': 'email_registered', 'message': '该邮箱已经注册，请直接登录'}, 409)
            code_id,code,error=reserve_verification_code(email,'register',ip,'')
            if error:return self.send_json(error,429)
            try:
                delivery=send_login_email(email,code,'register')
            except Exception as exc:
                with auth_db() as db:db.execute('UPDATE verification_codes SET consumed_at=? WHERE id=?',(auth_iso(),code_id))
                print(f'[CanvasFlow Auth] email delivery failed: {exc}')
                return self.send_json({'error':'email_delivery_failed','message':'验证码邮件发送失败，请检查邮件服务配置'},502)
            payload = {'sent': True, 'email': email, 'expiresIn': 600, 'delivery': delivery, 'purpose': 'register'}
            if delivery == 'development' and AUTH_DEV_MODE:
                payload['devCode'] = code
            return self.send_json(payload, 202)
        if path == '/api/auth/register':
            if not agreement_is_accepted(incoming):
                return self.send_json({'error': 'agreement_required', 'message': '请先阅读并同意用户服务协议和隐私政策', 'agreementVersion': AGREEMENT_VERSION}, 400)
            email = normalize_email(incoming.get('email'))
            password, password_error = validate_password(incoming.get('password'))
            code = str(incoming.get('code') or '').strip()
            email_error = registration_email_error(incoming.get('email'))
            if email_error:
                return self.send_json(email_error, 400)
            if password_error:
                return self.send_json({'error': 'weak_password', 'message': password_error}, 400)
            if not re.fullmatch(r'\d{6}', code):
                return self.send_json({'error': 'invalid_code', 'message': '请输入邮箱收到的六位验证码'}, 400)
            current_dt = auth_now(); current = auth_iso(current_dt)
            with auth_db() as db:
                db.execute('BEGIN IMMEDIATE')
                row = db.execute("SELECT * FROM verification_codes WHERE channel = 'email' AND identifier = ? AND purpose = 'register' AND consumed_at IS NULL ORDER BY created_at DESC LIMIT 1", (email,)).fetchone()
                if not row:
                    return self.send_json({'error': 'code_not_found', 'message': '请先获取注册验证码'}, 400)
                if row['expires_at'] <= current:
                    db.execute('UPDATE verification_codes SET consumed_at = ? WHERE id = ?', (current, row['id']))
                    return self.send_json({'error': 'code_expired', 'message': '验证码已过期，请重新获取'}, 400)
                if int(row['attempts'] or 0) >= 5:
                    db.execute('UPDATE verification_codes SET consumed_at = ? WHERE id = ?', (current, row['id']))
                    return self.send_json({'error': 'attempt_limit', 'message': '验证码错误次数过多，请重新获取'}, 429)
                if not hmac.compare_digest(row['code_hash'], verification_digest(email, code, 'register')):
                    db.execute('UPDATE verification_codes SET attempts = attempts + 1 WHERE id = ?', (row['id'],))
                    return self.send_json({'error': 'code_mismatch', 'message': '验证码不正确'}, 400)
                identity_row = db.execute("SELECT i.user_id, u.nickname, u.avatar, u.role, u.password_hash FROM auth_identities i JOIN users u ON u.id = i.user_id WHERE i.type = 'email' AND i.normalized_identifier = ?", (email,)).fetchone()
                password_hash, password_salt = create_password_hash(password)
                if identity_row and identity_row['password_hash']:
                    return self.send_json({'error': 'email_registered', 'message': '该邮箱已经注册，请直接登录'}, 409)
                if identity_row:
                    user_id, nickname, avatar, role = identity_row['user_id'], identity_row['nickname'], identity_row['avatar'], identity_row['role'] or 'user'
                    db.execute('UPDATE users SET password_hash = ?, password_salt = ?, updated_at = ? WHERE id = ?', (password_hash, password_salt, current, user_id))
                    is_new = False
                else:
                    user_id = f'user-{uuid.uuid4().hex}'
                    nickname = email_display_name(email)
                    avatar = (nickname[:1] or 'C').upper()
                    role = 'user'
                    db.execute('INSERT INTO users (id, nickname, avatar, status, role, password_hash, password_salt, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', (user_id, nickname, avatar, 'active', 'user', password_hash, password_salt, current, current))
                    db.execute('INSERT INTO auth_identities (id, user_id, type, identifier, normalized_identifier, verified_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)', (f'identity-{uuid.uuid4().hex}', user_id, 'email', email, email, current, current))
                    is_new = True
                db.execute('UPDATE verification_codes SET consumed_at = ? WHERE id = ?', (current, row['id']))
                record_agreement_acceptance(db, user_id, email, 'register', self.client_ip(), self.headers.get('User-Agent'), current)
                token = create_session(db, user_id, current_dt)
            user = {'id': user_id, 'nickname': nickname, 'avatar': avatar, 'email': email, 'phone': '', 'role': role}
            return self.send_json({'user': user, 'isNew': is_new}, 201 if is_new else 200, {'Set-Cookie': self.auth_cookie(token)})
        if path == '/api/auth/login':
            if not agreement_is_accepted(incoming):
                return self.send_json({'error': 'agreement_required', 'message': '请先阅读并同意用户服务协议和隐私政策', 'agreementVersion': AGREEMENT_VERSION}, 400)
            email = normalize_email(incoming.get('email'))
            password = str(incoming.get('password') or '')
            if not email or not password:
                return self.send_json({'error': 'missing_credentials', 'message': '请输入邮箱和密码'}, 400)
            current_dt = auth_now(); current = auth_iso(current_dt)
            window_start = auth_iso(current_dt - timedelta(minutes=15))
            ip = self.client_ip()
            with auth_db() as db:
                db.execute('BEGIN IMMEDIATE')
                failed_email = db.execute('SELECT COUNT(*) FROM login_attempts WHERE identifier = ? AND successful = 0 AND created_at >= ?', (email, window_start)).fetchone()[0]
                failed_ip = db.execute('SELECT COUNT(*) FROM login_attempts WHERE requested_ip = ? AND successful = 0 AND created_at >= ?', (ip, window_start)).fetchone()[0]
                if failed_email >= 10 or failed_ip >= 30:
                    return self.send_json({'error': 'login_limited', 'message': '登录失败次数过多，请 15 分钟后再试'}, 429)
                account = db.execute("SELECT i.user_id, i.identifier AS email, u.nickname, u.avatar, u.status, u.role, u.phone, u.password_hash, u.password_salt FROM auth_identities i JOIN users u ON u.id = i.user_id WHERE i.type = 'email' AND i.normalized_identifier = ?", (email,)).fetchone()
                credentials_valid = bool(account and account['password_hash'] and verify_password(password, account['password_hash'], account['password_salt']))
                if credentials_valid and account['status'] == 'suspended':
                    return self.send_json({'error': 'account_suspended', 'message': ACCOUNT_SUSPENDED_MESSAGE}, 403, {'Set-Cookie': self.auth_cookie(clear=True)})
                valid = bool(credentials_valid and account['status'] == 'active')
                db.execute('INSERT INTO login_attempts (id, identifier, requested_ip, successful, created_at) VALUES (?, ?, ?, ?, ?)', (f'attempt-{uuid.uuid4().hex}', email, ip, 1 if valid else 0, current))
                if not valid:
                    return self.send_json({'error': 'invalid_credentials', 'message': '邮箱或密码不正确'}, 401)
                record_agreement_acceptance(db, account['user_id'], email, 'login', ip, self.headers.get('User-Agent'), current)
                token = create_session(db, account['user_id'], current_dt)
                user = {'id': account['user_id'], 'nickname': account['nickname'], 'avatar': account['avatar'], 'email': account['email'], 'phone': account['phone'] or '', 'role': account['role'] or 'user'}
            return self.send_json({'user': user}, 200, {'Set-Cookie': self.auth_cookie(token)})
        if path == '/api/auth/verify-code':
            return self.send_json({'error': 'deprecated_flow', 'message': '请使用邮箱、密码和验证码完成注册'}, 410)
        if path == '/api/auth/logout':
            token = self.session_token()
            if token:
                with auth_db() as db:
                    db.execute('DELETE FROM sessions WHERE token_hash = ?', (session_digest(token),))
            return self.send_json({'loggedOut': True}, 200, {'Set-Cookie': self.auth_cookie(clear=True)})
        user = self.authenticated_user()
        if not user:
            return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
        if path == '/api/agent/quote':
            try:return self.send_json({'quote':agent_chat_quote(user,incoming)})
            except ValueError as error:return self.send_json({'error':'invalid_attachment','message':str(error)},400)
        if path == '/api/ai/quote':
            _, quote = quote_request(user, path, incoming)
            return self.send_json({'quote':quote})
        if path in PAID_GENERATION_PATHS:
            prepare_request_generation(user, path, incoming)
        if path.startswith('/api/ai/') or path in ('/api/generate','/api/agent/chat'):
            validate_new_media(user['id'],incoming)
            ACCOUNT_STORAGE.ensure(user['id'],1)
        if re.fullmatch(r'/api/assets/[^/]+/share', path):
            if not isinstance(incoming.get('shared'), bool):
                return self.send_json({'error': 'invalid_share', 'message': '分享状态必须为开启或关闭'}, 400)
            item_id = path.split('/')[-2]
            with LOCK:
                items = read_assets()
                target = next((item for item in items if item.get('id') == item_id), None)
                if not target: return self.send_json({'error': 'asset_not_found'}, 404)
                if target.get('ownerId') != user['id']:
                    return self.send_json({'error': 'forbidden', 'message': '只能操作自己的素材'}, 403)
                target['shared'] = incoming['shared']
                write_file(ASSETS_FILE, items)
            return self.send_json({'asset': target})
        if re.fullmatch(r'/api/community/shares/(?:projects|images|videos|music|models)(?:/[^/]+)?',path):
            return self.community_share_api(path,incoming)
        if path.startswith('/api/previs/assets') or re.fullmatch(r'/api/models/[^/]+/favorite',path):
            return self.previs_assets_api(path, 'POST', incoming)
        if path == '/api/media/migrate-inline':
            if user.get('role') != 'admin': return self.send_json({'error': 'forbidden', 'message': '需要管理员权限'}, 403)
            # 默认 dry-run：真迁移必须显式传 dryRun=false（避免误点一下就动一百多 MB 数据）
            dry_run = incoming.get('dryRun') is not False
            try:
                limit = int(incoming.get('limit') or 0)
            except (TypeError, ValueError):
                limit = 0
            return self.send_json({'report': migrate_inline_assets(dry_run=dry_run, limit=max(0, limit))})
        if path == '/api/account/phone':
            phone = normalize_phone(incoming.get('phone'))
            current_password = str(incoming.get('currentPassword') or '')
            if not phone:
                return self.send_json({'error': 'invalid_phone', 'message': '请输入有效的 11 位手机号'}, 400)
            with auth_db() as db:
                account = db.execute('SELECT password_hash, password_salt FROM users WHERE id = ?', (user['id'],)).fetchone()
                if not account or not account['password_hash'] or not verify_password(current_password, account['password_hash'], account['password_salt']):
                    return self.send_json({'error': 'invalid_credentials', 'message': '当前密码不正确'}, 401)
                taken = db.execute('SELECT 1 FROM users WHERE phone = ? AND id != ?', (phone, user['id'])).fetchone()
                if taken:
                    return self.send_json({'error': 'phone_registered', 'message': '该手机号已被其他账户使用'}, 409)
                db.execute('UPDATE users SET phone = ?, updated_at = ? WHERE id = ?', (phone, auth_iso(), user['id']))
            return self.send_json({'phone': phone, 'message': '手机号已更新'}, 200)
        if path == '/api/account/email/send-code':
            email = normalize_email(incoming.get('email'))
            if not email:
                return self.send_json({'error': 'invalid_email', 'message': '请输入有效的新邮箱地址'}, 400)
            current_password=str(incoming.get('currentPassword') or '')
            with auth_db() as db:
                account=db.execute('SELECT password_hash,password_salt FROM users WHERE id=?',(user['id'],)).fetchone()
                if not account or not account['password_hash'] or not verify_password(current_password,account['password_hash'],account['password_salt']):
                    return self.send_json({'error':'invalid_credentials','message':'请使用当前密码确认更换邮箱'},401)
            current_dt = auth_now(); current = auth_iso(current_dt)
            minute_ago = auth_iso(current_dt - timedelta(seconds=60))
            hour_ago = auth_iso(current_dt - timedelta(hours=1))
            day_ago = auth_iso(current_dt - timedelta(days=1))
            ip = self.client_ip()
            with auth_db() as db:
                own = db.execute("SELECT normalized_identifier FROM auth_identities WHERE type = 'email' AND user_id = ?", (user['id'],)).fetchone()
                if own and own['normalized_identifier'] == email:
                    return self.send_json({'error': 'same_email', 'message': '新邮箱和当前邮箱相同'}, 400)
                taken = db.execute("SELECT 1 FROM auth_identities WHERE type = 'email' AND normalized_identifier = ? AND user_id != ?", (email, user['id'])).fetchone()
                if taken:
                    return self.send_json({'error': 'email_registered', 'message': '该邮箱已被其他账户使用'}, 409)
            code_id,code,error=reserve_verification_code(email,'change_email',ip,user['id'])
            if error:return self.send_json(error,429)
            try:
                delivery=send_login_email(email,code,'change_email')
            except Exception as exc:
                with auth_db() as db:db.execute('UPDATE verification_codes SET consumed_at=? WHERE id=?',(auth_iso(),code_id))
                print(f'[CanvasFlow Auth] email delivery failed: {exc}')
                return self.send_json({'error':'email_delivery_failed','message':'验证码邮件发送失败，请检查邮件服务配置'},502)
            payload = {'sent': True, 'email': email, 'expiresIn': 600, 'delivery': delivery, 'purpose': 'change_email'}
            if delivery == 'development' and AUTH_DEV_MODE:
                payload['devCode'] = code
            return self.send_json(payload, 202)
        if path == '/api/account/email':
            email = normalize_email(incoming.get('email'))
            code = str(incoming.get('code') or '').strip()
            if not email:
                return self.send_json({'error': 'invalid_email', 'message': '请输入有效的新邮箱地址'}, 400)
            if not re.fullmatch(r'\d{6}', code):
                return self.send_json({'error': 'invalid_code', 'message': '请输入新邮箱收到的六位验证码'}, 400)
            current_dt = auth_now(); current = auth_iso(current_dt)
            with auth_db() as db:
                db.execute('BEGIN IMMEDIATE')
                own = db.execute("SELECT id, normalized_identifier FROM auth_identities WHERE type = 'email' AND user_id = ?", (user['id'],)).fetchone()
                if own and own['normalized_identifier'] == email:
                    return self.send_json({'error': 'same_email', 'message': '新邮箱和当前邮箱相同'}, 400)
                taken = db.execute("SELECT 1 FROM auth_identities WHERE type = 'email' AND normalized_identifier = ? AND user_id != ?", (email, user['id'])).fetchone()
                if taken:
                    return self.send_json({'error': 'email_registered', 'message': '该邮箱已被其他账户使用'}, 409)
                row = db.execute("SELECT * FROM verification_codes WHERE channel = 'email' AND identifier = ? AND purpose = 'change_email' AND requested_user_id=? AND consumed_at IS NULL ORDER BY created_at DESC LIMIT 1", (email,user['id'])).fetchone()
                if not row:
                    return self.send_json({'error': 'code_not_found', 'message': '请先获取新邮箱的验证码'}, 400)
                if row['expires_at'] <= current:
                    db.execute('UPDATE verification_codes SET consumed_at = ? WHERE id = ?', (current, row['id']))
                    return self.send_json({'error': 'code_expired', 'message': '验证码已过期，请重新获取'}, 400)
                if int(row['attempts'] or 0) >= 5:
                    db.execute('UPDATE verification_codes SET consumed_at = ? WHERE id = ?', (current, row['id']))
                    return self.send_json({'error': 'attempt_limit', 'message': '验证码错误次数过多，请重新获取'}, 429)
                if not hmac.compare_digest(row['code_hash'], verification_digest(email, code, 'change_email')):
                    db.execute('UPDATE verification_codes SET attempts = attempts + 1 WHERE id = ?', (row['id'],))
                    return self.send_json({'error': 'code_mismatch', 'message': '验证码不正确'}, 400)
                db.execute('UPDATE verification_codes SET consumed_at = ? WHERE id = ?', (current, row['id']))
                if own:
                    db.execute("UPDATE auth_identities SET identifier = ?, normalized_identifier = ?, verified_at = ? WHERE id = ?", (email, email, current, own['id']))
                else:
                    db.execute("INSERT INTO auth_identities (id, user_id, type, identifier, normalized_identifier, verified_at, created_at) VALUES (?, ?, 'email', ?, ?, ?, ?)", (f'identity-{uuid.uuid4().hex}', user['id'], email, email, current, current))
                account = db.execute('SELECT nickname, avatar, role, phone FROM users WHERE id = ?', (user['id'],)).fetchone()
            updated = {'id': user['id'], 'nickname': account['nickname'], 'avatar': account['avatar'], 'email': email, 'phone': account['phone'] or '', 'role': account['role'] or 'user'}
            return self.send_json({'user': updated, 'message': '邮箱已更新，下次登录请使用新邮箱'}, 200)
        if path == '/api/account/password':
            current_password = str(incoming.get('currentPassword') or '')
            new_password, password_error = validate_password(incoming.get('newPassword'))
            if password_error:
                return self.send_json({'error': 'weak_password', 'message': password_error}, 400)
            with auth_db() as db:
                account = db.execute('SELECT password_hash, password_salt FROM users WHERE id = ?', (user['id'],)).fetchone()
                if not account or not account['password_hash'] or not verify_password(current_password, account['password_hash'], account['password_salt']):
                    return self.send_json({'error': 'invalid_credentials', 'message': '当前密码不正确'}, 401)
                if verify_password(new_password, account['password_hash'], account['password_salt']):
                    return self.send_json({'error': 'same_password', 'message': '新密码不能和当前密码相同'}, 400)
                password_hash, password_salt = create_password_hash(new_password)
                db.execute('UPDATE users SET password_hash = ?, password_salt = ?, updated_at = ? WHERE id = ?', (password_hash, password_salt, auth_iso(), user['id']))
                db.execute('DELETE FROM sessions WHERE user_id=? AND token_hash<>?',(user['id'],session_digest(self.session_token())))
                db.execute("UPDATE verification_codes SET consumed_at=? WHERE purpose='change_email' AND requested_user_id=? AND consumed_at IS NULL", (auth_iso(), user['id']))
            return self.send_json({'updated': True, 'message': '密码已更新，下次登录请使用新密码'}, 200)
        if path.startswith('/api/jobs/') and path.endswith('/cancel'):
            job_id = path.split('/')[-2]
            target = self.find_job(job_id, user['id'])
            if not target: return self.send_json({'error': 'job_not_found', 'message': '任务不存在'}, 404)
            # sync=False：取消不该顺带去上游查一次状态。
            current = job_view(target, sync=False)
            if current.get('status') in {'completed', 'failed'}:
                return self.send_json({'error': 'job_not_cancellable', 'message': '任务已经结束，无法取消'}, 409)
            entry = next((item for item in visible_ai_models(user['id']) if item.get('id') == current.get('modelId')), None)
            # 配了「取消接口」才去通知上游；没配就如实说没通知，不假装成功。
            kind = current.get('kind') or 'video'
            if kind not in ('video','image'):
                return self.send_json({'error':'job_not_cancellable','message':'该类型任务暂不支持取消，请等待任务完成'},409)
            notified, message = cancel_provider_job(entry, current, kind) if entry else (False, '找不到任务对应的模型配置，未通知上游')
            if not notified:
                return self.send_json({'error':'upstream_cancel_failed','message':message,'upstreamCancelled':False},409)
            with LOCK:
                latest = self.find_job(job_id, user['id'])
                if not latest or latest.get('status') in ('completed','failed'):
                    return self.send_json({'error':'job_not_cancellable','message':'任务已结束，请刷新查看结果'},409)
                cancelled = dict(latest)
                cancelled.update({
                    'status': 'failed', 'progress': 0, 'upstreamCancelled': True,
                    'error': f'任务已取消（{message}）', 'cancelledAt': now(),
                })
                append_job(cancelled)
            return self.send_json({
                'cancelled': True, 'upstreamCancelled': bool(notified), 'message': message,
                'job': {key: value for key, value in cancelled.items() if key != 'referenceImages'},
            })
        if path.startswith('/api/jobs/') and path.endswith('/retry'):
            original_id = path.split('/')[-2]
            original = self.find_job(original_id, user['id'])
            if not original: return self.send_json({'error': 'job_not_found', 'message': '任务不存在'}, 404)
            if original.get('providerProtocol') == DEPTH_PROTOCOL:
                try:
                    recovered = self.server.depth_service.recover(original)
                except DepthError as exc:
                    return self.send_json({'message': str(exc)}, exc.status)
                return self.send_json({'job': recovered}, 202)
            current = job_view(original)
            if current.get('status') != 'failed': return self.send_json({'error': 'job_not_retryable', 'message': '只有失败任务可以重试'}, 409)
            # Reuse the normal submit validation/adapter and copy all generation
            # inputs, instead of maintaining a second, incomplete retry payload.
            retry_input = {key: clone(current[key]) for key in (
                'prompt', 'projectId', 'modelId', 'generationSettings', 'advancedSettings',
                'upstreamInputs', 'referenceImages', 'sourceVideos', 'sourceAudios', 'boundMediaSlots',
                'styleTone', 'cameraControl', 'cameraPresets') if key in current}
            retry_input['outputId'] = str(incoming.get('outputId') or current.get('outputId') or '')[:100]
            workspace_id, _ = self.workspace_scope(user)
            public_job, failure = create_video_job(user, retry_input, workspace_id, retry_of=current)
            if failure:
                return self.send_json({key: value for key, value in failure.items() if key != 'status'}, failure['status'])
            return self.send_json({'job': public_job}, 202)
        if path == '/api/credits/recharge':
            return self.send_json({'error':'payment_not_configured','message':'在线支付尚未开通，请联系客服充值。积分只能由管理员核实到账后调整。'},503)
        if path == '/api/ai/tts':
            # ★ 轮询式提交：前端传 asyncTask=true 时**立即返回 jobId**，进度与结果由 /api/jobs/{id} 轮询。
            #   不传则保持原来的「一次请求等结果」行为 —— 向后兼容旧前端与其它调用方。
            if incoming.get('asyncTask') is True or 'audioComposer' in incoming:
                public_job, failure = create_audio_job(user, incoming, self.workspace_scope(user)[0])
                if failure:
                    return self.send_json({key: value for key, value in failure.items() if key != 'status'}, failure['status'])
                return self.send_json({'jobId': public_job['id'], 'job': public_job}, 202)
            model_id = str(incoming.get('modelId') or '').strip()
            entry = next((m for m in visible_ai_models(user['id']) if m.get('id') == model_id and m.get('enabled') and model_has_usage(m, 'tts')), None) if model_id else None
            if not entry:
                return self.send_json({'error': 'tts_model_not_found', 'message': '所选 TTS 模型不存在或未启用，请在管理后台「模型接入」中配置文字转语音模型'}, 400)
            # ★★ 统一媒体端点（音乐 / 语音生成）：走 `POST /v1/media/generate` + 轮询。
            #    绝不能落到下面的 `call_tts` —— `audio/speech` 在 lk888 这类平台上是**路由级 404**
            #    （接口清单里只有 media/generate + skills/*），而音乐生成模型只从 media/generate 收。
            if media_generate_entry(entry):
                submitted, error = submit_audio_media_generate(
                    entry, incoming.get('text'), voice=str(incoming.get('voice') or ''),
                    spec=media_audio_spec(incoming))
                if error:
                    return self.send_json({'error': 'tts_failed', 'message': error}, 502)
                deadline = time.monotonic() + max(1, provider_timeout_value(entry, 'imageTotalWait', 3)) * 60
                polled, error = poll_audio_task(
                    entry, submitted, str(entry.get('baseUrl') or '').rstrip('/'),
                    str(entry.get('apiKey') or '').strip(), deadline)
                if error:
                    return self.send_json({'error': 'tts_failed', 'message': error}, 502)
                audio_data, error = finish_audio_result(polled, time.monotonic() + 120)
                if error:
                    return self.send_json({'error': 'tts_failed', 'message': error}, 502)
                audio_format = 'wav' if audio_data.startswith('data:audio/wav') else 'mp3'
                return self.send_json({'audio': audio_data, 'format': audio_format,
                                       'billing': charge_generation_after(
                                           user, entry, prompt_text=str(incoming.get('text') or ''),
                                           calls=1, label=entry.get('name'))}, 200)
            raw_volume = incoming.get('volume')
            audio_data, error = call_tts(
                entry, incoming.get('text'),
                voice=str(incoming.get('voice') or 'alloy'),
                speed=incoming.get('speed') or 1.0,
                pitch=incoming.get('pitch') or 0,
                volume=1.0 if raw_volume is None else raw_volume,
                mode=str(incoming.get('mode') or 'speech'),
                spec=sanitize_audio_spec(incoming.get('spec')),
            )
            if error:
                return self.send_json({'error': 'tts_failed', 'message': error}, 502)
            return self.send_json({'audio': audio_data, 'format': 'mp3',
                                   'billing': charge_generation_after(
                                       user, entry, prompt_text=str(incoming.get('text') or ''),
                                       calls=1, label=entry.get('name'))}, 200)
        if path == '/api/ai/image-generate':
            # ★ 轮询式提交：前端传 asyncTask=true 时**立即返回 jobId**，进度与结果由 /api/jobs/{id} 轮询。
            #   不传则保持原来的「一次请求等结果」行为 —— 向后兼容旧前端与其它调用方。
            if incoming.get('asyncTask') is True:
                public_job, failure = create_image_job(user, incoming, self.workspace_scope(user)[0])
                if failure:
                    return self.send_json({key: value for key, value in failure.items() if key != 'status'}, failure['status'])
                return self.send_json({'jobId': public_job['id'], 'job': public_job}, 202)
            model_id = str(incoming.get('modelId') or '').strip()
            entry = next((m for m in visible_ai_models(user['id']) if m.get('id') == model_id and m.get('enabled') and model_has_usage(m, 't2i')), None) if model_id else None
            if not entry:
                return self.send_json({'error': 'ai_model_not_found', 'message': '所选生图模型不存在或未启用，请在管理后台「模型接入」中配置'}, 400)
            raw_references = incoming.get('referenceImages')
            references = [item for item in raw_references if isinstance(item, str) and item.strip()] if isinstance(raw_references, list) else []
            # ★ 预设提示词由**服务端**注入：前端（尤其普通用户/VIP）手里没有正文，只传 presetScene。
            #   管理员那边即使把正文一起传上来，也以库里的为准 —— 免得两边悄悄不一致。
            # ★ 用户自己写的补充内容（`prompt`）**拼在后面一起发**：预设是起点，用户可以再补充。
            preset_scene = str(incoming.get('presetScene') or '').strip()[:80]
            preset_text = preset_prompt_text(preset_scene) if preset_scene else ''
            user_text = str(incoming.get('prompt') or '').strip()
            reference_image = incoming.get('referenceImage')
            has_image = bool(references or isinstance(reference_image, str) and reference_image.strip())
            if issue := preset_image_input_error(preset_scene, user_text, has_image):
                return self.send_json({'error':'preset_input_required','message':issue}, 400)
            prompt_text = '\n'.join([part for part in (preset_text, user_text) if part]) or None
            # ★ r884：`tt-image-2.5-token` 这类**按 Token** 的生图模型正是「上游先预扣」的典型 ——
            #   所以这里也走两阶段（预扣 → 拿上游 usage 结算）。按次模型则是一次性平扣（差额为 0）。
            entry=image_entry_options(entry,incoming)
            if entry.get('_outpaint'):
                prompt_text = render_outpaint_prompt(entry['_outpaint'])
                preset_scene = 'outpaint'
            charge = open_generation_charge(user, entry, prompt_text=prompt_text or '', calls=1,
                                            label=entry.get('name'))
            trace = {}
            image_data, error = call_image_generation(
                entry, prompt_text,
                size=str(incoming.get('size') or '1024x1024'),
                reference_image=incoming.get('referenceImage') if isinstance(incoming.get('referenceImage'), str) else None,
                reference_images=references,
                quality=incoming.get('quality') if isinstance(incoming.get('quality'), str) else None,
                trace=trace,
            )
            if image_data and not error and preset_scene == '720_panoramic':
                try:
                    image_data = prepare_panorama_image(image_data, str(incoming.get('size') or ''))
                except ValueError as exc:
                    error = str(exc)
            settlement = settle_generation_charge(charge, trace.get('usage'), failed=bool(error),
                                                  label=entry.get('name'))
            if error:
                return self.send_json({'error': 'image_generate_failed', 'message': error}, 502)
            return self.send_json({'image': image_data, 'model': entry.get('name'),
                                   'billing': billing_payload(charge, settlement, trace.get('usage'))}, 201)
        if path == '/api/ai/image-to-text':
            model_id = str(incoming.get('modelId') or '').strip()
            entry = next((m for m in visible_ai_models(user['id']) if m.get('id') == model_id and m.get('enabled')), None) if model_id else None
            if model_id and not entry:
                return self.send_json({'error': 'ai_model_not_found', 'message': '所选模型不存在或未启用', 'debug': {'model_id': model_id, 'enabled_ids': [m.get('id') for m in visible_ai_models(user['id']) if m.get('enabled')], 'file': str(AI_MODELS_FILE)}}, 400)
            if entry:
                description, error = describe_image_with_model(incoming.get('image'), incoming.get('instruction'), entry)
                model_name = entry.get('name')
            else:
                description, error = describe_image_with_ai(incoming.get('image'), incoming.get('instruction'))
                model_name = str(os.environ.get('OPENAI_VISION_MODEL') or '服务端默认模型')
            if error:
                status = 503 if 'OPENAI_API_KEY' in error else 502
                return self.send_json({'error': 'image_to_text_failed', 'message': error}, status)
            # ★ r884：图生文按次 / 按 Token 计费。输入侧要加**图片 token 余量** ——
            #   只按 instruction 那几十个字估算会严重低估（图才是上下文的大头）。
            return self.send_json({'description': description, 'model': model_name,
                                   'billing': charge_generation_after(
                                       user, entry, prompt_text=str(incoming.get('instruction') or ''),
                                       output_text=description or '',
                                       extra_input_tokens=VISION_INPUT_TOKEN_ALLOWANCE,
                                       label=(entry or {}).get('name'))})
        if path in ('/api/ai/video-dubbing','/api/ai/video-dubbing/capabilities','/api/ai/video-dubbing/status'):
            return self.video_dubbing_request(path,user,incoming)
        if path in ('/api/ai/shot-breakdown','/api/ai/shot-breakdown/status'):
            return self.shot_breakdown_request(user, incoming, status_only=path.endswith('/status'))
        if path in ('/api/ai/video-to-prompt', '/api/ai/video-prompt-frames', '/api/media-tools/element-video-source'):
            from video_prompt import INSTRUCTION, VideoServiceError, extract_frames, generate, selected_video_file, source_video_file
            frames_only = path == '/api/ai/video-prompt-frames'
            element_source = path == '/api/media-tools/element-video-source'
            if not frames_only and not element_source:
                if incoming.get('mode') != 'video':
                    return self.send_json({'message':'请选择整段视频分析模式'}, 400)
                instruction = incoming.get('instruction', '')
                if not isinstance(instruction, str) or len(instruction) > 4000:
                    return self.send_json({'message':'视频反推提示词应为不超过 4000 字的文本'}, 400)
                instruction = instruction.strip() or INSTRUCTION
                model_id = str(incoming.get('modelId') or '').strip()
                entry = next((m for m in visible_ai_models(user['id']) if m.get('enabled')
                              and m.get('id') == model_id and model_video_understanding(m)), None)
                if not entry:
                    return self.send_json({'message':'所选模型未启用或不支持整段视频理解'}, 400)
                if not provider_has_credentials(entry):
                    return self.send_json({'message':'请在供应商设置中配置视频理解接口凭证'}, 400)
            workspace, valid = self.workspace_scope(user)
            if self.request_workspace_id() and self.request_workspace_id() != workspace:
                return self.send_json({'message':'工作区不存在'}, 404)
            if incoming.get('projectId'):
                project = next((p for p in read_projects() if p.get('id') == incoming['projectId']
                                and p.get('ownerId') == user['id'] and in_workspace(p, workspace, valid)), None)
                if not project:
                    return self.send_json({'message':'项目不存在或不属于当前工作区'}, 404)
            try:
                with source_video_file(incoming.get('videoUrl'), user['id'], check_media=validate_new_media,
                        resolve_media=resolve_media_file, media_opener=open_media_url, size_limit=MEDIA_FETCH_MAX_BYTES) as source:
                    if element_source:
                        from shot_breakdown import probe
                        duration, _ = probe(source, ROOT)
                        start, end = incoming.get('trimStart'), incoming.get('trimEnd')
                        if start is None and end is None:
                            return self.send_json({'url':incoming['videoUrl'], 'duration':duration})
                        if (type(start) not in (float, int) or type(end) not in (float, int)
                                or not 0 <= start < end <= duration + .05):
                            return self.send_json({'message':'截取范围必须在来源视频时长以内。'}, 400)
                        with selected_video_file(source, ROOT, start, min(end, duration)) as clip:
                            if clip.stat().st_size > MEDIA_MAX_BYTES:
                                raise ValueError('截取的视频超过本地素材大小上限，请缩短截取范围。')
                            actual, _ = probe(clip, ROOT)
                            saved = save_media_blob(clip.read_bytes(), 'video/mp4', '元素替换参考片段.mp4', owner_id=user['id'])
                        return self.send_json({'url':saved['url'], 'duration':actual})
                    if frames_only:
                        frames = extract_frames(source, ROOT, incoming.get('trimStart'), incoming.get('trimEnd'), incoming.get('frameCount'))
                        return self.send_json(frames)
                    timeout = provider_timeout_value(entry, 'textExec', 120)
                    with selected_video_file(source, ROOT, incoming.get('trimStart'), incoming.get('trimEnd')) as selected:
                        charge = open_generation_charge(user, entry, prompt_text=instruction)
                        try:
                            text, usage = generate(selected, entry, open_http_url, auth_headers(entry), timeout, instruction=instruction)
                        except Exception:
                            settle_generation_charge(charge, failed=True)
                            raise
                settlement = settle_generation_charge(charge, usage)
                return self.send_json({'text':text, 'model':entry.get('name'), 'billing':billing_payload(charge, settlement, usage)})
            except StorageError as error:
                return self.send_json({'message':str(error)}, error.status)
            except VideoServiceError as error:
                return self.send_json({'message':str(error)}, 502)
        if path == '/api/ai/text-generate':
            # 文本节点底部面板的「发送」：用户输入的是要求，交给语言大模型生成正文后再写回节点。
            prompt = str(incoming.get('prompt') or '').strip()
            purpose = incoming.get('purpose')
            _, output_limit, _ = text_generation_profile(purpose)
            # ★★ 脚本节点的「智能合成」走**预设模板**：前端只传 `presetScene` + 这一镜的字段值，
            #   服务端把模板里的 `【字段】` 占位替换掉再送模型。
            #   为什么不让前端拼好整段？—— 预设提示词正文按设计**只下发给管理员**，
            #   普通用户 / VIP 在浏览器里根本拿不到它（见 `preset_prompts_for_role`）。
            preset_scene = str(incoming.get('presetScene') or '').strip()
            if preset_scene:
                template = read_preset_prompts().get(preset_scene, {}).get('prompt')
                if template:
                    prompt = render_preset_template(template, incoming.get('presetFields')).strip()
            if not prompt:
                return self.send_json({'error': 'empty_prompt', 'message': '请先写下你想生成的内容'}, 400)
            model_id = str(incoming.get('modelId') or '').strip()
            entry = next((m for m in visible_ai_models(user['id']) if m.get('id') == model_id and m.get('enabled')), None) if model_id else None
            if model_id and not entry:
                return self.send_json({'error': 'ai_model_not_found', 'message': '所选文本模型不存在或未启用，请在管理后台「模型接入」中配置'}, 400)
            # ★ 调用方没指定模型时，**自动挑一个启用中的文本模型**。
            #   以前这里直接落到 `generate_text_with_ai`（只认服务端 OPENAI_API_KEY），
            #   于是本机明明在「模型接入」里启用了文本模型，调用方（如脚本节点的「合成提示词」）
            #   却收到「未配置语言模型」—— 要求每个调用点都知道 modelId 太脆了。
            if not entry:
                entry = next((m for m in visible_ai_models(user['id']) if m.get('enabled') and model_has_usage(m, 'text')), None)
            if purpose == 'script_storyboard' and entry and not model_has_usage(entry, 'text'):
                return self.send_json({'message': '分镜脚本需要文本模型，请重新选择模型'}, 400)
            references = incoming.get('referenceImages', [])
            if references and not entry and not default_text_model_entry():
                return self.send_json({'message': '未配置语言模型，请先启用一个文本模型'}, 400)
            if purpose == 'script_asset_recognition' and not references:
                return self.send_json({'message':'识别脚本资产需要至少一张参考图'}, 400)
            try:
                if incoming.get('purpose') == 'video_prompt_frames':
                    from video_prompt import validate_frame_images
                    validate_frame_images(references)
                    images = references
                else:
                    if not isinstance(references, list):
                        return self.send_json({'message': '参考图片列表格式无效'}, 400)
                    images = [video_reference_values(user['id'], ref, 'image')[1] for ref in references]
            except ValueError as error:
                return self.send_json({'message': str(error)}, 400)
            charge, settlement, trace = None, None, {}
            if entry:
                # ★ r884 两阶段：预扣（按提示词估算 + max_tokens 上限）→ 上游 usage → 结算多退少补。
                #   输出上限由同一 profile 决定，必须与真正的模型请求一致，
                #   否则预扣上限和真实上限对不上（这是「预扣」唯一允许的误差来源）。
                # ★ 预扣的输入侧必须与真正发出去的文本一致（`text_generation_input_text`），
                #   否则系统提示那几十个 token 会被漏算，预扣系统性偏低。
                charge = open_generation_charge(user, entry,
                                                prompt_text=text_generation_input_text(prompt, purpose),
                                                extra_input_tokens=len(images) * VISION_INPUT_TOKEN_ALLOWANCE,
                                                max_tokens=output_limit, label=entry.get('name'))
                text, error = generate_text_with_model(prompt, entry, trace=trace, purpose=purpose, reference_images=images)
                settlement = settle_generation_charge(charge, trace.get('usage'), failed=bool(error),
                                                      label=entry.get('name'))
                model_name = entry.get('name')
            else:
                text, error = generate_text_with_ai(prompt, purpose=purpose, reference_images=images)
                model_name = str(os.environ.get('OPENAI_TEXT_MODEL') or '服务端默认模型')
            if error:
                return self.send_json({'error': 'text_generate_failed', 'message': error}, 502)
            return self.send_json({'text': text, 'model': model_name,
                                   'billing': billing_payload(charge, settlement, trace.get('usage'))})
        if path == '/api/ai/translate':
            # 节点卡片上的「翻译提示词」：中英互译，@节点引用等结构标记原样保留。
            raw_text = str(incoming.get('text') or '')
            if not raw_text.strip():
                return self.send_json({'error': 'empty_text', 'message': '提示词为空，请输入内容后点击'}, 400)
            model_id = str(incoming.get('modelId') or '').strip()
            models = [model for model in visible_ai_models(user['id']) if model.get('enabled') and model_has_usage(model, 'text')]
            if model_id:
                entry = next((model for model in models if model.get('id') == model_id), None)
                if not entry:
                    return self.send_json({'error': 'ai_model_not_found', 'message': '所选语言模型不存在或未启用'}, 400)
            else:
                entry = next((model for model in models if provider_has_credentials(model)), None) or default_text_model_entry()
            translated, error, direction = translate_prompt_text(raw_text, entry)
            if error:
                return self.send_json({'error': 'translate_failed', 'message': error}, 502)
            # ★ r884：翻译按 Token 计费 —— 逐段并发调用，逐段汇总 usage 不划算，
            #   而我们**同时知道输入与输出文本**，按真实长度估算比预扣更贴近实际。
            return self.send_json({'text': translated, 'direction': direction, 'model': entry.get('model') or entry.get('name'),
                                   'billing': charge_generation_after(
                                       user, entry, prompt_text=raw_text, output_text=translated or '',
                                       label=(entry or {}).get('name'))})
        if path == '/api/admin/ai-providers':
            scope, err = self.model_scope_request(user)
            if err: return self.send_json(err, 403)
            item = provider_record(incoming)
            validate_provider_access(user.get('role'), item['baseUrl'])
            if not item['provider'] or not item['baseUrl']:
                return self.send_json({'error': 'invalid_provider'}, 400)
            with LOCK:
                rows = read_ai_providers()
                if any(provider_identity(row) == provider_identity(item)
                       and (item.get('providerGroup') == 'canvasflow' or row.get('providerGroup') == 'canvasflow'
                            or row.get('id') in BUILTIN_PROVIDERS) for row in rows):
                    return self.send_json({'error': 'duplicate_provider', 'message': '已存在同名配置，请换一个名称'}, 409)
                if (item.get('providerGroup') == 'canvasflow'
                        and any(provider_identity(row) == provider_identity(item) for row in visible_ai_models(user['id']))):
                    return self.send_json({'error': 'duplicate_provider', 'message': '该名称已被其他模型配置使用'}, 409)
                source = next((row for row in rows if row['id'] == incoming.get('inheritKeyFrom')), None)
                if source and http_origin(source['baseUrl']) == http_origin(item['baseUrl']):
                    item['apiKey'] = item.get('apiKey') or source.get('apiKey') or ''
                rows.append(item)
                write_file(AI_PROVIDERS_FILE, rows)
            return self.send_json({'provider': ai_provider_public(item)}, 201)
        if path == '/api/admin/ai-models':
            scope, err = self.model_scope_request(user)
            if err: return self.send_json(err, 403)
            item = normalize_ai_model(incoming)
            validate_provider_access(user.get('role'),item['baseUrl'])
            if not item['name'] or not item['model'] or not item['baseUrl']:
                return self.send_json({'error': 'invalid_ai_model', 'message': '名称、模型标识和接口地址不能为空'}, 400)
            # ★ 归属：主供应商留空（所有人可见可调），供应商设置写当前用户（只有本人可见可用）
            item['ownerId'] = '' if scope == 'global' else str(user['id'])
            # 面板里新增/复制模型时，密钥从不下发浏览器，所以由服务端按来源模型继承。
            # ★ 只能继承**自己可见范围内**的模型 —— 否则随便传个 id 就能把别人的 Key 偷过来。
            source_id = str(incoming.get('inheritKeyFrom') or '').strip()
            if source_id and not item.get('apiKey'):
                source = next((m for m in visible_ai_models(user['id']) + read_ai_providers() if m.get('id') == source_id), None)
                if source:
                    if http_origin(source['baseUrl'])!=http_origin(item['baseUrl']):raise NetworkAccessError('只能在同一个接口主机内继承 API Key')
                    item['apiKey'] = str(source.get('apiKey') or '')
            with LOCK:
                items = scoped_ai_models(scope, user['id'])
                # ★ 查重必须查**全局**：id 全局唯一，否则私有模型能用主供应商的 id 造出重复条目
                if any(m.get('id') == item['id'] for m in read_ai_models()):
                    return self.send_json({'error': 'ai_model_exists', 'message': '模型 ID 已存在'}, 409)
                items.insert(0, item)
                write_scoped_ai_models(scope, user['id'], items)
            return self.send_json({'model': ai_model_public(item)}, 201)
        if path == '/api/admin/ai-models/batch-test':
            scope, err = self.model_scope_request(user)
            if err: return self.send_json(err, 403)
            auto_disable = incoming.get('autoDisable') is not False
            items = scoped_ai_models(scope, user['id'])
            targets = [m for m in items if provider_has_credentials(m)]
            results = []

            def probe_one(item):
                try:validate_provider_access(user.get('role'),item.get('baseUrl') or '')
                except NetworkAccessError as error:return {'id':item.get('id'),'name':item.get('name'),'type':item.get('type'),'ok':False,'message':str(error)}
                ok, message = probe_models_endpoint(item, timeout=10)
                return {'id': item.get('id'), 'name': item.get('name'), 'type': item.get('type'), 'ok': ok, 'message': message}

            if targets:
                with ThreadPoolExecutor(max_workers=6) as pool:
                    results = list(pool.map(probe_one, targets))

            disabled_ids = []
            if auto_disable:
                with LOCK:
                    items = scoped_ai_models(scope, user['id'])
                    for item in items:
                        if not item.get('enabled'): continue
                        entry = next((r for r in results if r['id'] == item.get('id')), None)
                        if entry and not entry['ok']:
                            item['enabled'] = False
                            item['updated_at'] = auth_iso()
                            disabled_ids.append(item.get('id'))
                    if disabled_ids: write_scoped_ai_models(scope, user['id'], items)
            for r in results:
                r['action'] = 'disabled' if r['id'] in disabled_ids else ('skipped' if r.get('skipped') else 'kept')
            skipped_no_key = [m.get('name') or m.get('id') for m in items if not provider_has_credentials(m)]
            ok_count = sum(1 for r in results if r['ok'])
            fail_count = len(results) - ok_count
            return self.send_json({'ok': True, 'tested': len(results), 'passed': ok_count, 'failed': fail_count, 'disabled': disabled_ids, 'skippedNoKey': skipped_no_key, 'results': results})
        if path == '/api/admin/ai-models/fetch-remote':
            scope, err = self.model_scope_request(user)
            if err: return self.send_json(err, 403)
            base_url = str(incoming.get('baseUrl') or '').strip().rstrip('/')
            validate_provider_access(user.get('role'),base_url)
            api_key = str(incoming.get('apiKey') or '').strip()
            protocol = str(incoming.get('protocol') or 'openai').lower()
            provider_id = str(incoming.get('providerId') or '').strip()
            # 密钥永不下发浏览器，所以「用已保存的密钥拉列表」必须由服务端自己按地址回查。
            # ★ 回查范围 = 自己可见的模型（含主供应商）—— 普通 VIP 也能借用主供应商的 Key 拉列表。
            if provider_id:
                saved_provider = next((row for row in read_ai_providers() if row.get('id') == provider_id), None)
                if not saved_provider or saved_provider.get('baseUrl', '').rstrip('/') != base_url:
                    return self.send_json({'error': 'provider_not_found', 'message': '找不到与接口地址对应的供应商'}, 404)
                api_key = api_key or str(saved_provider.get('apiKey') or '')
            elif base_url and not api_key:
                same = next((m for m in visible_ai_models(user['id']) + read_ai_providers()
                             if str(m.get('baseUrl') or '').rstrip('/') == base_url and str(m.get('apiKey') or '').strip()), None)
                if same: api_key = str(same.get('apiKey') or '')
            if not base_url or not provider_has_credentials({'apiKey':api_key,'authMode':incoming.get('authMode'),'protocol':protocol}):
                return self.send_json({'error': 'missing_config', 'message': '请先填写接口地址和 API Key 再拉取模型列表'}, 400)
            # ★ r864：改走**带开通状态与模态**的目录接口（见 `fetch_remote_catalog` 的说明）。
            #   `models` 的元素是对象（`{id, name, type, usages, available}`）；旧前端那行
            #   `item.id || item.name || item` 仍然吃得下，所以向后兼容。
            entries, diagnostics, error = fetch_remote_catalog(base_url, api_key, protocol, incoming.get('authMode'))
            if error and not entries:
                return self.send_json({'error': 'fetch_failed', 'message': error, 'diagnostics': diagnostics}, 502)
            known = any(entry.get('available') is not None for entry in entries)
            available_count = sum(1 for entry in entries if entry.get('available') is True)
            # ★ 已开通的排前面：目录是**平台全量**（实测 174 条、只有 19 条已开通），
            #   不排序的话调用方（面板 / 任何脚本）看到的前几十条几乎全是"加了也用不了"的。
            entries.sort(key=lambda item: 0 if item.get('available') is True else 1)
            return self.send_json({'ok': True, 'count': len(entries),
                                   'availableCount': available_count if known else None,
                                   'source': 'skills' if any(entry.get('type') for entry in entries) else 'models',
                                   'models': entries, 'diagnostics': diagnostics})
        # 从上游拉某个模型的参数表（2026-09-25）。
        # ★ 只回传、**不落盘** —— 让管理员在面板里看清楚再决定保存，避免误拉把登记表覆盖掉。
        if path == '/api/admin/model-specs/fetch-upstream':
            if user.get('role') != 'admin':
                return self.send_json({'error': 'forbidden', 'message': '需要管理员权限'}, 403)
            model_name = str(incoming.get('model') or '').strip()
            if not model_name:
                return self.send_json({'error': 'bad_request', 'message': '请先填写上游模型名'}, 400)
            base_url = str(incoming.get('baseUrl') or '').strip()
            if base_url:validate_provider_access(user.get('role'),base_url)
            api_key = str(incoming.get('apiKey') or '').strip()
            entry = None
            # ★★★ 密钥永不下发浏览器 → 没带 key 时由服务端自己把凭据找回来（含主供应商的行）。
            #   回查逻辑单独成函数（`find_model_for_spec_fetch`），因为这里是"拉取失败"的高发点：
            #   见那个函数的说明 —— 只认一种匹配键 = 用户填展示名/大小写不一致时直接报
            #   「缺少接口地址或 API Key」，与上游无关。
            if not api_key:
                entry, lookup_error = find_model_for_spec_fetch(
                    read_ai_models(), subject=model_name, model_id=incoming.get('modelId'))
                if entry:
                    saved_url = str(entry.get('baseUrl') or '')
                    if base_url and (not http_origin(saved_url) or http_origin(base_url) != http_origin(saved_url)):
                        return self.send_json({'error': 'credential_origin_mismatch',
                                               'message': '接口地址与保存凭据不属于同一服务，请提供该地址对应的 API Key'}, 400)
                    api_key = str(entry.get('apiKey') or '')
                    base_url = base_url or saved_url
                    # 回查命中的那一行，上游名以**模型行里的 `model`** 为准
                    # （登记表的键可能是展示名，直接拿去请求上游会 404）。
                    canonical = str(entry.get('model') or '').strip()
                    if canonical:
                        model_name = canonical
                elif not base_url:
                    return self.send_json({'error': 'fetch_failed', 'message': lookup_error}, 502)
            rows, meta, error = fetch_upstream_specs(model_name, base_url, api_key, auth_mode=(entry or {}).get('authMode') if not incoming.get('apiKey') else incoming.get('authMode'))
            if error:
                return self.send_json({'error': 'fetch_failed', 'message': error}, 502)
            return self.send_json({'ok': True, 'model': model_name, 'rows': rows, 'meta': meta})
        # ★★★ 生命周期同步（2026-09-25，用户需求）：模型**停用**后连带清理它的登记行。
        #   删除模型那条路径由服务端在写入时自动清理（见 PUT /api/admin/ai-models），
        #   这里补的是「停用」——停用不一定走保存流程，所以给前端一个显式入口。
        #   `dryRun` 只回报要清什么，不落盘（面板可先提示再执行）。
        if path == '/api/admin/model-specs/prune':
            if user.get('role') != 'admin':
                return self.send_json({'error': 'forbidden', 'message': '需要管理员权限'}, 403)
            scope, err = self.model_scope_request(user)
            if err: return self.send_json(err, 403)
            live = scoped_ai_models(scope, user['id'])
            # 只看启用的：停用的模型等同于"不在模型表里"，登记行一并清掉。
            enabled = [m for m in live if m.get('enabled') is not False]
            if incoming.get('dryRun') is True:
                specs = read_model_specs()
                preview = []
                live_names = {str(m.get('model') or '').strip() for m in enabled}
                live_names |= {str(m.get('name') or '').strip() for m in enabled}
                for kind in ('audio', 'image', 'video'):
                    table = specs.get(kind) or {}
                    if not isinstance(table, dict):
                        continue
                    for subject in table:
                        if subject != '*' and subject not in live_names:
                            preview.append(f'{kind}:{subject}')
                return self.send_json({'ok': True, 'dryRun': True, 'wouldRemove': preview})
            removed, changed = prune_model_specs(enabled)
            return self.send_json({'ok': True, 'removed': removed, 'changed': changed})
        if path == '/api/admin/provider-models-test':
            scope, err = self.model_scope_request(user)
            if err: return self.send_json(err, 403)
            ids = incoming.get('ids') if isinstance(incoming.get('ids'), list) else []
            wanted = {str(item) for item in ids}
            items = scoped_ai_models(scope, user['id'])
            # ★ 空 ids 就是「没有要测的模型」，**不是**「测全部」——
            #   否则前端传空数组会顺手把用户整库模型全探一遍。
            targets = [m for m in items if str(m.get('id')) in wanted]
            probes = {}
            results = []
            for item in targets:
                entry_base = str(item.get('baseUrl') or '').strip()
                entry_key = str(item.get('apiKey') or '').strip()
                entry_model = str(item.get('model') or '').strip()
                if not entry_base or not provider_has_credentials(item) or not entry_model:
                    results.append({'id': item.get('id'), 'ok': False, 'message': '模型配置不完整（接口地址 / API Key）',
                                    'steps': [{'name': '配置检查', 'ok': False, 'free': True, 'ms': 0,
                                               'detail': '模型配置不完整（接口地址 / API Key）'}]})
                    continue
                identity = probe_identity(item)
                if identity not in probes:
                    started = time.monotonic()
                    probes[identity] = (probe_models_endpoint_cached(item, timeout=15), int((time.monotonic() - started) * 1000))
                (ok, message), ms = probes[identity]
                results.append({'id': item.get('id'), 'ok': ok, 'message': message,
                                'steps': [{'name': '翻配模型连通性' if native_video_dubbing(item) else '连通性（GET /models）',
                                           'ok': ok, 'free': True, 'detail': message, 'ms': ms}]})
            return self.send_json({'results': results, 'probed': len(probes), 'cached': len(targets) - len(probes)})
        if path.startswith('/api/admin/ai-models/') and path.endswith('/test'):
            scope, err = self.model_scope_request(user)
            if err: return self.send_json(err, 403)
            # do_POST 顶部已统一解析请求体（incoming），二次 read_json 会阻塞到客户端超时。
            deep = incoming.get('deep') is True
            model_id = path.split('/')[-2]
            entry = next((m for m in scoped_ai_models(scope, user['id']) if m.get('id') == model_id), None)
            if not entry: return self.send_json({'error': 'ai_model_not_found', 'message': '模型不存在'}, 404)
            validate_provider_access(user.get('role'),entry.get('baseUrl') or '')
            kind = str(entry.get('type') or 'i2t')

            # 分步报告：每一步都带上「是否通过 / 说明 / 耗时 / 命中的上游端点」，方便直接定位配置问题。
            steps = []
            started = time.monotonic()
            probe_started = time.monotonic()
            probe_ok, probe_message = probe_models_endpoint_cached(entry)
            steps.append({
                'name': '翻配模型连通性' if native_video_dubbing(entry) else '连通性（GET /models）',
                'ok': probe_ok, 'free': True,
                'detail': probe_message, 'ms': int((time.monotonic() - probe_started) * 1000),
            })
            if not deep:
                return self.send_json({'ok': probe_ok, 'message': probe_message, 'free': True, 'steps': steps})

            # 最小实测：真实调用、产生少量费用。视频按次计费高，只做端点预览不做实测。
            trace = {}
            step_started = time.monotonic()
            if native_video_dubbing(entry):
                steps.append({'name':'多语种翻配','ok':probe_ok,'free':True,'skipped':True,'ms':0,
                              'detail':'生成翻配需提供有对白的视频，可在视频节点的「多语种翻配」中实测。'})
            elif kind == 'video':
                preview = video_endpoint_preview(entry)
                steps.append({
                    'name': '视频链路', 'ok': probe_ok, 'free': True, 'skipped': True,
                    'detail': '视频按次计费较高，未做在线实测；生成时会按下列顺序尝试端点。',
                    'endpoints': preview, 'ms': 0,
                })
            elif kind == 't2i':
                image_data, error = call_image_generation(entry, 'a minimal test image', size='256x256', timeout=90, trace=trace)
                steps.append({
                    'name': '图片链路（生成 256px 测试图）', 'ok': not error, 'free': False,
                    'detail': error or f'已生成测试图（约 {len(image_data or "") // 1024} KB）',
                    'endpoint': trace.get('endpoint', ''), 'transport': trace.get('transport', ''),
                    'ms': int((time.monotonic() - step_started) * 1000),
                })
            elif kind == 'tts':
                audio_data, error = call_tts(entry, '你好', timeout=60, trace=trace)
                steps.append({
                    'name': '音频链路（合成 2 个字）', 'ok': not error, 'free': False,
                    'detail': error or f'已合成音频（约 {len(audio_data or "") // 1024} KB）',
                    'endpoint': trace.get('endpoint', ''), 'ms': int((time.monotonic() - step_started) * 1000),
                })
            else:
                text, error = call_chat_completion(entry, [{'type': 'text', 'text': 'ping'}], max_tokens=1, timeout=30, trace=trace)
                steps.append({
                    'name': '文本链路（1 个输出 token）', 'ok': not error, 'free': False,
                    'detail': error or f'已返回内容（{len(text or "")} 个字符）',
                    'endpoint': trace.get('endpoint', ''), 'ms': int((time.monotonic() - step_started) * 1000),
                })

            ok = all(step['ok'] for step in steps)
            failed = next((step for step in steps if not step['ok']), None)
            total_ms = int((time.monotonic() - started) * 1000)
            message = '全部通过' if ok else f"{failed['name']}失败：{failed['detail']}"
            return self.send_json({'ok': ok, 'message': message, 'steps': steps, 'totalMs': total_ms})
        if path == '/api/projects':
            incoming.update({'ownerId': user['id'], 'ownerName': user['nickname'], 'ownerAvatar': user['avatar']})
            project = clean_project(incoming)
            project['workspaceId'] = self.workspace_scope(user)[0]
            with LOCK:
                projects = read_projects()
                if incoming.get('restoreConflictCopy') is True:
                    original = next((item for item in projects if item['id'] == project['id']), None)
                    if original:
                        if original.get('ownerId') != user['id'] or original.get('workspaceId') != project['workspaceId']:
                            return self.send_json({'error': 'project_id_unavailable'}, 409)
                        return self.send_json({'project': original})
                existing = {item.get('id') for item in projects}
                while project['id'] in existing: project['id'] = f'project-{uuid.uuid4().hex[:8]}'
                # New projects should be visible immediately at the top of the project space.
                project['revision'] = max(1, project_revision(project))
                validate_new_media(user['id'],project)
                projects.insert(0, project)
                write_file(PROJECTS_FILE, projects)
            return self.send_json({'project': project}, 201)
        if path == '/api/assets':
            incoming.update({'ownerId': user['id'], 'ownerName': user['nickname'], 'ownerAvatar': user['avatar']})
            name, kind = str(incoming.get('name') or '未命名素材')[:160], str(incoming.get('kind') or 'file')[:30]
            data = incoming.get('data') if isinstance(incoming.get('data'), str) else ''
            # **优先接受 mediaId 引用**（r684）。内联 base64 只在 <=5MB 时才存得下，
            # 超一点服务端就静默丢掉 —— 用户看到的是一张「存过但打不开」的素材。
            # 现在前端先落盘拿 mediaId，素材表只留引用，多大都不怕。
            media_id = str(incoming.get('mediaId') or '').strip()
            if media_id and not resolve_media_file(media_id):
                return self.send_json({'error': 'media_not_found', 'message': '媒体文件不存在，请重新上传'}, 400)
            # ★★ 配额闸门：素材库 3 GB。超了直接拒绝，并明确告诉用户怎么办。
            #   ★ 这里**只拒绝入库、不删已经落盘的 media 文件** —— 同一个 mediaId 很可能
            #     还被画布节点引用着（前端流程是「先上传拿 mediaId，再建素材行」），
            #     删掉会让用户画布上的图当场裂开。代价是极端情况下 media/ 留一份孤儿文件，
            #     那比「删错用户的图」轻得多。
            media_path = resolve_media_file(media_id) if media_id else None
            try: kind=validate_asset_media(kind,media_path,data)
            except ValueError as error: return self.send_json({'error':'invalid_file_format','message':str(error)},400)
            incoming_bytes = 0
            if not incoming_bytes and data.startswith('data:'):
                _, _, payload = data.partition(',')
                incoming_bytes = max(0, len(payload) * 3 // 4)
            used_bytes = user_storage_usage(user['id'])
            limit=ACCOUNT_STORAGE.quota(user['id'])
            if used_bytes + incoming_bytes > limit:
                return self.send_json({
                    'error': 'storage_quota_exceeded',
                    'message': (f'个人存储空间不足，请删除部分素材'
                                f'（已用 {human_bytes(used_bytes)} / {human_bytes(limit)}）'),
                    'storage': user_storage_view(user['id']),
                }, 413)
            asset = {'id': f'asset-{uuid.uuid4().hex[:10]}', 'name': name, 'kind': kind, 'size': str(incoming.get('size') or f'{max(1, len(data) // 1024)} KB')[:40], 'hasPreview': bool(data or media_id), 'tag': str(incoming.get('tag') or '')[:20], 'ownerId': str(incoming.get('ownerId') or 'user-canvasflow')[:100], 'ownerName': str(incoming.get('ownerName') or '林默').strip()[:120] or '林默', 'ownerAvatar': str(incoming.get('ownerAvatar') or '林')[:4], 'shared': bool(incoming.get('shared', False))}
            if media_id:
                asset['mediaId'] = media_id
                asset['mediaUrl'] = f'/media/{media_id}'
            elif data.startswith('data:'):
                # ★ 以前这里是 `and len(data) <= 5_000_000`：超限就**静默丢掉**，
                #   用户看到的是一张「存过但打不开」的空卡（历史上已经攒了 9 条）。
                #   现在改成：能解出来就**透明转存成落盘文件**，多大都不怕；
                #   解不出来就明确报错，绝不静默丢。
                mime, raw = decode_data_uri(data)
                if not raw:
                    return self.send_json({'error': 'invalid_asset_data',
                                           'message': '素材内容无法解析（不是合法的 base64 data URI），请改用上传接口'}, 400)
                try:
                    blob = save_media_blob(raw, mime, name)
                except ValueError as exc:
                    return self.send_json({'error': 'asset_too_large', 'message': f'素材过大：{exc}'}, 400)
                asset['mediaId'] = blob['mediaId']
                asset['mediaUrl'] = blob['url']
                asset['size'] = f'{len(raw) // 1024} KB'
            asset['workspaceId'] = self.workspace_scope(user)[0]
            asset['createdAt'] = now()
            if incoming.get('origin') in ('generated','uploaded'):asset['origin']=incoming['origin']
            voice_job = incoming.get('roleVoiceJobId')
            if kind == 'audio' and isinstance(voice_job, str) and voice_job:
                source = self.find_job(voice_job, user['id'])
                if source and source.get('workspaceId') == asset['workspaceId'] and source.get('audioUrl') == asset.get('mediaUrl') and source.get('roleVoiceProfile'):
                    asset['roleVoiceProfile'] = source['roleVoiceProfile']
                    metadata = incoming.get('roleVoiceMetadata', {})
                    limits = {'language': 80, 'ageGroup': 40, 'gender': 40, 'accent': 80, 'description': 2000}
                    if not isinstance(metadata, dict) or any(not isinstance(metadata.get(k, ''), str) or
                            len(metadata.get(k, '')) > limit for k, limit in limits.items()):
                        return self.send_json({'error': 'invalid_voice_metadata', 'message': '音色资料格式不正确或超过长度限制。'}, 400)
                    asset['roleVoiceMetadata'] = {k: metadata[k].strip() for k in limits if metadata.get(k, '').strip()}
                    if not all(asset['roleVoiceMetadata'].get(k) for k in ('language','ageGroup','gender')) or not str(incoming.get('name','')).removeprefix('角色音色 · ').strip():
                        return self.send_json({'error':'missing_voice_metadata','message':'请填写名称、语言、年龄段和性别。'},400)
                    if asset['roleVoiceProfile'].get('kind') == 'preview':
                        try:
                            asset['roleVoiceProfile'] = registered_role_voice(source,user['id'],name.removeprefix('角色音色 · '),asset['roleVoiceMetadata'])
                        except (ValueError,OSError) as exc:
                            return self.send_json({'error':'voice_registration_failed','message':str(exc)},409)
                    asset['roleVoiceJobId'] = voice_job
                else:
                    return self.send_json({'error': 'invalid_voice_source', 'message': '未找到此工作区对应的音色生成记录。'}, 400)
            validate_new_media(user['id'],asset)
            with LOCK:
                assets = read_assets()
                existing = None
                if asset.get('roleVoiceProfile'):
                    existing = next((entry for entry in assets if entry.get('ownerId') == user['id']
                                     and entry.get('workspaceId') == asset['workspaceId']
                                     and entry.get('mediaId') == media_id and
                                     (entry.get('roleVoiceJobId') == voice_job or
                                      (not entry.get('roleVoiceJobId') and entry.get('roleVoiceProfile') == asset['roleVoiceProfile']))), None)
                if not existing:
                    assets.append(asset)
                    write_file(ASSETS_FILE, assets)
            return self.send_json({'asset': existing or asset}, 200 if existing else 201)
        if path == '/api/music':
            incoming.update({'ownerId': user['id'], 'ownerName': user['nickname'], 'ownerAvatar': user['avatar']})
            if 'shared' in incoming and not isinstance(incoming['shared'],bool):
                return self.send_json({'error':'invalid_share','message':'分享状态必须为开启或关闭'},400)
            incoming.setdefault('shared',False)
            name = str(incoming.get('name') or '未命名音乐').strip()[:160] or '未命名音乐'
            data = str(incoming.get('data') or '')
            try:
                validate_asset_media('audio', data=data)
            except ValueError as error:
                return self.send_json({'error': 'invalid_file_format', 'message': str(error)}, 400)
            track = {'id': f'music-{uuid.uuid4().hex[:10]}', 'name': name, 'artist': str(incoming.get('artist') or incoming.get('ownerName') or '本地上传').strip()[:120], 'duration': str(incoming.get('duration') or '本地音频')[:30], 'size': str(incoming.get('size') or f'{max(1, len(data) // 1024)} KB')[:40], 'likes': 0, 'ownerId': str(incoming.get('ownerId') or 'user-canvasflow')[:100], 'ownerName': str(incoming.get('ownerName') or '林默').strip()[:120] or '林默', 'ownerAvatar': str(incoming.get('ownerAvatar') or '林')[:4], 'shared': bool(incoming.get('shared', True))}
            if data.startswith('data:audio/'):
                if len(data) > 5_000_000:
                    return self.send_json({'error': 'music_too_large', 'message': '音乐文件过大（超过 5MB），请改用上传接口'}, 400)
                track['data'] = data
            elif data:
                return self.send_json({'error': 'invalid_music_data', 'message': '音乐内容格式不正确'}, 400)
            with LOCK:
                items = read_music(); items.insert(0, track); write_music(items)
            return self.send_json({'music': track}, 201)
        if path == '/api/models':
            # The legacy endpoint must enforce the same real-file rules as publication.
            validate_new_media(user['id'],incoming)
            try:
                workspace = self.workspace_scope(user)[0]
                with LOCK:
                    model = prepare_share('models', incoming, user, None, resolve_media_file,
                                          clean_project, now(), workspace)
                    items = read_models(); items.insert(0, model); write_models(items)
                return self.send_json({'model': model}, 201)
            except CommunityShareError as error:
                return self.send_json({'error': 'invalid_model', 'message': str(error)}, error.status)
        if path == '/api/generate':
            public_job, failure = create_video_job(user, incoming, self.workspace_scope(user)[0])
            if failure:
                return self.send_json({key: value for key, value in failure.items() if key != 'status'}, failure['status'])
            return self.send_json({'job': public_job}, 202)
        if path == '/api/agent/chat':
            return self.agent_chat(user, incoming)
        if path == '/api/agent/sessions':
            return self.agent_create_session(user, incoming)
        if path == '/api/agent/share':
            return self.agent_share_create(user, incoming)
        if path == '/api/workspaces':
            name = str(incoming.get('name') or '').strip()[:40]
            if not name: return self.send_json({'error': 'invalid_name', 'message': '请填写工作区名称'}, 400)
            stamp = now()
            created = {'id': f'workspace-{secrets.token_hex(8)}', 'userId': user['id'], 'name': name,
                       'type': str(incoming.get('type') or '个人空间').strip()[:20] or '个人空间',
                       'isDefault': False, 'createdAt': stamp, 'updatedAt': stamp}
            with LOCK:
                items = read_workspaces(); items.append(created); write_workspaces(items)
            return self.send_json({'workspace': workspace_view(created)}, 201)
        if path == '/api/agent/skills':
            name = str(incoming.get('name') or '').strip()
            prompt = str(incoming.get('prompt') or '').strip()
            skill, error = save_agent_skill(
                user['id'], name, str(incoming.get('description') or ''),
                prompt, icon=str(incoming.get('icon') or 'wand'),
                source=str(incoming.get('source') or 'user'), files=incoming.get('files'),
                primary_path=str(incoming.get('primarySkillFilePath') or ''), create_only=True, metadata=incoming.get('metadata'))
            if error: return self.send_json({'error': 'invalid_skill', 'message': error}, 400)
            return self.send_json({'skill': skill})
        return self.send_json({'error': 'not_found'}, 404)
    def do_DELETE(self):
        try:
            return self._route_delete()
        except PayloadTooLarge:
            return self.send_json({'error': 'payload_too_large', 'message': '请求体超过 8MB 限制'}, 413)
    def _route_delete(self):
        path = unquote(urlparse(self.path).path).rstrip('/')
        if path == '/api/workspace/materials' or path.startswith('/api/workspace/materials/'):
            return self.workspace_materials_api(path,'DELETE')
        if path == '/api/portfolio' or path.startswith('/api/portfolio/'):
            return self.portfolio_api(path,'DELETE')
        if path.startswith('/api/admin/notifications/'):
            return self.notifications_api(path,'DELETE')
        user = self.authenticated_user()
        if not user: return self.send_json({'error': 'unauthenticated', 'message': '请先登录'}, 401)
        if path.startswith('/api/admin/ai-providers/'):
            scope, err = self.model_scope_request(user)
            if err: return self.send_json(err, 403)
            provider_id = path.split('/')[-1]
            if provider_id in BUILTIN_PROVIDERS:
                return self.send_json({'error': 'builtin_provider', 'message': '内置供应商不可删除'}, 403)
            with LOCK:
                rows = read_ai_providers()
                remaining = [row for row in rows if row.get('id') != provider_id]
                if len(rows) == len(remaining): return self.send_json({'error': 'provider_not_found'}, 404)
                write_file(AI_PROVIDERS_FILE, remaining)
            return self.send_json({'deleted': True})
        # 管理员删除单条积分调整记录：台账余额 = SUM(CAST(ROUND(amount * 100) AS INTEGER)) / 100.0，删记录即回退该笔调整
        if path.startswith('/api/admin/credit-history/'):
            if user.get('role') != 'admin': return self.send_json({'error': 'forbidden', 'message': '需要管理员权限'}, 403)
            record_id = path.split('/')[-1]
            if not record_id: return self.send_json({'error': 'invalid_record', 'message': '缺少记录 ID'}, 400)
            with auth_db() as db:
                row = db.execute('SELECT id FROM credit_ledger WHERE id = ?', (record_id,)).fetchone()
                if not row: return self.send_json({'error': 'record_not_found', 'message': '记录不存在或已删除'}, 404)
                db.execute('DELETE FROM credit_ledger WHERE id = ?', (record_id,))
            return self.send_json({'deleted': True, 'id': record_id})
        # 管理后台 → 套餐管理：删除订阅套餐
        if path.startswith('/api/admin/plans/'):
            if user.get('role') != 'admin': return self.send_json({'error': 'forbidden', 'message': '需要管理员权限'}, 403)
            plan_id = path.split('/')[-1]
            if not plan_id: return self.send_json({'error': 'invalid_plan', 'message': '缺少套餐 ID'}, 400)
            with LOCK:
                plans = read_subscription_plans()
                index = next((i for i, item in enumerate(plans) if str(item.get('id')) == plan_id), None)
                if index is None: return self.send_json({'error': 'plan_not_found', 'message': '套餐不存在或已被删除'}, 404)
                removed = plans.pop(index)
                write_subscription_plans(plans)
            return self.send_json({'deleted': True, 'id': plan_id, 'plan': plan_public(removed), 'plans': [plan_public(item) for item in plans]})
        if path.startswith('/api/follows/'):
            result, err = social_set_follow(user['id'], path.split('/')[-1], False)
            return self.send_json(result, err or 200)
        if path.startswith('/api/likes/'):
            parts = path.split('/')          # ['', 'api', 'likes', '<kind>', '<id>']
            if len(parts) == 5:
                result, err = social_set_like(user['id'], parts[3], parts[4], False)
                return self.send_json(result, err or 200)
            return self.send_json({'error': 'invalid_target', 'message': '点赞对象不存在'}, 400)
        if path.startswith('/api/workspaces/'):
            target_id = path.split('/')[-1]
            with LOCK:
                items = read_workspaces()
                target = next((item for item in items
                               if item.get('id') == target_id and item.get('userId') == user['id']), None)
                if not target: return self.send_json({'error': 'workspace_not_found', 'message': '工作区不存在'}, 404)
                if target.get('isDefault'):
                    return self.send_json({'error': 'cannot_delete_default', 'message': '默认工作区不能删除'}, 400)
                if len([item for item in items if item.get('userId') == user['id']]) <= 1:
                    return self.send_json({'error': 'last_workspace', 'message': '至少需要保留一个工作区'}, 400)
                remaining = [item for item in items if item.get('id') != target_id]
                with FILM_WORKBENCH.lock:
                    try:
                        for workspace, project_id in list(FILM_WORKBENCH.workers):
                            if workspace == target_id:
                                FILM_WORKBENCH.release_project(workspace, project_id)
                    except (FilmUnavailable, OSError) as exc:
                        return self.send_json({'error':'film_move_blocked','message':str(exc)},409)
                    write_workspaces(remaining)
            # 空间里的内容不会被连带删除：它们的 workspaceId 指向一个已不存在的工作区，
            # item_workspace_id() 会把它们退回主人自己的默认工作区，所以这里不必重写数据文件。
            return self.send_json({'deleted': True, 'id': target_id})
        if path.startswith('/api/jobs/') and len(path.split('/')) == 4:
            job_id = path.split('/')[-1]
            target = self.find_job(job_id, user['id'])
            if not target: return self.send_json({'error': 'job_not_found', 'message': '任务不存在'}, 404)
            if target.get('status') in ('queued','running','processing'):
                return self.send_json({'error':'job_active','message':'任务仍在执行，请等待任务结束后删除历史'},409)
            try:
                with LOCK:
                    lines = JOBS_FILE.read_text(encoding='utf-8').splitlines() if JOBS_FILE.exists() else []
                    kept = []
                    for line in lines:
                        try: item = json.loads(line)
                        except json.JSONDecodeError: kept.append(line); continue
                        if item.get('id') != job_id: kept.append(line)
                    temp=JOBS_FILE.with_name(JOBS_FILE.name+'.'+uuid.uuid4().hex+'.tmp')
                    try:
                        temp.write_text(('\n'.join(kept)+('\n' if kept else '')),encoding='utf-8');temp.replace(JOBS_FILE)
                    finally:temp.unlink(missing_ok=True)
            except OSError as exc:
                return self.send_json({'error': 'job_delete_failed', 'message': f'删除任务记录失败：{exc}'}, 500)
            return self.send_json({'deleted': True, 'id': job_id})
        if path.startswith('/api/admin/ai-models/'):
            scope, err = self.model_scope_request(user)
            if err: return self.send_json(err, 403)
            model_id = path.split('/')[-1]
            removed_target = None
            with LOCK:
                items = scoped_ai_models(scope, user['id'])
                removed_target = next((m for m in items if m.get('id') == model_id), None)
                remaining = [m for m in items if m.get('id') != model_id]
                if len(remaining) == len(items): return self.send_json({'error': 'ai_model_not_found', 'message': '模型不存在'}, 404)
                remember_ai_provider(removed_target)
                write_scoped_ai_models(scope, user['id'], remaining)
                if any(m.get('id') == model_id for m in DEFAULT_AI_MODELS):
                    try:
                        dismissed = json.loads((DATA_DIR / 'ai-models-dismissed.json').read_text(encoding='utf-8'))
                    except (FileNotFoundError, json.JSONDecodeError):
                        dismissed = []
                    if model_id not in dismissed:
                        dismissed.append(model_id)
                        (DATA_DIR / 'ai-models-dismissed.json').write_text(json.dumps(dismissed), encoding='utf-8')
            # ★★★ 生命周期同步（2026-09-25，用户需求）：删掉模型 → 连带清掉它的规格登记。
            #   放在 LOCK **外面**：`prune_model_specs` 自己读模型表，在锁内再读会自我等待。
            #   ★ 清理失败**不能**让删除接口报错 —— 模型已经删了，这是既成事实；
            #     登记表多留一行只是脏数据，下次停用/保存时还会被清掉。
            specs_removed = []
            try:
                # 传「当前剩下的全部模型」：删掉的那个自然不在里面 → 它的登记行被清。
                specs_removed, _ = prune_model_specs(remaining)
            except Exception as exc:  # noqa: BLE001 —— 清理是尽力而为，绝不能连累主流程
                print(f'[CanvasFlow API] 模型 {model_id} 删除后清理规格登记失败：{exc}')
            payload = {'deleted': True, 'id': model_id}
            if specs_removed:
                payload['specsRemoved'] = specs_removed
                payload['message'] = f'已同时删除该模型的规格配置（{"、".join(specs_removed)}）'
            if removed_target:
                payload['removedModel'] = {'model': removed_target.get('model'), 'name': removed_target.get('name')}
            return self.send_json(payload)
        if path.startswith('/api/admin/users/'):
            if user.get('role') != 'admin': return self.send_json({'error': 'forbidden', 'message': '需要管理员权限'}, 403)
            target_id = path.split('/')[-1]
            if target_id == user['id']: return self.send_json({'error': 'cannot_delete_self', 'message': '不能删除当前登录的管理员账户'}, 400)
            with auth_db() as db:
                if not db.execute('SELECT 1 FROM users WHERE id=?', (target_id,)).fetchone(): return self.send_json({'error': 'user_not_found', 'message': '用户不存在或已被删除'}, 404)
                email = db.execute("SELECT identifier FROM auth_identities WHERE user_id=? AND type='email'", (target_id,)).fetchone()
                db.execute('DELETE FROM sessions WHERE user_id=?', (target_id,))
                db.execute('DELETE FROM credit_ledger WHERE user_id=?', (target_id,))
                db.execute('DELETE FROM agreement_acceptances WHERE user_id=?', (target_id,))
                db.execute('DELETE FROM auth_identities WHERE user_id=?', (target_id,))
                if email:
                    db.execute("DELETE FROM verification_codes WHERE channel='email' AND identifier=?", (email['identifier'],))
                    db.execute('DELETE FROM login_attempts WHERE identifier=?', (email['identifier'],))
                db.execute('DELETE FROM users WHERE id=?', (target_id,))
            return self.send_json({'deleted': True, 'id': target_id})
        if path.startswith('/api/projects/'):
            item_id = path.split('/')[-1]
            workspace_id, valid = self.workspace_scope(user)
            with LOCK:
                projects = read_projects()
                target = next((item for item in projects if item.get('id') == item_id), None)
                if not target: return self.send_json({'error': 'project_not_found'}, 404)
                if target.get('ownerId') != user['id']:
                    return self.send_json({'error': 'forbidden', 'message': '只能删除自己的项目'}, 403)
                if not in_workspace(target, workspace_id, valid):
                    return self.send_json({'error': 'workspace_mismatch', 'message': '该项目属于另一个工作区，请先切换过去'}, 403)
                try:
                    archived_film=FILM_WORKBENCH.archive_project(workspace_id,item_id,target.get('projectName') or '')
                except (FilmUnavailable,OSError) as exc:
                    return self.send_json({'error':'film_archive_failed','message':'关联成片未能移入回收区，项目已保留：'+str(exc)},409)
                remaining = [item for item in projects if item.get('id') != item_id]
                write_file(PROJECTS_FILE, remaining)
                # 项目没了 → 它节点上的 `previewMedia` / `videoUrl` 引用也随之消失（r686）。
                # 顺手把因此变成孤儿的落盘文件清掉，否则删项目也还是只增不减。
                orphaned = set()
                for node in (target.get('nodes') or []):
                    if not isinstance(node, dict):
                        continue
                    urls = [node.get('previewMedia'), node.get('videoUrl')]
                    urls.extend(result.get('url') for result in node.get('imageResults', []) if isinstance(result, dict))
                    for value in urls:
                        if isinstance(value, str) and value.startswith('/media/'):
                            orphaned.add(value.split('/media/', 1)[1].split('?')[0])
                purged_media = [mid for mid in orphaned if purge_media_if_unused(mid)[0]]
            return self.send_json({'deleted': True, 'id': item_id, 'remaining': len(remaining),
                                   'mediaFilesDeleted': len(purged_media),'archivedFilm':archived_film})
        if path.startswith('/api/music/'):
            item_id = path.split('/')[-1]
            with LOCK:
                items = read_music(); remaining = [item for item in items if item.get('id') != item_id]
                if len(remaining) == len(items): return self.send_json({'error': 'music_not_found'}, 404)
                target = next(item for item in items if item.get('id') == item_id)
                if target.get('ownerId') != user['id']: return self.send_json({'error':'forbidden','message':'只能删除自己分享的内容'},403)
                write_music(remaining)
            return self.send_json({'deleted': True, 'id': item_id, 'remaining': len(remaining)})
        if path.startswith('/api/models/'):
            item_id = path.split('/')[-1]
            with LOCK:
                items = read_models(); remaining = [item for item in items if item.get('id') != item_id]
                if len(remaining) == len(items): return self.send_json({'error': 'model_not_found'}, 404)
                target = next(item for item in items if item.get('id') == item_id)
                if target.get('ownerId') != user['id']: return self.send_json({'error':'forbidden','message':'只能删除自己分享的内容'},403)
                write_models(remaining)
            return self.send_json({'deleted': True, 'id': item_id, 'remaining': len(remaining)})
        if path.startswith('/api/media/'):
            # 显式删掉落盘文件（r686）。老实现根本没有这个口子 —— 上传只进不出。
            if user.get('role') != 'admin':
                return self.send_json({'error': 'forbidden', 'message': '直接清理媒体文件需要管理员权限，请从自己的素材或项目中删除'}, 403)
            media_id = path.split('/')[-1]
            if not resolve_media_file(media_id):
                return self.send_json({'error': 'media_not_found', 'message': '媒体文件不存在'}, 404)
            # **默认拒绝删除仍被引用的文件**：删素材/删项目才是正确的入口，
            # 直接删文件会让正在用它的项目变成空卡，而且没有任何提示。
            with LOCK:
                deleted, refs = purge_media_if_unused(media_id)
            if not deleted and refs:
                return self.send_json({
                    'error': 'media_in_use', 'mediaId': media_id, 'referencedBy': refs[:10],
                    'message': f'该文件仍被 {len(refs)} 处引用，删掉会让那些卡片变成空图。请先删除对应素材或项目。',
                }, 409)
            return self.send_json({'deleted': deleted, 'mediaId': media_id})
        if path.startswith('/api/assets/'):
            item_id = path.split('/')[-1]
            media_id, purged, refs = '', False, []
            with LOCK:
                items = read_assets(); remaining = [item for item in items if item.get('id') != item_id]
                if len(remaining) == len(items): return self.send_json({'error': 'asset_not_found'}, 404)
                removed = next(item for item in items if item.get('id') == item_id)
                if removed.get('ownerId') != user['id']: return self.send_json({'error':'forbidden','message':'只能删除自己分享的内容'},403)
                media_id = str(removed.get('mediaId') or '')
                write_file(ASSETS_FILE, remaining)
                # 顺手清掉落盘文件（r686）：老实现只摘表里的行，`server-data/media/` 里的文件
                # 会永久留着 —— 删得越多，本地磁盘越只增不减。
                # **只在这个文件确实没人再引用时才删**（别的素材可能共用，项目快照也可能挂着它）。
                if media_id:
                    purged, refs = purge_media_if_unused(media_id)
            return self.send_json({'deleted': True, 'id': item_id, 'remaining': len(remaining),
                                   'mediaId': media_id, 'mediaFileDeleted': purged,
                                   'mediaStillUsedBy': refs[:5]})
        if path.startswith('/api/agent/sessions/'):
            return self.agent_session_delete(user, path.split('/')[-1])
        if path.startswith('/api/agent/skills/'):
            skill_id = path.split('/')[-1]
            with LOCK:
                items = read_agent_skills()
                remaining = [i for i in items
                             if not (i.get('id') == skill_id and i.get('userId') == user['id'])]
                if len(remaining) == len(items):
                    return self.send_json({'error': 'skill_not_found', 'message': '技能不存在'}, 404)
                write_agent_skills(remaining)
            return self.send_json({'deleted': True, 'id': skill_id})
        return self.send_json({'error': 'not_found'}, 404)
    def do_OPTIONS(self):
        self.send_response(204); self.send_header('Allow', 'GET,HEAD,POST,PUT,DELETE,OPTIONS'); self.send_header('Content-Length', '0'); self.end_headers()


def main():
    import sys
    # 5173 is a popular Vite default; allow `python server.py 5174` or CANVASFLOW_PORT to avoid clashing.
    raw_port = sys.argv[1] if len(sys.argv) > 1 else os.environ.get('CANVASFLOW_PORT') or 5173
    try:
        port = int(raw_port)
    except (TypeError, ValueError):
        print(f'无效端口「{raw_port}」，使用默认端口 5173')
        port = 5173
    server = ThreadingHTTPServer(('127.0.0.1', port), Handler, data_lease=_STARTUP_DATA_LEASE if not _STARTUP_DATA_LEASE.closed else None)
    ACCOUNT_STORAGE.sync(force=True)
    origin = f'http://127.0.0.1:{server.server_port}'
    if sys.stdout.isatty():
        print('CanvasFlow 本机访问链接（两分钟内有效）：', server.local_access.browser_url(origin))
    else:
        print(f'CanvasFlow local server running at {origin}')
    if os.environ.get('CANVASFLOW_DESKTOP_PARENT_PIPE') == '1':
        def watch_desktop_host():
            try:
                while sys.stdin.buffer.read(1):
                    pass
            finally:
                server.shutdown()
        threading.Thread(target=watch_desktop_host, daemon=True).start()
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally:
        FILM_WORKBENCH.close()
        server.server_close()


if __name__ == '__main__':
    main()
elif not NATIVE_SERVER_START:
    # A library import does not own a running server. Server instances reacquire
    # the same lock before serving and keep it until server_close().
    _STARTUP_DATA_LEASE.close()

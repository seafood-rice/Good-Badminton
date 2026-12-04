"""The one ``before_request`` that applies ``policies.POLICIES`` (spec 5.1), plus CSRF and proxy setup.

Order of checks:
1. no endpoint (unknown URL, wrong method): Flask's own 404/405 follows;
2. the endpoint has no policy: 500 and a log line (fail closed);
3. unsafe methods: the ``X-Kestrel-Client: 1`` header (403 ``csrf``), then the ``Origin`` header;
4. ``public`` passes;
5. no valid session: 401 ``auth``;
6. terms not accepted: 403 ``terms`` (except ``pre_terms``);
7. ``admin`` and the admin flag: 403 ``admin``;
8. a match or profile target: no access (missing or foreign) 404; read-only access on a write
   level 403 ``read_only``;
9. a listing route for an account that is not the legacy owner: the empty payload of the same shape.
"""
import time
from urllib.parse import urlsplit

from flask import g, jsonify, request
from werkzeug.middleware.proxy_fix import ProxyFix

from . import access, accounts, config, listings, mail, tokens
from .db import ensure_ready
from .policies import (ADMIN, MATCH_READ, MATCH_WRITE, POLICIES, PRE_TERMS, PROFILE_READ, PROFILE_WRITE,
                       PUBLIC, job_target, strip_video_ext)

CSRF_HEADER = 'X-Kestrel-Client'
CSRF_VALUE = '1'
SESSION_COOKIE = 'kestrel_session'
SAFE_METHODS = frozenset({'GET', 'HEAD', 'OPTIONS'})
EXTENSION_KEY = 'kestrel_auth'

_NEED_LOGIN = {'error': '请先登录 / please sign in', 'reason': 'auth'}
_NOT_FOUND = {'error': '未找到 / not found'}
_NEED_TERMS = {'error': '请先接受条款 / please accept the terms first', 'reason': 'terms'}
_READ_ONLY = {'error': '只读权限 / read-only access', 'reason': 'read_only'}
_NEED_ADMIN = {'error': '需要管理员权限 / admin only', 'reason': 'admin'}
_NO_CLIENT = {'error': '缺少客户端标记 / missing client header', 'reason': 'csrf'}
_BAD_ORIGIN = {'error': '请求来源不被允许 / request origin not allowed', 'reason': 'csrf'}
_NO_POLICY = {'error': '服务器配置错误 / server configuration error'}
_UNAVAILABLE = {'error': '账户服务暂不可用 / account service unavailable'}


class AuthContext:
    """What the enforcer and the auth routes share. Tests may replace ``clock`` or ``sender``."""

    def __init__(self, db_path, clock=time.time):
        self.db_path = db_path            # callable: the current kestrel.db path (a getter, like ATHLETES_PATH)
        self.clock = clock
        self.sender = None                # set lazily from the environment (mail.sender_from_env)

    def path(self):
        path = self.db_path()
        ensure_ready(path)                # lazy: `import app` must not need the state root
        return path

    def mailer(self):
        if self.sender is None:
            self.sender = mail.sender_from_env()
        return self.sender


def context(app=None):
    from flask import current_app
    return (app or current_app).extensions[EXTENSION_KEY]


def _json(status, body):
    resp = jsonify(body)
    resp.status_code = status
    return resp


def _origin_of(url):
    parts = urlsplit(url or '')
    return f'{parts.scheme}://{parts.netloc}'.lower() if parts.scheme and parts.netloc else ''


def _origin_allowed():
    """No Origin header (non-browser clients, same-origin GET-like forms): allowed. Otherwise it must
    be this server's own origin or the configured public one."""
    origin = request.headers.get('Origin')
    if origin is None:
        return True
    allowed = {_origin_of(request.host_url)}
    public = config.public_origin()
    if public:
        allowed.add(public.lower())
    return origin.strip().lower() in allowed


_MALFORMED = object()


def _clean_id(value):
    """A target id the access check may look at: None when the request names no target at all (the route
    then gives its own 400), ``_MALFORMED`` for anything that is not one plain path segment, else the id.

    Malformed: not a string, padding, a separator, ``..``, a drive colon, NUL or another control
    character, or a trailing dot (Windows drops trailing dots and spaces, so ``clip.`` would reach ``clip``)."""
    if value is None or value == '':
        return None
    if not isinstance(value, str) or value != value.strip():
        return _MALFORMED
    if any(c in value for c in '/\\:') or '..' in value or value.endswith('.'):
        return _MALFORMED
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        return _MALFORMED
    return value


def _raw_target(target):
    if target.source == 'url':
        return (request.view_args or {}).get(target.key)
    if target.source == 'json':
        body = request.get_json(silent=True)
        return body.get(target.key) if isinstance(body, dict) else None
    if target.source == 'form':
        return request.form.get(target.key)
    return None


def _resolve_target(policy, account):
    """``(access, error_response)``. access is 'write', 'read' or None; the response is set only
    when the request must stop (a training job named by a non-admin)."""
    target = policy.target
    raw = _raw_target(target)
    if target.kind == 'job':
        if _clean_id(raw) is _MALFORMED:
            return None, None
        kind, raw = job_target(raw)
        if kind == 'training':
            return (access.WRITE, None) if account.can_admin else (None, None)
        target_kind = 'match'
    else:
        target_kind = target.kind
    if target_kind == 'match':
        value = _MALFORMED if _clean_id(raw) is _MALFORMED else _clean_id(strip_video_ext(raw))
        if value is _MALFORMED:
            return None, None
        g.match_id = value
        return access.match_access(account, value), None
    value = _clean_id(raw)
    if value is _MALFORMED:
        return None, None
    g.profile_id = value
    return access.profile_access(account, value), None


def _enforce():
    endpoint = request.endpoint
    if endpoint is None:
        return None                       # Flask answers 404 / 405 itself
    policy = POLICIES.get(endpoint)
    if policy is None:
        print(f'auth: no access policy for endpoint {endpoint!r} ({request.method} {request.path}); refused')
        return _json(500, _NO_POLICY)

    if request.method not in SAFE_METHODS:
        if request.headers.get(CSRF_HEADER) != CSRF_VALUE:
            return _json(403, _NO_CLIENT)
        if not _origin_allowed():
            return _json(403, _BAD_ORIGIN)
    if policy.level == PUBLIC:
        return None

    ctx = context()
    try:
        account = tokens.session_account(ctx.path(), request.cookies.get(SESSION_COOKIE), ctx.clock())
        if account is not None and policy.level != PRE_TERMS \
                and not accounts.has_accepted_terms(ctx.path(), account.id):
            g.account = account
            return _json(403, _NEED_TERMS)
    except Exception as exc:              # an unreadable state root must refuse, never wave through
        print(f'auth: account lookup failed ({type(exc).__name__}: {exc}); refused')
        return _json(503, _UNAVAILABLE)
    if account is None:
        return _json(401, _NEED_LOGIN)
    g.account = account

    if policy.level == ADMIN or policy.admin:
        if not account.can_admin:
            return _json(403, _NEED_ADMIN)
    if policy.target is not None and policy.level in (MATCH_READ, MATCH_WRITE, PROFILE_READ, PROFILE_WRITE):
        granted, error = _resolve_target(policy, account)
        if error is not None:
            return error
        if granted is None:
            return _json(404, _NOT_FOUND)
        if policy.level in (MATCH_WRITE, PROFILE_WRITE) and granted != access.WRITE:
            return _json(403, _READ_ONLY)
    if policy.listing and not account.is_legacy_owner:
        return listings.empty_response(policy.listing)
    return None


def install(app, db_path, clock=time.time):
    """Install the enforcer on ``app`` (call after every route is registered).

    ``db_path`` is a callable returning the ``kestrel.db`` path, read per request. When
    ``GB_TRUSTED_PROXIES`` names n hops, werkzeug's ProxyFix trusts that many ``X-Forwarded-For/-Proto/-Host``
    values, which is what the rate limits, the ``Origin`` check and cookie scheme see. Returns the context."""
    hops = config.trusted_proxies()
    if hops:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=hops, x_proto=hops, x_host=hops)
    ctx = AuthContext(db_path, clock)
    app.extensions[EXTENSION_KEY] = ctx
    app.before_request(_enforce)
    return ctx

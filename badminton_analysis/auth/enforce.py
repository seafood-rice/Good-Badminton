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

Listings are not decided here: a listing route filters its rows to the account's visible ids itself
(``access.visible_match_ids`` / ``visible_profile_ids``, passed to the blueprints by app.py).
"""
import time
from urllib.parse import urlsplit

from flask import g, jsonify, request
from werkzeug.datastructures import ImmutableMultiDict, MultiDict
from werkzeug.middleware.proxy_fix import ProxyFix

from . import access, accounts, config, mail, tokens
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

    def __init__(self, db_path, clock=time.time, job_match=None):
        self.db_path = db_path            # callable: the current kestrel.db path (a getter, like ATHLETES_PATH)
        self.clock = clock
        self.job_match = job_match        # callable job_id -> match stem recorded when the job was queued, or None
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


def _strip(raw, target):
    """The id a match target names: a video extension (and the target's own suffixes) removed."""
    value = strip_video_ext(raw)
    if isinstance(value, str):
        for suffix in target.suffixes:
            if value.endswith(suffix):
                return value[:-len(suffix)]
    return value


def _resolve_one(target, account, ctx, optional=False):
    """``(access, error_response)`` for one target. access is 'write', 'read' or None; the response is
    set only when the request must stop (never today: kept so a check can answer for itself)."""
    raw = _raw_target(target)
    path = ctx.path()
    if target.kind == 'job':
        if _clean_id(raw) is _MALFORMED:
            return None, None
        kind, stem = job_target(raw, ctx.job_match)
        if kind == 'training':
            return (access.WRITE if account.can_admin else None), None
        if kind == 'unknown':
            # No such job: the route answers its own 404 for the owner; anyone else gets the common 404.
            return (access.WRITE if account.is_legacy_owner else None), None
        granted, canonical = access.resolve_match(path, account, stem)
        g.match_id = canonical
        return granted, None
    if target.kind == 'match':
        stripped = _MALFORMED if _clean_id(raw) is _MALFORMED else _clean_id(_strip(raw, target))
        if stripped is _MALFORMED:
            return None, None
        if stripped is None:           # the request names no match: the route gives its own 400
            return (access.WRITE if account.is_legacy_owner else None), None
        granted, canonical = access.resolve_match(path, account, stripped)
        g.match_id = canonical
        _use_canonical(target, raw, stripped, canonical)
        return granted, None
    value = _clean_id(raw)
    if value is _MALFORMED:
        return None, None
    if value is None:
        if optional:
            return access.WRITE, None
        return (access.WRITE if account.is_legacy_owner else None), None
    granted, canonical = access.resolve_profile(path, account, value)
    g.profile_id = canonical
    _use_canonical(target, raw, value, canonical)
    return granted, None


def _use_canonical(target, raw, cleaned, canonical):
    """A target that differs from the stored id only by case is replaced by the stored spelling (the part the
    cleaning stripped, such as a video extension, is kept), so the route works on the folder the access check
    approved: Linux folders are case-sensitive, and an upper-case copy of an id would otherwise create a second
    folder, job and (on a migrate re-run) registry row. A URL argument, a JSON body field and a form field are
    all rewritten, so every route sees the stored spelling."""
    if not (isinstance(raw, str) and isinstance(canonical, str) and canonical != cleaned
            and canonical.lower() == cleaned.lower() and raw.startswith(cleaned)):
        return
    replacement = canonical + raw[len(cleaned):]
    if target.source == 'url':
        if request.view_args:
            request.view_args[target.key] = replacement
    elif target.source == 'json':
        body = request.get_json(silent=True)
        if isinstance(body, dict):
            rewritten = dict(body)
            rewritten[target.key] = replacement
            request._cached_json = (rewritten, rewritten)
    elif target.source == 'form':
        fields = MultiDict(request.form)
        fields.setlist(target.key, [replacement] + fields.getlist(target.key)[1:])
        request.form = ImmutableMultiDict(fields)


def _resolve_target(policy, account):
    """``(access, error_response)`` over the policy's targets; the weakest answer wins, None is a 404."""
    ctx = context()
    granted, error = _resolve_one(policy.target, account, ctx, optional=policy.optional)
    if error is not None or granted is None:
        return granted, error
    if policy.second is not None:
        second, error = _resolve_one(policy.second, account, ctx, optional=True)
        if error is not None or second is None:
            return second, error
        if second != access.WRITE:
            granted = second
    return granted, None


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
    return None


def install(app, db_path, clock=time.time, job_match=None):
    """Install the enforcer on ``app`` (call after every route is registered).

    ``db_path`` is a callable returning the ``kestrel.db`` path, read per request. When
    ``GB_TRUSTED_PROXIES`` names n hops, werkzeug's ProxyFix trusts that many ``X-Forwarded-For/-Proto/-Host``
    values, which is what the rate limits, the ``Origin`` check and cookie scheme see. ``job_match`` maps a job
    id to the match stem recorded when the job was queued. Returns the context."""
    hops = config.trusted_proxies()
    if hops:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=hops, x_proto=hops, x_host=hops)
    ctx = AuthContext(db_path, clock, job_match)
    app.extensions[EXTENSION_KEY] = ctx
    app.before_request(_enforce)
    return ctx

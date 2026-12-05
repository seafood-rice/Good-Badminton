"""Sign-in routes: request a link, verify it, who am I, sign out, accept the terms (spec section 6).

Error bodies are static bilingual strings (``中文 / English``); nothing from an exception reaches a
response. Who may call what is decided by ``badminton_analysis/auth/policies.py``, not here.
"""
import html
import json
import threading

from flask import Blueprint, jsonify, request

from badminton_analysis.auth import accounts, config, mail, tokens
from badminton_analysis.auth.enforce import CSRF_HEADER, CSRF_VALUE, SESSION_COOKIE, context

_BAD_BODY = {'error': '请求内容无效 / invalid request body'}
_BAD_EMAIL = {'error': '邮箱地址无效 / invalid email address'}
_TOO_MANY = {'error': '请求过于频繁，请稍后再试 / too many requests, try again later', 'reason': 'rate'}
_BAD_LINK = {'error': '链接无效或已过期 / the link is invalid or has expired', 'reason': 'link'}
_BAD_TERMS = {'error': '条款版本无效 / unknown terms version'}

_VERIFY_PAGE = """<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>Kestrel</title>
<style>
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
font-family:system-ui,sans-serif;background:#0f1419;color:#e6edf3}
main{max-width:22rem;padding:2rem;text-align:center}
button{font:inherit;padding:.7rem 1.6rem;border:0;border-radius:.4rem;background:#2f81f7;color:#fff;cursor:pointer}
button[disabled]{opacity:.5;cursor:default}
p{line-height:1.5}
</style>
</head>
<body>
<main>
<h1>Kestrel</h1>
<p id="lead"></p>
<button id="go" type="button" data-token="__TOKEN__"></button>
<p id="msg" role="status"></p>
</main>
<script>
(function () {
  // The language picked in the app (prefs.js PREF_KEYS.lang) wins over the browser's.
  var saved = null;
  try { saved = window.localStorage.getItem('kestrel_lang'); } catch (e) { saved = null; }
  var zh = saved === 'zh' || saved === 'en' ? saved === 'zh' : !/^en/i.test(navigator.language || 'zh');
  var T = zh
    ? { lead: '点击下方按钮完成登录。', go: '登录', busy: '正在登录…', bad: '链接无效或已过期，请回到登录页重新获取。', net: '无法连接到服务，请重试。' }
    : { lead: 'Press the button below to finish signing in.', go: 'Sign in', busy: 'Signing in…', bad: 'This link is invalid or has expired. Go back to the sign-in page for a new one.', net: 'Cannot reach the server. Please try again.' };
  document.documentElement.lang = zh ? 'zh' : 'en';
  var btn = document.getElementById('go'), msg = document.getElementById('msg');
  document.getElementById('lead').textContent = T.lead;
  btn.textContent = T.go;
  var token = btn.getAttribute('data-token');
  if (!token) { btn.disabled = true; msg.textContent = T.bad; return; }
  btn.addEventListener('click', function () {
    btn.disabled = true; msg.textContent = T.busy;
    fetch('/api/auth/verify', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', '__HEADER__': '__VALUE__' },
      body: JSON.stringify({ token: token })
    }).then(function (r) {
      if (r.ok) { location.replace('/'); return; }
      msg.textContent = T.bad;
    }).catch(function () { btn.disabled = false; msg.textContent = T.net; });
  });
})();
</script>
</body>
</html>
"""


def _body():
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else None


def _deliver(sender, to, subject, text, on_failure=None):
    """Send now, or on a thread for a slow sender (so the answer takes no longer for a real account).

    A failed send logs the server's reply (``mail.describe_failure``: no address, no settings) and calls
    ``on_failure`` (the route voids the link so it does not count towards the per-email limit)."""
    def run():
        try:
            sender.send(to, subject, text)
        except Exception as exc:          # the link is lost; the user asks again
            print(f'auth: sign-in email was not sent ({mail.describe_failure(exc)})', flush=True)
            if on_failure is not None:
                try:
                    on_failure()
                except Exception as cleanup_exc:
                    print(f'auth: could not void the unsent link ({type(cleanup_exc).__name__})', flush=True)

    if getattr(sender, 'slow', False):
        threading.Thread(target=run, daemon=True).start()
    else:
        run()


def register(app):
    bp = Blueprint('auth', __name__)

    @bp.route('/api/auth/link', methods=['POST'])
    def request_link():
        body = _body()
        if body is None:
            return jsonify(_BAD_BODY), 400
        try:
            email = accounts.normalize_email(body.get('email'))
        except accounts.InvalidEmail:
            return jsonify(_BAD_EMAIL), 400
        ctx = context()
        path = ctx.path()
        ip = request.remote_addr
        now = ctx.clock()
        # Every well-formed request counts against the address, before the email is looked up, so a 429
        # says nothing about accounts.
        if not tokens.allow_link_request(path, ip, now):
            return jsonify(_TOO_MANY), 429
        account = accounts.get_by_email(path, email)
        if account is not None:
            try:
                raw = tokens.issue_login_token(path, account, ip, now)
            except tokens.RateLimited:
                raw = None                # 3 per email per 15 minutes: the answer stays the same 200
                print(f'auth: no sign-in link sent ({tokens.EMAIL_LIMIT} already sent to this address in '
                      f'{tokens.EMAIL_WINDOW // 60} minutes)', flush=True)
            if raw is not None:
                try:
                    subject, text = mail.login_message(raw)
                    _deliver(ctx.mailer(), account.email, subject, text,
                             on_failure=lambda: tokens.void_login_token(path, raw))
                except mail.MailConfigError as exc:
                    print(f'auth: mail is not configured ({exc}); no link was sent')
        return jsonify({'ok': True})

    @bp.route('/auth/verify', methods=['GET'])
    def verify_page():
        token = request.args.get('t', '')
        page = (_VERIFY_PAGE.replace('__TOKEN__', html.escape(token[:200], quote=True))
                .replace('__HEADER__', json.dumps(CSRF_HEADER)[1:-1])
                .replace('__VALUE__', CSRF_VALUE))
        resp = app.response_class(page, mimetype='text/html')
        resp.headers['Cache-Control'] = 'no-store'
        resp.headers['Referrer-Policy'] = 'no-referrer'
        return resp

    @bp.route('/api/auth/verify', methods=['POST'])
    def verify():
        body = _body()
        if body is None:
            return jsonify(_BAD_BODY), 400
        ctx = context()
        path = ctx.path()
        account = tokens.redeem(path, body.get('token'), ctx.clock())
        if account is None:
            return jsonify(_BAD_LINK), 400
        raw = tokens.create_session(path, account.id, ctx.clock())
        resp = jsonify({'ok': True})
        resp.set_cookie(SESSION_COOKIE, raw, max_age=tokens.SESSION_TTL, httponly=True, samesite='Lax',
                        secure=config.cookie_secure(), path='/')
        return resp

    @bp.route('/api/auth/me', methods=['GET'])
    def me():
        from flask import g
        ctx = context()
        account = g.account
        return jsonify({
            'account': {'id': account.id, 'email': account.email, 'is_admin': account.is_admin,
                        'plan': account.plan, 'locale': account.locale},
            'needs_terms': not accounts.has_accepted_terms(ctx.path(), account.id),
            'terms_version': accounts.TERMS_VERSION,
        })

    @bp.route('/api/auth/logout', methods=['POST'])
    def logout():
        ctx = context()
        tokens.end_session(ctx.path(), request.cookies.get(SESSION_COOKIE))
        resp = jsonify({'ok': True})
        resp.delete_cookie(SESSION_COOKIE, path='/', samesite='Lax', secure=config.cookie_secure(), httponly=True)
        return resp

    @bp.route('/api/consents', methods=['POST'])
    def consents():
        from flask import g
        body = _body()
        if body is None:
            return jsonify(_BAD_BODY), 400
        if body.get('kind') != 'terms' or body.get('version') != accounts.TERMS_VERSION:
            return jsonify(_BAD_TERMS), 400
        accounts.record_terms(context().path(), g.account.id, accounts.TERMS_VERSION)
        return jsonify({'ok': True})

    app.register_blueprint(bp)

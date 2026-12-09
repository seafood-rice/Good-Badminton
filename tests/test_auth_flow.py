"""Sign-in end to end: link, verify page, session cookie, terms gate, CSRF header, Origin, limits,
the PR 1 listing behaviour for accounts that are not the legacy owner, and the path fixes."""
import io
import re

import pytest
from flask import Flask

import app as webapp
from badminton_analysis.auth import access, accounts, db, enforce
from badminton_analysis.web import auth_routes

LOGIN_REQUIRED = {'error': '请先登录 / please sign in', 'reason': 'auth'}


def _token(auth_env):
    match = re.search(r'/auth/verify\?t=([\w-]+)', auth_env.mail.sent[-1]['text'])
    assert match, auth_env.mail.sent[-1]['text']
    return match.group(1)


def _sign_in(auth_env, client, email):
    """The whole flow for an existing account; returns the session cookie header."""
    assert client.post('/api/auth/link', json={'email': email}).status_code == 200
    resp = client.post('/api/auth/verify', json={'token': _token(auth_env)})
    assert resp.status_code == 200
    return resp.headers.get('Set-Cookie')


@pytest.fixture
def pilot(auth_env):
    """An invited account that has not signed in yet, and an anonymous client."""
    account = accounts.create_account(auth_env.db_path, 'pilot@example.test')
    return account, auth_env.client(None)


def test_full_sign_in_flow(auth_env, pilot):
    account, client = pilot
    assert client.get('/api/auth/me').status_code == 401
    cookie = _sign_in(auth_env, client, 'Pilot@Example.test')
    assert 'kestrel_session=' in cookie and 'HttpOnly' in cookie and 'SameSite=Lax' in cookie
    assert 'Secure' not in cookie and 'Max-Age=2592000' in cookie
    me = client.get('/api/auth/me').get_json()
    assert me['account']['email'] == 'pilot@example.test' and me['needs_terms'] is True
    assert me['account']['is_admin'] is False and me['terms_version'] == accounts.TERMS_VERSION
    # terms gate
    gate = client.get('/api/videos')
    assert gate.status_code == 403 and gate.get_json()['reason'] == 'terms'
    assert client.post('/api/consents', json={'kind': 'terms', 'version': 'wrong'}).status_code == 400
    assert client.post('/api/consents', json={'kind': 'terms', 'version': accounts.TERMS_VERSION}).status_code == 200
    assert client.get('/api/videos').status_code == 200
    assert client.get('/api/auth/me').get_json()['needs_terms'] is False
    # logout
    assert client.post('/api/auth/logout').status_code == 200
    resp = client.get('/api/videos')
    assert resp.status_code == 401 and resp.get_json() == LOGIN_REQUIRED


def test_the_link_works_once(auth_env, pilot):
    _, client = pilot
    client.post('/api/auth/link', json={'email': 'pilot@example.test'})
    token = _token(auth_env)
    assert client.post('/api/auth/verify', json={'token': token}).status_code == 200
    again = auth_env.client(None).post('/api/auth/verify', json={'token': token})
    assert again.status_code == 400 and again.get_json()['reason'] == 'link'
    assert 'Set-Cookie' not in again.headers


def test_expired_link_is_refused(auth_env, pilot):
    _, client = pilot
    now = [1_000_000.0]
    auth_env.monkeypatch.setattr(webapp.auth_context, 'clock', lambda: now[0])
    client.post('/api/auth/link', json={'email': 'pilot@example.test'})
    now[0] += 16 * 60
    assert client.post('/api/auth/verify', json={'token': _token(auth_env)}).status_code == 400


def test_unknown_and_known_emails_look_the_same(auth_env, pilot):
    _, client = pilot
    known = client.post('/api/auth/link', json={'email': 'pilot@example.test'})
    sent = len(auth_env.mail.sent)
    unknown = client.post('/api/auth/link', json={'email': 'stranger@example.test'})
    assert (known.status_code, known.get_json()) == (unknown.status_code, unknown.get_json()) == (200, {'ok': True})
    assert len(auth_env.mail.sent) == sent == 1
    assert client.post('/api/auth/link', json={'email': 'not an email'}).status_code == 400
    assert client.post('/api/auth/link', data='nope', content_type='text/plain').status_code == 400


def test_fourth_link_in_15_minutes_is_silently_dropped(auth_env, pilot):
    _, client = pilot
    codes = [client.post('/api/auth/link', json={'email': 'pilot@example.test'}).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 200]
    assert len(auth_env.mail.sent) == 3


def test_twenty_one_links_from_one_address_hit_429(auth_env):
    client = auth_env.client(None)
    for i in range(21):
        accounts.create_account(auth_env.db_path, f'p{i}@example.test')
    codes = [client.post('/api/auth/link', json={'email': f'p{i}@example.test'}).status_code for i in range(21)]
    assert codes[:20] == [200] * 20 and codes[20] == 429
    # a stranger's email gets the same 429 from the same address: the limit says nothing about accounts
    assert client.post('/api/auth/link', json={'email': 'stranger@example.test'}).status_code == 429


def test_verify_page_has_a_button_and_does_not_spend_the_token(auth_env, pilot):
    _, client = pilot
    client.post('/api/auth/link', json={'email': 'pilot@example.test'})
    token = _token(auth_env)
    page = client.get(f'/auth/verify?t={token}')
    body = page.get_data(as_text=True)
    assert page.status_code == 200 and page.mimetype == 'text/html'
    assert f'data-token="{token}"' in body and '/api/auth/verify' in body and 'X-Kestrel-Client' in body
    assert page.headers['Referrer-Policy'] == 'no-referrer' and 'no-store' in page.headers['Cache-Control']
    assert client.get('/api/auth/me').status_code == 401        # GET signed nobody in
    assert client.post('/api/auth/verify', json={'token': token}).status_code == 200


def test_verify_page_escapes_the_token():
    page = Flask('x')
    auth_routes.register(page)
    # the page route needs no session, so a bare app is enough
    body = page.test_client().get('/auth/verify?t="><script>alert(1)</script>').get_data(as_text=True)
    assert '<script>alert(1)</script>' not in body


def test_session_cookie_is_secure_behind_an_https_public_url(auth_env, pilot, monkeypatch):
    monkeypatch.setenv('GB_PUBLIC_URL', 'https://kestrel.example.test')
    _, client = pilot
    assert 'Secure' in _sign_in(auth_env, client, 'pilot@example.test')


def test_unsafe_methods_need_the_client_header(auth_env, pilot):
    account, _ = pilot
    bare = auth_env.client(None, csrf=False)
    for url in ('/api/auth/link', '/api/auth/verify', '/api/auth/logout', '/api/consents'):
        resp = bare.post(url, json={})
        assert resp.status_code == 403 and resp.get_json()['reason'] == 'csrf', url
    owner_bare = auth_env.client(auth_env.owner, csrf=False)
    assert owner_bare.post('/api/delete/x', json={'scope': 'all'}).status_code == 403
    assert owner_bare.get('/api/videos').status_code == 200          # reads never need it
    wrong = auth_env.client(None)
    wrong.environ_base['HTTP_X_KESTREL_CLIENT'] = '0'
    assert wrong.post('/api/auth/link', json={'email': 'pilot@example.test'}).status_code == 403


def test_origin_must_be_this_server_or_the_public_url(auth_env, pilot, monkeypatch):
    _, client = pilot
    body = {'email': 'pilot@example.test'}
    assert client.post('/api/auth/link', json=body, headers={'Origin': 'https://evil.example'}).status_code == 403
    assert client.post('/api/auth/link', json=body, headers={'Origin': 'null'}).status_code == 403
    assert client.post('/api/auth/link', json=body, headers={'Origin': 'http://localhost'}).status_code == 200
    assert client.post('/api/auth/link', json=body).status_code == 200            # no Origin: not a browser
    monkeypatch.setenv('GB_PUBLIC_URL', 'https://kestrel.example.test')
    assert client.post('/api/auth/link', json=body,
                       headers={'Origin': 'https://kestrel.example.test'}).status_code == 200
    assert client.post('/api/auth/link', json=body,
                       headers={'Origin': 'https://kestrel.example.test.evil.example'}).status_code == 403


def test_trusted_proxies_apply_proxyfix(auth_env, monkeypatch):
    monkeypatch.setenv('GB_TRUSTED_PROXIES', '1')
    monkeypatch.setenv('GB_PUBLIC_URL', 'https://kestrel.example.test')
    fresh = Flask('proxied')
    auth_routes.register(fresh)
    enforce.install(fresh, db_path=lambda: auth_env.db_path)
    accounts.create_account(auth_env.db_path, 'pilot@example.test')
    resp = fresh.test_client().post(
        '/api/auth/link', json={'email': 'pilot@example.test'},
        headers={'X-Forwarded-For': '203.0.113.9', 'X-Forwarded-Proto': 'https',
                 'X-Forwarded-Host': 'kestrel.example.test', 'Origin': 'https://kestrel.example.test'})
    assert resp.status_code == 200
    with db.tx(auth_env.db_path) as conn:
        assert conn.execute('SELECT requester_ip FROM login_tokens').fetchone()[0] == '203.0.113.9'
    monkeypatch.delenv('GB_TRUSTED_PROXIES')
    plain = Flask('plain')
    enforce.install(plain, db_path=lambda: auth_env.db_path)
    assert not hasattr(plain.wsgi_app, 'x_for')


def test_an_unreadable_accounts_database_refuses_instead_of_waving_through(auth_env, monkeypatch):
    client = auth_env.client(auth_env.owner)
    monkeypatch.setattr(webapp.auth_context, 'db_path', lambda: auth_env.db_path.parent / 'no' / 'such' / 'kestrel.db')
    resp = client.get('/api/videos')
    assert resp.status_code == 503


def test_a_read_only_grant_cannot_write(auth_env, monkeypatch):
    """Coach shares arrive in PR 3; the enforcer already turns a 'read' grant into 403 read_only.
    (A real coach grant is exercised in tests/test_auth_access.py.)"""
    other = auth_env.client(auth_env.account('coach@example.test'))
    monkeypatch.setattr(access, 'resolve_match', lambda path, account, match_id: (access.READ, match_id))
    write = other.post('/api/delete/clip', json={'scope': 'all'})
    assert write.status_code == 403 and write.get_json()['reason'] == 'read_only'
    read = other.get('/api/insights/video/clip')
    assert read.status_code not in (401, 403) and read.get_json() != {'error': '未找到 / not found'}


def test_non_admin_cannot_use_admin_routes_and_training_jobs_are_admin_only(auth_env):
    other = auth_env.client(auth_env.account('other@example.test'))
    assert other.get('/api/stroke-model').status_code == 403
    assert other.post('/api/tags/rename', json={'from': 'a', 'to': 'b'}).status_code == 403
    assert other.get('/api/status/train_strokes').status_code == 404       # not found, not forbidden
    assert other.get('/api/status/posture_clip').status_code == 404
    owner = auth_env.client(auth_env.owner)
    assert owner.get('/api/status/train_strokes').status_code == 404       # no such job, the route's own answer
    assert owner.get('/api/stroke-model').status_code == 200


# --------------------------------------------------------------------------- listings in PR 1

@pytest.fixture
def library(tmp_path, monkeypatch):
    videos = tmp_path / 'videos'
    videos.mkdir()
    outputs = tmp_path / 'outputs'
    (outputs / 'clip').mkdir(parents=True)
    (videos / 'clip.mp4').write_bytes(b'\0')
    monkeypatch.setattr(webapp, 'VIDEOS', videos)
    monkeypatch.setattr(webapp, 'OUTPUTS', outputs)
    monkeypatch.setattr(webapp, '_video_duration_sec', lambda p: None)
    monkeypatch.setattr(webapp, '_ensure_thumbnail', lambda *a, **k: None)
    return videos, outputs


def test_the_owner_sees_the_library_and_other_accounts_see_none(auth_env, library):
    owner = auth_env.client(auth_env.owner)
    other = auth_env.client(auth_env.account('other@example.test'))
    assert [v['name'] for v in owner.get('/api/videos').get_json()] == ['clip']
    assert owner.get('/api/stats').get_json()['videos'] == 1
    assert owner.get('/api/jobs/slots').get_json()['max_jobs'] >= 1

    assert other.get('/api/videos').get_json() == []
    assert other.get('/api/stats').get_json() == {'videos': 0, 'analyzed': 0, 'rallies': 0, 'avg_technique_score': None}
    assert other.get('/api/jobs').get_json() == []
    slots = other.get('/api/jobs/slots').get_json()
    assert slots['running'] == [] and slots['queued'] == [] and slots['max_jobs'] == owner.get('/api/jobs/slots').get_json()['max_jobs']
    assert other.get('/api/athletes').get_json() == {'athletes': [], 'squads': []}
    overview = other.get('/api/insights/overview').get_json()
    assert set(overview) == set(owner.get('/api/insights/overview').get_json())
    assert other.get('/api/insights/overview?athlete=a_deadbeef').status_code == 404
    assert other.get('/api/insights/overview?range=bogus').status_code == 400
    assert other.get('/api/matches/clip').status_code == 404
    assert other.get('/api/output/clip/thumb.jpg').status_code == 404


def test_other_accounts_cannot_write_to_the_owners_matches(auth_env, library):
    videos, outputs = library
    other = auth_env.client(auth_env.account('other@example.test'))
    for method, url, body in (('post', '/api/delete/clip', {'scope': 'all'}),
                              ('put', '/api/videos/clip/tags', {'tags': ['x']}),
                              ('post', '/api/analyze', {'video': 'clip.mp4'}),
                              ('delete', '/api/output/clip/anything', None),
                              ('put', '/api/matches/clip', {})):
        resp = getattr(other, method)(url, json=body) if body is not None else getattr(other, method)(url)
        assert resp.status_code == 404, (method, url, resp.status_code)
    assert (videos / 'clip.mp4').exists() and (outputs / 'clip').exists()


# --------------------------------------------------------------------------- path fixes

def test_serve_output_stays_inside_the_run_folder(auth_env, tmp_path, monkeypatch):
    outputs = tmp_path / 'outputs'
    (outputs / 'vid' / 'sub').mkdir(parents=True)
    (outputs / 'vid' / 'sub' / 'a.txt').write_text('inside')
    (outputs / 'secret.txt').write_text('outside')
    (outputs / 'other').mkdir()
    (outputs / 'other' / 'b.txt').write_text('other run')
    monkeypatch.setattr(webapp, 'OUTPUTS', outputs)
    owner = auth_env.client(auth_env.owner)
    assert owner.get('/api/output/vid/sub/a.txt').get_data(as_text=True) == 'inside'
    for url in ('/api/output/vid/../secret.txt', '/api/output/vid/%2e%2e/secret.txt',
                '/api/output/vid/sub/../../secret.txt', '/api/output/vid/../other/b.txt',
                '/api/output/vid/C:/Windows/win.ini'):
        resp = owner.get(url)
        assert resp.status_code == 404 and b'outside' not in resp.data and b'other run' not in resp.data, url
    assert webapp._contained_output_file('vid', '../secret.txt') is None
    assert webapp._contained_output_file('..', 'outputs/secret.txt') is None
    assert webapp._contained_output_file('vid', 'sub/a.txt') == (outputs / 'vid' / 'sub' / 'a.txt').resolve()


def test_template_route_serves_only_the_exact_name(auth_env, tmp_path, monkeypatch):
    templates = tmp_path / 'templates'
    templates.mkdir()
    (templates / '_auto_clip.png').write_bytes(b'png-bytes')
    (templates / '_auto_clip2.png').write_bytes(b'other')
    (templates / '_auto_pic.jpg').write_bytes(b'jpg-bytes')
    monkeypatch.setattr(webapp, 'TEMPLATES', templates)
    owner = auth_env.client(auth_env.owner)
    assert owner.get('/api/template/clip').data == b'png-bytes'
    assert owner.get('/api/template/pic').data == b'jpg-bytes'
    assert owner.get('/api/template/cl').status_code == 404          # the old prefix match served clip's image
    assert owner.get('/api/template/..%2f..%2fx').status_code == 404
    assert owner.get('/api/template/clip..').status_code == 404


def test_upload_rejects_path_names(auth_env, tmp_path, monkeypatch):
    videos = tmp_path / 'videos'
    videos.mkdir()
    monkeypatch.setattr(webapp, 'VIDEOS', videos)
    monkeypatch.setattr(webapp, '_ensure_thumbnail', lambda *a, **k: None)
    owner = auth_env.client(auth_env.owner)
    for name in ('../evil.mp4', 'a/b.mp4', 'a\\b.mp4', '..', ' padded.mp4'):
        resp = owner.post('/api/upload', data={'file': (io.BytesIO(b'x'), name)}, content_type='multipart/form-data')
        assert resp.status_code == 400, name
    assert list(videos.iterdir()) == [] and not (tmp_path / 'evil.mp4').exists()
    ok = owner.post('/api/upload', data={'file': (io.BytesIO(b'x'), 'match 1.mp4')}, content_type='multipart/form-data')
    # PR 2: the client's name is display text only; the file is saved under a new id (tests/test_auth_access.py).
    assert ok.status_code == 200 and not (videos / 'match 1.mp4').exists()
    assert ok.get_json()['display_name'] == 'match 1.mp4' and (videos / ok.get_json()['filename']).exists()


# --------------------------------------------------------------------------- QA review fixes

def test_dockerfile_healthcheck_url_is_public():
    from pathlib import Path
    from urllib.parse import urlsplit
    text = (Path(webapp.PROJECT_ROOT) / 'Dockerfile').read_text(encoding='utf-8')
    url = re.search(r"HEALTHCHECK.*?urlopen\('([^']+)'", text, re.S).group(1)
    path = urlsplit(url).path
    from flask.testing import FlaskClient
    resp = FlaskClient(webapp.app, webapp.app.response_class).get(path)       # no cookie, no header
    assert resp.status_code == 200 and resp.get_json() == {'ok': True}
    # the data route stays behind sign-in
    assert path != '/api/models'


def test_ip_limit_reveals_nothing_about_accounts(auth_env):
    accounts.create_account(auth_env.db_path, 'victim@example.test')
    client = auth_env.client(None)
    for i in range(19):          # a mix of unknown emails; nothing here has an account
        assert client.post('/api/auth/link', json={'email': f'nobody{i}@example.test'}).status_code == 200
    known = client.post('/api/auth/link', json={'email': 'victim@example.test'})       # the 20th
    assert known.status_code == 200
    after_known = client.post('/api/auth/link', json={'email': 'victim@example.test'})
    after_unknown = client.post('/api/auth/link', json={'email': 'stranger@example.test'})
    assert (after_known.status_code, after_known.get_json()) == (after_unknown.status_code, after_unknown.get_json())
    assert after_known.status_code == 429


def test_malformed_links_do_not_count_against_the_ip(auth_env):
    client = auth_env.client(None)
    for _ in range(25):
        assert client.post('/api/auth/link', json={'email': 'nonsense'}).status_code == 400
    assert client.post('/api/auth/link', json={'email': 'ok@example.test'}).status_code == 200


def test_an_admin_flag_alone_gives_no_admin_rights(auth_env):
    from badminton_analysis.auth.policies import ADMIN, POLICIES
    second = auth_env.client(auth_env.account('second@example.test', admin=True))
    checked = 0
    for rule in webapp.app.url_map.iter_rules():
        policy = POLICIES[rule.endpoint]
        if policy.level != ADMIN and not policy.admin:
            continue
        url = re.sub(r'<(?:\w+:)?\w+>', 'x', rule.rule)
        for method in sorted(rule.methods - {'HEAD', 'OPTIONS'}):
            resp = second.open(url, method=method, json={})
            assert resp.status_code == 403 and resp.get_json()['reason'] == 'admin', (method, rule.rule)
            checked += 1
    assert checked >= 15
    assert second.get('/api/status/train_strokes').status_code == 404


@pytest.mark.parametrize('name', ['clip.', 'clip:x', 'C:evil', 'a\x00b', 'a\tb', 'a\nb', ' clip', 'clip ', 'a..b', '\x7f'])
def test_malformed_ids_are_404_for_everyone_including_the_owner(auth_env, name):
    owner = auth_env.client(auth_env.owner)
    for resp in (owner.post('/api/analyze', json={'video': name}),
                 owner.post('/api/analyze', json={'video': name + '.mp4'}),
                 owner.post('/api/detect', json={'video': name})):
        assert resp.status_code == 404 and resp.get_json() == {'error': '未找到 / not found'}, name


def test_an_absent_target_still_reaches_the_route(auth_env):
    owner = auth_env.client(auth_env.owner)
    resp = owner.post('/api/posture/analyze', json={'stroke_type': 'smash'})
    assert resp.status_code == 400 and 'video' in resp.get_json()['error']


def test_session_cookie_replayed_after_logout_is_refused(auth_env, pilot):
    _, client = pilot
    cookie = _sign_in(auth_env, client, 'pilot@example.test')
    raw = re.search(r'kestrel_session=([^;]+)', cookie).group(1)
    assert client.post('/api/auth/logout').status_code == 200
    replay = auth_env.client(None)
    replay.set_cookie('kestrel_session', raw)
    resp = replay.get('/api/auth/me')
    assert resp.status_code == 401 and resp.get_json() == LOGIN_REQUIRED


def test_token_is_redacted_from_the_access_log():
    import logging
    from badminton_analysis.auth import logfilter
    flt = logfilter.RedactTokenFilter()
    rec = logging.LogRecord('werkzeug', logging.INFO, __file__, 1, '%s - - [%s] "%s" %s -',
                            ('127.0.0.1', 'now', 'GET /auth/verify?t=SeCrEt-token_1&x=2 HTTP/1.1', 200), None)
    assert flt.filter(rec) is True
    out = rec.getMessage()
    assert 'SeCrEt' not in out and 't=[redacted]&x=2' in out
    plain = logging.LogRecord('werkzeug', logging.INFO, __file__, 1, 'GET /api/videos?sort=t', (), None)
    flt.filter(plain)
    assert plain.getMessage() == 'GET /api/videos?sort=t'
    logfilter.install()
    logfilter.install()
    assert sum(isinstance(f, logfilter.RedactTokenFilter) for f in logging.getLogger('werkzeug').filters) == 1


def test_bind_warning(monkeypatch):
    from badminton_analysis.auth import config
    monkeypatch.delenv('GB_TRUSTED_PROXIES', raising=False)
    assert config.bind_warning('0.0.0.0') is None
    monkeypatch.setenv('GB_TRUSTED_PROXIES', '1')
    assert config.bind_warning('127.0.0.1') is None and config.bind_warning('localhost') is None
    assert 'X-Forwarded' in config.bind_warning('0.0.0.0')


def test_a_link_whose_email_failed_does_not_use_up_the_address_limit(auth_env, pilot, capsys):
    """While SMTP was misconfigured, three failed sends filled the 3-per-15-minutes limit and the first link
    after the fix was dropped silently. A failed send now voids its link, so it does not count."""
    _, client = pilot
    ctx = client.application.extensions['kestrel_auth']

    class Failing:
        slow = False

        def send(self, to, subject, text):
            raise OSError('smtp down')

    auth_env.monkeypatch.setattr(ctx, 'sender', Failing())
    for _ in range(3):
        assert client.post('/api/auth/link', json={'email': 'pilot@example.test'}).status_code == 200
    assert capsys.readouterr().out.count('auth: sign-in email was not sent (OSError)') == 3

    auth_env.monkeypatch.setattr(ctx, 'sender', auth_env.mail)
    before = len(auth_env.mail.sent)
    assert client.post('/api/auth/link', json={'email': 'pilot@example.test'}).status_code == 200
    assert len(auth_env.mail.sent) == before + 1


def test_a_request_over_the_address_limit_is_logged_without_the_address(auth_env, pilot, capsys):
    _, client = pilot
    for _ in range(4):
        assert client.post('/api/auth/link', json={'email': 'pilot@example.test'}).status_code == 200
    out = capsys.readouterr().out
    assert 'auth: no sign-in link sent (3 already sent to this address in 15 minutes)' in out
    assert out.count('auth: no sign-in link sent') == 1
    assert 'pilot@example.test' not in out.split('auth: no sign-in link sent')[1].splitlines()[0]

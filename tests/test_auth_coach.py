"""Share with my coach (spec 8): coach grants, read-only access, revoke, re-share, the share email.

Driven through the HTTP routes on tmp state, with the policy table (``POLICIES``) enumerating the write routes so
a route added later is covered without a new test.
"""
import io
import json
import re

import pytest

import app as webapp
from badminton_analysis.auth import accounts, db, proposals, shares, tokens
from badminton_analysis.auth.policies import POLICIES, WRITE_LEVELS

COACH_EMAIL = 'coach@example.test'


@pytest.fixture
def lib(tmp_path, monkeypatch):
    videos = tmp_path / 'videos'
    videos.mkdir()
    outputs = tmp_path / 'outputs'
    outputs.mkdir()
    monkeypatch.setattr(webapp, 'VIDEOS', videos)
    monkeypatch.setattr(webapp, 'OUTPUTS', outputs)
    monkeypatch.setattr(webapp, 'TEMPLATES', tmp_path / 'templates')
    monkeypatch.setattr(webapp, '_ensure_thumbnail', lambda *a, **k: None)
    monkeypatch.setattr(webapp, '_video_duration_sec', lambda p: None)
    return videos, outputs


def _upload(client, name, profile_id=None):
    data = {'file': (io.BytesIO(b'video'), name)}
    if profile_id:
        data['profile_id'] = profile_id
    return client.post('/api/upload', data=data, content_type='multipart/form-data')


def _profile(client, name, year=1990):
    return client.post('/api/profiles', json={'for': 'self', 'name': name, 'birth_year': year}).get_json()['id']


def _child(client, name):
    return client.post('/api/profiles', json={'for': 'child', 'name': name, 'birth_year': 2016,
                                              'guardian_consent_version': 'guardian-1'}).get_json()['id']


@pytest.fixture
def world(auth_env, lib):
    """Account A with two profiles (P1 'Alice Sharer', P2 'Kid Private'), a match on each and one with no
    profile; a coach account with no grants yet."""
    videos, outputs = lib
    a_account = auth_env.account('a@example.test', plan='paid')
    a = auth_env.client(a_account)
    p1 = _profile(a, 'Alice Sharer')
    p2 = _child(a, 'Kid Private')
    ids = {}
    for key, name, profile in (('m1', 'one.mov', p1), ('m2', 'two.mov', p2), ('m3', 'three.mov', None)):
        ids[key] = _upload(a, name, profile).get_json()['id']
        out = outputs / ids[key]
        out.mkdir()
        (out / 'strokes.json').write_text('{}', encoding='utf-8')
        assert a.put(f'/api/videos/{ids[key]}/tags', json={'tags': ['tag-' + key]}).status_code == 200
    k_account = auth_env.account(COACH_EMAIL)
    return {'env': auth_env, 'a': a, 'a_account': a_account, 'p1': p1, 'p2': p2, **ids, 'k_account': k_account,
            'k': auth_env.client(k_account)}


def _share(world, email=COACH_EMAIL, profile=None):
    return world['a'].post(f"/api/profiles/{profile or world['p1']}/shares", json={'email': email})


# ----------------------------------------------------------------------------------------- the share route

def test_sharing_creates_a_free_account_for_a_new_email_and_emails_a_link(world):
    env = world['env']
    res = _share(world, 'New.Coach@Example.test')
    assert res.status_code == 201
    body = res.get_json()
    assert body['emailed'] is True and body['already'] is False
    assert set(body) == {'ok', 'email', 'already', 'emailed'}      # no account id, no `created`
    assert body['email'] == 'new.coach@example.test'
    coach = accounts.get_by_email(env.db_path, 'new.coach@example.test')
    assert coach is not None and coach.plan == 'free' and not coach.is_admin and not coach.is_legacy_owner
    sent = [m for m in env.mail.sent if m['to'] == 'new.coach@example.test']
    assert len(sent) == 1
    text = sent[0]['text']
    # one bilingual line naming the sharer's verified email, nothing the sharer typed (no profile name or id)
    assert 'a@example.test shared an athlete profile with you on Kestrel.' in text
    assert 'a@example.test 在 Kestrel 上与你分享了一个运动员档案。' in text
    assert re.search(r'/auth/verify\?t=[\w-]+', text)
    assert 'Alice Sharer' not in text and 'Kid Private' not in text and world['p1'] not in text


def test_the_share_email_link_signs_the_coach_in(world):
    env = world['env']
    _share(world)
    link = re.search(r'/auth/verify\?t=([\w-]+)', env.mail.sent[-1]['text']).group(1)
    anon = env.client(None)
    assert anon.post('/api/auth/verify', json={'token': link}).status_code == 200
    assert anon.get('/api/auth/me').get_json()['account']['email'] == COACH_EMAIL


def test_sharing_with_an_existing_account_keeps_it_and_its_plan(world):
    env = world['env']
    env.account('other@example.test', plan='paid')
    res = _share(world, 'other@example.test')
    assert res.status_code == 201
    assert accounts.get_by_email(env.db_path, 'other@example.test').plan == 'paid'


def test_sharing_with_yourself_or_an_owner_or_guardian_is_refused(world):
    env = world['env']
    assert _share(world, 'a@example.test').status_code == 400
    assert _share(world, 'A@Example.TEST').get_json()['reason'] == 'self'
    guardian = env.account('guardian@example.test')
    env.grant(world['p1'], guardian, 'guardian')
    # an account that already owns or guards the profile: a plain "nothing added" answer (no grant, no email)
    res = _share(world, 'guardian@example.test')
    assert res.status_code == 200 and res.get_json()['already'] is True and res.get_json()['emailed'] is False
    assert not [m for m in env.mail.sent if m['to'] == 'guardian@example.test']
    assert _rows(env, "SELECT COUNT(*) FROM profile_access WHERE relation = 'coach'") == [(0,)]


def test_an_invalid_email_or_body_is_a_400(world):
    assert _share(world, 'not-an-email').status_code == 400
    assert world['a'].post(f"/api/profiles/{world['p1']}/shares", json=['x']).status_code == 400


def test_sharing_twice_is_harmless_and_sends_no_second_email(world):
    env = world['env']
    assert _share(world).status_code == 201
    again = _share(world)
    assert again.status_code == 200 and again.get_json()['already'] is True and again.get_json()['emailed'] is False
    assert _rows(env, "SELECT COUNT(*) FROM profile_access WHERE relation = 'coach' AND revoked_at IS NULL") == [(1,)]
    assert len([m for m in env.mail.sent if m['to'] == COACH_EMAIL]) == 1


def test_the_number_of_coaches_per_profile_is_capped(world, monkeypatch):
    monkeypatch.setattr(proposals, 'MAX_COACH_GRANTS_PER_PROFILE', 2)
    assert _share(world, 'c1@example.test').status_code == 201
    assert _share(world, 'c2@example.test').status_code == 201
    res = _share(world, 'c3@example.test')
    assert res.status_code == 409 and res.get_json()['reason'] == 'limit'
    assert accounts.get_by_email(world['env'].db_path, 'c3@example.test') is None      # no account made either
    assert _share(world, 'c3@example.test', profile=world['p2']).status_code == 201    # the cap is per profile
    assert proposals.MAX_COACH_GRANTS_PER_PROFILE == 2


def test_the_cap_is_checked_inside_the_transaction(world):
    env = world['env']
    for n in range(2):
        shares.add_coach(env.db_path, world['p1'], world['a_account'], f'c{n}@example.test', max_coaches=2)
    with pytest.raises(shares.LimitReached):
        shares.add_coach(env.db_path, world['p1'], world['a_account'], 'c9@example.test', max_coaches=2)


def test_a_hit_email_limit_keeps_the_grant_and_skips_the_email(world):
    env = world['env']
    coach = world['k_account']
    for _ in range(tokens.EMAIL_LIMIT):
        tokens.issue_login_token(env.db_path, coach, '1.1.1.1')
    res = _share(world)
    assert res.status_code == 201
    assert res.get_json()['emailed'] is False
    assert [m for m in env.mail.sent if m['to'] == COACH_EMAIL] == []
    assert world['k'].get('/api/videos').status_code == 200
    assert [v['name'] for v in world['k'].get('/api/videos').get_json()] == [world['m1']]


def test_the_owner_lists_and_revokes_shares(world):
    a = world['a']
    _share(world)
    listed = a.get(f"/api/profiles/{world['p1']}/shares").get_json()['shares']
    assert [s['email'] for s in listed] == [COACH_EMAIL]
    account_id = listed[0]['account_id']
    assert a.delete(f"/api/profiles/{world['p1']}/shares/{account_id}").status_code == 200
    assert a.get(f"/api/profiles/{world['p1']}/shares").get_json() == {'shares': []}
    assert a.delete(f"/api/profiles/{world['p1']}/shares/{account_id}").status_code == 404     # already revoked
    assert a.delete(f"/api/profiles/{world['p1']}/shares/{world['a_account'].id}").status_code == 404   # not a coach


def test_revoke_never_touches_an_owner_or_guardian_grant(world):
    env = world['env']
    guardian = env.account('guardian@example.test')
    env.grant(world['p1'], guardian, 'guardian')
    assert world['a'].delete(f"/api/profiles/{world['p1']}/shares/{guardian.id}").status_code == 404
    assert env.client(guardian).get('/api/videos').status_code == 200
    assert world['m1'] in [v['name'] for v in env.client(guardian).get('/api/videos').get_json()]


# -------------------------------------------------------------------------------------- what a coach sees

def test_a_coach_sees_exactly_the_shared_profiles_matches(world):
    _share(world)
    k = world['k']
    videos = k.get('/api/videos').get_json()
    assert [v['name'] for v in videos] == [world['m1']]
    assert videos[0]['access'] == 'read' and videos[0]['profile_id'] == world['p1']
    assert k.get('/api/stats').get_json()['videos'] == 1
    athletes = k.get('/api/athletes').get_json()
    assert [x['id'] for x in athletes['athletes']] == [world['p1']] and athletes['squads'] == []
    mine = k.get('/api/profiles').get_json()['profiles']
    assert [(p['id'], p['relation'], p['kind']) for p in mine] == [(world['p1'], 'coach', 'shared')]
    assert [v['name'] for v in k.get(f"/api/videos?profile={world['p1']}").get_json()] == [world['m1']]
    assert k.get(f"/api/videos?profile={world['p2']}").status_code == 404
    for url in ('/api/videos', '/api/stats', '/api/athletes', '/api/jobs', '/api/jobs/slots', '/api/profiles',
                '/api/insights/overview'):
        text = k.get(url).get_data(as_text=True)
        for secret in (world['m2'], world['m3'], world['p2'], 'Kid Private', 'tag-m2', 'tag-m3'):
            assert secret not in text, (url, secret)
    assert 'tag-m1' in k.get('/api/videos').get_data(as_text=True)


def test_a_coach_can_read_the_shared_match_and_nothing_else(world):
    _share(world)
    k, m1, m2, m3 = world['k'], world['m1'], world['m2'], world['m3']
    for url in (f'/api/output/{m1}/strokes.json', f'/api/matches/{m1}', f'/api/insights/video/{m1}',
                f'/api/strategy/{m1}', f'/api/delete-preview/{m1}?scope=all'):
        resp = k.get(url)
        assert resp.status_code in (200, 403), (url, resp.status_code)
    assert k.get(f'/api/output/{m1}/strokes.json').status_code == 200
    assert k.get(f'/api/matches/{m1}').status_code == 200
    assert k.get(f'/api/insights/video/{m1}').status_code == 200
    assert k.get(f'/api/strategy/{m1}').status_code == 200
    for other in (m2, m3):
        for url in (f'/api/output/{other}/strokes.json', f'/api/matches/{other}', f'/api/insights/video/{other}',
                    f'/api/strategy/{other}'):
            assert k.get(url).status_code == 404, url
    assert k.get(f"/api/profiles/{world['p2']}/shares").status_code == 404


def test_a_coach_with_no_grants_sees_an_empty_library(world):
    k = world['k']
    assert k.get('/api/videos').get_json() == []
    assert k.get('/api/athletes').get_json() == {'athletes': [], 'squads': []}
    assert k.get('/api/profiles').get_json() == {'profiles': []}
    assert k.get('/api/stats').get_json()['videos'] == 0


def _write_cases(world):
    """``(label, method, url, kwargs)`` for every write-level route, aimed at the shared match / profile."""
    cases = []
    job = 'job_' + world['m1']
    webapp.jobs[job] = {'status': 'running', 'match_stem': world['m1'], 'video_name': world['m1'] + '.mov'}
    values = {'match': world['m1'], 'profile': world['p1'], 'job': job}
    for rule in webapp.app.url_map.iter_rules():
        policy = POLICIES[rule.endpoint]
        if policy.level not in WRITE_LEVELS:
            continue
        for method in sorted(rule.methods - {'HEAD', 'OPTIONS'}):
            def fill(key_values):
                def sub(m):
                    return key_values.get(m.group(2), 'a/b' if m.group(1) == 'path' else 'x')
                return re.sub(r'<(?:(\w+):)?(\w+)>', sub, rule.rule)
            url_values, body, kwargs = {}, {}, {}
            for target in (policy.target, policy.second):
                if target is None:
                    continue
                value = values[target.kind]
                if target.source == 'url':
                    url_values[target.key] = value
                elif target.source == 'json':
                    body[target.key] = value + '.mov' if target.kind == 'match' else value
                else:
                    kwargs = {'data': {'file': (io.BytesIO(b'x'), 'x.mp4'), target.key: value},
                              'content_type': 'multipart/form-data'}
            if rule.endpoint == 'profiles.set_match_profile':
                body['profile_id'] = world['p1']
            if not kwargs:
                kwargs = {'json': body} if method != 'GET' else {}
            cases.append((f'{method} {rule.rule} [{rule.endpoint}]', method, fill(url_values), kwargs))
    return cases


def test_every_write_route_answers_a_coach_with_403(world):
    _share(world)
    k = world['k']
    cases = _write_cases(world)
    assert len(cases) >= 40
    seen = set()
    for label, method, url, kwargs in cases:
        resp = k.open(url, method=method, **kwargs)
        body = resp.get_json(silent=True) or {}
        assert resp.status_code == 403, (label, resp.status_code, body)
        assert body.get('reason') in ('read_only', 'admin'), (label, body)
        seen.add(body['reason'])
    assert seen == {'read_only', 'admin'}                  # both kinds of refusal were exercised
    # nothing was changed by any of those attempts
    assert [v['name'] for v in world['a'].get('/api/videos').get_json()].count(world['m1']) == 1
    assert world['m1'] in [v['name'] for v in k.get('/api/videos').get_json()]


def test_a_coach_cannot_share_or_delete_what_was_shared_with_them(world):
    _share(world)
    k = world['k']
    for method, url, kwargs in (('POST', f"/api/profiles/{world['p1']}/shares", {'json': {'email': 'x@example.test'}}),
                                ('GET', f"/api/profiles/{world['p1']}/shares", {}),
                                ('GET', f"/api/profiles/{world['p1']}/delete-preview", {}),
                                ('POST', f"/api/profiles/{world['p1']}/delete", {'json': {'confirm': 'Alice Sharer'}})):
        resp = k.open(url, method=method, **kwargs)
        assert resp.status_code == 403 and resp.get_json()['reason'] == 'read_only', (method, url)
    assert accounts.get_by_email(world['env'].db_path, 'x@example.test') is None
    assert world['a'].get(f"/api/profiles/{world['p1']}/delete-preview").status_code == 200   # still there


# ------------------------------------------------------------------------------------- revoke and re-share

def test_revoking_ends_access_on_the_next_request_and_a_reshare_restores_it(world):
    a, k = world['a'], world['k']
    _share(world)
    assert k.get(f"/api/matches/{world['m1']}").status_code == 200
    account_id = a.get(f"/api/profiles/{world['p1']}/shares").get_json()['shares'][0]['account_id']
    assert a.delete(f"/api/profiles/{world['p1']}/shares/{account_id}").status_code == 200
    assert k.get(f"/api/matches/{world['m1']}").status_code == 404                 # the same session, the next request
    assert k.get(f"/api/output/{world['m1']}/strokes.json").status_code == 404
    assert k.get('/api/videos').get_json() == [] and k.get('/api/profiles').get_json() == {'profiles': []}
    assert k.put(f"/api/matches/{world['m1']}", json={'date': '2026-12-01'}).status_code == 404   # not 403: not visible
    again = _share(world)
    assert again.status_code == 201
    assert k.get(f"/api/matches/{world['m1']}").status_code == 200
    assert [v['name'] for v in k.get('/api/videos').get_json()] == [world['m1']]
    rows = _rows(world['env'], "SELECT revoked_at IS NULL FROM profile_access WHERE relation = 'coach' ORDER BY id")
    assert rows == [(0,), (1,)]                                                    # the history is kept


def test_revoking_one_profile_leaves_the_coachs_other_share(world):
    a, k = world['a'], world['k']
    _share(world)
    _share(world, profile=world['p2'])
    assert sorted(v['name'] for v in k.get('/api/videos').get_json()) == sorted([world['m1'], world['m2']])
    account_id = a.get(f"/api/profiles/{world['p2']}/shares").get_json()['shares'][0]['account_id']
    a.delete(f"/api/profiles/{world['p2']}/shares/{account_id}")
    assert [v['name'] for v in k.get('/api/videos').get_json()] == [world['m1']]


def _rows(env, sql, *args):
    with db.tx(env.db_path) as conn:
        return [tuple(r) for r in conn.execute(sql, args).fetchall()]


def test_the_policy_table_lists_the_new_routes():
    for endpoint in ('profiles.list_shares', 'profiles.add_share', 'profiles.revoke_share',
                     'profiles.delete_preview', 'profiles.delete_profile'):
        assert POLICIES[endpoint].level == 'profile_write' and POLICIES[endpoint].target.key == 'profile_id'
    json.dumps(sorted(POLICIES))


# ---------------------------------------------------------------------- review fixes: the share route is bounded

def test_the_share_answer_is_the_same_for_a_new_and_an_existing_account(world):
    world['env'].account('exists@example.test')
    old = _share(world, 'exists@example.test')
    new = _share(world, 'nobody@example.test')
    assert old.status_code == new.status_code == 201
    old_body, new_body = old.get_json(), new.get_json()
    assert set(old_body) == set(new_body) == {'ok', 'email', 'already', 'emailed'}
    assert {k: v for k, v in old_body.items() if k != 'email'} == {k: v for k, v in new_body.items() if k != 'email'}


def test_a_share_counts_against_the_accounts_own_share_budget(world, monkeypatch):
    monkeypatch.setattr(tokens, 'SHARE_LIMIT', 2)
    assert _share(world, 'one@example.test').status_code == 201
    assert _share(world, 'two@example.test').status_code == 201
    res = _share(world, 'three@example.test')
    assert res.status_code == 429 and res.get_json()['reason'] == 'rate'
    assert accounts.get_by_email(world['env'].db_path, 'three@example.test') is None
    assert not [m for m in world['env'].mail.sent if m['to'] == 'three@example.test']


def test_share_and_revoke_cycles_stop_at_the_per_sharer_caps(world, monkeypatch):
    env = world['env']
    monkeypatch.setattr(proposals, 'MAX_ACCOUNTS_CREATED_PER_SHARER_PER_DAY', 3)
    monkeypatch.setattr(proposals, 'MAX_COACH_GRANTS_PER_SHARER_PER_DAY', 5)
    sent_before = len(env.mail.sent)
    statuses = []
    for i in range(8):
        res = _share(world, f'cycle{i}@example.test')
        statuses.append(res.status_code)
        if res.status_code == 201:
            listed = world['a'].get(f"/api/profiles/{world['p1']}/shares").get_json()['shares']
            account_id = [s for s in listed if s['email'] == f'cycle{i}@example.test'][0]['account_id']
            assert world['a'].delete(f"/api/profiles/{world['p1']}/shares/{account_id}").status_code == 200
    assert statuses == [201, 201, 201, 429, 429, 429, 429, 429]          # 3 new accounts a day, revoked or not
    assert _rows(env, "SELECT COUNT(*) FROM accounts WHERE email LIKE 'cycle%'") == [(3,)]
    assert len(env.mail.sent) - sent_before == 3
    assert _share(world, 'cycle4@example.test').get_json()['reason'] == 'share_limit'


def test_the_per_sharer_grant_cap_counts_existing_accounts_and_revoked_grants(world, monkeypatch):
    env = world['env']
    monkeypatch.setattr(proposals, 'MAX_COACH_GRANTS_PER_SHARER_PER_DAY', 2)
    for name in ('e1', 'e2', 'e3'):
        env.account(f'{name}@example.test')
    for name in ('e1', 'e2'):
        assert _share(world, f'{name}@example.test').status_code == 201
        listed = world['a'].get(f"/api/profiles/{world['p1']}/shares").get_json()['shares']
        world['a'].delete(f"/api/profiles/{world['p1']}/shares/{listed[0]['account_id']}")
    assert _share(world, 'e3@example.test').status_code == 429
    assert _rows(env, "SELECT COUNT(*) FROM profile_access WHERE account_id IN "
                      "(SELECT id FROM accounts WHERE email = 'e3@example.test')") == [(0,)]


def test_sharing_with_a_deleted_account_is_a_no_op_answer(world):
    env = world['env']
    victim = env.account('gone@example.test')
    with db.tx(env.db_path) as conn:
        conn.execute("UPDATE accounts SET deleted_at = 't' WHERE id = ?", (victim.id,))
    res = _share(world, 'gone@example.test')           # like any share that adds nothing: no grant, no email
    assert res.status_code == 200 and res.get_json()['already'] is True and res.get_json()['emailed'] is False
    assert not [m for m in env.mail.sent if m['to'] == 'gone@example.test']
    assert _rows(env, 'SELECT COUNT(*) FROM profile_access WHERE account_id = ?', victim.id) == [(0,)]


def test_a_coach_created_by_a_share_meets_the_terms_gate_before_consent(world):
    env = world['env']
    _share(world, 'fresh.coach@example.test')
    k = env.client(accounts.get_by_email(env.db_path, 'fresh.coach@example.test'))
    res = k.get('/api/videos')
    assert res.status_code == 403 and res.get_json()['reason'] == 'terms'
    assert k.get(f"/api/matches/{world['m1']}").status_code == 403


def test_a_coach_cannot_read_the_sharers_other_profile_through_a_shared_match(world):
    a = world['a']
    r = a.put(f"/api/matches/{world['m1']}", json={'date': '2026-12-01', 'upper': {'athlete_id': world['p1']},
                                                  'lower': {'athlete_id': world['p2']}})
    assert r.status_code == 200
    _share(world)
    text = world['k'].get(f"/api/matches/{world['m1']}").get_data(as_text=True)
    body = json.loads(text)
    assert body['upper'] == {'athlete_id': world['p1']} and body['lower'] is None
    assert world['p2'] not in text and 'Kid Private' not in text
    assert world['p2'] in a.get(f"/api/matches/{world['m1']}").get_data(as_text=True)     # the owner still sees it


def test_a_plan_get_by_a_coach_writes_nothing(world, lib, monkeypatch):
    videos, outputs = lib
    monkeypatch.setattr(webapp, 'generate_plan', lambda summary, weeks=4: {'weeks': weeks})
    for m in (world['m1'],):
        (outputs / m / 'technique_summary.json').write_text('{}', encoding='utf-8')
        (outputs / m / 'posture').mkdir()
        (outputs / m / 'posture' / 'drill_summary.json').write_text('{}', encoding='utf-8')
    _share(world)
    k = world['k']
    for url, plan in ((f"/api/training-plan/{world['m1']}", outputs / world['m1'] / 'training_plan.json'),
                      (f"/api/posture-plan/{world['m1']}", outputs / world['m1'] / 'posture' / 'training_plan.json')):
        res = k.get(url)
        assert res.status_code == 200 and res.get_json() == {'weeks': 4}
        assert not plan.exists()                               # generated in memory only
        assert world['a'].get(url).status_code == 200 and plan.exists()      # the owner's GET still saves


def test_served_files_are_private_and_not_stored(world, lib):
    videos, outputs = lib
    (outputs / world['m1'] / 'clip.mp4').write_bytes(b'0123456789')
    a = world['a']
    res = a.get(f"/api/output/{world['m1']}/clip.mp4", headers={'Range': 'bytes=0-3'})
    assert res.status_code == 206 and res.get_data() == b'0123'            # range requests still work
    assert res.headers['Cache-Control'] == 'private, no-store'
    assert a.get(f"/api/output/{world['m1']}/strokes.json").headers['Cache-Control'] == 'private, no-store'


# --------------------------------------------------------------- second review: no oracle, own rate bucket, job access

def test_once_a_cap_is_used_up_new_and_existing_addresses_get_identical_answers(world, monkeypatch):
    env = world['env']
    monkeypatch.setattr(proposals, 'MAX_ACCOUNTS_CREATED_PER_SHARER_PER_DAY', 3)
    monkeypatch.setattr(proposals, 'MAX_COACH_GRANTS_PER_SHARER_PER_DAY', 50)
    env.account('already.here@example.test')
    for i in range(3):
        assert _share(world, f'fresh{i}@example.test').status_code == 201
    new = _share(world, 'brand.new@example.test')
    existing = _share(world, 'already.here@example.test')
    coach_again = _share(world, 'fresh0@example.test')            # already a coach: also refused, same answer
    assert new.status_code == existing.status_code == coach_again.status_code == 429
    assert new.get_json() == existing.get_json() == coach_again.get_json()
    assert accounts.get_by_email(env.db_path, 'brand.new@example.test') is None
    assert _rows(env, "SELECT COUNT(*) FROM profile_access pa JOIN accounts a ON a.id = pa.account_id "
                      "WHERE a.email = 'already.here@example.test'") == [(0,)]


def test_shares_use_their_own_bucket_and_never_lock_the_sign_in_route(world, monkeypatch):
    env = world['env']
    monkeypatch.setattr(proposals, 'MAX_COACH_GRANTS_PER_SHARER_PER_DAY', 1000)
    monkeypatch.setattr(proposals, 'MAX_ACCOUNTS_CREATED_PER_SHARER_PER_DAY', 1000)
    monkeypatch.setattr(proposals, 'MAX_COACH_GRANTS_PER_PROFILE', 1000)
    statuses = [_share(world, f'burst{i}@example.test').status_code for i in range(tokens.SHARE_LIMIT + 5)]
    assert statuses[:tokens.SHARE_LIMIT] == [201] * tokens.SHARE_LIMIT
    assert set(statuses[tokens.SHARE_LIMIT:]) == {429}                  # the account's own limit
    anon = env.client(None)
    res = anon.post('/api/auth/link', json={'email': 'a@example.test'})
    assert res.status_code == 200                                       # the same address can still sign in
    assert _rows(env, "SELECT COUNT(*) FROM link_requests WHERE ip NOT LIKE 'share:%'") == [(1,)]


def test_the_share_budget_is_per_account(world, monkeypatch):
    env = world['env']
    monkeypatch.setattr(tokens, 'SHARE_LIMIT', 1)
    assert _share(world, 'one@example.test').status_code == 201
    assert _share(world, 'two@example.test').status_code == 429
    other = env.client(env.account('other.sharer@example.test', plan='paid'))
    other_profile = _profile(other, 'Other Person')
    assert other.post(f'/api/profiles/{other_profile}/shares', json={'email': 'x@example.test'}).status_code == 201


def test_job_rows_carry_the_callers_access(world):
    world['a'].post  # the owner
    _share(world)
    webapp.jobs[world['m1']] = {'status': 'running', 'video_name': world['m1'] + '.mov', 'match_stem': world['m1']}
    webapp.jobs[world['m2']] = {'status': 'running', 'video_name': world['m2'] + '.mov', 'match_stem': world['m2']}
    try:
        owner_rows = {r['id']: r.get('access') for r in world['a'].get('/api/jobs').get_json()}
        coach_rows = {r['id']: r.get('access') for r in world['k'].get('/api/jobs').get_json()}
    finally:
        webapp.jobs.pop(world['m1'], None)
        webapp.jobs.pop(world['m2'], None)
    assert owner_rows[world['m1']] == owner_rows[world['m2']] == 'write'
    assert coach_rows == {world['m1']: 'read'}                        # only the shared match, and read-only


def test_the_delete_preview_counts_only_records_the_caller_can_see(world):
    a = world['a']
    other = world['env'].client(world['env'].account('other.owner@example.test', plan='paid'))
    other_profile = _profile(other, 'Stranger Person', 1991)
    mine = _upload(a, 'mine.mov', world['p1']).get_json()['id']
    theirs = _upload(other, 'theirs.mov', other_profile).get_json()['id']
    store = webapp.libathletes.load(webapp.ATHLETES_PATH)
    store['matches'][theirs] = {'date': '2026-12-02', 'upper': {'athlete_id': other_profile},
                                'lower': {'athlete_id': world['p1']}, 'result': None}
    store['matches'][world['m3']] = {'date': '2026-12-03', 'upper': {'athlete_id': world['p2']},
                                     'lower': {'athlete_id': world['p1']}, 'result': None}
    webapp.libathletes.save(store, webapp.ATHLETES_PATH)
    body = a.get(f"/api/profiles/{world['p1']}/delete-preview").get_json()
    assert body['references'] == 1             # m3 is mine and names the athlete; the stranger's record is not counted

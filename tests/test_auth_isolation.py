"""Two accounts never see each other's matches or profiles (spec 1, done-means 2; plan PR 2 task 8).

Account A has a profile, an uploaded match with results, a job and a match record. Account B must get the
common 404 on every route that names one of A's matches, profiles or jobs, and none of A's data in any listing.
"""
import io
import json
import re

import pytest

import app as webapp
from badminton_analysis.auth import matches
from badminton_analysis.auth.policies import POLICIES
from badminton_analysis.web.job_slots import JobSlots

NOT_FOUND = {'error': '未找到 / not found'}
SECRET_NAME = 'Alice Secretname'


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


def _upload(client, name='IMG_1270.mov', profile_id=None):
    data = {'file': (io.BytesIO(b'video-bytes'), name)}
    if profile_id:
        data['profile_id'] = profile_id
    return client.post('/api/upload', data=data, content_type='multipart/form-data')


@pytest.fixture
def two(auth_env, lib, monkeypatch):
    """A (with data) and B (empty): clients plus A's ids."""
    videos, outputs = lib
    account_a = auth_env.account('a@example.test', plan='paid')
    account_b = auth_env.account('b@example.test', plan='paid')
    a, b = auth_env.client(account_a), auth_env.client(account_b)
    profile = a.post('/api/profiles', json={'for': 'self', 'name': SECRET_NAME, 'birth_year': 1990}).get_json()['id']
    up = _upload(a, 'Alice Match.mov', profile).get_json()
    match_id = up['id']
    out = outputs / match_id
    out.mkdir()
    (out / 'strokes.json').write_text('{}', encoding='utf-8')
    (out / 'rally_segments.json').write_text('{}', encoding='utf-8')
    (out / 'thumb.jpg').write_bytes(b'jpg')
    (webapp.TEMPLATES).mkdir(exist_ok=True)
    (webapp.TEMPLATES / f'_auto_{match_id}.png').write_bytes(b'png')
    rec = {'date': '2026-12-01', 'upper': {'name': 'Opponent Secret'}, 'lower': {'athlete_id': profile}, 'result': None}
    assert a.put(f'/api/matches/{match_id}', json=rec).status_code == 200
    job = {'status': 'running', 'progress': 5, 'message': 'x', 'video_name': up['filename'], 'match_stem': match_id,
           'stage': 'analyzing', 'updated': 1.0}
    webapp.jobs[match_id] = dict(job)
    webapp.jobs['posture_' + match_id] = dict(job)
    webapp.jobs['strategy_' + match_id] = dict(job)
    queue = JobSlots(10_000, on_queue_change=webapp._queue_changed)
    monkeypatch.setattr(webapp, '_job_slots', queue)
    monkeypatch.setattr(queue, 'snapshot', lambda: {'max_jobs': 2, 'running': [match_id, 'train_strokes'],
                                                    'queued': ['posture_' + match_id]})
    return {'a': a, 'b': b, 'account_a': account_a, 'account_b': account_b, 'profile': profile,
            'match': match_id, 'file': up['filename'], 'env': auth_env}


def _fill(rule, key, value):
    """The URL of ``rule`` with ``key`` set to ``value`` and every other argument a harmless placeholder."""
    def sub(m):
        name = m.group(2)
        if name == key:
            return value
        return 'a/b' if m.group(1) == 'path' else 'x'
    return re.sub(r'<(?:(\w+):)?(\w+)>', sub, rule)


def _routes():
    out = []
    for rule in webapp.app.url_map.iter_rules():
        for method in sorted(rule.methods - {'HEAD', 'OPTIONS'}):
            out.append((rule.endpoint, method, rule.rule))
    return sorted(out)


def _target_cases(ids):
    """``(endpoint, method, url, kwargs)`` for every route that names one of A's matches, profiles or jobs."""
    cases = []
    for endpoint, method, rule in _routes():
        policy = POLICIES[endpoint]
        for target in (policy.target, policy.second):
            if target is None:
                continue
            value = {'match': ids['match'], 'profile': ids['profile'], 'job': 'posture_' + ids['match']}[target.kind]
            if target.source == 'url':
                url = _fill(rule, target.key, value)
                body = {}
            else:
                url = _fill(rule, '', 'x')
                if endpoint == 'profiles.set_match_profile':
                    url = _fill(rule, 'match_id', ids['own_match'])      # B's own match, A's profile in the body
                key = target.key
                body = {key: ids['file'] if target.kind == 'match' else value}
            kwargs = {'json': body} if method != 'GET' else {}
            if target.source == 'form':
                kwargs = {'data': {'file': (io.BytesIO(b'x'), 'x.mp4'), target.key: value},
                          'content_type': 'multipart/form-data'}
            cases.append((endpoint, method, url, kwargs))
    return cases


def test_b_gets_the_common_404_on_every_route_that_names_a_match_a_profile_or_a_job_of_a(two, lib):
    b, env = two['b'], two['env']
    own = _upload(b, 'Mine.mov').get_json()
    two['own_match'] = own['id']
    cases = _target_cases(two)
    admin_only = {e for e, p in POLICIES.items() if p.level == 'admin'}
    checked = skipped = 0
    for endpoint, method, url, kwargs in cases:
        if endpoint in admin_only or endpoint in ('rally_labels.put_labels', 'stroke_labels.put_labels',
                                                  'athletes.delete_athlete'):
            skipped += 1                                 # admin AND the target: the admin check answers first
            continue
        resp = b.open(url, method=method, **kwargs)
        assert resp.status_code == 404, (endpoint, method, url, resp.status_code)
        body = resp.get_json(silent=True)
        assert body in (NOT_FOUND,), (endpoint, method, url, body)
        checked += 1
    assert checked + skipped == len(cases) and checked >= 30, (checked, skipped)
    # the same names in other spellings: upper case, a video extension, a trailing dot
    for variant in (two['match'].upper(), two['match'] + '.mp4', two['file']):
        for url in (f'/api/output/{variant}/thumb.jpg', f'/api/technique/{variant}', f'/api/matches/{variant}',
                    f'/api/insights/video/{variant}', f'/api/strategy/{variant}', f'/api/strategy/{variant}.md',
                    f'/api/strategy/{variant}.html'):
            assert b.get(url).status_code == 404, url


def test_a_still_has_access_to_everything_b_is_refused(two):
    a, match_id = two['a'], two['match']
    assert a.get(f'/api/output/{match_id}/thumb.jpg').status_code == 200
    assert a.get(f'/api/matches/{match_id}').status_code == 200
    assert a.get(f'/api/insights/video/{match_id}').status_code == 200
    assert a.get(f'/api/status/{match_id}').status_code == 200
    assert a.get(f'/api/status/posture_{match_id}').status_code == 200
    assert a.get(f'/api/template/{match_id}').status_code == 200
    assert a.get(f'/api/strategy/{match_id}').status_code == 200
    # A's own match, any case, resolves to the stored folder
    assert a.get(f'/api/output/{match_id.upper()}/thumb.jpg').status_code == 200


def test_none_of_a_data_is_in_any_of_bs_listings(two):
    b = two['b']
    secrets = [two['match'], two['profile'], two['file'], SECRET_NAME, 'Opponent Secret', 'Alice Match']
    urls = ['/api/videos', '/api/stats', '/api/athletes', '/api/jobs', '/api/jobs/slots', '/api/profiles',
            '/api/insights/overview', '/api/insights/overview?range=season', '/api/models', '/api/auth/me']
    for url in urls:
        resp = b.get(url)
        assert resp.status_code == 200, url
        text = resp.get_data(as_text=True)
        for secret in secrets:
            assert secret not in text, (url, secret)
    assert b.get('/api/videos').get_json() == []
    assert b.get('/api/athletes').get_json() == {'athletes': [], 'squads': []}
    assert b.get('/api/jobs').get_json() == []
    slots = b.get('/api/jobs/slots').get_json()
    assert slots['running'] == [] and slots['queued'] == []
    overview = b.get('/api/insights/overview').get_json()
    assert json.dumps(overview).count(two['match']) == 0
    # an athlete B cannot see is unknown, not forbidden
    assert b.get(f"/api/insights/overview?athlete={two['profile']}").status_code == 404
    assert b.get(f"/api/videos?profile={two['profile']}").status_code == 404
    assert b.get('/api/insights/overview?squad=s_x').status_code == 404


def test_a_sees_its_own_data_in_every_listing_and_the_owner_sees_none_of_it(two):
    a, owner = two['a'], two['env'].client(two['env'].owner)
    assert [v['name'] for v in a.get('/api/videos').get_json()] == [two['match']]
    assert a.get('/api/stats').get_json()['videos'] == 1
    assert [x['id'] for x in a.get('/api/athletes').get_json()['athletes']] == [two['profile']]
    assert {j['id'] for j in a.get('/api/jobs').get_json()} == {two['match'], 'posture_' + two['match'],
                                                              'strategy_' + two['match']}
    assert two['match'] in a.get('/api/jobs/slots').get_json()['running']
    assert 'train_strokes' not in a.get('/api/jobs/slots').get_json()['running']        # training is the admin's
    # the owner (admin, legacy owner) has no access to a pilot user's data
    assert owner.get('/api/videos').get_json() == []
    assert owner.get('/api/athletes').get_json()['athletes'] == []
    assert owner.get(f"/api/matches/{two['match']}").status_code == 404
    assert owner.get(f"/api/output/{two['match']}/thumb.jpg").status_code == 404
    assert owner.get('/api/jobs').get_json() == []
    assert owner.get('/api/jobs/slots').get_json()['running'] == ['train_strokes']
    assert two['match'] not in owner.get('/api/insights/overview').get_data(as_text=True)


def test_the_owner_still_sees_unregistered_output_and_its_own_jobs(two, lib):
    videos, outputs = lib
    owner = two['env'].client(two['env'].owner)
    (videos / 'cli_run.mp4').write_bytes(b'x')
    (outputs / 'cli_run').mkdir()
    (outputs / 'cli_run' / 'strokes.json').write_text('{}', encoding='utf-8')
    webapp.jobs['cli_run'] = {'status': 'running', 'video_name': 'cli_run.mp4', 'match_stem': 'cli_run', 'updated': 1.0}
    assert [v['name'] for v in owner.get('/api/videos').get_json()] == ['cli_run']
    assert [j['id'] for j in owner.get('/api/jobs').get_json()] == ['cli_run']
    other = two['b']
    assert other.get('/api/videos').get_json() == []


def test_two_accounts_uploading_the_same_file_name_get_different_ids(two, lib):
    videos, _outputs = lib
    a, b = two['a'], two['b']
    first = _upload(a, 'IMG_1270.MOV').get_json()
    second = _upload(b, 'IMG_1270.MOV').get_json()
    third = _upload(b, 'IMG_1270.MOV').get_json()
    ids = {first['id'], second['id'], third['id']}
    assert len(ids) == 3 and all(matches.ID_RE.match(i) for i in ids)
    assert first['filename'] == first['id'] + '.mov'                    # extension lower-cased, the name never used
    assert {p.name for p in videos.iterdir()} == {two['file']} | {i + '.mov' for i in ids}
    assert not any(p.name.startswith('.upload-') for p in videos.iterdir())
    assert first['display_name'] == second['display_name'] == 'IMG_1270.MOV'
    mine = {v['name']: v for v in b.get('/api/videos').get_json()}
    assert set(mine) == {second['id'], third['id']} and mine[second['id']]['display_name'] == 'IMG_1270.MOV'
    assert mine[second['id']]['access'] == 'write' and mine[second['id']]['filename'] == second['id'] + '.mov'
    assert {v['name'] for v in a.get('/api/videos').get_json()} == {two['match'], first['id']}
    # A cannot analyse, read or delete B's upload even knowing its id and file name
    assert a.post('/api/analyze', json={'video': second['filename']}).status_code == 404
    assert a.post(f"/api/delete/{second['id']}", json={'scope': 'all'}).status_code == 404
    assert (videos / second['filename']).exists()


def test_new_ids_skip_names_already_used_in_any_case(two, lib, monkeypatch):
    videos, outputs = lib
    (outputs / 'M_AAAAAAAAAAAA').mkdir()
    (videos / 'M_BBBBBBBBBBBB.MP4').write_bytes(b'x')
    two['env'].add_match(two['account_b'], 'm_cccccccccccc')
    wanted = iter(['m_aaaaaaaaaaaa', 'm_bbbbbbbbbbbb', 'M_CCCCCCCCCCCC', 'm_dddddddddddd'])
    monkeypatch.setattr(matches, 'candidate_id', lambda: next(wanted))
    resp = _upload(two['b'], 'x.mp4')
    assert resp.get_json()['id'] == 'm_dddddddddddd'


def test_an_upload_with_a_profile_that_is_not_the_uploaders_is_404_and_stores_nothing(two, lib):
    videos, _ = lib
    before = sorted(p.name for p in videos.iterdir())
    resp = _upload(two['b'], 'x.mp4', two['profile'])
    assert resp.status_code == 404 and resp.get_json() == NOT_FOUND
    assert sorted(p.name for p in videos.iterdir()) == before


def test_uploads_need_a_video_extension_and_never_use_the_client_path(two, lib):
    videos, _ = lib
    b = two['b']
    assert _upload(b, 'notes.txt').status_code == 400
    assert _upload(b, 'a.mp4/../../evil.mp4').status_code == 400
    assert not (videos.parent / 'evil.mp4').exists()


def test_put_match_rejects_athletes_and_links_the_writer_cannot_see(two):
    a, b, env = two['a'], two['b'], two['env']
    own = _upload(b, 'Mine.mov').get_json()['id']
    # B names A's profile as a side: it looks like an unknown athlete
    resp = b.put(f'/api/matches/{own}', json={'date': '2026-12-01', 'upper': {'athlete_id': two['profile']}})
    assert resp.status_code == 400 and SECRET_NAME not in resp.get_data(as_text=True)
    # B links its upload to A's match: A's match does not exist for B
    resp = b.put(f'/api/matches/{own}', json={'part_of': two['match']})
    assert resp.status_code == 404
    assert b.put(f'/api/matches/{own}', json={'date': '2026-12-01', 'upper': {'name': 'Free Text'}}).status_code == 200
    # A links two of its own matches with different profiles: refused as an invalid link
    other = _upload(a, 'Second.mov').get_json()['id']
    assert a.put(f'/api/matches/{other}', json={'part_of': two['match']}).status_code == 400
    assert a.put(f"/api/matches/{other}/profile", json={'profile_id': two['profile']}).status_code == 200
    assert a.put(f'/api/matches/{other}', json={'part_of': two['match']}).status_code == 200


def test_a_job_is_found_by_the_stem_recorded_when_it_was_queued_not_by_its_id(auth_env, lib):
    """A video named posture_x.mp4 has the match job id 'posture_x'; it is not match x's posture job."""
    b = auth_env.client(auth_env.account('b@example.test'))
    auth_env.add_match(auth_env.account('c@example.test'), 'x')
    auth_env.add_match(auth_env.account('d@example.test'), 'posture_x')
    owner_of_posture_x = auth_env.client(auth_env.account('e@example.test'))
    webapp.jobs['posture_x'] = {'status': 'running', 'match_stem': 'posture_x', 'updated': 1.0}
    assert b.get('/api/status/posture_x').status_code == 404
    assert owner_of_posture_x.get('/api/status/posture_x').status_code == 404
    from badminton_analysis.auth import accounts
    accounts_d = accounts.get_by_email(auth_env.db_path, 'd@example.test')
    assert auth_env.client(accounts_d).get('/api/status/posture_x').status_code == 200
    accounts_c = accounts.get_by_email(auth_env.db_path, 'c@example.test')
    assert auth_env.client(accounts_c).get('/api/status/posture_x').status_code == 404       # 'x' is c's, not this job
    webapp.jobs['posture_y'] = {'status': 'running', 'match_stem': 'x', 'updated': 1.0}      # a posture job of match x
    assert auth_env.client(accounts_c).get('/api/status/posture_y').status_code == 200


def test_training_jobs_are_the_admins_and_unknown_jobs_look_the_same_as_foreign_ones(two):
    a, b, owner = two['a'], two['b'], two['env'].client(two['env'].owner)
    assert a.get('/api/status/train_strokes').status_code == 404
    assert b.post('/api/jobs/nonexistent/cancel').get_json() == NOT_FOUND
    assert b.post(f"/api/jobs/posture_{two['match']}/cancel").get_json() == NOT_FOUND
    assert owner.get('/api/status/nonexistent').status_code == 404


def test_the_listing_policies_are_exactly_the_filtered_routes():
    """The routes marked as filtered listings (their rows are checked against A's data above)."""
    listings = [e for e, p in POLICIES.items() if p.listing]
    assert set(listings) == {'api_videos', 'api_stats', 'api_job_slots', 'insights.list_jobs', 'athletes.list_athletes',
                             'insights.insights_overview'}

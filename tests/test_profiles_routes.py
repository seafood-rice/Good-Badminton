"""Profiles: create with the age gate and the guardian consent, the account's list, assigning a match to a
profile, per-account name uniqueness (badminton_analysis/web/profiles_routes.py, spec 3 and 7)."""
import datetime
import io
import json

import pytest

import app as webapp
from badminton_analysis.auth import db, markets, profiles, proposals

THIS_YEAR = datetime.date.today().year
GUARDIAN = profiles.GUARDIAN_CONSENT_VERSION


@pytest.fixture
def lib(tmp_path, monkeypatch):
    videos = tmp_path / 'videos'
    videos.mkdir()
    outputs = tmp_path / 'outputs'
    outputs.mkdir()
    monkeypatch.setattr(webapp, 'VIDEOS', videos)
    monkeypatch.setattr(webapp, 'OUTPUTS', outputs)
    monkeypatch.setattr(webapp, '_ensure_thumbnail', lambda *a, **k: None)
    monkeypatch.setattr(webapp, '_video_duration_sec', lambda p: None)
    return videos, outputs


def _post(client, **body):
    return client.post('/api/profiles', json=body)


def _athletes():
    return json.loads(webapp.ATHLETES_PATH.read_text(encoding='utf-8'))['athletes']


def _upload(client, name='IMG_1270.mov', profile_id=None):
    data = {'file': (io.BytesIO(b'video'), name)}
    if profile_id:
        data['profile_id'] = profile_id
    return client.post('/api/upload', data=data, content_type='multipart/form-data')


# ------------------------------------------------------------------------------------ the age rule

def test_is_minor_boundaries():
    today = datetime.date(2026, 12, 8)
    assert markets.is_minor(2026 - 18, 'AU', today) is True       # turns 18 this year: a minor until next year
    assert markets.is_minor(2026 - 19, 'AU', today) is False
    assert markets.is_minor(2015, 'AU', today) is True
    assert markets.is_minor(None, 'AU', today) is False           # the owner's legacy profiles
    assert markets.MARKETS == {'AU': {'guardian_under': 18}}
    assert markets.is_minor(2026 - 18, 'ZZ', today) is True       # an unknown country uses the default market


def test_valid_birth_year():
    today = datetime.date(2026, 12, 8)
    for ok in (1950, 2026):
        assert markets.valid_birth_year(ok, today)
    for bad in (1800, 2027, '2000', 2000.5, True, None):
        assert not markets.valid_birth_year(bad, today)


# --------------------------------------------------------------------------------- creating profiles

def test_an_adult_creates_their_own_profile(auth_env, lib):
    account = auth_env.account('adult@example.test')
    client = auth_env.client(account)
    resp = _post(client, **{'for': 'self'}, name='Tom Tan', birth_year=THIS_YEAR - 30)
    assert resp.status_code == 201
    body = resp.get_json()
    assert body['name'] == 'Tom Tan' and body['relation'] == 'owner' and body['kind'] == 'me'
    assert body['guardian_managed'] is False and body['id'] in _athletes()
    listed = client.get('/api/profiles').get_json()['profiles']
    assert [(p['id'], p['name'], p['kind']) for p in listed] == [(body['id'], 'Tom Tan', 'me')]
    with db.tx(auth_env.db_path) as conn:
        row = conn.execute('SELECT * FROM profiles WHERE id = ?', (body['id'],)).fetchone()
        assert row['birth_year'] == THIS_YEAR - 30 and row['created_by'] == account.id and not row['guardian_managed']
        assert conn.execute('SELECT COUNT(*) FROM consents WHERE kind = ?', ('guardian',)).fetchone()[0] == 0


@pytest.mark.parametrize('years_old', [0, 10, 17, 18])
def test_a_minor_cannot_create_their_own_profile(auth_env, lib, years_old):
    client = auth_env.client(auth_env.account('kid@example.test'))
    resp = _post(client, **{'for': 'self'}, name='Kid', birth_year=THIS_YEAR - years_old)
    assert resp.status_code == 400 and resp.get_json()['reason'] == 'minor'
    assert not webapp.ATHLETES_PATH.exists() or _athletes() == {}


def test_a_guardian_adds_a_child_with_consent_and_the_child_has_no_account(auth_env, lib):
    parent = auth_env.account('parent@example.test')
    client = auth_env.client(parent)
    with db.tx(auth_env.db_path) as conn:
        accounts_before = conn.execute('SELECT COUNT(*) FROM accounts').fetchone()[0]
    resp = _post(client, **{'for': 'child'}, name='Junior', birth_year=THIS_YEAR - 12, guardian_consent_version=GUARDIAN)
    assert resp.status_code == 201
    body = resp.get_json()
    assert body['relation'] == 'guardian' and body['kind'] == 'child' and body['guardian_managed'] is True
    with db.tx(auth_env.db_path) as conn:
        assert conn.execute('SELECT COUNT(*) FROM accounts').fetchone()[0] == accounts_before
        consent = conn.execute("SELECT * FROM consents WHERE kind = 'guardian'").fetchone()
        assert (consent['account_id'], consent['profile_id'], consent['version']) == (parent.id, body['id'], GUARDIAN)
        grant = conn.execute('SELECT * FROM profile_access WHERE profile_id = ?', (body['id'],)).fetchall()
        assert [(g['account_id'], g['relation']) for g in grant] == [(parent.id, 'guardian')]


@pytest.mark.parametrize('version', [None, '', 'guardian-0', 5])
def test_a_child_profile_needs_the_guardian_consent_version(auth_env, lib, version):
    client = auth_env.client(auth_env.account('parent@example.test'))
    body = {'for': 'child', 'name': 'Junior', 'birth_year': THIS_YEAR - 12}
    if version is not None:
        body['guardian_consent_version'] = version
    resp = client.post('/api/profiles', json=body)
    assert resp.status_code == 400 and resp.get_json()['reason'] == 'guardian_consent'
    with db.tx(auth_env.db_path) as conn:
        assert conn.execute('SELECT COUNT(*) FROM profiles').fetchone()[0] == 0


def test_an_adult_cannot_be_added_as_a_child(auth_env, lib):
    client = auth_env.client(auth_env.account('parent@example.test'))
    resp = _post(client, **{'for': 'child'}, name='Grown', birth_year=THIS_YEAR - 30, guardian_consent_version=GUARDIAN)
    assert resp.status_code == 400 and resp.get_json()['reason'] == 'adult'


@pytest.mark.parametrize('body', [
    {'for': 'someone', 'name': 'X', 'birth_year': 1990},
    {'for': 'self', 'name': '', 'birth_year': 1990},
    {'for': 'self', 'name': 'X' * 200, 'birth_year': 1990},
    {'for': 'self', 'name': 'X', 'birth_year': '1990'},
    {'for': 'self', 'name': 'X', 'birth_year': THIS_YEAR + 1},
    {'for': 'self', 'name': 'X', 'birth_year': 1800},
    {'for': 'self', 'name': 'X'},
])
def test_bad_profile_requests_are_400(auth_env, lib, body):
    client = auth_env.client(auth_env.account('adult@example.test'))
    assert client.post('/api/profiles', json=body).status_code == 400
    assert client.post('/api/profiles', data='not json', content_type='text/plain').status_code == 400


def test_one_own_profile_per_account_and_a_cap(auth_env, lib, monkeypatch):
    client = auth_env.client(auth_env.account('adult@example.test'))
    assert _post(client, **{'for': 'self'}, name='Me', birth_year=1990).status_code == 201
    again = _post(client, **{'for': 'self'}, name='Me Again', birth_year=1990)
    assert again.status_code == 409 and again.get_json()['reason'] == 'exists'
    monkeypatch.setattr(proposals, 'MAX_PROFILES_PER_ACCOUNT', 2)
    assert _post(client, **{'for': 'child'}, name='C1', birth_year=THIS_YEAR - 9,
                 guardian_consent_version=GUARDIAN).status_code == 201
    capped = _post(client, **{'for': 'child'}, name='C2', birth_year=THIS_YEAR - 9, guardian_consent_version=GUARDIAN)
    assert capped.status_code == 409 and capped.get_json()['reason'] == 'limit'


def test_names_are_unique_per_account_not_globally(auth_env, lib):
    a = auth_env.client(auth_env.account('a@example.test'))
    b = auth_env.client(auth_env.account('b@example.test'))
    assert _post(a, **{'for': 'self'}, name='Tom', birth_year=1990).status_code == 201
    assert _post(b, **{'for': 'self'}, name='Tom', birth_year=1985).status_code == 201     # another account's Tom
    duplicate = _post(a, **{'for': 'child'}, name='tom', birth_year=THIS_YEAR - 9, guardian_consent_version=GUARDIAN)
    assert duplicate.status_code == 409 and duplicate.get_json()['reason'] == 'duplicate'
    # neither list shows the other's profile
    assert len(a.get('/api/profiles').get_json()['profiles']) == 1
    assert len(b.get('/api/profiles').get_json()['profiles']) == 1


def test_a_failed_database_write_leaves_no_athlete(auth_env, lib, monkeypatch):
    client = auth_env.client(auth_env.account('adult@example.test'))

    def boom(*args, **kwargs):
        raise RuntimeError('disk full')

    monkeypatch.setattr(profiles, 'create', boom)
    resp = _post(client, **{'for': 'self'}, name='Tom', birth_year=1990)
    assert resp.status_code == 500 and 'disk full' not in resp.get_data(as_text=True)
    # the rows come first now, so a failed insert never reaches the file (was: the athlete written, then removed)
    assert not webapp.ATHLETES_PATH.exists() or _athletes() == {}


def test_a_stranger_never_sees_the_list_of_another_account(auth_env, lib):
    a = auth_env.client(auth_env.account('a@example.test'))
    _post(a, **{'for': 'self'}, name='Tom', birth_year=1990)
    b = auth_env.client(auth_env.account('b@example.test'))
    assert b.get('/api/profiles').get_json() == {'profiles': []}


# ------------------------------------------------------------------- a guardian manages the child's matches

def test_a_guardian_reads_and_writes_the_childs_matches_and_others_cannot(auth_env, lib):
    parent_account = auth_env.account('parent@example.test')
    parent = auth_env.client(parent_account)
    child = _post(parent, **{'for': 'child'}, name='Junior', birth_year=THIS_YEAR - 12,
                  guardian_consent_version=GUARDIAN).get_json()['id']
    uploaded = _upload(parent, profile_id=child)
    assert uploaded.status_code == 200 and uploaded.get_json()['profile_id'] == child
    match_id = uploaded.get_json()['id']

    other_parent_account = auth_env.account('other-parent@example.test')
    auth_env.grant(child, other_parent_account, 'guardian')            # a second guardian (shares arrive in PR 3)
    second = auth_env.client(other_parent_account)
    assert second.put(f'/api/matches/{match_id}', json={'date': '2026-12-01'}).status_code == 200
    assert second.get(f'/api/matches/{match_id}').status_code == 200

    stranger = auth_env.client(auth_env.account('stranger@example.test'))
    assert stranger.get(f'/api/matches/{match_id}').status_code == 404
    assert stranger.put(f'/api/matches/{match_id}', json={'date': '2026-12-01'}).status_code == 404
    assert stranger.put(f'/api/matches/{match_id}/profile', json={'profile_id': None}).status_code == 404


# --------------------------------------------------------------------------- PUT /api/matches/<id>/profile

def test_assigning_a_match_to_a_profile(auth_env, lib):
    a = auth_env.client(auth_env.account('a@example.test'))
    mine = _post(a, **{'for': 'self'}, name='Tom', birth_year=1990).get_json()['id']
    match_id = _upload(a).get_json()['id']                              # no profile: the uploader's alone
    assert a.get('/api/videos').get_json()[0]['profile_id'] is None
    assert a.put(f'/api/matches/{match_id}/profile', json={'profile_id': mine}).get_json() == {
        'ok': True, 'match_id': match_id, 'profile_id': mine}
    assert a.get('/api/videos').get_json()[0]['profile_id'] == mine
    assert a.put(f'/api/matches/{match_id}/profile', json={'profile_id': None}).status_code == 200
    assert a.get('/api/videos').get_json()[0]['profile_id'] is None
    assert a.put(f'/api/matches/{match_id}/profile', json={}).status_code == 400
    assert a.put(f'/api/matches/{match_id}/profile', json={'profile_id': 5}).status_code == 404     # malformed id: nothing named


def test_assigning_needs_write_access_to_both_the_match_and_the_profile(auth_env, lib):
    a = auth_env.client(auth_env.account('a@example.test'))
    b = auth_env.client(auth_env.account('b@example.test'))
    a_profile = _post(a, **{'for': 'self'}, name='Tom', birth_year=1990).get_json()['id']
    b_profile = _post(b, **{'for': 'self'}, name='Ben', birth_year=1990).get_json()['id']
    a_match = _upload(a).get_json()['id']
    # somebody else's profile or match is a plain 404, the same as one that does not exist
    assert a.put(f'/api/matches/{a_match}/profile', json={'profile_id': b_profile}).status_code == 404
    assert b.put(f'/api/matches/{a_match}/profile', json={'profile_id': b_profile}).status_code == 404
    assert b.put(f'/api/matches/{a_match}/profile', json={'profile_id': a_profile}).status_code == 404
    assert a.put(f'/api/matches/{a_match}/profile', json={'profile_id': 'a_nothere'}).status_code == 404
    assert a.get('/api/videos').get_json()[0]['profile_id'] is None


def test_a_linked_match_cannot_change_profile(auth_env, lib):
    a = auth_env.client(auth_env.account('a@example.test'))
    mine = _post(a, **{'for': 'self'}, name='Tom', birth_year=1990).get_json()['id']
    first = _upload(a, profile_id=mine).get_json()['id']
    second = _upload(a, 'IMG_1271.mov', profile_id=mine).get_json()['id']
    record = {'date': '2026-12-01', 'upper': {'name': 'X'}, 'lower': {'athlete_id': mine}, 'result': None}
    assert a.put(f'/api/matches/{first}', json=record).status_code == 200
    assert a.put(f'/api/matches/{second}', json={'part_of': first}).status_code == 200
    resp = a.put(f'/api/matches/{second}/profile', json={'profile_id': None})
    assert resp.status_code == 409 and resp.get_json()['reason'] == 'linked'

"""Regression tests for the PR 2 review (tenant isolation and data safety).

1. the case of a JSON / form match target, the case-insensitive match id index, migrate re-runs
2. a pilot account never replaces a corrupt shared store (athletes.json, tags)
3. tag rename / delete touch only the acting account's videos
4. profile create: the SQLite rows first, the file second
5. deleting an athlete retires its profile rows
6. the owner promoted by migrate keeps the paid plan
7. the profile limits are checked inside the create transaction
8. an empty profile_id does not clear a match's profile
"""
import io
import json
import sqlite3
import threading

import pytest
from flask import request

import app as webapp
from badminton_analysis.auth import accounts, db, migrate, profiles
from badminton_analysis.library import athletes as libathletes
from badminton_analysis.library import tags as libtags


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


@pytest.fixture
def pilot(auth_env, lib):
    account = auth_env.account('b@example.test', plan='paid')
    return account, auth_env.client(account)


def _upload(client, name='IMG_1270.mov', profile_id=None):
    data = {'file': (io.BytesIO(b'video'), name)}
    if profile_id:
        data['profile_id'] = profile_id
    return client.post('/api/upload', data=data, content_type='multipart/form-data')


def _profile(client, name='Bee', year=1990):
    return client.post('/api/profiles', json={'for': 'self', 'name': name, 'birth_year': year})


def _rows(auth_env, sql, *args):
    with db.tx(auth_env.db_path) as conn:
        return [tuple(r) for r in conn.execute(sql, args).fetchall()]


# ---------------------------------------------------------------------------------- 1. case of targets

def test_json_and_form_targets_reach_the_route_in_the_stored_spelling(auth_env, pilot, monkeypatch):
    account, b = pilot
    profile = _profile(b).get_json()['id']
    match_id = _upload(b, profile_id=profile).get_json()['id']
    seen = {}

    def clip():
        seen['clip'] = request.get_json()['video']
        return {'ok': True}

    def upload():
        seen['form'] = request.form['profile_id']
        return {'ok': True}

    monkeypatch.setitem(webapp.app.view_functions, 'api_clip', clip)
    monkeypatch.setitem(webapp.app.view_functions, 'api_upload', upload)
    assert b.post('/api/clip', json={'video': match_id.upper() + '.mp4'}).status_code == 200
    assert seen['clip'] == match_id + '.mp4'                  # stored spelling, the extension kept
    assert b.post('/api/clip', json={'video': match_id.upper()}).status_code == 200
    assert seen['clip'] == match_id
    res = b.post('/api/upload', data={'profile_id': profile.upper(), 'file': (io.BytesIO(b'v'), 'x.mp4')},
                 content_type='multipart/form-data')
    assert res.status_code == 200 and seen['form'] == profile


def test_an_upper_case_json_target_then_a_migrate_rerun_adds_nothing(auth_env, pilot, lib, monkeypatch):
    videos, outputs = lib
    account, b = pilot
    assert auth_env.owner.is_legacy_owner
    match_id = _upload(b).get_json()['id']
    seen = {}
    monkeypatch.setitem(webapp.app.view_functions, 'api_clip',
                        lambda: seen.update(video=request.get_json()['video']) or {'ok': True})
    assert b.post('/api/clip', json={'video': match_id.upper() + '.mov'}).status_code == 200
    assert seen['video'] == match_id + '.mov'
    # what an upper-case route would have created on a case-sensitive disk: a folder with the wrong spelling
    paths = {'db': auth_env.db_path, 'athletes': webapp.ATHLETES_PATH, 'videos': videos, 'outputs': outputs}
    (outputs / match_id.upper()).mkdir(exist_ok=True)
    migrate.migrate(paths, 'owner@example.test')
    migrate.migrate(paths, 'owner@example.test')
    rows = _rows(auth_env, 'SELECT id, uploaded_by FROM matches WHERE lower(id) = ?', match_id.lower())
    assert len(rows) == 1 and rows[0][1] == account.id
    owner = auth_env.client(auth_env.owner)
    assert match_id not in [v['name'] for v in owner.get('/api/videos').get_json()]
    assert match_id.upper() not in [v['name'] for v in owner.get('/api/videos').get_json()]


def test_a_match_id_is_unique_ignoring_case(auth_env):
    account = auth_env.account('c@example.test')
    auth_env.add_match(account, 'm_abc123abc123')
    with pytest.raises(sqlite3.IntegrityError):
        auth_env.add_match(account, 'M_ABC123ABC123')


def test_the_case_index_refuses_to_guess_when_rows_already_collide(tmp_path):
    path = tmp_path / 'data' / 'kestrel.db'
    db.ensure_schema(path)
    with db.tx(path) as conn:
        conn.execute('DROP INDEX matches_id_nocase')
        conn.execute('UPDATE schema_meta SET version = 3')
        for match_id in ('m_aaa', 'M_AAA'):
            conn.execute("INSERT INTO matches(id, uploaded_by, original_filename, video_file) VALUES (?, 'x', 'f', 'f')",
                         (match_id,))
    with pytest.raises(db.SchemaConflict) as err:
        db.ensure_schema(path)
    assert 'm_aaa' in str(err.value) and 'M_AAA' in str(err.value)
    with db.tx(path) as conn:                      # nothing changed
        assert conn.execute('SELECT MAX(version) FROM schema_meta').fetchone()[0] == 3
        assert conn.execute('SELECT COUNT(*) FROM matches').fetchone()[0] == 2


def test_migrate_does_not_register_a_case_variant_of_a_registered_match(auth_env, tmp_path):
    root = tmp_path / 'state'
    for sub in ('videos', 'outputs', 'data'):
        (root / sub).mkdir(parents=True)
    paths = migrate.paths_for(root)
    paths['db'] = auth_env.db_path
    account = auth_env.account('c@example.test')
    auth_env.add_match(account, 'm_abc123abc123')
    (root / 'videos' / 'M_ABC123ABC123.mp4').write_bytes(b'v')
    (root / 'outputs' / 'M_ABC123ABC123').mkdir()
    result = migrate.migrate(paths, 'owner@example.test')
    assert result['matches'] == 0
    assert _rows(auth_env, 'SELECT id FROM matches') == [('m_abc123abc123',)]


# ------------------------------------------------------------------------------- 2. corrupt shared stores

def test_a_pilot_account_does_not_replace_a_corrupt_athlete_store(auth_env, pilot):
    account, b = pilot
    own = _profile(b, 'Bee').get_json()['id']
    mine = _upload(b, profile_id=own).get_json()['id']
    webapp.ATHLETES_PATH.write_bytes(b'{ owner data, damaged')
    before = webapp.ATHLETES_PATH.read_bytes()
    res = _profile(b, 'Bee Two', 1991)
    assert res.status_code == 500
    assert b.put(f'/api/matches/{mine}', json={'date': '2026-12-01'}).status_code == 500
    assert webapp.ATHLETES_PATH.read_bytes() == before
    assert not list(webapp.ATHLETES_PATH.parent.glob('athletes*corrupt*'))
    assert _rows(auth_env, 'SELECT COUNT(*) FROM profiles WHERE created_by = ?', account.id) == [(1,)]  # no new row
    owner = auth_env.client(auth_env.owner)        # the owner still may replace it (spec 9): unchanged rule
    assert _profile(owner, 'Owner Me', 1980).status_code == 201
    assert webapp.ATHLETES_PATH.read_bytes() != before


def test_a_pilot_account_does_not_replace_a_corrupt_tag_store(auth_env, pilot):
    account, b = pilot
    mine = _upload(b).get_json()['id']
    webapp.TAGS_PATH.write_bytes(b'not json at all')
    before = webapp.TAGS_PATH.read_bytes()
    assert b.put(f'/api/videos/{mine}/tags', json={'tags': ['smash']}).status_code == 500
    assert webapp.TAGS_PATH.read_bytes() == before
    assert not list(webapp.TAGS_PATH.parent.glob('library_tags*corrupt*'))


# ------------------------------------------------------------------------------- 3. tag rename / delete

def _seed_tags(auth_env, pilot, lib):
    videos, _ = lib
    account, b = pilot
    mine = _upload(b).get_json()['id']
    (videos / 'legacy_one.mp4').write_bytes(b'v')
    (videos / 'legacy_two.mp4').write_bytes(b'v')
    assert b.put(f'/api/videos/{mine}/tags', json={'tags': ['smash', 'bee2']}).status_code == 200
    owner = auth_env.client(auth_env.owner)
    for stem in ('legacy_one', 'legacy_two'):
        assert owner.put(f'/api/videos/{stem}/tags', json={'tags': ['smash']}).status_code == 200
    return owner, b, mine


def test_tag_rename_touches_only_the_acting_accounts_videos(auth_env, pilot, lib):
    owner, b, mine = _seed_tags(auth_env, pilot, lib)
    res = owner.post('/api/tags/rename', json={'from': 'smash', 'to': 'practice'})
    assert res.status_code == 200 and res.get_json()['affected'] == 2     # not 3: B's video is not counted
    data = libtags.load(webapp.TAGS_PATH)
    assert data[mine] == ['bee2', 'smash']                                   # B's tags untouched
    assert data['legacy_one'] == ['practice']
    assert b.get('/api/videos').get_json()[0]['tags'] == ['bee2', 'smash']


def test_tag_delete_touches_only_the_acting_accounts_videos(auth_env, pilot, lib):
    owner, b, mine = _seed_tags(auth_env, pilot, lib)
    res = owner.delete('/api/tags/smash')
    assert res.status_code == 200 and res.get_json()['affected'] == 2
    data = libtags.load(webapp.TAGS_PATH)
    assert data[mine] == ['bee2', 'smash'] and 'legacy_one' not in data and 'legacy_two' not in data


def test_a_pilot_accounts_tag_rename_leaves_the_owners_tags(auth_env, pilot, lib):
    owner, b, mine = _seed_tags(auth_env, pilot, lib)
    res = b.post('/api/tags/rename', json={'from': 'smash', 'to': 'practice'})
    assert res.status_code in (200, 403)                                    # admin-only routes may refuse outright
    data = libtags.load(webapp.TAGS_PATH)
    assert data['legacy_one'] == ['smash'] and data['legacy_two'] == ['smash']


# ---------------------------------------------------------------------------- 4. the order of a create

def test_profile_rows_exist_before_the_name_is_written(auth_env, pilot, monkeypatch):
    account, b = pilot
    real_save = libathletes.save
    seen = {}

    def spy(data, path):
        seen['rows_at_save'] = _rows(auth_env, 'SELECT id FROM profiles WHERE created_by = ?', account.id)
        seen['owner_sees'] = [r['id'] for r in profiles.list_for_account(auth_env.db_path, auth_env.owner)]
        return real_save(data, path)

    monkeypatch.setattr(libathletes, 'save', spy)
    res = _profile(b)
    assert res.status_code == 201
    assert seen['rows_at_save'] == [(res.get_json()['id'],)]       # the row (and so its owner) came first
    assert seen['owner_sees'] == []


def test_a_failing_file_write_removes_the_new_rows(auth_env, pilot, monkeypatch):
    account, b = pilot
    monkeypatch.setattr(libathletes, 'save', lambda data, path: (_ for _ in ()).throw(OSError('disk full')))
    res = b.post('/api/profiles', json={'for': 'child', 'name': 'Kid', 'birth_year': 2016,
                                        'guardian_consent_version': profiles.GUARDIAN_CONSENT_VERSION})
    assert res.status_code == 500
    for table in ('profiles', 'profile_access'):
        assert _rows(auth_env, f'SELECT COUNT(*) FROM {table}') == [(0,)]
    assert _rows(auth_env, "SELECT COUNT(*) FROM consents WHERE kind = 'guardian'") == [(0,)]
    assert not webapp.ATHLETES_PATH.exists() or 'Kid' not in webapp.ATHLETES_PATH.read_text(encoding='utf-8')
    owner = auth_env.client(auth_env.owner)
    assert 'Kid' not in json.dumps(owner.get('/api/athletes').get_json())


def test_a_failing_row_insert_writes_no_athlete(auth_env, pilot, monkeypatch):
    account, b = pilot

    def boom(*a, **k):
        raise sqlite3.OperationalError('locked')

    monkeypatch.setattr(profiles, 'create', boom)
    assert _profile(b).status_code == 500
    assert not webapp.ATHLETES_PATH.exists() or json.loads(
        webapp.ATHLETES_PATH.read_text(encoding='utf-8'))['athletes'] == {}


def test_an_athlete_with_a_retired_profile_row_is_not_the_owners(auth_env):
    env = auth_env
    other = env.account('c@example.test')
    env.add_profile(other, 'ath_gone', deleted=True)
    from badminton_analysis.auth import access
    visible = access.visible_profile_ids(env.db_path, env.owner, ['ath_gone', 'ath_free'])
    assert 'ath_free' in visible and 'ath_gone' not in visible
    assert access.resolve_profile(env.db_path, env.owner, 'ath_gone')[0] is None


# --------------------------------------------------------------------------------- 5. delete an athlete

def test_deleting_an_athlete_retires_its_profile_rows(auth_env, lib):
    videos, _ = lib
    owner = auth_env.client(auth_env.owner)
    auth_env.add_match(auth_env.owner, 'legacy_one', legacy=True)
    (videos / 'legacy_one.mp4').write_bytes(b'v')
    athlete = _profile(owner, 'Gone Soon', 1985).get_json()['id']
    assert owner.put('/api/matches/legacy_one/profile', json={'profile_id': athlete}).status_code == 200
    assert _rows(auth_env, 'SELECT profile_id FROM matches WHERE id = ?', 'legacy_one') == [(athlete,)]
    assert owner.delete(f'/api/athletes/{athlete}').status_code == 200
    assert _rows(auth_env, 'SELECT deleted_at IS NOT NULL FROM profiles WHERE id = ?', athlete) == [(1,)]
    assert _rows(auth_env, 'SELECT revoked_at IS NOT NULL FROM profile_access WHERE profile_id = ?', athlete) == [(1,)]
    assert _rows(auth_env, 'SELECT profile_id FROM matches WHERE id = ?', 'legacy_one') == [(None,)]
    listed = owner.get('/api/profiles').get_json()['profiles']
    assert athlete not in [p['id'] for p in listed]
    assert all(p['name'] for p in listed)


def test_forget_is_idempotent(auth_env):
    owner = auth_env.owner
    auth_env.add_profile(owner, 'ath_x')
    profiles.forget(auth_env.db_path, 'ath_x')
    profiles.forget(auth_env.db_path, 'ath_x')
    assert profiles.list_for_account(auth_env.db_path, owner) == []


# ------------------------------------------------------------------------------ 6. the promoted owner

def test_migrate_promotes_an_existing_free_account_to_paid(tmp_path):
    root = tmp_path / 'state'
    for sub in ('videos', 'outputs', 'data'):
        (root / sub).mkdir(parents=True)
    paths = migrate.paths_for(root)
    db.ensure_schema(paths['db'])
    accounts.create_account(paths['db'], 'owner@example.test', plan='free')
    migrate.migrate(paths, 'owner@example.test')
    owner = accounts.get_by_email(paths['db'], 'owner@example.test')
    assert owner.is_legacy_owner and owner.plan == 'paid'


# ------------------------------------------------------------------------------ 7. limits in the transaction

def test_the_limits_are_checked_inside_the_create_transaction(auth_env):
    account = auth_env.account('c@example.test')
    kw = {'birth_year': 1990, 'guardian_managed': False, 'country': 'AU'}
    profiles.create(auth_env.db_path, account, 'ath_1', max_profiles=2, one_self=True, **kw)
    with pytest.raises(profiles.HaveSelf):
        profiles.create(auth_env.db_path, account, 'ath_2', max_profiles=2, one_self=True, **kw)
    profiles.create(auth_env.db_path, account, 'ath_3', max_profiles=2, one_self=False, **kw)
    with pytest.raises(profiles.LimitReached):
        profiles.create(auth_env.db_path, account, 'ath_4', max_profiles=2, one_self=False, **kw)
    assert [r['id'] for r in profiles.list_for_account(auth_env.db_path, account)] == ['ath_1', 'ath_3']


def test_two_racing_creates_of_a_self_profile_make_one(auth_env):
    account = auth_env.account('c@example.test')
    kw = {'birth_year': 1990, 'guardian_managed': False, 'country': 'AU', 'max_profiles': 10, 'one_self': True}
    outcomes = []
    gate = threading.Barrier(2)

    def run(n):
        gate.wait()
        try:
            profiles.create(auth_env.db_path, account, f'ath_{n}', **kw)
            outcomes.append('ok')
        except profiles.HaveSelf:
            outcomes.append('have_self')

    threads = [threading.Thread(target=run, args=(n,)) for n in (1, 2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(outcomes) == ['have_self', 'ok']


def test_the_route_answers_from_the_in_transaction_check(auth_env, pilot, monkeypatch):
    account, b = pilot
    assert _profile(b).status_code == 201
    # a stale pre-read would have said "no profiles yet"; the route no longer reads before the transaction
    monkeypatch.setattr(profiles, 'list_for_account', lambda *a, **k: [])
    res = _profile(b, 'Bee Again')
    assert res.status_code == 409 and res.get_json()['reason'] == 'exists'


# ------------------------------------------------------------------------------ 8. empty profile_id

def test_an_empty_profile_id_is_a_bad_request_and_only_null_clears(auth_env, pilot):
    account, b = pilot
    profile = _profile(b).get_json()['id']
    match_id = _upload(b, profile_id=profile).get_json()['id']
    assert _rows(auth_env, 'SELECT profile_id FROM matches WHERE id = ?', match_id) == [(profile,)]
    assert b.put(f'/api/matches/{match_id}/profile', json={'profile_id': ''}).status_code == 400
    assert _rows(auth_env, 'SELECT profile_id FROM matches WHERE id = ?', match_id) == [(profile,)]
    assert b.put(f'/api/matches/{match_id}/profile', json={'profile_id': None}).status_code == 200
    assert _rows(auth_env, 'SELECT profile_id FROM matches WHERE id = ?', match_id) == [(None,)]

"""The live deployment of PR 2: a database as PR 1 left it (owner on 'free', 31 legacy matches, 5 profiles)
upgrades in place and the owner still sees and can do everything they could before."""
import json

import pytest

import app as webapp
from badminton_analysis.auth import accounts, db, migrate
from badminton_analysis.library import athletes as libathletes
from tests.auth_fixtures import AuthEnv

OWNER = 'owner@example.test'
LEGACY_STEMS = [f'DJI_20261024_{n:04d}_D' for n in range(1, 32)]


@pytest.fixture
def live(tmp_path, monkeypatch):
    root = tmp_path / 'state'
    for sub in ('videos', 'outputs', 'data', 'templates'):
        (root / sub).mkdir(parents=True)
    for i, stem in enumerate(LEGACY_STEMS):
        (root / 'videos' / (stem + ('.MP4' if i % 2 else '.MOV'))).write_bytes(b'v')
        out = root / 'outputs' / stem
        out.mkdir()
        if i % 3 == 0:
            (out / 'detections.jsonl').write_text('{}\n', encoding='utf-8')
            (out / 'rally_segments.json').write_text('{}', encoding='utf-8')
    store = libathletes.empty()
    names = ['Axelsen', 'Sindhu', 'Momota', 'Marin', 'Tai']
    ids = []
    for name in names:
        store, athlete_id = libathletes.add_athlete(store, name)
        ids.append(athlete_id)
    store = libathletes.set_match(store, LEGACY_STEMS[0], {
        'date': '2026-10-24', 'upper': {'athlete_id': ids[0]}, 'lower': {'athlete_id': ids[1]}, 'result': None})
    store = libathletes.set_match(store, LEGACY_STEMS[1], {'part_of': LEGACY_STEMS[0], 'sides_swapped': True})
    libathletes.save(store, root / 'data' / 'athletes.json')

    paths = migrate.paths_for(root)
    migrate.migrate(paths, OWNER)
    # roll the database back to what PR 1 left on the live system: schema 2, the owner on the default plan
    with db.tx(paths['db']) as conn:
        conn.execute("UPDATE accounts SET plan = 'free'")
        conn.execute('UPDATE schema_meta SET version = 2')
    monkeypatch.setattr(webapp, 'VIDEOS', root / 'videos')
    monkeypatch.setattr(webapp, 'OUTPUTS', root / 'outputs')
    monkeypatch.setattr(webapp, 'TEMPLATES', root / 'templates')
    monkeypatch.setattr(webapp, 'ATHLETES_PATH', paths['athletes'])
    monkeypatch.setattr(webapp, '_ensure_thumbnail', lambda *a, **k: None)
    monkeypatch.setattr(webapp, '_video_duration_sec', lambda p: None)
    return paths, ids


def _owner_client(paths, monkeypatch):
    env = AuthEnv(paths['db'], monkeypatch)
    owner = accounts.get_by_email(paths['db'], OWNER)
    return env, owner, env.client(owner)


def test_the_live_like_database_upgrades_and_the_owner_is_paid(live, monkeypatch):
    paths, _ids = live
    owner = accounts.get_by_email(paths['db'], OWNER)
    assert owner.plan == 'free'
    with db.tx(paths['db']) as conn:
        before = (conn.execute('SELECT COUNT(*) FROM matches').fetchone()[0],
                  conn.execute('SELECT COUNT(*) FROM profiles').fetchone()[0])
    assert before == (31, 5)
    db.ensure_schema(paths['db'])
    db.ensure_schema(paths['db'])                                      # idempotent
    owner = accounts.get_by_email(paths['db'], OWNER)
    assert owner.plan == 'paid' and owner.can_admin
    with db.tx(paths['db']) as conn:
        assert conn.execute('SELECT MAX(version) FROM schema_meta').fetchone()[0] == db.SCHEMA_VERSION
        assert (conn.execute('SELECT COUNT(*) FROM matches').fetchone()[0],
                conn.execute('SELECT COUNT(*) FROM profiles').fetchone()[0]) == before


def test_the_owner_still_sees_and_reaches_everything(live, monkeypatch):
    paths, ids = live
    db.ensure_schema(paths['db'])
    env, owner, client = _owner_client(paths, monkeypatch)

    videos = client.get('/api/videos').get_json()
    assert sorted(v['name'] for v in videos) == sorted(LEGACY_STEMS)
    assert all(v['display_name'] == v['name'] and v['access'] == 'write' and v['profile_id'] is None for v in videos)
    assert client.get('/api/stats').get_json()['videos'] == 31
    athletes = client.get('/api/athletes').get_json()
    assert sorted(a['id'] for a in athletes['athletes']) == sorted(ids)
    for stem in LEGACY_STEMS:
        assert client.get(f'/api/matches/{stem}').status_code == 200
        assert client.get(f'/api/insights/video/{stem}').status_code in (200, 404)     # the route's own answer
        assert client.get(f'/api/output/{stem}/detections.jsonl').status_code in (200, 404)
        assert client.get(f'/api/delete-preview/{stem}?scope=all').status_code == 200
    assert client.get('/api/matches/' + LEGACY_STEMS[1]).get_json()['part_of'] == LEGACY_STEMS[0]
    overview = client.get('/api/insights/overview?range=season')
    assert overview.status_code == 200
    assert client.get(f'/api/insights/overview?athlete={ids[0]}').status_code == 200
    # profiles: the five legacy athletes are the owner's profiles; no birth year, so adults
    listed = client.get('/api/profiles').get_json()['profiles']
    assert sorted(p['id'] for p in listed) == sorted(ids)
    assert all(p['relation'] == 'owner' and p['birth_year'] is None and not p['guardian_managed'] for p in listed)
    # the admin routes and the label routes the owner always had
    assert client.get('/api/stroke-model').status_code == 200
    assert client.get(f'/api/rally-labels/{LEGACY_STEMS[0]}').status_code == 200
    assert client.put(f'/api/matches/{LEGACY_STEMS[2]}', json={'date': '2026-10-25'}).status_code == 200
    # a pilot account sees none of it
    other = env.client(env.account('pilot@example.test'))
    assert other.get('/api/videos').get_json() == []
    assert other.get('/api/athletes').get_json() == {'athletes': [], 'squads': []}
    assert other.get(f'/api/matches/{LEGACY_STEMS[0]}').status_code == 404


def test_strategy_reports_keep_running_for_the_owner_after_the_upgrade(live, monkeypatch):
    paths, _ids = live
    db.ensure_schema(paths['db'])
    monkeypatch.setattr(webapp, 'AUTH_DB_PATH', paths['db'])
    monkeypatch.setattr(webapp.auth_context, 'db_path', lambda: paths['db'])
    assert webapp._uploader_may_have_strategy(LEGACY_STEMS[0]) is True        # a legacy row: uploaded_by the owner
    assert webapp._uploader_may_have_strategy('cli_run_with_no_row') is True    # unregistered: the owner's too
    owner = accounts.get_by_email(paths['db'], OWNER)
    accounts.set_plan(paths['db'], OWNER, 'free')
    assert owner is not None and webapp._uploader_may_have_strategy(LEGACY_STEMS[0]) is False


def test_the_owner_without_the_upgrade_would_have_lost_reports(live, monkeypatch):
    """Documents why the schema step exists: on the PR 1 database the paid-only flag refuses the owner."""
    paths, _ids = live
    monkeypatch.setattr(webapp, 'AUTH_DB_PATH', paths['db'])
    monkeypatch.setattr(webapp.auth_context, 'db_path', lambda: paths['db'])
    from badminton_analysis.auth import flags
    assert flags.is_enabled(paths['db'], 'strategy_report', accounts.get_by_email(paths['db'], OWNER)) is False
    json.dumps({})

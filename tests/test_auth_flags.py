"""The plan flag (auth/flags.py, spec 4.2), the schema upgrade that keeps the owner on 'paid', and the free
plan's upload quota (all PROPOSALS: auth/proposals.py)."""
import io
import threading

import pytest

import app as webapp
from badminton_analysis.auth import accounts, db, flags, matches, proposals
from badminton_analysis.web.job_slots import JobSlots


def _free(env, email='free@example.test'):
    return env.account(email, plan='free')


def _paid(env, email='paid@example.test'):
    return env.account(email, plan='paid')


# ------------------------------------------------------------------------------------------- is_enabled

def test_the_pilot_proposal_is_one_paid_only_feature_seeded_by_the_schema(auth_env):
    assert proposals.PAID_ONLY_FEATURES == ('strategy_report',)
    with db.tx(auth_env.db_path) as conn:
        rows = [tuple(r) for r in conn.execute('SELECT key, paid_only, enabled FROM features')]
    assert rows == [('strategy_report', 1, 1)]


def test_paid_only_feature_follows_the_plan(auth_env):
    assert flags.is_enabled(auth_env.db_path, 'strategy_report', _paid(auth_env)) is True
    assert flags.is_enabled(auth_env.db_path, 'strategy_report', _free(auth_env)) is False
    assert flags.is_enabled(auth_env.db_path, 'strategy_report', None) is False


def test_unknown_feature_is_a_key_error(auth_env):
    with pytest.raises(KeyError):
        flags.is_enabled(auth_env.db_path, 'no_such_feature', _paid(auth_env))


def test_the_kill_switch_beats_the_plan(auth_env):
    paid = _paid(auth_env)
    with db.tx(auth_env.db_path) as conn:
        conn.execute("UPDATE features SET enabled = 0 WHERE key = 'strategy_report'")
    assert flags.is_enabled(auth_env.db_path, 'strategy_report', paid) is False
    with db.tx(auth_env.db_path) as conn:
        conn.execute("INSERT INTO features(key, paid_only, enabled) VALUES ('open_feature', 0, 1)")
    assert flags.is_enabled(auth_env.db_path, 'open_feature', _free(auth_env, 'f2@example.test')) is True


# ----------------------------------------------------------------------------------- the schema upgrade

def _v2_database(path, owner_plan='free'):
    """A database exactly as PR 1 left it: schema version 2 and a legacy owner on the default plan."""
    db.ensure_schema(path)
    with db.tx(path) as conn:
        conn.execute('UPDATE schema_meta SET version = 2')
        conn.execute("INSERT INTO accounts(id, email, plan, is_admin, is_legacy_owner, created_at) "
                     "VALUES ('acc_owner', 'owner@example.test', ?, 1, 1, '2026-12-03T00:00:00Z')", (owner_plan,))
        conn.execute("INSERT INTO accounts(id, email, plan, created_at) "
                     "VALUES ('acc_pilot', 'pilot@example.test', 'free', '2026-12-03T00:00:00Z')")


def _plans(path):
    with db.tx(path) as conn:
        return {r['id']: r['plan'] for r in conn.execute('SELECT id, plan FROM accounts')}


def test_the_upgrade_moves_only_the_legacy_owner_from_free_to_paid(tmp_path):
    path = tmp_path / 'kestrel.db'
    _v2_database(path)
    db.ensure_schema(path)
    assert _plans(path) == {'acc_owner': 'paid', 'acc_pilot': 'free'}
    with db.tx(path) as conn:
        assert conn.execute('SELECT MAX(version) FROM schema_meta').fetchone()[0] == db.SCHEMA_VERSION


def test_the_upgrade_runs_once_so_a_later_downgrade_sticks(tmp_path):
    path = tmp_path / 'kestrel.db'
    _v2_database(path)
    db.ensure_schema(path)
    accounts.set_plan(path, 'owner@example.test', 'free')           # the owner deliberately downgrades
    db.ensure_schema(path)
    db.ensure_schema(path)
    assert _plans(path)['acc_owner'] == 'free'


def test_the_upgrade_leaves_a_paid_owner_and_an_empty_database_alone(tmp_path):
    path = tmp_path / 'kestrel.db'
    _v2_database(path, owner_plan='paid')
    db.ensure_schema(path)
    assert _plans(path)['acc_owner'] == 'paid'
    fresh = tmp_path / 'fresh.db'
    db.ensure_schema(fresh)                                          # no owner yet: nothing to move
    with db.tx(fresh) as conn:
        assert conn.execute('SELECT COUNT(*) FROM accounts').fetchone()[0] == 0


# ---------------------------------------------------------------------------- the strategy report route

@pytest.fixture
def report_env(tmp_path, monkeypatch):
    outputs = tmp_path / 'outputs'
    (outputs / 'clip').mkdir(parents=True)
    (outputs / 'clip' / 'rally_segments.json').write_text('{}', encoding='utf-8')
    monkeypatch.setattr(webapp, 'OUTPUTS', outputs)
    monkeypatch.setattr(webapp, 'VIDEOS', tmp_path / 'videos')
    monkeypatch.setattr(webapp, 'ATHLETES_PATH', tmp_path / 'data' / 'athletes.json')
    monkeypatch.delenv('GB_STRATEGY_REPORT', raising=False)
    monkeypatch.setattr(webapp, '_job_slots', JobSlots(10_000, on_queue_change=webapp._queue_changed))
    started = []
    monkeypatch.setattr(webapp, 'queue_strategy_job', lambda stem, focus=None: (started.append(stem) or True, 'strategy_' + stem, False))
    return outputs, started


def _own_folder(env, account, match_id):
    env.add_match(account, match_id, None)
    (webapp.OUTPUTS / match_id).mkdir()
    (webapp.OUTPUTS / match_id / 'rally_segments.json').write_text('{}', encoding='utf-8')


def test_regenerate_is_403_plan_for_a_free_account_and_works_on_paid(auth_env, report_env):
    _outputs, started = report_env
    free, paid = _free(auth_env), _paid(auth_env)
    _own_folder(auth_env, free, 'm_ffffffffffff')       # both own their match, so access is not the question
    _own_folder(auth_env, paid, 'm_aaaaaaaaaaaa')
    refused = auth_env.client(free).post('/api/strategy/m_ffffffffffff/regenerate', json={})
    assert refused.status_code == 403 and refused.get_json()['reason'] == 'plan'
    assert started == []
    assert auth_env.client(paid).post('/api/strategy/m_aaaaaaaaaaaa/regenerate', json={}).status_code == 200
    assert started == ['m_aaaaaaaaaaaa']
    # the legacy owner (paid after the upgrade) keeps working on its own library
    assert auth_env.client(auth_env.owner).post('/api/strategy/clip/regenerate', json={}).status_code == 200


def test_get_strategy_says_whether_the_plan_allows_a_report(auth_env, report_env):
    free = _free(auth_env)
    auth_env.add_match(free, 'm_aaaaaaaaaaaa', None)
    (webapp.OUTPUTS / 'm_aaaaaaaaaaaa').mkdir()
    assert auth_env.client(free).get('/api/strategy/m_aaaaaaaaaaaa').get_json()['plan_allowed'] is False
    assert auth_env.client(auth_env.owner).get('/api/strategy/clip').get_json()['plan_allowed'] is True


def test_downgrading_to_free_stops_regenerate_straight_away(auth_env, report_env):
    paid = _paid(auth_env)
    auth_env.add_match(paid, 'm_aaaaaaaaaaaa', None)
    (webapp.OUTPUTS / 'm_aaaaaaaaaaaa').mkdir()
    (webapp.OUTPUTS / 'm_aaaaaaaaaaaa' / 'rally_segments.json').write_text('{}', encoding='utf-8')
    client = auth_env.client(paid)
    assert client.post('/api/strategy/m_aaaaaaaaaaaa/regenerate', json={}).status_code == 200
    accounts.set_plan(auth_env.db_path, 'paid@example.test', 'free')
    assert client.post('/api/strategy/m_aaaaaaaaaaaa/regenerate', json={}).status_code == 403


# --------------------------------------------------------------- queueing on completion checks the uploader

@pytest.fixture
def queued(tmp_path, monkeypatch):
    outputs = tmp_path / 'outputs'
    monkeypatch.setattr(webapp, 'OUTPUTS', outputs)
    monkeypatch.setattr(webapp, 'ATHLETES_PATH', tmp_path / 'data' / 'athletes.json')
    monkeypatch.delenv('GB_STRATEGY_REPORT', raising=False)
    calls = []
    monkeypatch.setattr(webapp, 'queue_strategy_job', lambda stem, focus=None: (calls.append(stem) or True, 'strategy_' + stem, False))
    return calls


def test_a_finished_analysis_queues_a_report_only_for_a_paid_uploader(auth_env, queued):
    auth_env.owner                                                      # creates the owner account
    free, paid = _free(auth_env), _paid(auth_env)
    auth_env.add_match(free, 'm_aaaaaaaaaaaa')
    auth_env.add_match(paid, 'm_bbbbbbbbbbbb')
    webapp._after_match_completed('m_aaaaaaaaaaaa')
    webapp._after_match_completed('m_bbbbbbbbbbbb')
    assert queued == ['m_bbbbbbbbbbbb']


def test_an_unregistered_stem_belongs_to_the_owner_so_it_still_gets_its_report(auth_env, queued):
    auth_env.owner
    webapp._after_match_completed('cli_run')
    assert queued == ['cli_run']
    queued.clear()
    accounts.set_plan(auth_env.db_path, 'owner@example.test', 'free')
    webapp._after_match_completed('cli_run')
    assert queued == []


def test_a_plan_lookup_that_fails_queues_nothing(auth_env, queued, monkeypatch):
    auth_env.owner
    monkeypatch.setattr(webapp.auth_flags, 'is_enabled', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('db')))
    webapp._after_match_completed('cli_run')
    assert queued == []


# ----------------------------------------------------------------------------------------- upload quota

@pytest.fixture
def lib(tmp_path, monkeypatch):
    videos = tmp_path / 'videos'
    videos.mkdir()
    monkeypatch.setattr(webapp, 'VIDEOS', videos)
    monkeypatch.setattr(webapp, 'OUTPUTS', tmp_path / 'outputs')
    monkeypatch.setattr(webapp, '_ensure_thumbnail', lambda *a, **k: None)
    monkeypatch.setattr(webapp, '_video_duration_sec', lambda p: None)
    return videos


def _upload(client, name='IMG_1270.mov'):
    return client.post('/api/upload', data={'file': (io.BytesIO(b'video'), name)}, content_type='multipart/form-data')


def test_a_free_account_gets_the_proposed_monthly_uploads_then_a_bilingual_403(auth_env, lib):
    assert proposals.FREE_UPLOADS_PER_MONTH == 2
    client = auth_env.client(_free(auth_env))
    assert _upload(client).status_code == 200
    assert _upload(client).status_code == 200
    third = _upload(client)
    assert third.status_code == 403 and third.get_json()['reason'] == 'quota'
    zh, en = third.get_json()['error'].split(' / ', 1)
    assert zh and en and any('一' <= c <= '鿿' for c in zh)
    assert len([p for p in lib.iterdir() if p.suffix == '.mov']) == 2          # the refused upload left no file


def test_the_quota_counts_this_calendar_month_in_utc_only(auth_env, lib):
    free = _free(auth_env)
    client = auth_env.client(free)
    for i in range(2):        # two uploads from last month do not count
        auth_env.add_match(free, f'm_00000000000{i}', None, created_at='2026-01-31T23:59:59Z')
    assert _upload(client).status_code == 200
    assert _upload(client).status_code == 200
    assert _upload(client).status_code == 403
    assert matches.month_start_iso().endswith('-01T00:00:00Z')


def test_deleting_an_upload_does_not_hand_the_quota_back(auth_env, lib):
    client = auth_env.client(_free(auth_env))
    first = _upload(client).get_json()['id']
    assert _upload(client).status_code == 200
    assert client.post(f'/api/delete/{first}', json={'scope': 'all'}).status_code == 200
    assert _upload(client).status_code == 403


def test_legacy_videos_and_other_accounts_do_not_count_and_paid_is_unlimited(auth_env, lib):
    free = _free(auth_env)
    auth_env.add_match(auth_env.owner, 'legacy_one', None, legacy=True)
    other = auth_env.client(_free(auth_env, 'other@example.test'))
    assert _upload(other).status_code == 200 and _upload(other).status_code == 200
    mine = auth_env.client(free)
    assert _upload(mine).status_code == 200                              # the other account's two do not count
    paid = auth_env.client(_paid(auth_env))
    assert all(_upload(paid).status_code == 200 for _ in range(4))
    owner = auth_env.client(auth_env.owner)
    assert all(_upload(owner).status_code == 200 for _ in range(3))      # plan 'paid' after the upgrade


def test_quota_left(auth_env):
    free, paid = _free(auth_env), _paid(auth_env)
    assert matches.quota_left(auth_env.db_path, free) == 2
    assert matches.quota_left(auth_env.db_path, paid) is None
    auth_env.add_match(free, 'm_aaaaaaaaaaaa', None)
    assert matches.quota_left(auth_env.db_path, free) == 1


def test_a_race_for_the_last_upload_cannot_pass_the_quota(auth_env):
    free = _free(auth_env)
    auth_env.add_match(free, 'm_aaaaaaaaaaaa', None)
    results = []

    def go(match_id):
        try:
            matches.insert_upload(auth_env.db_path, free, match_id, 'x.mp4', match_id + '.mp4')
            results.append('ok')
        except matches.QuotaExceeded:
            results.append('quota')

    threads = [threading.Thread(target=go, args=(f'm_00000000000{i}',)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ['ok', 'quota', 'quota', 'quota']

"""Delete my data (spec 9): a profile, its matches and everything stored about them, on tmp state roots."""
import io
import json

import pytest

import app as webapp
from badminton_analysis.auth import db, deletion
from badminton_analysis.library import athletes as libathletes
from badminton_analysis.library import tags as libtags

NAME = 'Tom Deleteme'


@pytest.fixture
def lib(tmp_path, monkeypatch):
    videos = tmp_path / 'videos'
    outputs = tmp_path / 'outputs'
    templates = tmp_path / 'templates'
    for folder in (videos, outputs, templates, tmp_path / 'rally_labels', tmp_path / 'stroke_labels'):
        folder.mkdir()
    monkeypatch.setattr(webapp, 'VIDEOS', videos)
    monkeypatch.setattr(webapp, 'OUTPUTS', outputs)
    monkeypatch.setattr(webapp, 'TEMPLATES', templates)
    monkeypatch.setattr(webapp, '_ensure_thumbnail', lambda *a, **k: None)
    monkeypatch.setattr(webapp, '_video_duration_sec', lambda p: None)
    return videos, outputs, templates


def _upload(client, name, profile_id=None):
    data = {'file': (io.BytesIO(b'video-bytes'), name)}
    if profile_id:
        data['profile_id'] = profile_id
    return client.post('/api/upload', data=data, content_type='multipart/form-data')


def _profile(client, name, year=1990):
    return client.post('/api/profiles', json={'for': 'self', 'name': name, 'birth_year': year}).get_json()['id']


def _child(client, name):
    return client.post('/api/profiles', json={'for': 'child', 'name': name, 'birth_year': 2016,
                                              'guardian_consent_version': 'guardian-1'}).get_json()['id']


def _rows(env, sql, *args):
    with db.tx(env.db_path) as conn:
        return [tuple(r) for r in conn.execute(sql, args).fetchall()]


def _decorate(match_id, lib, extra=None):
    """Everything a finished analysis leaves behind for one match."""
    videos, outputs, templates = lib
    out = outputs / match_id
    (out / 'posture').mkdir(parents=True)
    (out / 'strokes.json').write_text('{}', encoding='utf-8')
    (out / 'strategy.json').write_text('{}', encoding='utf-8')
    (out / 'posture' / 'drill_summary.json').write_text('{}', encoding='utf-8')
    (templates / f'_auto_{match_id}.png').write_bytes(b'png')
    (webapp.RALLY_LABELS_DIR).mkdir(exist_ok=True)
    (webapp.RALLY_LABELS_DIR / f'{match_id}.json').write_text('{}', encoding='utf-8')
    (webapp.STROKE_LABELS_DIR).mkdir(exist_ok=True)
    (webapp.STROKE_LABELS_DIR / f'{match_id}.json').write_text('{}', encoding='utf-8')


def _files_of(match_id, lib):
    videos, outputs, templates = lib
    return [p for p in (outputs / match_id, templates / f'_auto_{match_id}.png',
                        webapp.RALLY_LABELS_DIR / f'{match_id}.json', webapp.STROKE_LABELS_DIR / f'{match_id}.json')
            if p.exists()] + [p for p in videos.iterdir() if p.stem == match_id]


@pytest.fixture
def world(auth_env, lib):
    """Account B: profile P (NAME) with matches m1 m2, profile Q with m3, one match with no profile (m4).
    Account C has a match whose record names P as its opponent."""
    b_account = auth_env.account('b@example.test', plan='paid')
    b = auth_env.client(b_account)
    p, q = _profile(b, NAME), _child(b, 'Other Keep')
    ids = {}
    for key, profile in (('m1', p), ('m2', p), ('m3', q), ('m4', None)):
        ids[key] = _upload(b, key + '.mov', profile).get_json()['id']
        _decorate(ids[key], lib)
        assert b.put(f'/api/matches/{ids[key]}', json={'date': '2026-12-01',
                                                      'upper': {'name': 'Free Text'}}).status_code == 200
        assert b.put(f'/api/videos/{ids[key]}/tags', json={'tags': ['keepme' if key in ('m3', 'm4') else 'gone']}
                     ).status_code == 200
    c_account = auth_env.account('c@example.test', plan='paid')
    c = auth_env.client(c_account)
    c_profile = _profile(c, 'Cee Person', 1992)
    mc = _upload(c, 'c1.mov', c_profile).get_json()['id']
    _decorate(mc, lib)
    store = libathletes.load(webapp.ATHLETES_PATH)
    store['matches'][mc] = {'date': '2026-12-02', 'upper': {'athlete_id': c_profile}, 'lower': {'athlete_id': p},
                            'result': None}
    libathletes.save(store, webapp.ATHLETES_PATH)
    return {'env': auth_env, 'b': b, 'b_account': b_account, 'c': c, 'p': p, 'q': q, 'mc': mc,
            'c_profile': c_profile, 'lib': lib, **ids}


def _delete(world, confirm=NAME, profile=None, client=None):
    return (client or world['b']).post(f"/api/profiles/{profile or world['p']}/delete", json={'confirm': confirm})


# ---------------------------------------------------------------------------------------------- the preview

def test_the_preview_counts_the_profiles_matches_and_files(world):
    res = world['b'].get(f"/api/profiles/{world['p']}/delete-preview")
    body = res.get_json()
    assert res.status_code == 200 and body['name'] == NAME and body['matches'] == 2
    assert body['files'] >= 2 * 5                    # per match: video, strokes, strategy, drill summary, template...
    assert world['b'].get(f"/api/profiles/{world['q']}/delete-preview").get_json()['matches'] == 1


# ---------------------------------------------------------------------------------------------- the gate

def test_a_wrong_confirmation_name_is_a_400_and_nothing_is_touched(world):
    for confirm in ('', 'tom deleteme', NAME + ' ', 'Tom', None, 5):
        res = _delete(world, confirm)
        assert res.status_code == 400 and res.get_json()['reason'] == 'confirm', confirm
    assert world['b'].post(f"/api/profiles/{world['p']}/delete", json={}).status_code == 400
    assert world['b'].post(f"/api/profiles/{world['p']}/delete", data='x').status_code == 400
    assert _files_of(world['m1'], world['lib']) and _files_of(world['m2'], world['lib'])
    assert world['p'] in [p['id'] for p in world['b'].get('/api/profiles').get_json()['profiles']]
    assert _rows(world['env'], 'SELECT COUNT(*) FROM deletion_log') == [(0,)]


# ---------------------------------------------------------------------------------------------- a full delete

def test_deleting_a_profile_removes_its_files_rows_and_traces(world):
    env, b, lib = world['env'], world['b'], world['lib']
    res = _delete(world)
    assert res.status_code == 200 and res.get_json() == {'ok': True, 'complete': True}
    for key in ('m1', 'm2'):
        assert _files_of(world[key], lib) == [], key
    # everything else of B's is intact
    for key in ('m3', 'm4'):
        assert len(_files_of(world[key], lib)) >= 5, key
    assert sorted(v['name'] for v in b.get('/api/videos').get_json()) == sorted([world['m3'], world['m4']])
    assert [p['id'] for p in b.get('/api/profiles').get_json()['profiles']] == [world['q']]
    # the athlete, the match records, the tags
    store = libathletes.load(webapp.ATHLETES_PATH)
    assert world['p'] not in store['athletes'] and world['q'] in store['athletes']
    assert world['m1'] not in store['matches'] and world['m2'] not in store['matches']
    assert world['m3'] in store['matches'] and world['m4'] in store['matches']
    tags = libtags.load(webapp.TAGS_PATH)
    assert world['m1'] not in tags and world['m2'] not in tags and world['m3'] in tags
    # the rows: profile, grants, consents gone; matches scrubbed tombstones (the free quota does not refund)
    assert _rows(env, 'SELECT COUNT(*) FROM profiles WHERE id = ?', world['p']) == [(0,)]
    assert _rows(env, 'SELECT COUNT(*) FROM profile_access WHERE profile_id = ?', world['p']) == [(0,)]
    tomb = _rows(env, 'SELECT id, original_filename, video_file, profile_id, deleted_at IS NOT NULL FROM matches '
                      'WHERE id IN (?, ?) ORDER BY id', world['m1'], world['m2'])
    assert sorted(t[0] for t in tomb) == sorted([world['m1'], world['m2']])
    assert all(t[1:4] == ('', '', None) and t[4] == 1 for t in tomb)
    # deleting again: the profile is gone
    assert _delete(world).status_code == 404
    assert b.get(f"/api/profiles/{world['p']}/delete-preview").status_code == 404


def test_the_deletion_log_has_ids_and_counts_but_no_names(world):
    env = world['env']
    _delete(world)
    rows = _rows(env, 'SELECT account_id, profile_id, matches_deleted, at, done_at FROM deletion_log')
    assert len(rows) == 1
    account_id, profile_id, count, at, done_at = rows[0]
    assert (account_id, profile_id, count) == (world['b_account'].id, world['p'], 2) and at and done_at
    with db.tx(env.db_path) as conn:               # no name anywhere in the database
        dump = '\n'.join(conn.iterdump())
    assert NAME not in dump and 'Tom' not in dump
    assert 'm1.mov' not in dump and 'm2.mov' not in dump        # the uploaded file names went with the rows' scrub


def test_other_accounts_records_keep_their_match_with_the_reference_cleared(world):
    c = world['c']
    before = libathletes.load(webapp.ATHLETES_PATH)['matches'][world['mc']]
    assert before['lower'] == {'athlete_id': world['p']}
    _delete(world)
    store = libathletes.load(webapp.ATHLETES_PATH)
    after = store['matches'][world['mc']]
    assert after['lower'] is None and after['upper'] == {'athlete_id': world['c_profile']} and after['date']
    assert NAME not in json.dumps(store)
    assert c.get(f"/api/matches/{world['mc']}").status_code == 200
    assert world['mc'] in [v['name'] for v in c.get('/api/videos').get_json()]
    assert len(_files_of(world['mc'], world['lib'])) >= 5


def test_a_guardian_can_delete_and_a_coach_cannot(world):
    env = world['env']
    guardian = env.account('guardian@example.test')
    env.grant(world['p'], guardian, 'guardian')
    coach = env.account('coach@example.test')
    env.grant(world['p'], coach, 'coach')
    res = _delete(world, client=env.client(coach))
    assert res.status_code == 403 and res.get_json()['reason'] == 'read_only'
    assert _files_of(world['m1'], world['lib'])
    assert _delete(world, client=env.client(guardian)).status_code == 200
    assert _files_of(world['m1'], world['lib']) == []


def test_another_account_cannot_even_see_the_profile(world):
    assert _delete(world, client=world['c']).status_code == 404
    assert world['c'].get(f"/api/profiles/{world['p']}/delete-preview").status_code == 404
    assert _files_of(world['m1'], world['lib'])


# --------------------------------------------------------------------------------------------- active jobs

@pytest.mark.parametrize('job_id', ['{m}', 'posture_{m}', 'strategy_{m}'])
def test_an_active_job_refuses_the_delete_before_anything_is_written(world, job_id):
    key = job_id.format(m=world['m2'])
    webapp.jobs[key] = {'status': 'running', 'video_name': world['m2'] + '.mov', 'match_stem': world['m2']}
    res = _delete(world)
    assert res.status_code == 409 and res.get_json()['reason'] == 'jobs'
    assert world['m2'] in res.get_json()['matches']
    assert _rows(world['env'], 'SELECT COUNT(*) FROM profiles WHERE id = ? AND deleted_at IS NULL', world['p']) == [(1,)]
    assert _rows(world['env'], 'SELECT COUNT(*) FROM matches WHERE deleted_at IS NOT NULL') == [(0,)]
    assert _rows(world['env'], 'SELECT COUNT(*) FROM deletion_log') == [(0,)]
    assert _files_of(world['m1'], world['lib']) and _files_of(world['m2'], world['lib'])
    webapp.jobs[key]['status'] = 'done'
    assert _delete(world).status_code == 200            # once it ended the delete goes through


def test_a_queued_job_also_refuses(world):
    webapp.jobs[world['m1']] = {'status': 'pending', 'video_name': world['m1'] + '.mov', 'match_stem': world['m1']}
    assert _delete(world).status_code == 409


# ----------------------------------------------------------------------------------------------- the sweeper

def test_the_sweeper_finishes_a_half_done_delete(world):
    env, lib = world['env'], world['lib']
    hooks = webapp._deletion_hooks()
    log_id = deletion.begin(env.db_path, world['b_account'], world['p'], hooks)       # step 1 only, then a "crash"
    assert _files_of(world['m1'], lib) and _files_of(world['m2'], lib)
    assert world['b'].get('/api/profiles').get_json()['profiles'][0]['id'] == world['q']      # already invisible
    assert [v['name'] for v in world['b'].get('/api/videos').get_json()].count(world['m1']) == 0
    assert _rows(env, 'SELECT done_at IS NULL FROM deletion_log WHERE id = ?', log_id) == [(1,)]
    assert deletion.sweep(env.db_path, hooks) == 1
    assert _files_of(world['m1'], lib) == [] and _files_of(world['m2'], lib) == []
    assert world['p'] not in libathletes.load(webapp.ATHLETES_PATH)['athletes']
    assert _rows(env, 'SELECT done_at IS NOT NULL FROM deletion_log WHERE id = ?', log_id) == [(1,)]
    assert _rows(env, 'SELECT COUNT(*) FROM profiles WHERE id = ?', world['p']) == [(0,)]
    assert deletion.sweep(env.db_path, hooks) == 0                                    # nothing left to do


def test_a_failing_step_leaves_the_delete_open_and_the_next_sweep_completes_it(world, monkeypatch):
    env, lib = world['env'], world['lib']
    real = webapp._purge_match
    calls = []

    def flaky(stem):
        calls.append(stem)
        if len(calls) == 2:
            raise OSError('disk went away')
        return real(stem)

    monkeypatch.setattr(webapp, '_purge_match', flaky)
    res = _delete(world)
    assert res.status_code == 200 and res.get_json() == {'ok': True, 'complete': False}
    assert 'disk went away' not in res.get_data(as_text=True)
    assert _rows(env, 'SELECT COUNT(*) FROM deletion_log WHERE done_at IS NULL') == [(1,)]
    assert [v['name'] for v in world['b'].get('/api/videos').get_json()].count(world['m1']) == 0     # invisible anyway
    monkeypatch.setattr(webapp, '_purge_match', real)
    assert deletion.sweep(env.db_path, webapp._deletion_hooks()) == 1
    assert _files_of(world['m1'], lib) == [] and _files_of(world['m2'], lib) == []
    assert _rows(env, 'SELECT COUNT(*) FROM deletion_log WHERE done_at IS NULL') == [(0,)]


def test_a_corrupt_athlete_store_leaves_the_delete_open_and_untouched(world, monkeypatch):
    env = world['env']
    before = webapp.ATHLETES_PATH.read_bytes()

    def corrupt(path):
        raise libathletes.StoreCorrupt('damaged')      # the store went bad after the name check

    monkeypatch.setattr(libathletes, 'load_for_update', corrupt)
    res = _delete(world)
    assert res.status_code == 200 and res.get_json()['complete'] is False
    assert webapp.ATHLETES_PATH.read_bytes() == before                 # never replaced by an empty store
    assert _rows(env, 'SELECT COUNT(*) FROM deletion_log WHERE done_at IS NULL') == [(1,)]


def test_the_startup_sweep_runs_and_never_raises(world, monkeypatch, capsys):
    hooks = webapp._deletion_hooks()
    deletion.begin(world['env'].db_path, world['b_account'], world['p'], hooks)
    webapp._sweep_deletions_at_startup()
    assert 'finished 1 interrupted delete' in capsys.readouterr().out
    monkeypatch.setattr(webapp, 'AUTH_DB_PATH', world['env'].db_path.parent / 'missing' / 'x.db')
    webapp._sweep_deletions_at_startup()            # an unreadable database is reported, not raised


# ------------------------------------------------------------------------------------ the owner's live data

def test_the_legacy_owners_profile_delete_only_removes_matches_assigned_to_it(auth_env, lib):
    videos, outputs, templates = lib
    owner = auth_env.client(auth_env.owner)
    athlete = _profile(owner, 'Owner Athlete', 1980)
    other = _profile(owner, 'Owner Other', 1981)
    for stem in ('lg_assigned', 'lg_loose', 'lg_other'):
        (videos / f'{stem}.mp4').write_bytes(b'v')
        _decorate(stem, lib)
        auth_env.add_match(auth_env.owner, stem, legacy=True)
    (videos / 'cli_run.mp4').write_bytes(b'v')                 # no row at all: the fallback's, never a profile's
    _decorate('cli_run', lib)
    assert owner.put('/api/matches/lg_assigned/profile', json={'profile_id': athlete}).status_code == 200
    assert owner.put('/api/matches/lg_other/profile', json={'profile_id': other}).status_code == 200
    assert owner.post(f'/api/profiles/{athlete}/delete', json={'confirm': 'wrong'}).status_code == 400
    assert _files_of('lg_assigned', lib)
    res = owner.post(f'/api/profiles/{athlete}/delete', json={'confirm': 'Owner Athlete'})
    assert res.status_code == 200 and res.get_json()['complete'] is True
    assert _files_of('lg_assigned', lib) == []
    for stem in ('lg_loose', 'lg_other', 'cli_run'):
        assert len(_files_of(stem, lib)) >= 5, stem
    assert _rows(auth_env, 'SELECT id FROM matches WHERE id LIKE ? ORDER BY id', 'lg_%') == [('lg_loose',), ('lg_other',)]
    assert sorted(v['name'] for v in owner.get('/api/videos').get_json()) == ['cli_run', 'lg_loose', 'lg_other']
    assert [p['id'] for p in owner.get('/api/profiles').get_json()['profiles']] == [other]


def test_an_upload_deleted_with_its_profile_still_counts_against_the_free_quota(auth_env, lib):
    free = auth_env.account('free@example.test')                     # plan free: 2 uploads a month
    f = auth_env.client(free)
    p = _profile(f, 'Free Person', 1990)
    assert _upload(f, 'a.mov', p).status_code == 200
    assert _upload(f, 'b.mov', p).status_code == 200
    assert _upload(f, 'c.mov', p).status_code == 403
    assert f.post(f'/api/profiles/{p}/delete', json={'confirm': 'Free Person'}).status_code == 200
    again = _upload(f, 'd.mov')
    assert again.status_code == 403 and again.get_json()['reason'] == 'quota'


def test_the_athlete_erase_clears_every_reference_but_keeps_the_matches():
    store = libathletes.empty()
    store, a = libathletes.add_athlete(store, 'Gone Person')
    store, b = libathletes.add_athlete(store, 'Stays Person')
    store['matches']['one'] = {'date': '2026-12-01', 'upper': {'athlete_id': a}, 'lower': {'athlete_id': b}}
    store['matches']['two'] = {'date': '2026-12-02', 'format': 'doubles',
                               'players': {'P1': {'athlete_id': a}, 'P2': {'name': 'Free'}}, 'upper': None}
    out, cleared = libathletes.erase_athlete(store, a)
    assert cleared == 2 and a not in out['athletes'] and b in out['athletes']
    assert out['matches']['one']['upper'] is None and out['matches']['one']['lower'] == {'athlete_id': b}
    assert out['matches']['two']['players']['P1'] is None and out['matches']['two']['players']['P2'] == {'name': 'Free'}
    assert 'Gone Person' not in json.dumps(out)
    assert libathletes.erase_athlete(store, 'nobody')[1] == 0


def test_schema_v5_adds_done_at_to_the_deletion_log_once(tmp_path):
    path = tmp_path / 'data' / 'kestrel.db'
    db.ensure_schema(path)
    with db.tx(path) as conn:                      # a version-4 database: no done_at column yet
        conn.execute('ALTER TABLE deletion_log DROP COLUMN done_at')
        conn.execute("INSERT INTO deletion_log(account_id, profile_id, matches_deleted, at) VALUES ('a', 'p', 1, 't')")
        conn.execute('UPDATE schema_meta SET version = 4')
    db.ensure_schema(path)
    db.ensure_schema(path)
    with db.tx(path) as conn:
        columns = [r['name'] for r in conn.execute('PRAGMA table_info(deletion_log)')]
        assert columns.count('done_at') == 1
        assert conn.execute('SELECT MAX(version) FROM schema_meta').fetchone()[0] == db.SCHEMA_VERSION == 5
        assert conn.execute('SELECT done_at FROM deletion_log').fetchone()[0] == 't'   # a pre-v5 row is history, not pending work


# ----------------------------------------------------------------------- review fixes: never "complete" falsely

def _legacy_match(auth_env, pid, stem, video_name=None):
    with db.tx(auth_env.db_path) as conn:
        conn.execute("INSERT INTO matches(id, uploaded_by, profile_id, original_filename, video_file, legacy, "
                     "created_at) VALUES (?, ?, ?, ?, ?, 1, 't')",
                     (stem, auth_env.owner.id, pid, video_name or stem + '.mp4', video_name or stem + '.mp4'))


def test_an_unsafe_match_id_refuses_the_delete_before_anything_is_written(auth_env, lib):
    videos, outputs, templates = lib
    owner = auth_env.client(auth_env.owner)
    pid = _profile(owner, 'Owner Self')
    (videos / 'final..match.mp4').write_bytes(b'v')
    _legacy_match(auth_env, pid, 'final..match')
    res = owner.post(f'/api/profiles/{pid}/delete', json={'confirm': 'Owner Self'})
    assert res.status_code == 409 and res.get_json()['reason'] == 'unsafe'
    assert (videos / 'final..match.mp4').exists()
    assert _rows(auth_env, 'SELECT COUNT(*) FROM profiles WHERE id = ? AND deleted_at IS NULL', pid) == [(1,)]
    assert _rows(auth_env, 'SELECT COUNT(*) FROM deletion_log') == [(0,)]
    assert _rows(auth_env, "SELECT COUNT(*) FROM matches WHERE id = 'final..match' AND deleted_at IS NULL") == [(1,)]


def test_finish_never_skips_an_unsafe_stem_it_finds_later(auth_env, lib):
    owner = auth_env.client(auth_env.owner)
    pid = _profile(owner, 'Owner Self')
    hooks = webapp._deletion_hooks()
    log_id = deletion.begin(auth_env.db_path, auth_env.owner, pid, hooks)
    _legacy_match(auth_env, pid, 'bad..stem')                    # appeared after begin (e.g. by hand)
    assert deletion.finish(auth_env.db_path, log_id, pid, hooks) is False
    assert _rows(auth_env, 'SELECT done_at IS NULL FROM deletion_log WHERE id = ?', log_id) == [(1,)]


def test_the_delete_finds_files_whatever_their_case(auth_env, lib):
    videos, outputs, templates = lib
    owner = auth_env.client(auth_env.owner)
    pid = _profile(owner, 'Owner Self')
    (videos / 'DJI_0001.MP4').write_bytes(b'v')
    (templates / '_auto_DJI_0001.PNG').write_bytes(b'p')
    (outputs / 'DJI_0001').mkdir()
    (outputs / 'DJI_0001' / 'strokes.json').write_text('{}', encoding='utf-8')
    _legacy_match(auth_env, pid, 'dji_0001', 'x')
    res = owner.post(f'/api/profiles/{pid}/delete', json={'confirm': 'Owner Self'})
    assert res.get_json() == {'ok': True, 'complete': True}
    assert list(videos.iterdir()) == [] and list(templates.iterdir()) == [] and list(outputs.iterdir()) == []


def test_a_file_that_cannot_be_removed_leaves_the_log_open_and_the_row_reachable(world, monkeypatch):
    env, lib = world['env'], world['lib']
    real = webapp._remove_scope_files
    monkeypatch.setattr(webapp, '_remove_scope_files', lambda *a, **k: 0)        # removes nothing
    res = _delete(world)
    assert res.get_json() == {'ok': True, 'complete': False}
    assert _rows(env, 'SELECT COUNT(*) FROM deletion_log WHERE done_at IS NULL') == [(1,)]
    assert _files_of(world['m1'], lib)
    monkeypatch.setattr(webapp, '_remove_scope_files', real)
    assert deletion.sweep(env.db_path, webapp._deletion_hooks()) == 1
    assert _files_of(world['m1'], lib) == [] and _files_of(world['m2'], lib) == []


def test_a_corrupt_tag_store_leaves_the_delete_open_and_keeps_the_match_row(world):
    env = world['env']
    raw = webapp.TAGS_PATH.read_text(encoding='utf-8')
    webapp.TAGS_PATH.write_text(raw + '{', encoding='utf-8')
    res = _delete(world)
    assert res.get_json() == {'ok': True, 'complete': False}
    assert _rows(env, 'SELECT COUNT(*) FROM deletion_log WHERE done_at IS NULL') == [(1,)]
    # the profile link survives, so a retry still reaches this match's traces
    assert _rows(env, 'SELECT COUNT(*) FROM matches WHERE id = ? AND profile_id = ?', world['m1'], world['p']) == [(1,)]
    webapp.TAGS_PATH.write_text(raw, encoding='utf-8')
    assert deletion.sweep(env.db_path, webapp._deletion_hooks()) == 1
    assert world['m1'] not in webapp.TAGS_PATH.read_text(encoding='utf-8')


def test_the_old_delete_route_still_tolerates_a_corrupt_tag_store(world):
    webapp.TAGS_PATH.write_text('{', encoding='utf-8')
    res = world['b'].post(f"/api/delete/{world['m3']}", json={'scope': 'all'})
    assert res.status_code == 200


def test_a_relabel_job_owning_the_stem_refuses_the_delete(world, monkeypatch):
    monkeypatch.setattr(webapp, '_relabel_job_stems', {world['m1']})
    monkeypatch.setattr(webapp, '_relabel_job_active', lambda: True)
    res = _delete(world)
    assert res.status_code == 409 and res.get_json()['reason'] == 'jobs'
    assert _rows(world['env'], 'SELECT COUNT(*) FROM deletion_log') == [(0,)]


def test_a_job_that_appears_after_begin_leaves_the_log_open(world):
    env, lib = world['env'], world['lib']
    hooks = webapp._deletion_hooks()
    log_id = deletion.begin(env.db_path, world['b_account'], world['p'], hooks)
    webapp.jobs[world['m1']] = {'status': 'running', 'video_name': world['m1'] + '.mov'}
    try:
        assert deletion.finish(env.db_path, log_id, world['p'], hooks) is False
        assert _files_of(world['m1'], lib)                                  # nothing was touched
        assert _rows(env, 'SELECT done_at IS NULL FROM deletion_log WHERE id = ?', log_id) == [(1,)]
    finally:
        webapp.jobs.pop(world['m1'], None)
    assert deletion.sweep(env.db_path, hooks) == 1


def test_the_sweeper_never_deletes_a_live_profile(world):
    env, lib = world['env'], world['lib']
    with db.tx(env.db_path) as conn:        # a stale open row (a restored database, a hand edit)
        conn.execute("INSERT INTO deletion_log(account_id, profile_id, matches_deleted, at) "
                     "VALUES ('x', ?, 0, 't')", (world['p'],))
    webapp._sweep_deletions_at_startup()
    assert _rows(env, 'SELECT COUNT(*) FROM profiles WHERE id = ?', world['p']) == [(1,)]
    assert _rows(env, 'SELECT COUNT(*) FROM matches WHERE id = ? AND deleted_at IS NULL', world['m1']) == [(1,)]
    assert _files_of(world['m1'], lib)
    assert world['p'] in libathletes.load(webapp.ATHLETES_PATH)['athletes']


def test_a_v4_database_with_data_upgrades_to_v5_unchanged(tmp_path):
    """A version-4 database (the PR 2 schema) with accounts, profiles, grants and legacy matches."""
    import sqlite3
    path = tmp_path / 'data' / 'kestrel.db'
    db.ensure_schema(path)
    conn = sqlite3.connect(path)
    conn.execute('ALTER TABLE deletion_log DROP COLUMN done_at')
    conn.execute("UPDATE schema_meta SET version = 4")
    conn.execute("INSERT INTO accounts(id,email,plan,is_admin,is_legacy_owner,created_at) "
                 "VALUES('acc_owner','o@x.test','paid',1,1,'t')")
    for i in range(5):
        conn.execute("INSERT INTO profiles(id,country,guardian_managed,created_by,created_at) "
                     "VALUES(?, 'AU', 0, 'acc_owner','t')", (f'a_{i:08x}',))
        conn.execute("INSERT INTO profile_access(profile_id,account_id,relation,granted_by,granted_at) "
                     "VALUES(?, 'acc_owner','owner','acc_owner','t')", (f'a_{i:08x}',))
    for i in range(31):
        conn.execute("INSERT INTO matches(id,uploaded_by,profile_id,original_filename,video_file,legacy,created_at) "
                     "VALUES(?, 'acc_owner', NULL, ?, ?, 1, 't')", (f'DJI_{i:04d}_D', f'D{i}.MP4', f'D{i}.MP4'))
    conn.commit()

    def dump(c):
        out = {}
        for (t,) in c.execute("select name from sqlite_master where type='table' and name != 'schema_meta' "
                              "order by name"):
            out[t] = sorted(c.execute(f'select * from {t}').fetchall(), key=repr)
        return out

    before = dump(conn)
    conn.close()
    db.ensure_schema(path)
    db.ensure_schema(path)
    conn = sqlite3.connect(path)
    after = dump(conn)
    assert conn.execute('select max(version) from schema_meta').fetchone()[0] == 5
    assert before == after
    cols = [r[1] for r in conn.execute('pragma table_info(deletion_log)')]
    assert 'done_at' in cols
    conn.close()
    hooks = deletion.Hooks(purge_match=lambda s: None, forget_athlete=lambda p: None, stats=lambda s: (0, 0),
                           active=lambda s: False)
    assert deletion.sweep(path, hooks) == 0


def test_the_preview_reports_blocked_matches(auth_env, lib):
    owner = auth_env.client(auth_env.owner)
    pid = _profile(owner, 'Owner Self')
    _legacy_match(auth_env, pid, 'bad..stem')
    body = owner.get(f'/api/profiles/{pid}/delete-preview').get_json()
    assert body['blocked'] == 1 and body['matches'] == 1

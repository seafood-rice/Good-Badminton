"""The accounts database: schema, pragmas and the unique indexes the access rules rely on."""
import sqlite3

import pytest

from badminton_analysis.auth import accounts, db

TABLES = {'accounts', 'login_tokens', 'sessions', 'profiles', 'profile_access', 'matches', 'consents',
          'features', 'deletion_log', 'schema_meta'}


def _tables(path):
    with db.tx(path) as conn:
        return {r['name'] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_schema_has_every_table_and_is_idempotent(tmp_path):
    path = tmp_path / 'kestrel.db'
    db.ensure_schema(path)
    db.ensure_schema(path)
    assert TABLES <= _tables(path)
    with db.tx(path) as conn:
        assert [r['version'] for r in conn.execute('SELECT version FROM schema_meta')] == [db.SCHEMA_VERSION]
        assert conn.execute("SELECT paid_only FROM features WHERE key = 'strategy_report'").fetchone()[0] == 1


def test_connection_pragmas(tmp_path):
    path = tmp_path / 'kestrel.db'
    db.ensure_schema(path)
    conn = db.connect(path)
    try:
        assert conn.execute('PRAGMA journal_mode').fetchone()[0] == 'delete'
        assert conn.execute('PRAGMA busy_timeout').fetchone()[0] == 5000
    finally:
        conn.close()


def test_only_one_legacy_owner(tmp_path):
    path = tmp_path / 'kestrel.db'
    db.ensure_schema(path)
    accounts.create_account(path, 'a@example.test', is_legacy_owner=True)
    with pytest.raises(sqlite3.IntegrityError):
        accounts.create_account(path, 'b@example.test', is_legacy_owner=True)


def test_one_active_grant_per_profile_and_account(tmp_path):
    path = tmp_path / 'kestrel.db'
    db.ensure_schema(path)
    insert = "INSERT INTO profile_access(profile_id, account_id, relation, revoked_at) VALUES ('p', 'a', 'coach', ?)"
    with db.tx(path) as conn:
        conn.execute(insert, ('2026-01-01',))        # a revoked grant does not block a new one
        conn.execute(insert, (None,))
    with pytest.raises(sqlite3.IntegrityError):
        with db.tx(path) as conn:
            conn.execute(insert, (None,))


def test_newer_schema_is_refused(tmp_path):
    path = tmp_path / 'kestrel.db'
    db.ensure_schema(path)
    with db.tx(path) as conn:
        conn.execute('UPDATE schema_meta SET version = 99')
    with pytest.raises(db.SchemaTooNew):
        db.ensure_schema(path)


def test_ensure_ready_recreates_a_removed_file(tmp_path):
    path = tmp_path / 'kestrel.db'
    db.ensure_ready(path)
    path.unlink()
    db.ensure_ready(path)
    assert path.exists() and TABLES <= _tables(path)


def test_importing_app_does_not_need_the_state_root(tmp_path):
    """The schema is lazy: with a state root that does not exist, `import app` still works and
    creates nothing (a fresh interpreter, because the test suite has already imported app)."""
    import os
    import subprocess
    import sys
    missing = tmp_path / 'not-mounted'
    env = dict(os.environ, GB_STATE_DIR=str(missing), PYTHONUTF8='1')
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    done = subprocess.run([sys.executable, '-B', '-c', 'import app; print(app.AUTH_DB_PATH)'], cwd=root, env=env,
                          capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-500:]
    assert done.stdout.strip().splitlines()[-1] == str(missing / 'data' / 'kestrel.db')
    assert not missing.exists()

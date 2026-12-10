"""The accounts database: one stdlib ``sqlite3`` file, ``<state root>/data/kestrel.db``.

A connection per call, ``busy_timeout`` 5000 and ``journal_mode=DELETE`` (not WAL: the container
reaches the NAS LUN through a Docker Desktop bind mount, where WAL's shared-memory file is
unreliable). ``schema_meta(version)`` drives forward-only migrations. Every table of the design
(spec section 4) is created now; profiles, matches, consents and features are used from PR 2.
"""
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from . import proposals

SCHEMA_VERSION = 5

_SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS accounts(
  id TEXT PRIMARY KEY,
  email TEXT NOT NULL UNIQUE COLLATE NOCASE,
  country TEXT NOT NULL DEFAULT 'AU',
  locale TEXT NOT NULL DEFAULT 'en',
  data_region TEXT NOT NULL DEFAULT 'au',
  plan TEXT NOT NULL DEFAULT 'free' CHECK(plan IN ('free','paid')),
  is_admin INTEGER NOT NULL DEFAULT 0,
  is_legacy_owner INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  deleted_at TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS one_legacy_owner ON accounts(is_legacy_owner) WHERE is_legacy_owner = 1;
CREATE TABLE IF NOT EXISTS login_tokens(
  token_hash TEXT PRIMARY KEY,
  account_id TEXT NOT NULL,
  created_at REAL NOT NULL,
  expires_at REAL NOT NULL,
  used_at REAL,
  requester_ip TEXT);
CREATE INDEX IF NOT EXISTS login_tokens_account ON login_tokens(account_id, created_at);
CREATE INDEX IF NOT EXISTS login_tokens_ip ON login_tokens(requester_ip, created_at);
CREATE TABLE IF NOT EXISTS sessions(
  token_hash TEXT PRIMARY KEY,
  account_id TEXT NOT NULL,
  created_at REAL NOT NULL,
  expires_at REAL NOT NULL,
  last_seen REAL NOT NULL);
CREATE INDEX IF NOT EXISTS sessions_account ON sessions(account_id);
CREATE TABLE IF NOT EXISTS profiles(
  id TEXT PRIMARY KEY,
  birth_year INTEGER,
  country TEXT NOT NULL,
  guardian_managed INTEGER NOT NULL,
  created_by TEXT NOT NULL,
  created_at TEXT,
  deleted_at TEXT);
CREATE TABLE IF NOT EXISTS profile_access(
  id INTEGER PRIMARY KEY,
  profile_id TEXT NOT NULL,
  account_id TEXT NOT NULL,
  relation TEXT NOT NULL CHECK(relation IN ('owner','guardian','coach')),
  granted_by TEXT,
  granted_at TEXT,
  revoked_at TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS active_grant ON profile_access(profile_id, account_id) WHERE revoked_at IS NULL;
CREATE TABLE IF NOT EXISTS matches(
  id TEXT PRIMARY KEY,
  uploaded_by TEXT NOT NULL,
  profile_id TEXT,
  original_filename TEXT NOT NULL,
  video_file TEXT NOT NULL,
  legacy INTEGER NOT NULL DEFAULT 0,
  created_at TEXT,
  deleted_at TEXT);
CREATE TABLE IF NOT EXISTS consents(
  id INTEGER PRIMARY KEY,
  account_id TEXT NOT NULL,
  profile_id TEXT,
  kind TEXT NOT NULL CHECK(kind IN ('terms','guardian')),
  version TEXT NOT NULL,
  given_at TEXT,
  withdrawn_at TEXT);
CREATE TABLE IF NOT EXISTS features(
  key TEXT PRIMARY KEY,
  paid_only INTEGER NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS deletion_log(
  id INTEGER PRIMARY KEY,
  account_id TEXT,
  profile_id TEXT,
  matches_deleted INTEGER,
  at TEXT);
CREATE TABLE IF NOT EXISTS schema_meta(version INTEGER NOT NULL);
"""

# v2: every well-formed sign-in link request per address, whether or not the email has an account, so the
# per-address limit says nothing about which emails exist.
_SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS link_requests(ip TEXT NOT NULL, at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS link_requests_ip ON link_requests(ip, at);
"""

# v3 (PR 2, multi-tenant): the strategy report becomes a paid-only feature (proposals.PAID_ONLY_FEATURES), so the
# legacy owner's account moves from the default 'free' to 'paid' and keeps its reports. Runs once per database
# (the version is bumped); the owner can still be set back with ``cli set-plan``.
_V3_OWNER_PLAN = "UPDATE accounts SET plan = 'paid' WHERE is_legacy_owner = 1 AND plan = 'free'"

# v4 (PR 2 review): a match id is unique ignoring case. The ids are folder names, and Windows folders ignore case
# while the row key above did not, so ``M_ABC`` and ``m_abc`` could be two rows for one folder. The step first
# looks for rows that already collide and refuses to run (SchemaConflict) rather than guess which one to drop.
_V4_MATCH_ID_NOCASE = "CREATE UNIQUE INDEX IF NOT EXISTS matches_id_nocase ON matches(id COLLATE NOCASE)"
_V4_COLLISIONS = ("SELECT lower(id) AS k, group_concat(id, ', ') AS ids FROM matches "
                  "GROUP BY lower(id) HAVING COUNT(*) > 1")

# v5 (PR 3, delete my data): a deletion_log row is written when a delete starts and gets ``done_at`` when its files
# and rows are gone, so the start-up sweeper can find (and finish) a delete that was interrupted. The row holds ids
# and counts only, never a name.
_V5_DELETION_DONE = "ALTER TABLE deletion_log ADD COLUMN done_at TEXT"

# Seeded by the schema (proposal): the paid-only features of the pilot.
_SEED_FEATURES = tuple((key, 1, 1) for key in proposals.PAID_ONLY_FEATURES)

_ready = set()
_ready_lock = threading.Lock()


class SchemaTooNew(RuntimeError):
    """The database was written by a newer Kestrel than this one."""


class SchemaConflict(RuntimeError):
    """An upgrade step found rows it cannot reconcile on its own (listed in the message); nothing was changed."""


def connect(path):
    """A new connection to ``path`` (the caller closes it; ``tx`` does both)."""
    conn = sqlite3.connect(str(path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA busy_timeout = 5000')
    conn.execute('PRAGMA journal_mode = DELETE')
    return conn


@contextmanager
def tx(path, immediate=False):
    """One connection and one transaction: commit on success, roll back on error, always close.

    ``immediate=True`` takes the write lock up front, for check-then-write sequences."""
    conn = connect(path)
    try:
        if immediate:
            conn.execute('BEGIN IMMEDIATE')
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def ensure_schema(path):
    """Create or upgrade the schema at ``path``. Idempotent; creates ``data/`` (one level) if absent."""
    path = Path(path)
    path.parent.mkdir(exist_ok=True)
    conn = connect(path)
    try:
        conn.executescript(_SCHEMA_V1)
        row = conn.execute('SELECT MAX(version) AS v FROM schema_meta').fetchone()
        current = row['v'] if row and row['v'] is not None else None
        if current is None:
            conn.execute('INSERT INTO schema_meta(version) VALUES (1)')
        elif current > SCHEMA_VERSION:
            raise SchemaTooNew(f'{path} is schema version {current}; this Kestrel knows {SCHEMA_VERSION}')
        # Forward-only steps, each bumping schema_meta.
        if current is None or current < 2:
            conn.executescript(_SCHEMA_V2)
            conn.execute('UPDATE schema_meta SET version = 2')
        if current is None or current < 3:
            conn.execute(_V3_OWNER_PLAN)
            conn.execute('UPDATE schema_meta SET version = 3')
        if current is None or current < 4:
            clash = conn.execute(_V4_COLLISIONS).fetchall()
            if clash:
                conn.commit()
                listed = '; '.join(row['ids'] for row in clash)
                raise SchemaConflict(f'{path}: match ids that differ only by case ({listed}); '
                                     'remove or rename the duplicate rows by hand, then start again')
            conn.execute(_V4_MATCH_ID_NOCASE)
            conn.execute('UPDATE schema_meta SET version = 4')
        if current is None or current < 5:
            columns = {row['name'] for row in conn.execute('PRAGMA table_info(deletion_log)')}
            if 'done_at' not in columns:
                conn.execute(_V5_DELETION_DONE)
            # rows written before this version are history, not pending work: only a row opened by this
            # version's `begin` may be finished by the sweeper
            conn.execute('UPDATE deletion_log SET done_at = at WHERE done_at IS NULL')
            conn.execute('UPDATE schema_meta SET version = 5')
        conn.executemany('INSERT OR IGNORE INTO features(key, paid_only, enabled) VALUES (?, ?, ?)',
                         _SEED_FEATURES)
        conn.commit()
    finally:
        conn.close()


def ensure_ready(path):
    """``ensure_schema`` once per path per process (and again if the file was removed).

    Called lazily on first use so ``import app`` never needs the state root to exist."""
    path = Path(path)
    key = str(path)
    if key in _ready and path.exists():
        return
    with _ready_lock:
        if key in _ready and path.exists():
            return
        ensure_schema(path)
        _ready.add(key)

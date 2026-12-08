"""The ``matches`` table: ids for new uploads, rows, the free-plan quota (spec 3).

A new upload's id is ``m_`` + 12 hex digits; it is the folder name under outputs/, the video stem and the
job, label and tag key, exactly like the stem of a legacy video. The client's file name is kept only as
``original_filename`` for display and never reaches a path.
"""
import re
import secrets
from datetime import datetime, timezone

from . import db, proposals

ID_RE = re.compile(r'^m_[0-9a-f]{12}$')


class QuotaExceeded(Exception):
    """The free plan's uploads for this month are used up."""


class IdUnavailable(Exception):
    """No unused id was found (practically unreachable: 48 random bits and a retry loop)."""


def _now():
    return datetime.now(timezone.utc)


def _iso(when):
    return when.strftime('%Y-%m-%dT%H:%M:%SZ')


def month_start_iso(now=None):
    """The first instant of the current calendar month, UTC, as the ISO strings of ``created_at``."""
    now = now or _now()
    return _iso(now.replace(day=1, hour=0, minute=0, second=0, microsecond=0))


def uploads_this_month(conn, account_id, now=None):
    """New uploads (not legacy, deleted ones included so deleting never refunds) since the month began."""
    return conn.execute('SELECT COUNT(*) FROM matches WHERE uploaded_by = ? AND legacy = 0 AND created_at >= ?',
                        (account_id, month_start_iso(now))).fetchone()[0]


def quota_left(path, account, now=None):
    """Uploads still allowed this month: None for no limit (a paid plan), else a number >= 0."""
    if account.plan != 'free':
        return None
    with db.tx(path) as conn:
        used = uploads_this_month(conn, account.id, now)
    return max(0, proposals.FREE_UPLOADS_PER_MONTH - used)


def candidate_id():
    return 'm_' + secrets.token_hex(6)


def _taken_on_disk(candidate, dirs):
    lowered = candidate.lower()
    for folder in dirs:
        try:
            for entry in folder.iterdir():
                name = entry.name.lower()
                if name == lowered or name.startswith(lowered + '.'):
                    return True
        except OSError:
            continue
    return False


def new_match_id(path, disk_dirs=()):
    """An id unused (case-insensitively) in ``matches`` and as a name or stem in ``disk_dirs``
    (the videos and outputs folders)."""
    for _ in range(50):
        candidate = candidate_id()
        with db.tx(path) as conn:
            used = conn.execute('SELECT 1 FROM matches WHERE id = ? COLLATE NOCASE', (candidate,)).fetchone()
        if used is None and not _taken_on_disk(candidate, disk_dirs):
            return candidate
    raise IdUnavailable()


def insert_upload(path, account, match_id, original_filename, video_file, profile_id=None):
    """Insert the row of a new upload, re-checking the free quota in the same transaction.

    Raises ``QuotaExceeded`` (nothing written) or ``sqlite3.IntegrityError`` for an id already in use."""
    with db.tx(path, immediate=True) as conn:
        if account.plan == 'free' and uploads_this_month(conn, account.id) >= proposals.FREE_UPLOADS_PER_MONTH:
            raise QuotaExceeded()
        conn.execute(
            'INSERT INTO matches(id, uploaded_by, profile_id, original_filename, video_file, legacy, created_at) '
            'VALUES (?, ?, ?, ?, ?, 0, ?)',
            (match_id, account.id, profile_id, original_filename, video_file, _iso(_now())))


def remove_row(path, match_id):
    """Undo ``insert_upload`` when the file could not be put in place."""
    with db.tx(path) as conn:
        conn.execute('DELETE FROM matches WHERE id = ?', (match_id,))


def rows_by_id(path):
    """``{lower-case id: row dict}`` of the live matches (display name, profile, legacy flag, uploader)."""
    with db.tx(path) as conn:
        rows = conn.execute('SELECT id, uploaded_by, profile_id, original_filename, video_file, legacy '
                            'FROM matches WHERE deleted_at IS NULL').fetchall()
    return {row['id'].lower(): dict(row) for row in rows}


def set_profile(path, match_id, profile_id):
    """Assign a live match to a profile (None clears it); False when there is no such registered match."""
    with db.tx(path) as conn:
        return conn.execute('UPDATE matches SET profile_id = ? WHERE id = ? COLLATE NOCASE AND deleted_at IS NULL',
                            (profile_id, match_id)).rowcount > 0


def mark_deleted(path, match_id):
    """A deleted match: a legacy row is dropped (a later CLI run may reuse the stem), an upload's row is
    soft-deleted and stays, so the free plan's monthly count does not go back down."""
    with db.tx(path) as conn:
        conn.execute('DELETE FROM matches WHERE id = ? COLLATE NOCASE AND legacy = 1', (match_id,))
        conn.execute('UPDATE matches SET deleted_at = ? WHERE id = ? COLLATE NOCASE AND legacy = 0 '
                     'AND deleted_at IS NULL', (_iso(_now()), match_id))


def uploader_id(path, match_id):
    """The account id that uploaded a registered live match, else None."""
    with db.tx(path) as conn:
        row = conn.execute('SELECT uploaded_by FROM matches WHERE id = ? COLLATE NOCASE AND deleted_at IS NULL',
                           (match_id,)).fetchone()
    return row['uploaded_by'] if row is not None else None


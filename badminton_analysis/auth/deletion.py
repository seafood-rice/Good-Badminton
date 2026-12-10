"""Delete my data (spec 9): remove a profile, its matches and everything stored about them.

Order, which is what keeps a failure safe:
1. ``begin``: ONE transaction soft-deletes the profile and its matches, revokes the grants and writes a
   ``deletion_log`` row (ids and counts only, never a name). From then on everything is invisible to everyone
   (access.py: a deleted row is nothing), so a half-finished delete fails closed. A running or queued job on any
   of the matches refuses the delete first (``JobsActive``) and nothing is written.
2. ``finish``: per match the files and traces go (``hooks.purge_match``: outputs folder, video, template image,
   labels, tags entry, match record), then the athlete leaves ``athletes.json`` with every reference to it in other
   matches cleared (those matches stay), then the rows are removed and the log row gets ``done_at``.
   Any step that fails leaves the log row open.
3. ``sweep`` (at start-up) finishes every open log row, so an interrupted delete completes on the next start.

Only matches whose ``profile_id`` is the profile are touched: a legacy match with no profile (the owner's
library before profiles) is never reached from here.

A deleted upload keeps a scrubbed tombstone row (id, uploader and the two timestamps; the file name, the video
name and the profile link are cleared) so the free plan's monthly upload count does not go back down and the id is
not reused (PR 2's quota rule; a deviation from "hard-delete the rows" in spec 9, listed in the plan). A legacy row
has no quota meaning and is removed.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from . import db


class JobsActive(Exception):
    """An analysis job is queued or running on one of the matches; ``stems`` names them."""

    def __init__(self, stems):
        super().__init__(', '.join(stems))
        self.stems = list(stems)


class UnsafeStem(Exception):
    """A match of the profile has an id that is not one plain path segment, so its files cannot be addressed
    safely; nothing is written (``stems`` names them). The delete is refused rather than half done."""

    def __init__(self, stems):
        super().__init__(', '.join(stems))
        self.stems = list(stems)


@dataclass(frozen=True)
class Hooks:
    """What the app supplies (this module never imports ``app``): ``purge_match(stem)`` removes a match's files
    and traces, ``forget_athlete(profile_id)`` removes the athlete from ``athletes.json`` and clears references to
    it, ``stats(stem)`` -> ``(files, size_mb)``, ``active(stem)`` -> True while a job is queued or running."""
    purge_match: Callable
    forget_athlete: Callable
    stats: Callable
    active: Callable


def _now_iso():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _safe(stem):
    """A stem that is one plain path segment (ids come from our own rows, but a file path is built from them)."""
    return (isinstance(stem, str) and stem and stem == stem.strip() and '/' not in stem and '\\' not in stem
            and '..' not in stem and ':' not in stem)


def _stems(conn, profile_id, live_only):
    sql = 'SELECT id FROM matches WHERE profile_id = ? COLLATE NOCASE'
    if live_only:
        sql += ' AND deleted_at IS NULL'
    return [row['id'] for row in conn.execute(sql + ' ORDER BY id', (profile_id,))]


def profile_stems(path, profile_id):
    """The live match ids assigned to the profile (what a delete removes)."""
    with db.tx(path) as conn:
        return _stems(conn, profile_id, live_only=True)


def preview(path, profile_id, hooks):
    """``{'matches': n, 'files': f, 'size_mb': s}`` for what a delete would remove."""
    with db.tx(path) as conn:
        stems = _stems(conn, profile_id, live_only=True)
    files, size, blocked = 0, 0.0, 0
    for stem in stems:
        if _safe(stem):
            f, s = hooks.stats(stem)
            files += f
            size += s
        else:
            blocked += 1
    return {'matches': len(stems), 'files': files, 'size_mb': round(size, 1), 'blocked': blocked}


def begin(path, account, profile_id, hooks):
    """Step 1. Returns the ``deletion_log`` id. Raises ``UnsafeStem`` or ``JobsActive`` (nothing written) or
    ``LookupError`` when the profile is not live."""
    with db.tx(path) as conn:
        stems = _stems(conn, profile_id, live_only=True)
    unsafe = [stem for stem in stems if not _safe(stem)]
    if unsafe:
        raise UnsafeStem(unsafe)
    busy = [stem for stem in stems if _safe(stem) and hooks.active(stem)]
    if busy:
        raise JobsActive(busy)
    now = _now_iso()
    with db.tx(path, immediate=True) as conn:
        done = conn.execute('UPDATE profiles SET deleted_at = ? WHERE id = ? AND deleted_at IS NULL',
                            (now, profile_id)).rowcount
        if not done:
            raise LookupError(profile_id)
        count = conn.execute('UPDATE matches SET deleted_at = ? WHERE profile_id = ? COLLATE NOCASE '
                             'AND deleted_at IS NULL', (now, profile_id)).rowcount
        conn.execute('UPDATE profile_access SET revoked_at = ? WHERE profile_id = ? AND revoked_at IS NULL',
                     (now, profile_id))
        cursor = conn.execute('INSERT INTO deletion_log(account_id, profile_id, matches_deleted, at) '
                              'VALUES (?, ?, ?, ?)', (account.id, profile_id, count, now))
        return cursor.lastrowid


def finish(path, log_id, profile_id, hooks):
    """Steps 2 and 3 of the module docstring. True when everything is gone and the log row is closed, False
    when a step failed (printed without names; the sweeper retries)."""
    with db.tx(path) as conn:
        profile = conn.execute('SELECT deleted_at FROM profiles WHERE id = ?', (profile_id,)).fetchone()
        rows = conn.execute('SELECT id, legacy FROM matches WHERE profile_id = ? COLLATE NOCASE ORDER BY id',
                            (profile_id,)).fetchall()
    if profile is not None and profile['deleted_at'] is None:
        # An open log row for a profile that is alive (a stale row, a restored database): nothing was deleted
        # by `begin`, and this must never turn into a delete.
        print(f'Delete my data: log row {log_id} names a profile that is not deleted; left alone')
        return False
    stems = [row['id'] for row in rows]
    if any(not _safe(stem) for stem in stems):
        print(f'Delete my data: profile {profile_id} has a match whose id cannot be addressed safely; left open')
        return False
    if any(hooks.active(stem) for stem in stems):
        # a job started between `begin` and now: leave the log open, the sweeper finishes it later
        print(f'Delete my data: a job started on a match of profile {profile_id}; left open for the sweeper')
        return False
    for stem in stems:
        try:
            hooks.purge_match(stem)
        except Exception as exc:
            print(f'Delete my data: a match of profile {profile_id} was not fully removed '
                  f'({type(exc).__name__}); the sweeper will retry')
            return False
    try:
        hooks.forget_athlete(profile_id)
    except Exception as exc:
        print(f'Delete my data: the athlete record of profile {profile_id} was not removed '
              f'({type(exc).__name__}); the sweeper will retry')
        return False
    with db.tx(path, immediate=True) as conn:
        conn.execute('DELETE FROM matches WHERE profile_id = ? COLLATE NOCASE AND legacy = 1', (profile_id,))
        conn.execute("UPDATE matches SET original_filename = '', video_file = '', profile_id = NULL "
                     'WHERE profile_id = ? COLLATE NOCASE AND legacy = 0', (profile_id,))
        conn.execute('DELETE FROM consents WHERE profile_id = ?', (profile_id,))
        conn.execute('DELETE FROM profile_access WHERE profile_id = ?', (profile_id,))
        conn.execute('DELETE FROM profiles WHERE id = ?', (profile_id,))
        conn.execute('UPDATE deletion_log SET done_at = ? WHERE id = ?', (_now_iso(), log_id))
    return True


def sweep(path, hooks):
    """Finish every delete that was started and not completed (run at start-up). Returns how many it closed."""
    with db.tx(path) as conn:
        open_rows = conn.execute('SELECT id, profile_id FROM deletion_log WHERE done_at IS NULL '
                                 'AND profile_id IS NOT NULL ORDER BY id').fetchall()
    closed = 0
    for row in open_rows:
        if finish(path, row['id'], row['profile_id'], hooks):
            closed += 1
    return closed

"""Profile rows, grants and the guardian consent (spec 4 and 7).

A profile id is the ``athletes.json`` athlete id. ``create`` runs one transaction over the profile, its grant
and (for a child) the guardian consent, and the route calls it BEFORE it writes ``athletes.json``: an athlete with
no profile row falls back to the legacy owner (access.py), so writing the athlete first would let the owner see a
new account's profile name during the gap. If the file write then fails the route calls ``remove``; a profile row
without a name is harmless (it lists with an empty name and no one else can see it).
"""
from datetime import datetime, timezone

from . import db

GUARDIAN_CONSENT_VERSION = 'guardian-1'      # the guardian text the UI shows; a proposal, like the terms text


def _now_iso():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


class LimitReached(Exception):
    """The account already has ``max_profiles`` live profiles."""


class HaveSelf(Exception):
    """The account already has its own (non-child) profile."""


def _live_profiles(conn, account):
    return conn.execute(
        'SELECT pa.relation, p.guardian_managed FROM profile_access pa JOIN profiles p ON p.id = pa.profile_id '
        'WHERE pa.account_id = ? AND pa.revoked_at IS NULL AND p.deleted_at IS NULL', (account.id,)).fetchall()


def create(path, account, profile_id, *, birth_year, guardian_managed, country, consent_version=None,
           max_profiles=None, one_self=False):
    """Insert the profile, the account's grant (``guardian`` for a child, else ``owner``) and, for a child,
    the guardian consent row.

    ``max_profiles`` and ``one_self`` are checked inside the same IMMEDIATE transaction as the insert, so two
    requests racing cannot both pass (raises ``LimitReached`` / ``HaveSelf``, nothing written)."""
    now = _now_iso()
    with db.tx(path, immediate=True) as conn:
        if max_profiles is not None or one_self:
            mine = _live_profiles(conn, account)
            if max_profiles is not None and len(mine) >= max_profiles:
                raise LimitReached()
            if one_self and any(r['relation'] == 'owner' and not r['guardian_managed'] for r in mine):
                raise HaveSelf()
        conn.execute('INSERT INTO profiles(id, birth_year, country, guardian_managed, created_by, created_at) '
                     'VALUES (?, ?, ?, ?, ?, ?)',
                     (profile_id, birth_year, country, int(bool(guardian_managed)), account.id, now))
        conn.execute('INSERT INTO profile_access(profile_id, account_id, relation, granted_by, granted_at) '
                     'VALUES (?, ?, ?, ?, ?)',
                     (profile_id, account.id, 'guardian' if guardian_managed else 'owner', account.id, now))
        if guardian_managed:
            conn.execute("INSERT INTO consents(account_id, profile_id, kind, version, given_at) "
                         "VALUES (?, ?, 'guardian', ?, ?)", (account.id, profile_id, consent_version, now))


def list_for_account(path, account):
    """The account's live profiles with the relation: ``[{id, relation, birth_year, guardian_managed,
    country}]`` in creation order (names live in athletes.json)."""
    with db.tx(path) as conn:
        rows = conn.execute(
            'SELECT p.id, pa.relation, p.birth_year, p.guardian_managed, p.country '
            'FROM profile_access pa JOIN profiles p ON p.id = pa.profile_id '
            'WHERE pa.account_id = ? AND pa.revoked_at IS NULL AND p.deleted_at IS NULL '
            'ORDER BY p.created_at, p.id', (account.id,)).fetchall()
    return [{'id': r['id'], 'relation': r['relation'], 'birth_year': r['birth_year'],
             'guardian_managed': bool(r['guardian_managed']), 'country': r['country']} for r in rows]


def get(path, profile_id):
    with db.tx(path) as conn:
        row = conn.execute('SELECT * FROM profiles WHERE id = ? AND deleted_at IS NULL', (profile_id,)).fetchone()
    return dict(row) if row is not None else None


def forget(path, profile_id):
    """The athlete behind ``profile_id`` was deleted: soft-delete the profile, revoke every grant on it and
    unassign its matches (they stay with their uploaders, who can still reach them). Idempotent."""
    now = _now_iso()
    with db.tx(path, immediate=True) as conn:
        conn.execute('UPDATE profiles SET deleted_at = ? WHERE id = ? COLLATE NOCASE AND deleted_at IS NULL',
                     (now, profile_id))
        conn.execute('UPDATE profile_access SET revoked_at = ? WHERE profile_id = ? COLLATE NOCASE '
                     'AND revoked_at IS NULL', (now, profile_id))
        conn.execute('UPDATE matches SET profile_id = NULL WHERE profile_id = ? COLLATE NOCASE', (profile_id,))


def remove(path, profile_id):
    """Drop a profile's rows (a failed create's rollback once the athlete file could not be written)."""
    with db.tx(path) as conn:
        conn.execute('DELETE FROM consents WHERE profile_id = ?', (profile_id,))
        conn.execute('DELETE FROM profile_access WHERE profile_id = ?', (profile_id,))
        conn.execute('DELETE FROM profiles WHERE id = ?', (profile_id,))

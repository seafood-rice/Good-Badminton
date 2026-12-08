"""Who may touch which match or profile (spec 3 and 5.1).

Match access: the uploader (read/write); an active ``owner`` or ``guardian`` grant on the match's profile
(read/write); an active ``coach`` grant (read only). A soft-deleted match or profile is invisible to everyone.
``is_admin`` gives no data access by itself.

Legacy fallback: a match or profile with no row in the accounts database (hand-run CLI output, an athlete
added by the owner's admin route) belongs to the legacy-owner account and to nobody else. So a registered
match is never reached through the fallback, and every upload must insert its row.

A target the legacy owner names but that does not exist is let through: the route itself then answers its
usual 400 or 404, so nothing changes for the owner.

Ids are compared case-insensitively (Windows folders ignore case); the stored spelling is returned so the
route can use it.
"""
from . import db

READ = 'read'
WRITE = 'write'
COACH = 'coach'
_WRITERS = ('owner', 'guardian')


def _relation_access(relation):
    if relation in _WRITERS:
        return WRITE
    if relation == COACH:
        return READ
    return None


def _grants(conn, account):
    """``{profile_id: relation}`` of the account's active grants on live profiles."""
    rows = conn.execute(
        'SELECT pa.profile_id, pa.relation FROM profile_access pa JOIN profiles p ON p.id = pa.profile_id '
        'WHERE pa.account_id = ? AND pa.revoked_at IS NULL AND p.deleted_at IS NULL', (account.id,)).fetchall()
    out = {}
    for row in rows:
        # the strongest relation wins if the same profile is somehow granted twice
        if out.get(row['profile_id']) != WRITE:
            out[row['profile_id']] = _relation_access(row['relation'])
    return out


def _match_row_access(row, account, grants):
    if row['deleted_at'] is not None:
        return None
    if row['uploaded_by'] == account.id:
        return WRITE
    if row['profile_id']:
        return grants.get(row['profile_id'])
    return None


def resolve_match(path, account, match_id):
    """``(access, canonical_id)``: 'write', 'read' or None, and the id as stored (``match_id`` if unregistered)."""
    if account is None or not isinstance(match_id, str):
        return None, match_id
    with db.tx(path) as conn:
        row = conn.execute('SELECT id, uploaded_by, profile_id, deleted_at FROM matches '
                           'WHERE id = ? COLLATE NOCASE', (match_id,)).fetchone()
        if row is None:
            return (WRITE if account.is_legacy_owner else None), match_id
        return _match_row_access(row, account, _grants(conn, account)), row['id']


def match_access(path, account, match_id):
    """``'write'``, ``'read'`` or None (no access: the enforcer answers 404)."""
    return resolve_match(path, account, match_id)[0]


def match_profile(path, match_id):
    """The ``profile_id`` of a registered live match (None when unregistered, deleted or unassigned)."""
    with db.tx(path) as conn:
        row = conn.execute('SELECT profile_id FROM matches WHERE id = ? COLLATE NOCASE AND deleted_at IS NULL',
                           (match_id,)).fetchone()
    return row['profile_id'] if row is not None else None


def resolve_profile(path, account, profile_id):
    """``(access, canonical_id)`` for a profile, by the same rules."""
    if account is None or not isinstance(profile_id, str):
        return None, profile_id
    with db.tx(path) as conn:
        row = conn.execute('SELECT id, deleted_at FROM profiles WHERE id = ? COLLATE NOCASE',
                           (profile_id,)).fetchone()
        if row is None:
            return (WRITE if account.is_legacy_owner else None), profile_id
        if row['deleted_at'] is not None:
            return None, row['id']
        return _grants(conn, account).get(row['id']), row['id']


def profile_access(path, account, profile_id):
    """The same answer for a profile target."""
    return resolve_profile(path, account, profile_id)[0]


class Visible:
    """A set of ids an account may see, with its access per id; lookups ignore case."""

    def __init__(self, table):
        self._table = {key.lower(): (key, level) for key, level in table.items()}

    def access(self, item_id):
        entry = self._table.get(item_id.lower()) if isinstance(item_id, str) else None
        return entry[1] if entry else None

    def __contains__(self, item_id):
        return self.access(item_id) is not None

    def ids(self):
        return sorted(key for key, _level in self._table.values())

    def __len__(self):
        return len(self._table)


def visible_match_ids(path, account, disk_stems=()):
    """The matches ``account`` may see. ``disk_stems``: the stems found in videos/ and outputs/; the ones with
    no row at all are the legacy owner's (the fallback), everything else needs a row the account can reach."""
    if account is None:
        return Visible({})
    table = {}
    with db.tx(path) as conn:
        grants = _grants(conn, account)
        registered = set()
        for row in conn.execute('SELECT id, uploaded_by, profile_id, deleted_at FROM matches'):
            registered.add(row['id'].lower())
            level = _match_row_access(row, account, grants)
            if level is not None:
                table[row['id']] = level
    if account.is_legacy_owner:
        for stem in disk_stems:
            if isinstance(stem, str) and stem.lower() not in registered:
                table[stem] = WRITE
    return Visible(table)


def visible_profile_ids(path, account, athlete_ids=()):
    """The profiles ``account`` may see; ``athlete_ids`` with no row at all are the legacy owner's."""
    if account is None:
        return Visible({})
    with db.tx(path) as conn:
        grants = _grants(conn, account)
        registered = {row['id'].lower() for row in conn.execute('SELECT id FROM profiles')}
    table = {pid: level for pid, level in grants.items() if level is not None}
    if account.is_legacy_owner:
        for athlete_id in athlete_ids:
            if isinstance(athlete_id, str) and athlete_id.lower() not in registered:
                table[athlete_id] = WRITE
    return Visible(table)

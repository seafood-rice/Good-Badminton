"""Share a profile with a coach (spec 8): coach grants on ``profile_access``.

A coach grant is read-only (access.py: ``coach`` -> read). ``add_coach`` runs in one IMMEDIATE transaction so
the per-profile cap (``proposals.MAX_COACH_GRANTS_PER_PROFILE``, a proposal) cannot be raced past and a share
never half-happens: the account for a new email, the grant, nothing else. Revoking sets ``revoked_at``; grants
are read on every request, so access ends with the next one, and sharing again after a revoke inserts a new
row (the unique index on active grants is partial).
"""
import secrets
from datetime import datetime, timedelta, timezone

from . import accounts, db, proposals


class NoProfile(Exception):
    """The profile does not exist (or is deleted)."""


class SelfShare(Exception):
    """The email belongs to the account that is sharing."""


class AlreadyHasAccess(Exception):
    """The account already owns or guards the profile."""


class LimitReached(Exception):
    """The profile already has the maximum number of active coaches."""


class EmailUnavailable(Exception):
    """The address belongs to a deleted account: it cannot be shared with (the answer is a plain refusal)."""


class SharerLimit(Exception):
    """The sharer used up today's new coach grants or new accounts (revoked grants count too)."""


def _now_iso():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def add_coach(path, profile_id, sharer, email, max_coaches=None, now=None):
    """Grant ``email`` read access to ``profile_id``. Returns ``(account, created, granted)``: the coach's
    account, whether the share created that account (a free one), and whether a grant was added (False when an
    active coach grant already existed: sharing twice is harmless).

    Per-sharer daily caps (``proposals.MAX_COACH_GRANTS_PER_SHARER_PER_DAY`` and
    ``MAX_ACCOUNTS_CREATED_PER_SHARER_PER_DAY``, proposals) count the grants this account made in the last 24
    hours INCLUDING revoked ones, so share/revoke cycles cannot mint accounts or emails without end. An account
    the share created is recognised by its ``created_at`` being the grant's ``granted_at``.

    Both daily caps refuse every share once either is used up, whatever the address (a cap that only bit new
    addresses would tell the sharer which ones have accounts).

    Raises ``accounts.InvalidEmail``, ``NoProfile``, ``SelfShare``, ``AlreadyHasAccess``, ``EmailUnavailable``,
    ``LimitReached`` or ``SharerLimit``; nothing is written then."""
    email = accounts.normalize_email(email)
    cap = proposals.MAX_COACH_GRANTS_PER_PROFILE if max_coaches is None else max_coaches
    moment = now if now is not None else datetime.now(timezone.utc)
    now = moment.strftime('%Y-%m-%dT%H:%M:%SZ')
    since = (moment - timedelta(days=1)).strftime('%Y-%m-%dT%H:%M:%SZ')
    with db.tx(path, immediate=True) as conn:
        profile = conn.execute('SELECT id FROM profiles WHERE id = ? AND deleted_at IS NULL',
                               (profile_id,)).fetchone()
        if profile is None:
            raise NoProfile()
        row = conn.execute('SELECT * FROM accounts WHERE email = ?', (email,)).fetchone()
        if row is not None and row['id'] == sharer.id:
            raise SelfShare()
        # The sharer's daily caps come first and apply to EVERY address, new or existing, so that hitting one says
        # nothing about whether an address has an account.
        made = conn.execute("SELECT COUNT(*) FROM profile_access WHERE granted_by = ? AND relation = 'coach' "
                            'AND granted_at >= ?', (sharer.id, since)).fetchone()[0]
        new_accounts = conn.execute(
            "SELECT COUNT(*) FROM profile_access pa JOIN accounts a ON a.id = pa.account_id "
            "WHERE pa.granted_by = ? AND pa.relation = 'coach' AND pa.granted_at >= ? "
            'AND a.created_at = pa.granted_at', (sharer.id, since)).fetchone()[0]
        if (made >= proposals.MAX_COACH_GRANTS_PER_SHARER_PER_DAY
                or new_accounts >= proposals.MAX_ACCOUNTS_CREATED_PER_SHARER_PER_DAY):
            raise SharerLimit()
        if row is not None and row['deleted_at'] is not None:
            raise EmailUnavailable()
        created = row is None
        if not created:
            held = conn.execute('SELECT relation FROM profile_access WHERE profile_id = ? AND account_id = ? '
                                'AND revoked_at IS NULL', (profile_id, row['id'])).fetchall()
            if any(r['relation'] in ('owner', 'guardian') for r in held):
                raise AlreadyHasAccess()
            if held:                                   # already a coach: nothing to add
                return accounts._from_row(row), False, False
        if created:
            account_id = 'acc_' + secrets.token_hex(8)
            conn.execute('INSERT INTO accounts(id, email, country, locale, plan, is_admin, is_legacy_owner, '
                         "created_at) VALUES (?, ?, ?, ?, 'free', 0, 0, ?)",
                         (account_id, email, sharer.country, sharer.locale, now))
            row = conn.execute('SELECT * FROM accounts WHERE id = ?', (account_id,)).fetchone()
        active = conn.execute("SELECT COUNT(*) FROM profile_access WHERE profile_id = ? AND relation = 'coach' "
                              'AND revoked_at IS NULL', (profile_id,)).fetchone()[0]
        if active >= cap:
            raise LimitReached()
        conn.execute("INSERT INTO profile_access(profile_id, account_id, relation, granted_by, granted_at) "
                     "VALUES (?, ?, 'coach', ?, ?)", (profile_id, row['id'], sharer.id, now))
        return accounts._from_row(row), created, True


def list_coaches(path, profile_id):
    """The active coach grants on a profile: ``[{account_id, email, granted_at}]``, oldest first."""
    with db.tx(path) as conn:
        rows = conn.execute(
            "SELECT pa.account_id, a.email, pa.granted_at FROM profile_access pa JOIN accounts a "
            "ON a.id = pa.account_id WHERE pa.profile_id = ? AND pa.relation = 'coach' "
            'AND pa.revoked_at IS NULL ORDER BY pa.granted_at, pa.id', (profile_id,)).fetchall()
    return [{'account_id': r['account_id'], 'email': r['email'], 'granted_at': r['granted_at']} for r in rows]


def revoke(path, profile_id, account_id):
    """End a coach's access; False when that account has no active coach grant on the profile. Only coach
    grants can be revoked here: an owner or guardian grant is never touched."""
    with db.tx(path, immediate=True) as conn:
        return conn.execute("UPDATE profile_access SET revoked_at = ? WHERE profile_id = ? AND account_id = ? "
                            "AND relation = 'coach' AND revoked_at IS NULL",
                            (_now_iso(), profile_id, account_id)).rowcount > 0

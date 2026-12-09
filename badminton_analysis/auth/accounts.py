"""Accounts, and the terms consent the enforcer checks on every request."""
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

from . import db

TERMS_VERSION = 'pilot-1'          # the terms text the UI shows; bump it to ask everyone again
LEGACY_TERMS_VERSION = 'legacy-owner'   # recorded by the migration for the owner's own account
ACCEPTED_TERMS_VERSIONS = (TERMS_VERSION, LEGACY_TERMS_VERSION)
PLANS = ('free', 'paid')
MAX_EMAIL_LENGTH = 254


class InvalidEmail(ValueError):
    pass


class EmailTaken(ValueError):
    pass


@dataclass(frozen=True)
class Account:
    id: str
    email: str
    country: str
    locale: str
    data_region: str
    plan: str
    is_admin: bool
    is_legacy_owner: bool
    created_at: str

    @property
    def can_admin(self):
        """Admin rights in the pilot belong to the owner's account alone (spec 14.2)."""
        return self.is_admin and self.is_legacy_owner


def _now_iso():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def normalize_email(raw):
    """Trimmed, lower-cased address with exactly one ``@``; raises ``InvalidEmail`` otherwise."""
    if not isinstance(raw, str):
        raise InvalidEmail('not a string')
    email = raw.strip().lower()
    if not email or len(email) > MAX_EMAIL_LENGTH or email.count('@') != 1:
        raise InvalidEmail('invalid')
    local, domain = email.split('@')
    if (not local or '.' not in domain or domain.startswith('.') or domain.endswith('.')
            or any(c.isspace() or ord(c) < 32 or c in '<>,;"\\' for c in email)):
        raise InvalidEmail('invalid')
    return email


def _from_row(row):
    if row is None:
        return None
    return Account(id=row['id'], email=row['email'], country=row['country'], locale=row['locale'],
                   data_region=row['data_region'], plan=row['plan'], is_admin=bool(row['is_admin']),
                   is_legacy_owner=bool(row['is_legacy_owner']), created_at=row['created_at'])


def create_account(path, email, *, is_admin=False, is_legacy_owner=False, country='AU', locale='en', plan='free'):
    """Insert an account; ``EmailTaken`` when the address (any case) already has one."""
    email = normalize_email(email)
    if plan not in PLANS:
        raise ValueError('plan')
    account_id = 'acc_' + secrets.token_hex(8)
    try:
        with db.tx(path) as conn:
            conn.execute(
                'INSERT INTO accounts(id, email, country, locale, plan, is_admin, is_legacy_owner, created_at) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                (account_id, email, country, locale, plan, int(bool(is_admin)), int(bool(is_legacy_owner)),
                 _now_iso()))
    except sqlite3.IntegrityError as exc:
        if 'accounts.email' in str(exc):
            raise EmailTaken(email) from exc
        raise
    return get(path, account_id)


def get(path, account_id):
    with db.tx(path) as conn:
        return _from_row(conn.execute('SELECT * FROM accounts WHERE id = ? AND deleted_at IS NULL',
                                      (account_id,)).fetchone())


def get_by_email(path, email):
    """The live account for ``email`` (case-insensitive), or None (also for a malformed address)."""
    try:
        email = normalize_email(email)
    except InvalidEmail:
        return None
    with db.tx(path) as conn:
        return _from_row(conn.execute('SELECT * FROM accounts WHERE email = ? AND deleted_at IS NULL',
                                      (email,)).fetchone())


def legacy_owner(path):
    with db.tx(path) as conn:
        return _from_row(conn.execute(
            'SELECT * FROM accounts WHERE is_legacy_owner = 1 AND deleted_at IS NULL').fetchone())


def set_plan(path, email, plan):
    """Set ``free`` or ``paid``; returns the account, or None when there is none for ``email``."""
    if plan not in PLANS:
        raise ValueError('plan')
    account = get_by_email(path, email)
    if account is None:
        return None
    with db.tx(path) as conn:
        conn.execute('UPDATE accounts SET plan = ? WHERE id = ?', (plan, account.id))
    return get(path, account.id)


def has_accepted_terms(path, account_id):
    """True when the account has a current, not-withdrawn terms consent."""
    marks = ','.join('?' for _ in ACCEPTED_TERMS_VERSIONS)
    with db.tx(path) as conn:
        row = conn.execute(
            f"SELECT 1 FROM consents WHERE account_id = ? AND kind = 'terms' AND withdrawn_at IS NULL "
            f'AND version IN ({marks}) LIMIT 1', (account_id, *ACCEPTED_TERMS_VERSIONS)).fetchone()
    return row is not None


def record_terms(path, account_id, version):
    """Record the terms consent once per version (a repeat is a no-op)."""
    with db.tx(path, immediate=True) as conn:
        row = conn.execute(
            "SELECT 1 FROM consents WHERE account_id = ? AND kind = 'terms' AND version = ? "
            'AND withdrawn_at IS NULL', (account_id, version)).fetchone()
        if row is None:
            conn.execute("INSERT INTO consents(account_id, kind, version, given_at) VALUES (?, 'terms', ?, ?)",
                         (account_id, version, _now_iso()))

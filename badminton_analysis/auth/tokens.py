"""Sign-in links and sessions (spec section 6).

Both kinds of token are 32 random bytes shown once to their holder; only the sha256 is stored, so
a copy of the database cannot be used to sign in. Every function takes ``now`` (seconds since the
epoch, default the wall clock) so tests drive time without sleeping.
"""
import hashlib
import secrets
import time

from . import accounts, db

LOGIN_TTL = 15 * 60
SESSION_TTL = 30 * 24 * 3600
LAST_SEEN_EVERY = 5 * 60
EMAIL_LIMIT, EMAIL_WINDOW = 3, 15 * 60
IP_LIMIT, IP_WINDOW = 20, 3600
_PURGE_AFTER = 24 * 3600


class RateLimited(Exception):
    """``scope`` is 'email' (drop the request silently)."""

    def __init__(self, scope):
        super().__init__(scope)
        self.scope = scope


def hash_token(raw):
    return hashlib.sha256(str(raw).encode('utf-8')).hexdigest()


def _now(now):
    return time.time() if now is None else now


def allow_link_request(path, ip, now=None):
    """Count one well-formed link request from ``ip`` and say whether it may go on (False: answer 429).

    Every request counts, whether or not the email has an account, so a 429 reveals nothing about
    accounts. A refused request is not recorded. Old rows are pruned."""
    if not ip:
        return True
    now = _now(now)
    with db.tx(path, immediate=True) as conn:
        conn.execute('DELETE FROM link_requests WHERE at < ?', (now - IP_WINDOW,))
        count = conn.execute('SELECT COUNT(*) FROM link_requests WHERE ip = ?', (ip,)).fetchone()[0]
        if count >= IP_LIMIT:
            return False
        conn.execute('INSERT INTO link_requests(ip, at) VALUES (?, ?)', (ip, now))
    return True


SHARE_LIMIT, SHARE_WINDOW = 20, 3600


def allow_share_request(path, account_id, now=None):
    """Count one share attempt by a signed-in account in its OWN bucket and say whether it may go on (False: 429).

    Kept apart from the sign-in per-address budget (``allow_link_request``): behind a tunnel every user shares one
    address, and sharing must not be able to lock everyone out of signing in. The key cannot collide with an
    address (``share:`` prefix). Every well-formed attempt counts, whatever the target address."""
    now = _now(now)
    key = 'share:' + str(account_id)
    with db.tx(path, immediate=True) as conn:
        conn.execute('DELETE FROM link_requests WHERE ip = ? AND at < ?', (key, now - SHARE_WINDOW))
        count = conn.execute('SELECT COUNT(*) FROM link_requests WHERE ip = ?', (key,)).fetchone()[0]
        if count >= SHARE_LIMIT:
            return False
        conn.execute('INSERT INTO link_requests(ip, at) VALUES (?, ?)', (key, now))
    return True


def issue_login_token(path, account, ip, now=None):
    """A new sign-in token (the raw value, to be emailed) for ``account``.

    Raises ``RateLimited('email')`` at 3 per email per 15 minutes (counted from the stored tokens, so a
    restart does not reset it). The per-address limit is ``allow_link_request``."""
    now = _now(now)
    raw = secrets.token_urlsafe(32)
    with db.tx(path, immediate=True) as conn:
        count = conn.execute('SELECT COUNT(*) FROM login_tokens WHERE account_id = ? AND created_at > ?',
                             (account.id, now - EMAIL_WINDOW)).fetchone()[0]
        if count >= EMAIL_LIMIT:
            raise RateLimited('email')
        conn.execute('DELETE FROM login_tokens WHERE created_at < ?', (now - _PURGE_AFTER,))
        conn.execute('INSERT INTO login_tokens(token_hash, account_id, created_at, expires_at, requester_ip) '
                     'VALUES (?, ?, ?, ?, ?)', (hash_token(raw), account.id, now, now + LOGIN_TTL, ip or None))
    return raw


def void_login_token(path, raw):
    """Forget an unused sign-in token whose email could not be sent: nobody holds the link, and it must not
    count towards the 3-per-email limit (otherwise a mail outage locks the account out for 15 minutes)."""
    with db.tx(path, immediate=True) as conn:
        conn.execute('DELETE FROM login_tokens WHERE token_hash = ? AND used_at IS NULL', (hash_token(raw),))


def redeem(path, raw, now=None):
    """Spend a sign-in token: the account, or None when it is unknown, expired or already used.

    Single use is enforced by the conditional UPDATE (two racing requests cannot both win);
    spending one voids the account's other open tokens."""
    if not isinstance(raw, str) or not raw or len(raw) > 200:
        return None
    now = _now(now)
    token_hash = hash_token(raw)
    with db.tx(path, immediate=True) as conn:
        row = conn.execute('SELECT account_id FROM login_tokens WHERE token_hash = ?', (token_hash,)).fetchone()
        if row is None:
            return None
        spent = conn.execute('UPDATE login_tokens SET used_at = ? WHERE token_hash = ? AND used_at IS NULL '
                             'AND expires_at > ?', (now, token_hash, now)).rowcount
        if spent != 1:
            return None
        conn.execute('UPDATE login_tokens SET used_at = ? WHERE account_id = ? AND used_at IS NULL',
                     (now, row['account_id']))
        account_id = row['account_id']
    return accounts.get(path, account_id)


def create_session(path, account_id, now=None):
    """Start a session: the raw cookie value (only its hash is stored)."""
    now = _now(now)
    raw = secrets.token_urlsafe(32)
    with db.tx(path) as conn:
        conn.execute('DELETE FROM sessions WHERE expires_at < ?', (now,))
        conn.execute('INSERT INTO sessions(token_hash, account_id, created_at, expires_at, last_seen) '
                     'VALUES (?, ?, ?, ?, ?)', (hash_token(raw), account_id, now, now + SESSION_TTL, now))
    return raw


def session_account(path, raw, now=None):
    """The account behind a session cookie, or None (unknown, expired, or the account was deleted).

    ``last_seen`` is written at most every ``LAST_SEEN_EVERY`` seconds."""
    if not isinstance(raw, str) or not raw or len(raw) > 200:
        return None
    now = _now(now)
    token_hash = hash_token(raw)
    with db.tx(path) as conn:
        row = conn.execute('SELECT account_id, expires_at, last_seen FROM sessions WHERE token_hash = ?',
                           (token_hash,)).fetchone()
        if row is None:
            return None
        if row['expires_at'] <= now:
            conn.execute('DELETE FROM sessions WHERE token_hash = ?', (token_hash,))
            return None
        if now - row['last_seen'] >= LAST_SEEN_EVERY:
            conn.execute('UPDATE sessions SET last_seen = ? WHERE token_hash = ?', (now, token_hash))
        account_id = row['account_id']
    return accounts.get(path, account_id)


def end_session(path, raw):
    if not isinstance(raw, str) or not raw:
        return
    with db.tx(path) as conn:
        conn.execute('DELETE FROM sessions WHERE token_hash = ?', (hash_token(raw),))

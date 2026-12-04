"""Who may touch which match or profile.

PR 1 (legacy-owner rule, spec 3 last bullet and 5.1): every match and profile that exists today
belongs to the legacy-owner account, so that account may read and write any match or profile
target and every other account gets nothing (the enforcer answers 404). Registered matches,
grants and coach read access arrive in PR 2 and 3 by extending these two functions; the
enforcer already handles a 'read' answer (403 read_only on write routes).

A target the legacy owner names but that does not exist is let through: the route itself then
answers its usual 400 or 404, so nothing changes for the owner.
"""

READ = 'read'
WRITE = 'write'


def match_access(account, match_id):
    """``'write'``, ``'read'`` or None (no access: the enforcer answers 404)."""
    if account is not None and account.is_legacy_owner:
        return WRITE
    return None


def profile_access(account, profile_id):
    """The same answer for a profile target."""
    if account is not None and account.is_legacy_owner:
        return WRITE
    return None

"""Feature flags tied to the plan (spec 4.2).

``features`` rows are seeded by the schema from ``proposals.PAID_ONLY_FEATURES`` (a proposal). Payment is
taken by hand; the owner sets ``plan`` with ``python -m badminton_analysis.auth.cli set-plan <email> paid``.
``enabled = 0`` on a row is a kill switch for everyone.
"""
from . import db


def is_enabled(path, feature, account):
    """True when ``account`` may use ``feature``: unknown key -> ``KeyError``; ``enabled = 0`` -> False;
    else ``not paid_only or account.plan == 'paid'``. No account (None) is never enabled."""
    with db.tx(path) as conn:
        row = conn.execute('SELECT paid_only, enabled FROM features WHERE key = ?', (feature,)).fetchone()
    if row is None:
        raise KeyError(feature)
    if not row['enabled']:
        return False
    if account is None:
        return False
    return (not row['paid_only']) or account.plan == 'paid'

"""The pilot's open product questions, as named constants in one place.

Everything here is a PROPOSAL from the draft design (docs/superpowers/specs/2026-12-03-kestrel-phase1-pilot-foundation-design.md
section 14), not a decision: the owner has not answered these questions yet. Change a value here and
nothing else needs to move. Other proposals that live elsewhere: the market rule
(``markets.MARKETS``) and the admin-only label writes (``policies.POLICIES``, the ``rally_labels`` and
``stroke_labels`` PUT routes).
"""

# Proposal (question 4): invite-only sign-up. There is no open sign-up route; accounts come from
# ``python -m badminton_analysis.auth.cli invite <email>`` (or, in PR 3, from a coach share).
INVITE_ONLY = True

# Proposal (question 5): the one paid-only feature of the pilot. Seeded into the ``features`` table.
PAID_ONLY_FEATURES = ('strategy_report',)

# Proposal (question 5): a free-plan account may add this many new uploads per calendar month (UTC).
# The plan 'paid' is unlimited. Legacy (pre-account) videos never count.
FREE_UPLOADS_PER_MONTH = 2

# Proposal: an account other than the owner's may hold this many profiles (itself and its children).
MAX_PROFILES_PER_ACCOUNT = 10

# Proposal (question 7): the owner's existing athletes have no birth year, so they are treated as adults
# until the owner sets one (see docs/runbooks/pilot-accounts.md).
LEGACY_PROFILE_BIRTH_YEAR = None

# Proposal: a profile may have this many active coach grants at once (checked inside the share transaction).
MAX_COACH_GRANTS_PER_PROFILE = 5

# Proposal: one account may make this many new coach grants per rolling 24 hours (revoked grants count), and may
# cause this many new accounts to be created by its shares in the same time. Bounds the emails and accounts a
# share/revoke loop can produce.
MAX_COACH_GRANTS_PER_SHARER_PER_DAY = 5
MAX_ACCOUNTS_CREATED_PER_SHARER_PER_DAY = 3

"""Market rules, as one code constant (spec 7; no ``MarketConfig`` table in Phase 1).

Proposal, not a decision: Australia first, a person under 18 needs a guardian. Only the birth year is
stored, so the rule is conservative: a person is a minor while ``current_year - birth_year <= age``
(someone turning 18 this year counts as a minor until next year).
"""
import datetime

MARKETS = {'AU': {'guardian_under': 18}}
DEFAULT_COUNTRY = 'AU'
MIN_BIRTH_YEAR = 1900


def guardian_under(country):
    """The age below which a guardian must manage the profile in ``country`` (default market if unknown)."""
    market = MARKETS.get(str(country or '').upper()) or MARKETS[DEFAULT_COUNTRY]
    return market['guardian_under']


def valid_birth_year(value, today=None):
    """True for a plausible integer year (not a bool, not in the future)."""
    year = (today or datetime.date.today()).year
    return isinstance(value, int) and not isinstance(value, bool) and MIN_BIRTH_YEAR <= value <= year


def is_minor(birth_year, country=DEFAULT_COUNTRY, today=None):
    """True when the profile needs a guardian. ``birth_year`` None (the owner's legacy profiles) is an adult."""
    if birth_year is None:
        return False
    year = (today or datetime.date.today()).year
    return year - birth_year <= guardian_under(country)

"""Accounts: email normalisation, lookup, plan and terms."""
import pytest

from badminton_analysis.auth import accounts, db


@pytest.fixture
def path(tmp_path):
    p = tmp_path / 'kestrel.db'
    db.ensure_schema(p)
    return p


@pytest.mark.parametrize('raw,expected', [
    ('  Tom@Example.COM ', 'tom@example.com'),
    ('a.b+c@sub.example.org', 'a.b+c@sub.example.org'),
])
def test_normalize_email(raw, expected):
    assert accounts.normalize_email(raw) == expected


@pytest.mark.parametrize('raw', [None, 42, '', 'no-at', 'a@@b.c', 'a@b', '@b.c', 'a@.c', 'a b@c.d',
                                 'a@b\n.c', 'x' * 250 + '@b.co', 'a,b@c.d'])
def test_normalize_email_rejects(raw):
    with pytest.raises(accounts.InvalidEmail):
        accounts.normalize_email(raw)


def test_create_and_lookup_ignore_case(path):
    created = accounts.create_account(path, 'Tom@Example.com')
    assert created.email == 'tom@example.com' and created.plan == 'free'
    assert not created.is_admin and not created.is_legacy_owner
    assert accounts.get_by_email(path, 'TOM@example.COM').id == created.id
    assert accounts.get(path, created.id).email == 'tom@example.com'
    assert accounts.get_by_email(path, 'nobody@example.com') is None
    assert accounts.get_by_email(path, 'not an email') is None


def test_duplicate_email_is_refused(path):
    accounts.create_account(path, 'tom@example.com')
    with pytest.raises(accounts.EmailTaken):
        accounts.create_account(path, 'TOM@example.com')


def test_set_plan(path):
    accounts.create_account(path, 'tom@example.com')
    assert accounts.set_plan(path, 'tom@example.com', 'paid').plan == 'paid'
    assert accounts.set_plan(path, 'nobody@example.com', 'paid') is None
    with pytest.raises(ValueError):
        accounts.set_plan(path, 'tom@example.com', 'gold')
    assert not accounts.get_by_email(path, 'tom@example.com').can_admin


def test_admin_needs_both_flags(path):
    admin_only = accounts.create_account(path, 'a@example.com', is_admin=True)
    owner = accounts.create_account(path, 'o@example.com', is_admin=True, is_legacy_owner=True)
    assert not admin_only.can_admin and owner.can_admin


def test_terms_consent_by_version(path):
    account = accounts.create_account(path, 'tom@example.com')
    assert not accounts.has_accepted_terms(path, account.id)
    accounts.record_terms(path, account.id, 'older-version')
    assert not accounts.has_accepted_terms(path, account.id)      # only the current version counts
    accounts.record_terms(path, account.id, accounts.TERMS_VERSION)
    accounts.record_terms(path, account.id, accounts.TERMS_VERSION)   # repeat is a no-op
    assert accounts.has_accepted_terms(path, account.id)
    with db.tx(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM consents WHERE version = ?",
                            (accounts.TERMS_VERSION,)).fetchone()[0] == 1

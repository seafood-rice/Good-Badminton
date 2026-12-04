"""Sign-in tokens and sessions, with the clock injected."""
import pytest

from badminton_analysis.auth import accounts, db, tokens

T0 = 1_000_000.0


@pytest.fixture
def env(tmp_path):
    path = tmp_path / 'kestrel.db'
    db.ensure_schema(path)
    return path, accounts.create_account(path, 'tom@example.com')


def test_only_the_hash_is_stored(env):
    path, account = env
    raw = tokens.issue_login_token(path, account, '1.2.3.4', T0)
    with db.tx(path) as conn:
        stored = conn.execute('SELECT token_hash FROM login_tokens').fetchone()[0]
    assert stored == tokens.hash_token(raw) and raw not in stored and len(raw) >= 43


def test_redeem_once_then_never_again(env):
    path, account = env
    raw = tokens.issue_login_token(path, account, '1.2.3.4', T0)
    assert tokens.redeem(path, raw, T0 + 10).id == account.id
    assert tokens.redeem(path, raw, T0 + 20) is None


def test_redeem_expires_after_15_minutes(env):
    path, account = env
    raw = tokens.issue_login_token(path, account, '1.2.3.4', T0)
    assert tokens.redeem(path, raw, T0 + tokens.LOGIN_TTL + 1) is None
    raw2 = tokens.issue_login_token(path, account, '5.6.7.8', T0 + 2000)
    assert tokens.redeem(path, raw2, T0 + 2000 + tokens.LOGIN_TTL - 1) is not None


@pytest.mark.parametrize('bad', [None, '', 'nope', 'x' * 500, 12])
def test_wrong_tokens_are_refused(env, bad):
    path, _ = env
    assert tokens.redeem(path, bad, T0) is None


def test_using_a_token_voids_the_others(env):
    path, account = env
    first = tokens.issue_login_token(path, account, '1.1.1.1', T0)
    second = tokens.issue_login_token(path, account, '1.1.1.1', T0 + 1)
    assert tokens.redeem(path, second, T0 + 2) is not None
    assert tokens.redeem(path, first, T0 + 3) is None


def test_three_links_per_email_per_15_minutes(env):
    path, account = env
    for i in range(3):
        tokens.issue_login_token(path, account, f'9.9.9.{i}', T0 + i)
    with pytest.raises(tokens.RateLimited) as limited:
        tokens.issue_login_token(path, account, '9.9.9.9', T0 + 10)
    assert limited.value.scope == 'email'
    assert tokens.issue_login_token(path, account, '9.9.9.9', T0 + tokens.EMAIL_WINDOW + 5)


def test_twenty_link_requests_per_ip_per_hour_whatever_the_email(tmp_path):
    path = tmp_path / 'kestrel.db'
    db.ensure_schema(path)
    for _ in range(tokens.IP_LIMIT):
        assert tokens.allow_link_request(path, '7.7.7.7', T0)
    assert not tokens.allow_link_request(path, '7.7.7.7', T0 + 1)
    assert tokens.allow_link_request(path, '8.8.8.8', T0 + 1)
    assert tokens.allow_link_request(path, '7.7.7.7', T0 + tokens.IP_WINDOW + 1)   # the window moved on
    with db.tx(path) as conn:      # old rows are pruned
        assert conn.execute('SELECT COUNT(*) FROM link_requests WHERE at < ?', (T0 + 1,)).fetchone()[0] == 0


def test_schema_v1_database_is_upgraded(tmp_path):
    path = tmp_path / 'kestrel.db'
    db.ensure_schema(path)
    with db.tx(path) as conn:
        conn.execute('DROP TABLE link_requests')
        conn.execute('UPDATE schema_meta SET version = 1')
    db.ensure_schema(path)
    assert tokens.allow_link_request(path, '1.1.1.1', T0)
    with db.tx(path) as conn:
        assert conn.execute('SELECT version FROM schema_meta').fetchone()[0] == db.SCHEMA_VERSION == 2


def test_concurrent_redeem_has_one_winner(env):
    import threading
    path, account = env
    raw = tokens.issue_login_token(path, account, '1.1.1.1', T0)
    results, barrier = [], threading.Barrier(8)

    def go():
        barrier.wait()
        results.append(tokens.redeem(path, raw, T0 + 1))

    threads = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(r is not None for r in results) == 1 and len(results) == 8


def test_session_lifecycle(env):
    path, account = env
    raw = tokens.create_session(path, account.id, T0)
    assert tokens.session_account(path, raw, T0 + 5).id == account.id
    assert tokens.session_account(path, 'unknown', T0) is None
    tokens.end_session(path, raw)
    assert tokens.session_account(path, raw, T0 + 6) is None


def test_session_expires_after_30_days(env):
    path, account = env
    raw = tokens.create_session(path, account.id, T0)
    assert tokens.session_account(path, raw, T0 + tokens.SESSION_TTL - 1) is not None
    assert tokens.session_account(path, raw, T0 + tokens.SESSION_TTL + 1) is None
    assert tokens.session_account(path, raw, T0 + 10) is None      # and the row is gone


def test_last_seen_is_written_at_most_every_5_minutes(env):
    path, account = env
    raw = tokens.create_session(path, account.id, T0)

    def last_seen():
        with db.tx(path) as conn:
            return conn.execute('SELECT last_seen FROM sessions').fetchone()[0]

    tokens.session_account(path, raw, T0 + 60)
    assert last_seen() == T0
    tokens.session_account(path, raw, T0 + tokens.LAST_SEEN_EVERY)
    assert last_seen() == T0 + tokens.LAST_SEEN_EVERY


def test_a_deleted_account_has_no_session(env):
    path, account = env
    raw = tokens.create_session(path, account.id, T0)
    with db.tx(path) as conn:
        conn.execute("UPDATE accounts SET deleted_at = '2026-01-01'")
    assert tokens.session_account(path, raw, T0 + 1) is None

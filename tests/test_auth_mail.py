"""Mail senders: the log sender, SMTP with a fake smtplib.SMTP, and the environment rules."""
import smtplib

import pytest

from badminton_analysis.auth import mail

SMTP_ENV = {'GB_MAIL_BACKEND': 'smtp', 'GB_PUBLIC_URL': 'https://kestrel.example.test/',
            'GB_SMTP_HOST': 'smtp.example.test', 'GB_SMTP_PORT': '587', 'GB_SMTP_USER': 'sender-user',
            'GB_SMTP_PASSWORD': 'secret-value', 'GB_SMTP_FROM': 'Kestrel <sender@example.test>'}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in list(SMTP_ENV) + ['GB_MAIL_BACKEND']:
        monkeypatch.delenv(key, raising=False)


def test_default_is_the_log_sender(capsys):
    sender = mail.sender_from_env()
    assert isinstance(sender, mail.LogSender) and not sender.slow
    sender.send('tom@example.com', 'Hi', 'a link')
    assert sender.sent[0]['to'] == 'tom@example.com'
    assert 'a link' in capsys.readouterr().out


def test_unknown_backend_falls_back_to_log(monkeypatch):
    monkeypatch.setenv('GB_MAIL_BACKEND', 'carrier-pigeon')
    assert isinstance(mail.sender_from_env(), mail.LogSender)


def test_smtp_needs_a_public_url(monkeypatch):
    for key, value in SMTP_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv('GB_PUBLIC_URL')
    with pytest.raises(mail.MailConfigError, match='GB_PUBLIC_URL'):
        mail.sender_from_env()


def test_smtp_needs_host_and_from(monkeypatch):
    for key, value in SMTP_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv('GB_SMTP_FROM')
    with pytest.raises(mail.MailConfigError, match='GB_SMTP_FROM'):
        mail.sender_from_env()


def test_smtp_sender_uses_starttls_and_login(monkeypatch):
    for key, value in SMTP_ENV.items():
        monkeypatch.setenv(key, value)
    calls = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            calls.append(('connect', host, port, timeout))

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def ehlo(self):
            calls.append(('ehlo',))

        def starttls(self, context=None):
            calls.append(('starttls', context is not None))

        def login(self, user, password):
            calls.append(('login', user, password))

        def send_message(self, msg):
            calls.append(('send', msg['From'], msg['To'], msg['Subject'], msg.get_content()))

    monkeypatch.setattr(smtplib, 'SMTP', FakeSMTP)
    sender = mail.sender_from_env()
    assert isinstance(sender, mail.SmtpSender) and sender.slow
    sender.send('tom@example.com', 'Subject', 'Body text')
    names = [c[0] for c in calls]
    assert names.index('starttls') < names.index('login') < names.index('send')
    assert calls[0][:3] == ('connect', 'smtp.example.test', 587)
    assert calls[-1][1:4] == ('Kestrel <sender@example.test>', 'tom@example.com', 'Subject')
    assert 'Body text' in calls[-1][4]


def test_link_uses_the_public_url_and_never_a_host_header(monkeypatch):
    assert mail.login_link('abc') == '/auth/verify?t=abc'            # path only without GB_PUBLIC_URL
    monkeypatch.setenv('GB_PUBLIC_URL', 'https://kestrel.example.test/')
    assert mail.login_link('abc') == 'https://kestrel.example.test/auth/verify?t=abc'
    subject, text = mail.login_message('abc')
    assert text.count('https://kestrel.example.test/auth/verify?t=abc') == 2
    assert '登录' in subject and 'sign-in' in subject

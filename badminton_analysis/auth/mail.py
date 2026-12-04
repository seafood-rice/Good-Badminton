"""Sending the sign-in link (spec section 6).

``LogSender`` (the default) prints the link to the server log, for development, tests and an
operator who forwards links by hand. ``SmtpSender`` speaks SMTP with STARTTLS using settings from
the environment only (``GB_SMTP_HOST`` / ``GB_SMTP_PORT`` / ``GB_SMTP_USER`` / ``GB_SMTP_PASSWORD``
/ ``GB_SMTP_FROM``); no address or secret is ever read from, or written to, the repository. A
provider-API sender can be added behind the same ``send(to, subject, text)`` interface.
"""
import os
import smtplib
import ssl
from email.message import EmailMessage

from . import config

SMTP_TIMEOUT = 20


class MailConfigError(RuntimeError):
    pass


class LogSender:
    """Prints the message. ``sent`` keeps what was printed (tests read the link from it)."""
    slow = False

    def __init__(self):
        self.sent = []

    def send(self, to, subject, text):
        self.sent.append({'to': to, 'subject': subject, 'text': text})
        print(f'[kestrel mail] to {to}: {subject}\n{text}', flush=True)


class SmtpSender:
    """SMTP with STARTTLS. ``slow``: the web route sends it off the request thread."""
    slow = True

    def __init__(self, host, port, user, password, sender):
        self.host, self.port = host, int(port)
        self.user, self.password, self.sender = user, password, sender

    def send(self, to, subject, text):
        msg = EmailMessage()
        msg['From'] = self.sender
        msg['To'] = to
        msg['Subject'] = subject
        msg.set_content(text)
        with smtplib.SMTP(self.host, self.port, timeout=SMTP_TIMEOUT) as server:
            server.ehlo()
            server.starttls(context=ssl.create_default_context())
            server.ehlo()
            if self.user:
                server.login(self.user, self.password)
            server.send_message(msg)


def sender_from_env():
    """The sender for ``GB_MAIL_BACKEND`` (``log`` by default).

    ``smtp`` needs ``GB_PUBLIC_URL`` (a link built from the Host header could point a victim's
    email at an attacker's domain) and the ``GB_SMTP_*`` settings; otherwise ``MailConfigError``."""
    if config.mail_backend() != 'smtp':
        return LogSender()
    if not config.public_url():
        raise MailConfigError('GB_MAIL_BACKEND=smtp needs GB_PUBLIC_URL (the https address of this server)')
    env = {k: os.environ.get(k, '').strip() for k in
           ('GB_SMTP_HOST', 'GB_SMTP_PORT', 'GB_SMTP_USER', 'GB_SMTP_PASSWORD', 'GB_SMTP_FROM')}
    missing = [k for k in ('GB_SMTP_HOST', 'GB_SMTP_FROM') if not env[k]]
    if missing:
        raise MailConfigError('missing ' + ', '.join(missing))
    try:
        port = int(env['GB_SMTP_PORT'] or 587)
    except ValueError as exc:
        raise MailConfigError('GB_SMTP_PORT is not a number') from exc
    return SmtpSender(env['GB_SMTP_HOST'], port, env['GB_SMTP_USER'], env['GB_SMTP_PASSWORD'],
                      env['GB_SMTP_FROM'])


def login_link(raw_token):
    """The link to email. With ``GB_PUBLIC_URL`` it is absolute; without it (log backend only) it is
    a bare path, so a spoofed Host header can never put another domain in a link."""
    return f'{config.public_url()}/auth/verify?t={raw_token}'


def login_message(raw_token):
    """(subject, text) of the sign-in email, in both languages."""
    link = login_link(raw_token)
    subject = 'Kestrel 登录链接 / Your Kestrel sign-in link'
    text = (f'点击链接登录 Kestrel（15 分钟内有效，只能使用一次）：\n{link}\n\n'
            f'如果不是您本人请求，请忽略此邮件。\n\n'
            f'Use this link to sign in to Kestrel (valid for 15 minutes, single use):\n{link}\n\n'
            f'If you did not ask for it, ignore this email.\n')
    return subject, text

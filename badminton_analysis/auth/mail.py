"""Sending the sign-in link (spec section 6).

``LogSender`` (the default) prints the link to the server log, for development, tests and an
operator who forwards links by hand. ``SmtpSender`` speaks SMTP with STARTTLS using settings from
the environment only (``GB_SMTP_HOST`` / ``GB_SMTP_PORT`` / ``GB_SMTP_USER`` / ``GB_SMTP_PASSWORD``
/ ``GB_SMTP_FROM``); no address or secret is ever read from, or written to, the repository. A
provider-API sender can be added behind the same ``send(to, subject, text)`` interface.
"""
import os
import re
import smtplib
import ssl
import threading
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
                _login(server, self.user, self.password)
            server.send_message(msg)


def _login(server, user, password):
    """One AUTH PLAIN attempt when the server offers it, else ``smtplib``'s own login.

    ``SMTP.login`` tries every offered mechanism in turn. Gmail answers a wrong password on AUTH PLAIN with
    535 and then closes the connection on the AUTH LOGIN retry, so ``login`` raised
    ``SMTPServerDisconnected`` and the 535 (with its reason) never reached the log."""
    offered = (getattr(server, 'esmtp_features', None) or {}).get('auth', '').upper().split()
    if 'PLAIN' in offered and hasattr(server, 'auth_plain'):
        server.user, server.password = user, password
        server.auth('PLAIN', server.auth_plain)
    else:
        server.login(user, password)


_ADDRESS = re.compile(r'[^\s<>@]+@[^\s<>@]+')
_REPLY_CHARS = 120


def describe_failure(exc):
    """A log line for a failed send: the exception type, plus the server's code and the first line of its
    reply when it gave one. Email addresses in the reply are masked, and nothing else from the exception
    (which can carry addresses or settings) is included."""
    name = type(exc).__name__
    if isinstance(exc, smtplib.SMTPResponseException):
        reply = exc.smtp_error
        if isinstance(reply, bytes):
            reply = reply.decode('utf-8', 'replace')
        first = str(reply).splitlines()[0].strip() if str(reply).strip() else ''
        first = _ADDRESS.sub('[address]', first)[:_REPLY_CHARS]
        return f'{name} {exc.smtp_code}: {first}' if first else f'{name} {exc.smtp_code}'
    return name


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


def deliver(sender, to, subject, text, on_failure=None):
    """Send now, or on a thread for a slow sender (so the answer takes no longer for a real account).

    A failed send logs the server's reply (``describe_failure``: no address, no settings) and calls
    ``on_failure`` (the caller voids the link so it does not count towards the per-email limit)."""
    def run():
        try:
            sender.send(to, subject, text)
        except Exception as exc:          # the link is lost; the user asks again
            print(f'auth: sign-in email was not sent ({describe_failure(exc)})', flush=True)
            if on_failure is not None:
                try:
                    on_failure()
                except Exception as cleanup_exc:
                    print(f'auth: could not void the unsent link ({type(cleanup_exc).__name__})', flush=True)

    if getattr(sender, 'slow', False):
        threading.Thread(target=run, daemon=True).start()
    else:
        run()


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


def share_message(raw_token, sharer_email):
    """(subject, text) of the email a coach gets when a profile is shared with them, in both languages: one
    line saying who shared, then the usual single-use sign-in link. The line carries only the sharer's verified
    (normalised) email and fixed words: nothing the sharer typed (no profile name), so the message cannot be
    used to put text of their choosing in front of a stranger."""
    link = login_link(raw_token)
    subject = 'Kestrel 分享 / An athlete profile was shared with you on Kestrel'
    text = (f'{sharer_email} 在 Kestrel 上与你分享了一个运动员档案。\n'
            f'点击链接登录 Kestrel 查看（15 分钟内有效，只能使用一次）：\n{link}\n\n'
            f'{sharer_email} shared an athlete profile with you on Kestrel.\n'
            f'Use this link to sign in to Kestrel and view it (valid for 15 minutes, single use):\n{link}\n\n'
            f'If you were not expecting this, ignore this email.\n')
    return subject, text

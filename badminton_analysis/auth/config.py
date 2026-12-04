"""Environment-driven settings for sign-in, read on every call (never cached) so tests and the
operator see the current environment. Nothing here has a default that weakens security, and no
variable switches the access checks off."""
import os
from urllib.parse import urlsplit

PUBLIC_URL_ENV = 'GB_PUBLIC_URL'
TRUSTED_PROXIES_ENV = 'GB_TRUSTED_PROXIES'
MAIL_BACKEND_ENV = 'GB_MAIL_BACKEND'


def _clean(name):
    return os.environ.get(name, '').strip().strip('"\'').strip()


def public_url():
    """``GB_PUBLIC_URL`` without a trailing slash, or '' when unset or not an http(s) URL."""
    raw = _clean(PUBLIC_URL_ENV).rstrip('/')
    parts = urlsplit(raw)
    if parts.scheme not in ('http', 'https') or not parts.netloc:
        return ''
    return raw


def public_origin():
    """``scheme://host[:port]`` of ``GB_PUBLIC_URL``, or ''."""
    raw = public_url()
    if not raw:
        return ''
    parts = urlsplit(raw)
    return f'{parts.scheme}://{parts.netloc}'


def cookie_secure():
    """The session cookie is ``Secure`` when the public URL is https."""
    return public_url().startswith('https://')


def trusted_proxies():
    """How many reverse-proxy hops to trust (``GB_TRUSTED_PROXIES``); 0 when unset or invalid."""
    raw = _clean(TRUSTED_PROXIES_ENV)
    if not raw:
        return 0
    try:
        hops = int(raw)
    except ValueError:
        print(f'{TRUSTED_PROXIES_ENV}={raw!r} is not a number; no proxy is trusted')
        return 0
    return max(0, min(hops, 10))


LOOPBACK_HOSTS = ('127.0.0.1', 'localhost', '::1')


def bind_warning(host):
    """A start-up warning when proxy headers are trusted but the app listens beyond loopback, else None.

    ``GB_TRUSTED_PROXIES`` trusts ``X-Forwarded-*`` from whoever connects, so anyone who can reach the
    port directly could forge their address and host. In Docker the bind is inside the container, so
    this is a reminder to publish the port on 127.0.0.1 only (docs/runbooks/pilot-accounts.md)."""
    if trusted_proxies() and str(host).strip() not in LOOPBACK_HOSTS:
        return (f'WARNING: {TRUSTED_PROXIES_ENV} is set but the app listens on {host}. Anyone who can reach '
                'this port directly can forge X-Forwarded-* headers. Reach it only through the tunnel: bind '
                '127.0.0.1 (or, in Docker, publish the port as 127.0.0.1:5050:5050).')
    return None


def mail_backend():
    """'log' (default) or 'smtp'."""
    value = _clean(MAIL_BACKEND_ENV).lower() or 'log'
    return value if value in ('log', 'smtp') else 'log'

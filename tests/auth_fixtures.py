"""Test-only sign-in for the Flask app: no production switch turns the access checks off.

``AuthEnv`` owns a throw-away ``kestrel.db`` per test and seeds an owner account (admin, legacy
owner, terms accepted). ``tests/conftest.py`` makes every ``test_client()`` a ``FlaskClient``
that carries the owner's session cookie and the ``X-Kestrel-Client`` header, so the existing tests
reach the routes exactly as the owner does. New tests use ``anonymous_client`` and
``client_as(account)`` (see ``tests/test_auth_flow.py``).
"""
import sys
import time

import flask
from flask.testing import FlaskClient

from badminton_analysis.auth import accounts, db, tokens
from badminton_analysis.auth.mail import LogSender

OWNER_EMAIL = 'owner@example.test'
COOKIE = 'kestrel_session'
HEADER_ENVIRON_KEY = 'HTTP_X_KESTREL_CLIENT'


class AuthEnv:
    def __init__(self, db_path, monkeypatch):
        self.db_path = db_path
        self.monkeypatch = monkeypatch
        self.mail = LogSender()
        self._owner = None
        self._sessions = {}
        db.ensure_schema(db_path)

    # ---------------------------------------------------------------- accounts
    @property
    def owner(self):
        if self._owner is None:
            owner = accounts.create_account(self.db_path, OWNER_EMAIL, is_admin=True, is_legacy_owner=True)
            accounts.record_terms(self.db_path, owner.id, accounts.TERMS_VERSION)
            self._owner = owner
        return self._owner

    def account(self, email='someone@example.test', *, admin=False, terms=True):
        """A second account (not the legacy owner)."""
        account = accounts.create_account(self.db_path, email, is_admin=admin)
        if terms:
            accounts.record_terms(self.db_path, account.id, accounts.TERMS_VERSION)
        return account

    def session_for(self, account):
        if account.id not in self._sessions:
            self._sessions[account.id] = tokens.create_session(self.db_path, account.id)
        return self._sessions[account.id]

    # ----------------------------------------------------------------- clients
    def _webapp(self):
        return sys.modules.get('app')

    def attach(self, client, account=None, csrf=True):
        """Point the app at this test's database and give ``client`` the account's cookie and header."""
        app = client.application
        ctx = app.extensions.get('kestrel_auth')
        if ctx is None:                  # a Flask app a test built itself: no enforcer, nothing to do
            return client
        self.monkeypatch.setattr(ctx, 'db_path', lambda: self.db_path)
        self.monkeypatch.setattr(ctx, 'sender', self.mail)
        self.monkeypatch.setattr(ctx, 'clock', time.time)
        webapp = self._webapp()
        if webapp is not None and getattr(webapp, 'app', None) is app:
            self.monkeypatch.setattr(webapp, 'AUTH_DB_PATH', self.db_path)
        if csrf:
            client.environ_base[HEADER_ENVIRON_KEY] = '1'
        else:
            client.environ_base.pop(HEADER_ENVIRON_KEY, None)
        client.delete_cookie(COOKIE)
        if account is not None:
            client.set_cookie(COOKIE, self.session_for(account))
        return client

    def client(self, account=None, *, csrf=True, app=None):
        """A client signed in as ``account`` (None: anonymous). ``csrf=False`` omits the CSRF header."""
        app = app or self._webapp().app
        client = FlaskClient(app, app.response_class, use_cookies=True)
        return self.attach(client, account, csrf)

    def default_client_class(self):
        """The class installed as ``Flask.test_client_class``: signed in as the owner."""
        env = self

        class OwnerClient(FlaskClient):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                env.attach(self, env.owner if self.application.extensions.get('kestrel_auth') else None)

        return OwnerClient

    def install(self):
        self.monkeypatch.setattr(flask.Flask, 'test_client_class', self.default_client_class())
        webapp = self._webapp()
        if webapp is not None:
            self.monkeypatch.setattr(webapp, 'AUTH_DB_PATH', self.db_path)

# Runbook: pilot accounts (sign-in, invites, plan, tunnel)

PR 1 of `docs/superpowers/specs/2026-12-03-kestrel-phase1-pilot-foundation-design.md` (a draft; plan:
`docs/superpowers/plans/2026-12-03-kestrel-phase1-pilot-foundation.md`). After this change **every route except the
page shell, the static files and the sign-in endpoints needs a signed-in session**. In PR 1 only the owner's
account sees any data: every other account gets empty listings and 404 on every match or profile. Per-user
libraries arrive in PR 2 and 3.

Accounts, sessions and sign-in links live in one SQLite file, `<state root>/data/kestrel.db` (next to
`athletes.json`; the state root is `GB_STATE_DIR`, or the checkout). Run every command below on the host that runs
the app, with the project's Python, from the checkout folder.

## 1. First run: register the existing library under the owner account

```powershell
python -m badminton_analysis.auth.migrate --owner-email you@example.com
```

- Creates `data/kestrel.db`, the owner account (admin, "legacy owner", terms recorded as `legacy-owner`), a
  profile row for every athlete in `athletes.json`, and a match row for every video in `videos/` and every folder in
  `outputs/`.
- Safe to run again: it adds only what is missing. It refuses a different `--owner-email` from the stored one.
- `--state-dir <dir>` points it at another state root (a copy, a test folder); without it the same root as the app is used.
- Only the owner's account is an admin in the pilot: admin routes need both the admin flag and the legacy-owner flag, and there is no command to make another admin.

Until this has run the app starts, but nobody can sign in (the start-up line says so).

## 2. Invite a pilot user

```powershell
python -m badminton_analysis.auth.cli invite person@example.com
python -m badminton_analysis.auth.cli set-plan person@example.com paid     # free | paid, set by hand
```

`invite` creates a free account. The person opens the Kestrel address, types their email, and receives a sign-in
link. Only emails that already have an account receive one, and the page answers the same either way, so it never
reveals which emails exist. Accounts are created only by these commands (and, from PR 3, by a coach share).

The link works for 15 minutes and once. Using one voids the person's other open links. A session lasts 30 days and
ends at sign-out. Limits: 3 links per email per 15 minutes (extra requests are dropped silently) and 20 per
address per hour (HTTP 429).

## 3. Environment variables (put them in `.env` or the service environment; never in the repo)

| Variable | Default | Purpose |
|---|---|---|
| `GB_PUBLIC_URL` | unset | The address people use, for example the tunnel's `https://...` URL, without a trailing slash. It is the base of every emailed link, so a spoofed `Host` header cannot redirect a link. When it starts with `https`, the session cookie is `Secure`. Its origin is also accepted by the `Origin` check. Required when `GB_MAIL_BACKEND=smtp`. |
| `GB_TRUSTED_PROXIES` | `0` | Number of reverse-proxy hops to trust (`1` for one tunnel client on the host). Applies werkzeug `ProxyFix` to `X-Forwarded-For` / `-Proto` / `-Host`, so the rate limits and the `Origin` check see the real client and host. Leave it unset when nothing sits in front of the app: with it set, a client could forge those headers. |
| `GB_MAIL_BACKEND` | `log` | `log` prints the sign-in link to the server log (and the link is a bare `/auth/verify?t=...` path when `GB_PUBLIC_URL` is unset); `smtp` sends it by email. |
| `GB_SMTP_HOST` | - | SMTP server, for example `smtp-mail.outlook.com`. |
| `GB_SMTP_PORT` | `587` | STARTTLS port. |
| `GB_SMTP_USER` | - | Login name (for Outlook.com, the full address). |
| `GB_SMTP_PASSWORD` | - | Password or app password. |
| `GB_SMTP_FROM` | - | The `From:` line, for example `Kestrel <you@example.com>`. |

With Docker, `docker-compose.yml` passes these through from `.env`.

## 4. Sending the links

**Log sender (default).** Request a link on the sign-in page, find the line `[kestrel mail] to <email>` in the
server output (`docker compose logs app`), and forward the link to the person yourself. Without `GB_PUBLIC_URL` the
logged link is only a path; put the Kestrel address in front of it.

**Outlook.com by SMTP.** Set `GB_MAIL_BACKEND=smtp`, `GB_SMTP_HOST=smtp-mail.outlook.com`, `GB_SMTP_PORT=587`, and the
user, password and from address of your own mailbox. Risk: Microsoft has been retiring password (basic)
authentication for Outlook.com SMTP. If the server refuses the login, the sender logs `sign-in email was not sent`
and the person sees nothing. The options are then an app password, OAuth2 (XOAUTH2, more work in `mail.py`), or a
transactional email provider behind the same `send(to, subject, text)` interface. Until SMTP works, keep `log`.

**Gmail by SMTP.** `GB_SMTP_HOST=smtp.gmail.com`, `GB_SMTP_PORT=587`, `GB_SMTP_USER` and `GB_SMTP_FROM` both set to the
Gmail address, and `GB_SMTP_PASSWORD` set to an *app password* for that same account (Google Account, Security,
2-Step Verification on, then https://myaccount.google.com/apppasswords: 16 letters, spaces optional). The normal
account password is refused.

**When no email arrives:**
- Every `.env` edit needs `docker compose -p kestrel up -d --force-recreate app`, run from the main checkout. Run from
  a worktree, compose reads that folder's compose file and no `.env`, and mounts its empty folders.
- `auth: sign-in email was not sent (SMTPAuthenticationError 535: ...)` in the log: the server refused the user and
  password (for Gmail: a wrong address, or an app password made on another account). The reply after the code is the
  server's own text.
- `auth: no sign-in link sent (3 already sent to this address in 15 minutes)`: the per-email limit. The page shows
  the same "on its way" message either way, so it says nothing about which emails have accounts. A link whose email
  failed does not count towards the limit.
- Mail sent from a Gmail account to itself can land under Sent or All Mail rather than the inbox; check spam too.

## 5. Reaching the pilot through a tunnel

1. Start the tunnel client on the same host as the app and note its `https://` address.
2. Set `GB_PUBLIC_URL` to that address and `GB_TRUSTED_PROXIES=1`, then restart the app.
3. Open the address, sign in with a link, accept the terms (placeholder text, version `pilot-1`).
4. Browsers send an `Origin` header on writes; it must be the app's own origin or `GB_PUBLIC_URL`. A tunnel that
   rewrites the `Host` header without `X-Forwarded-Host` makes writes fail with 403 `csrf`: configure it to forward
   the host.

Anything that can reach the port without the tunnel is held to the same sign-in rules, but with
`GB_TRUSTED_PROXIES` set it could also forge `X-Forwarded-For` / `-Host` (its own rate-limit address, a fake host for the
`Origin` check). So publish the port on loopback only. For Docker, a compose override (`docker-compose.tunnel.yml`,
needs Compose 2.24+):

```yaml
services:
  app:
    ports: !override
      - "127.0.0.1:${GB_PORT:-5050}:5050"
```

run with `docker compose -f docker-compose.yml -f docker-compose.tunnel.yml up -d`. Without Docker, start the app
with `--host 127.0.0.1`. At start-up the app prints a warning when `GB_TRUSTED_PROXIES` is set and it is bound beyond
loopback (inside a container that bind is always `0.0.0.0`, so there the warning is only a reminder about the
published port).

The access log hides the value of `t=` in `/auth/verify?t=...` lines. The sign-in link itself still appears in the
log sender's output (`GB_MAIL_BACKEND=log`), by design.

## 6. Checks

- Signed out: `curl -i http://localhost:5050/api/videos` returns 401 with `"reason": "auth"`.
- `GET /healthz` is public and returns `{"ok": true}` (the Docker healthcheck uses it).
- Unsafe methods need the header `X-Kestrel-Client: 1`; the UI adds it. A `curl -X POST` without it returns 403.
- `python -m pytest tests/test_auth_route_coverage.py` fails when a route has no entry in
  `badminton_analysis/auth/policies.py`, the one file that lists who may call what.

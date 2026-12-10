# Runbook: pilot accounts (sign-in, invites, plan, tunnel)

PR 1 of `docs/superpowers/specs/2026-12-03-kestrel-phase1-pilot-foundation-design.md` (a draft; plan:
`docs/superpowers/plans/2026-12-03-kestrel-phase1-pilot-foundation.md`). After this change **every route except the
page shell, the static files and the sign-in endpoints needs a signed-in session**. Since PR 2 each account sees
only its own matches and profiles (section 7); coach sharing and "delete my data" arrive in PR 3.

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

## 7. Plans, quota, profiles and the schema upgrade (PR 2)

Every rule below marked "proposal" is an open question from the spec, not a decision. Each lives as one named
constant in `badminton_analysis/auth/proposals.py` (and the market rule in `auth/markets.py`), so changing one is a
one-line edit.

**Inviting a user (proposal: invite-only).** There is no open sign-up. An account exists only after
`python -m badminton_analysis.auth.cli invite person@example.com`. The person signs in with the emailed link,
accepts the terms, and on first run is asked to create a profile (for themselves, or for a child they are the
guardian of).

**Plans (proposal).** `free` and `paid`, set by hand: `python -m badminton_analysis.auth.cli set-plan <email> paid`.
- `strategy_report` is the only paid-only feature. A free account sees the strategy panel with a note instead of the
  Generate button, the server answers regenerate with 403 `{"reason": "plan"}`, and no strategy job is queued when
  that account's match finishes. Everything else works on both plans.
- Free quota: 2 new uploads per calendar month (UTC). A third upload answers 403 `{"reason": "quota"}` with a
  bilingual message. Soft-deleted uploads still count (no refund by deleting). `paid` is unlimited.
- Stroke and rally label writes, and the model, retrain and pipeline routes, stay admin-only (proposal), and only the
  owner is an admin.

**Profiles.** A profile is an athlete an account manages: "me", or a child the account is the guardian of. The top
bar switcher filters the library (`/api/videos?profile=<id>`) and the upload goes to the selected profile.
- Age gate (proposal, market `AU`): a person is a minor when the current year minus the birth year is 18 or less
  (only the year is stored, so this is conservative). "Me" with a minor birth year is refused (400 `minor`); "my
  child" with an adult birth year is refused (400 `adult`); a child needs the guardian consent box (400
  `guardian_consent`), which records a consent row (version `guardian-1`). The child has no account.
- Legacy profiles: the owner's five athletes have `birth_year` NULL and are treated as adults (proposal). Nothing
  asks the owner for a birth year.
- At most 10 profiles per account. Names are unique among the profiles the account can see.

**Upload ids.** A new upload is stored as `videos/m_<12 hex>.<ext>`; the file name the person chose is only kept as
the display name (`matches.original_filename`). Two accounts uploading `IMG_1270.mov` get two different ids and
never see each other's. The client file name is never used in a path.

**The schema upgrade on deploy.** `SCHEMA_VERSION` is now 5. `ensure_schema` runs the steps once at app start (and
again harmlessly):
- v3 sets the legacy owner's plan from `free` to `paid` so strategy reports keep running for the owner (a later
  `migrate` run promoting an existing account to owner sets `paid` too).
- v4 adds a unique index on `matches(id)` ignoring case (ids are folder names and Windows folders ignore case). If
  two existing rows already differ only by case the app refuses to start with `SchemaConflict` and lists them;
  nothing is changed, so remove or rename the duplicate by hand and start again. The live database has none.
- v5 adds a `done_at` column to `deletion_log` (PR 3, delete my data). Older code refuses a version-5 database
  the same way, so the rollback below needs the backup for PR 2 code as well.

Nothing else changes: the 31 legacy matches keep `profile_id` NULL and the owner as uploader, and the five profiles
stay as they are.

**Deploy steps and rollback.** The upgrade is one way: PR 1 code refuses a version-3 or later database (it answers
503, `SchemaTooNew`), so rolling the code back needs the database back too.
1. Stop the app (or `docker compose -p kestrel stop app`) and copy `data/kestrel.db` (on the NAS state root:
   `K:\kestrel\data\kestrel.db`) to `kestrel.db.before-pr2`.
2. Deploy the new image or code and start it. The upgrade runs at start.
3. Run the check below.
To roll back: stop the app, put `kestrel.db.before-pr2` back as `kestrel.db`, and start the previous image. Anything
written after the upgrade (new accounts, uploads, profiles) is lost with the copy; uploaded files stay on disk
under `videos/m_...` with no row, so only the owner would reach them.

Check after the restart:

```powershell
python -c "import sqlite3; c=sqlite3.connect(r'K:\kestrel\data\kestrel.db'); print(c.execute('select version from schema_meta').fetchall(), c.execute('select email, plan from accounts').fetchall())"
```

The version should read 3 and the owner's plan `paid`. Take a copy of `kestrel.db` first if you want a rollback.

**What each account sees.** `/api/videos`, `/api/stats`, athletes, the insights overview and the job lists are
filtered per account: a match is visible to its uploader and to the accounts with an active owner or guardian grant
on its profile (a coach grant is read-only, from PR 3). Anything with no registry row at all (a CLI run, a folder
copied in by hand) belongs to the legacy owner alone. The owner never sees another account's registered matches.
`GET /api/profiles` lists only the account's own profiles.

**Legacy matches have no profile.** The 31 matches that existed before the pilot have no profile until you assign
one (`PUT /api/matches/<id>/profile` with `{"profile_id": "<athlete id>"}`; `null` clears it, an empty string is
refused). Picking a profile in the top bar shows only the matches assigned to it, so on the owner's account a
profile looks empty until then. The switcher's first entry, "All matches" (also the default when nothing is
remembered), applies no profile filter and shows everything the account can see.

**Known limits.** Tag rename and delete change only the acting account's videos (the owner's and the owner's unregistered ones). Athletes the owner adds through
`POST /api/athletes` get no profile row, so they appear in the owner's lists but not in the switcher.

## 8. Sharing with a coach and deleting a profile's data (PR 3)

Open questions stay proposals: the coach limit below lives in `badminton_analysis/auth/proposals.py`
(`MAX_COACH_GRANTS_PER_PROFILE`, a proposal of 5 active coaches per profile; `MAX_COACH_GRANTS_PER_SHARER_PER_DAY` 5
and `MAX_ACCOUNTS_CREATED_PER_SHARER_PER_DAY` 3, proposals that count revoked grants too).

**Share with my coach.** The owner or a guardian of a profile picks it in the top-bar switcher and chooses
"Share with my coach...". Typing an email does three things in one step:
- if no account has that email, a free account is created (this is the other way, besides `cli invite`, that an
  account comes to exist, and it fits the invite-only proposal because only a signed-in owner or guardian can do it);
- the account gets a read-only `coach` grant on that one profile;
- a sign-in link is emailed with one line, "<the sharer's verified email> shared an athlete profile with you on
  Kestrel" (zh and en). It carries nothing the sharer typed: no profile name, no free text.
The answer is the same whether the address was new or already had an account (no account id, no `created`), and every
share counts against the per-address sign-in-link budget (429 `rate`). A sharer is also capped per day (429
`share_limit`), counting revoked grants, so share/revoke loops cannot mint accounts or emails. If the address already
got 3 sign-in links in the last 15 minutes the grant still stands and the dialog says no email was sent; the coach can
request a link on the sign-in page. Sharing with yourself is refused (400); sharing with an account that already
owns or guards the profile, or already coaches it, adds nothing and sends nothing (200, `already: true`). An address
whose account was deleted answers 400 `unavailable`. A coach created by a share meets the terms screen before anything
else. A coach sees only that profile's matches (never the sharer's other profiles or unassigned matches; a shared
match's record shows the other side as empty when it names a profile the coach cannot see), with `access: 'read'` on
every row; every write route answers 403 `read_only`, a plan GET by a coach never writes a file, and the UI hides the
write buttons (Record, Analyse, tags, clips, plan, strategy; rally and stroke labels and the Pipeline cancel / pause /
resume; on Players the rename, squad and delete controls). The legacy `kestrel-legacy.js` screens are not gated: the
server refuses their writes. Revoke ends access on the coach's next request (the match then answers 404); sharing again
afterwards works and adds a new grant row, the old one stays as history. Labels, models and squads stay admin-only.
Videos, outputs and templates are served `Cache-Control: private, no-store`.

**Delete my data.** The owner or guardian of a profile picks "Delete my data..." in the same menu. The dialog shows
how many matches and files will go and needs the exact profile name typed (the server checks it too: the profile id
for a profile with no name). Then, in order:
1. one transaction soft-deletes the profile and its matches and revokes every grant (everything vanishes at once),
   and writes a `deletion_log` row with ids and counts only, no names. A running or queued job on any of the matches
   refuses the delete first (409, "cancel it or wait"; this includes a relabel or re-segment run that owns the match);
   a match whose id is not one plain path segment refuses it too (409 `unsafe`); nothing is written then;
2. per match: the outputs folder, the video, the template image, rally and stroke labels, the tags entry and the match
   record are removed (files are matched ignoring case, and the delete checks afterwards that none is left; a tag,
   label or record cleanup that fails fails the step, and the match row goes last so a retry can still reach the
   rest), then the athlete leaves `athletes.json` and every reference to it in other matches is cleared (those matches
   stay; the dialog warns when other records name the athlete, e.g. an opponent);
3. the profile, grants and consents rows are removed, uploaded matches keep a scrubbed tombstone row (id, uploader and
   timestamps only) so the free plan's monthly count does not go back down, and the log row gets `done_at`.
If any step fails, or a job started between step 1 and step 2, the request answers `complete: false` (the UI says the
data is hidden and files finish at the next restart); the data is already invisible, and the **start-up sweeper**
finishes it on the next app start (it logs `Delete my data: finished N interrupted delete(s)`). The sweeper only acts
on a log row whose profile is already marked deleted (or gone): a stale open row for a live profile is left alone, and
the v5 upgrade closes every pre-existing log row. To check by hand: `select * from deletion_log where done_at is null;`.
**What a delete does not reach:** `*.corrupt-*` store backups, the SSD backups (`*.ssd-backup-*`) and NAS snapshots keep
whatever they held; remove those by hand if a deletion request must cover them.
Only matches whose profile is the deleted one are touched. On the owner's account that means the legacy matches
assigned to that profile: legacy matches with no profile, and CLI runs with no row, are never removed by this.
Deleting a whole account is not built yet (deferred).

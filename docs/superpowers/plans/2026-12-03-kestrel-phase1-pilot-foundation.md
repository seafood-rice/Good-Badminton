# Kestrel Phase 1 pilot foundation: implementation plan (draft)

Status: draft, waiting for the owner's review of the design
(`docs/superpowers/specs/2026-12-03-kestrel-phase1-pilot-foundation-design.md`). Nothing is built yet.

Three stacked PRs; each leaves the app working for the owner. Every task is test-first (write the failing
test, run it, implement, run it again). Team flow per task group: builder -> qa-reviewer -> shipper.

Test commands (from `.ai/STATE.md`):
- `PYTHONUTF8=1 ./.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider --basetemp <unique>`
  (in this worktree the venv is the main checkout's: `../../../.venv/Scripts/python.exe`)
- `node --test tests/js/*.test.mjs`

## PR 1: sign-in and enforcement (branch `claude/commercial-phase1-pilot-5d9777`)

New package `badminton_analysis/auth/`.

1. **`auth/db.py`**: `connect(path)` (busy_timeout 5000, `journal_mode=DELETE`, row factory), `ensure_schema(path)`
   with `schema_meta` version 1 and every table in spec section 4 (profiles/matches/consents/features created now,
   used from PR 2). Tests: `tests/test_auth_db.py` (schema idempotent, unique indexes hold).
2. **`auth/accounts.py`**: `create_account(email, ...)`, `get_by_email`, `get(id)`, email normalisation
   (trim, lower-case, one `@`, length <= 254). Tests: `tests/test_auth_accounts.py`.
3. **`auth/tokens.py`**: `issue_login_token(account, ip)` -> raw token (sha256 stored, 15 min, rate limits 3/email/15
   min and 20/IP/h), `redeem(raw)` -> account or None (single use, voids others), `create_session`,
   `session_account(raw)`, `end_session`. Inject a clock for tests. Tests: `tests/test_auth_tokens.py`
   (expiry, reuse, wrong token, limits, last_seen throttling).
4. **`auth/mail.py`**: `LogSender`, `SmtpSender`, `sender_from_env()`; link base from `GB_PUBLIC_URL`, SMTP refused
   without it. Tests: `tests/test_auth_mail.py` (SMTP with a fake `smtplib.SMTP`).
5. **`auth/migrate.py`** (`python -m badminton_analysis.auth.migrate --owner-email`): spec 4.1 steps; safe to
   run twice; refuses a different owner email. Tests: `tests/test_auth_migrate.py` on a tmp state root with
   athletes, videos and output folders; run twice, compare row counts.
6. **`auth/cli.py`**: `invite <email>`, `set-plan <email> free|paid`, `make-admin <email>`. Tests: `tests/test_auth_cli.py`.
7. **`auth/policies.py`**: `Policy(level, target)`, extractors (`url`, `json_video`, `job`, `profile`), and
   `POLICIES` for every current endpoint (spec 5.2). Until PR 2, match checks resolve through the legacy-owner rule
   (all existing data is the owner's).
8. **`auth/enforce.py`**: `install(app, db_path_getter, ...)`: `before_request` steps 1-6 of spec 5.1, the CSRF
   header and `Origin` check on unsafe methods, `ProxyFix` when `GB_TRUSTED_PROXIES` is set.
9. **`badminton_analysis/web/auth_routes.py`**: `POST /api/auth/link`, `GET /auth/verify`, `POST /api/auth/verify`,
   `GET /api/auth/me`, `POST /api/auth/logout`, `POST /api/consents` (terms only in PR 1).
10. **`app.py`**: `AUTH_DB_PATH = DATA / 'kestrel.db'` (getter, like `ATHLETES_PATH`), `ensure_schema` at start-up
    after the state preflight, register auth routes, install the enforcer last. Path fixes: `serve_output` checks
    the resolved file is inside `OUTPUTS / <id>`; `/api/template` drops the prefix fallback (or keeps it bounded to
    the exact `_auto_<id>` name plus a known suffix list; check callers first).
11. **`tests/conftest.py`**: autouse fixture per spec section 11 (`SignedInClient`), plus `anonymous_client` and
    `client_as(...)` helper fixtures in a new `tests/auth_fixtures.py`.
12. **`tests/test_auth_route_coverage.py`**: spec 5.3 (every endpoint has a policy; unsafe methods are not read
    levels; anonymous gets 401 on every non-public route).
13. **`tests/test_auth_flow.py`**: request link -> link logged -> verify -> `/api/auth/me` -> logout -> 401; terms
    gate (403 `reason: terms`, then 200 after consent); CSRF header missing -> 403; mismatched Origin -> 403.
14. **UI**: `core/api.js` adds `X-Kestrel-Client: 1` to every request and raises a typed `auth` error on 401;
    `legacy/kestrel-legacy.js` upload adds the header. New `views/login.js` (email form, sent message) and a terms
    panel; `main.js` boots by calling `/api/auth/me` and shows login/terms instead of the shell when needed; a
    sign-out item in the top bar. Strings `auth.*` and `terms.*` in `core/i18n.js` (zh + en). Node tests:
    `tests/js/login_view.test.mjs`, api header test in `tests/js/api.test.mjs`.
15. **Docs**: `docs/runbooks/pilot-accounts.md` (migrate, invite, set-plan, env vars `GB_PUBLIC_URL`,
    `GB_MAIL_BACKEND`, `GB_SMTP_*`, `GB_TRUSTED_PROXIES`); README pointer; `.env.example` entries if present.
16. **Verify**: full pytest, node tests, live check on port 5071 (signed-out 401, link from the server log, sign
    in, library loads, video plays). Record in `.ai/STATE.md`.

## PR 2: multi-tenant (stacked on PR 1)

1. [x] **`auth/access.py`**: `can_read_match(account, id)`, `can_write_match`, `visible_match_ids(account)`,
   `can_read_profile`, `can_write_profile`, `visible_profile_ids(account)`, using `matches` + `profile_access` +
   the legacy-owner fallback; deleted rows invisible. Tests: `tests/test_auth_access.py` (owner, guardian, coach,
   stranger, uploader, legacy, deleted).
2. [x] **Upload ids**: `/api/upload` requires `profile_id` (profile_write), checks the free quota, saves to
   `.upload-<id>.part`, inserts the row, renames. `/api/videos` and `/api/stats` filter by `visible_match_ids`, add
   `display_name`, `profile_id`, `access`; `?profile=` filter. Tests: two accounts upload `IMG_1270.mov`, get two
   ids, each sees only their own.
3. [x] **Filtered blueprints**: optional `visible_stem` / `visible_profile` getters on `insights_routes.register`
   (overview `_run_stems`, the store reduced to visible matches, unseen `athlete` -> 404; `/api/jobs` rows) and
   `athletes_routes.register` (list, match counts). `/api/jobs/slots` ids filtered. A test asserts `app.py`
   passes every getter.
4. [x] **Profiles and age gate**: `badminton_analysis/web/profiles_routes.py` `GET/POST /api/profiles`,
   `PUT /api/matches/<id>/profile`; `auth/markets.py` constant and `is_minor(birth_year, country, today)`;
   guardian consent row. `library/athletes.py` `among=` for name uniqueness. `PUT /api/matches/<id>` athlete-id and
   `part_of` checks. Tests: `tests/test_profiles_routes.py` (self adult ok, self minor 400, child minor ok with
   consent, child without consent 400, child adult 400, guardian reads/writes the child's matches, the child has no
   account).
5. [x] **Plan flag**: `auth/flags.py` `is_enabled`; strategy queueing on job completion checks
   `is_enabled('strategy_report', uploader)`; the strategy regenerate route returns 403 `reason: plan` when off.
   Tests: `tests/test_auth_flags.py`.
   Carry-overs from the PR 1 review: (a) compare ids case-insensitively (Windows folders ignore case) and make routes
   use `g.match_id` (the cleaned id) instead of re-reading the URL; (b) record each job's match stem when it is
   queued and look it up, instead of parsing `posture_` / `strategy_` prefixes from the id (a video named
   `posture_x.mp4` has the match job id `posture_x`, which `job_target` reads as match `x`).
6. [x] **Admin-only labels and models**: policy levels from spec 5.2 (already declared in PR 1; tests added here with a
   non-admin account).
7. [x] **UI**: profile switcher in the top bar (`shell/topbar.js`), "Add a child" form, upload asks which profile,
   library shows `display_name`. Strings `profile.*`. Node tests for the switcher model.
8. [x] **Verify** (2026-12-08: full pytest 3139 passed / 1 skipped, node 594 passed, live two-account check on port
   5071 with a scratch state root upgraded from a v2 database): two-account isolation test (`tests/test_auth_isolation.py`: account B gets 404 on every A match and
   profile route, sees none in listings), full pytest, node tests, live check with two accounts.

Built as a draft; deviations from the text above:
- Open questions are proposals in `auth/proposals.py` (invite-only, `strategy_report` the only paid-only feature, 2
  free uploads per UTC month, label writes admin-only, legacy profiles birth year NULL = adult).
- `auth/listings.py` is gone; the routes filter through `visible_*` getters passed from `app.py`. A schema v3 step
  sets the legacy owner's plan to `paid` (idempotent).
- `profile_id` on `/api/upload` is optional on the server (needs profile_write when given); the UI sends the selected
  or only profile. Quota is counted from `matches` rows (soft-deleted included) and re-checked at insert.
- Jobs record `match_stem` when queued; `job_target` reads that, not the id prefix.
- `display_name` is the stem for legacy rows (the owner's UI is unchanged) and the original file name for uploads.
- QA review fixes (all with tests in `tests/test_auth_review_fixes.py`): JSON and form match/profile targets are
  rewritten to the stored spelling; schema v4 adds a case-insensitive unique index on `matches(id)` (refuses to run
  when existing rows collide) and `migrate` inserts with `WHERE NOT EXISTS ... COLLATE NOCASE`; a pilot account's
  write never replaces a corrupt `athletes.json` or tag store; tag rename/delete only touch the acting account's
  videos; a profile create inserts the SQLite rows first and `athletes.json` second (rows removed if the file write
  fails); deleting an athlete soft-deletes its profile and grants and unassigns its matches; `migrate` sets the
  owner's plan to `paid`; the profile limits are checked inside the create transaction; `PUT /api/matches/<id>/profile`
  with `""` is 400.
- Known and left alone: the 404 vs 400 answer of `PUT /api/matches/<id>` for a `part_of` that names a foreign id
  lets a signed-in account learn that such an id exists (low severity: ids are random hex).
- Tests: `test_auth_access`, `test_profiles_routes`, `test_auth_flags`, `test_auth_isolation`, `test_auth_upgrade`
  (live-like DB), `test_auth_listings_wired`; node `profiles.test.mjs`, `profile_form.test.mjs`.

## PR 3: coach sharing and delete my data (stacked on PR 2)

1. **Shares**: `profiles_routes.py` `GET/POST /api/profiles/<id>/shares`, `DELETE .../shares/<account_id>`;
   creates the coach account if needed and sends a link. Tests: coach sees only shared profiles' matches, gets 403
   `read_only` on every write route, loses access on revoke (next request 404), re-share works.
2. **Delete my data**: `auth/deletion.py` (spec section 9), reusing `/api/delete` scope-`all` helpers from `app.py`
   (move them into a shared function first, behaviour unchanged, covered by `tests/test_app_delete.py`); 409 on
   active jobs; start-up sweeper. Routes `GET .../delete-preview`, `POST .../delete`. Tests on a tmp state root:
   files gone, other accounts' records keep their matches with the reference cleared, `deletion_log` has no names,
   sweeper finishes a half-done delete.
3. **UI**: share dialog, coach read-only state (write controls hidden when `access == 'read'`), delete-my-data
   dialog with name confirmation. Strings `share.*`, `delete_data.*`. Node tests.
4. **Verify**: full pytest, node tests, live check (owner shares with a coach account, coach signs in and sees the
   profile, owner revokes, coach gets an empty library; a guardian deletes a child profile and its files are gone).
   Record results in `.ai/STATE.md`; remove the Active work row after the last merge.

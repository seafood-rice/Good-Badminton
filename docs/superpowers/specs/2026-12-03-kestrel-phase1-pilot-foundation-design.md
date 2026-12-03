# Kestrel Phase 1 pilot foundation: accounts, access checks, match ids, sharing

Status: **draft for owner review (2026-12-03). Nothing here is built and nothing here is final.**
It implements Phase 1 of the draft commercialisation plan
(`docs/superpowers/specs/2026-11-22-kestrel-commercialisation-design.md`, sections 3, 4, 5, 6, 10), which is
itself a draft. Plan: `docs/superpowers/plans/2026-12-03-kestrel-phase1-pilot-foundation.md`.

## 1. Goal and done-means

Goal: about 20 pilot users can sign in with an emailed link, see only their own (or their child's) matches, share
a profile read-only with a coach, and delete their data; the owner keeps every existing result working.

Done means:
1. A signed-out request to any route except the public ones (section 5.2) gets 401.
2. Two test accounts cannot see each other's matches or profiles (404, as if they did not exist).
3. A guardian creates and manages a child profile (under 18 in Australia); the child has no login.
4. A coach sees only profiles shared with them, cannot write, and loses access when the share is revoked.
5. A test lists every route in `app.url_map` and fails if any has no declared policy.
6. Full pytest and `node --test tests/js/*.test.mjs` pass; a live check on a worktree server (port 5071).

Out of scope: billing, admin console, upload transcode, social features (no public profiles, feeds or follows;
plan section 10.1), `MarketConfig` table (one code constant instead), coach labels, training on pilot users' labels.

## 2. Proposed approach in one paragraph

The existing video stem stays the match id, so nothing on disk is renamed: `outputs/<id>/`, label files, tags,
`posture_<id>` / `strategy_<id>` job ids and `athletes.json` match keys keep working. New uploads are saved as
`videos/m_<12 hex><ext>`, with the client's filename kept only as a display name. Accounts, sessions, profiles,
grants, consents and the plan flag live in one stdlib-`sqlite3` file, `<state root>/data/kestrel.db`. One
`before_request` enforcer reads a central policy table (endpoint -> level + target) and fails closed when a route
has no entry. No new dependency: `sqlite3`, `secrets`, `hashlib`, `smtplib`, and werkzeug's `ProxyFix` (ships with Flask).

## 3. Match identity

- **Id = folder name = video stem = job/label/tag key.** Every downstream path is built from the stem, so if the
  file on disk is `<id><ext>`, nothing downstream changes.
- **Legacy results:** each existing stem becomes its own match id (`matches.legacy = 1`). No folder rename;
  `part_of` links stay valid. The migration registers every existing video and output folder.
- **New uploads:** id `m_` + `secrets.token_hex(6)` (regex `^m_[0-9a-f]{12}$`), checked unused in `matches`,
  `outputs/` and `videos/`. Saved to `videos/.upload-<id>.part`, row inserted, then renamed to
  `videos/<id><lowercased ext>`. The client filename is never used in a path (this also fixes today's
  unvalidated `VIDEOS / file.filename` in `/api/upload`).
- **Display:** `matches.original_filename`; `/api/videos` adds `display_name`, `profile_id` and `access`
  (`write` | `read`). `name` stays the id. The UI shows `display_name` where it shows the stem today.
- **"Me" in the match:** `matches.profile_id`, set at upload (form field) or later with
  `PUT /api/matches/<id>/profile`. Which side/player is "me" is read from the match record (the side whose
  `athlete_id == profile_id`, through `resolve_record`, so swapped parts work). Legacy matches have
  `profile_id = NULL` and are visible to their uploader, the owner.
- **`part_of` links:** allowed only when the writer can write both matches and both have the same `profile_id`.
- **Unregistered folders** (hand-run CLI output): visible only to the legacy-owner account, and only if the
  folder or video exists. A soft-deleted match (`deleted_at` set) is invisible to everyone.

## 4. Data model (SQLite, `<state root>/data/kestrel.db`)

Connection per call, `busy_timeout=5000`, `journal_mode=DELETE` (not WAL: the container reaches the NAS LUN
through a Docker Desktop bind mount, where WAL's shared-memory file is unreliable). `schema_meta(version)` drives
forward-only migrations.

```sql
accounts(id TEXT PK /*acc_<hex>*/, email TEXT UNIQUE NOT NULL COLLATE NOCASE,
  country TEXT NOT NULL DEFAULT 'AU', locale TEXT NOT NULL DEFAULT 'en', data_region TEXT NOT NULL DEFAULT 'au',
  plan TEXT NOT NULL DEFAULT 'free' CHECK(plan IN ('free','paid')),
  is_admin INT NOT NULL DEFAULT 0, is_legacy_owner INT NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL, deleted_at TEXT);
CREATE UNIQUE INDEX one_legacy_owner ON accounts(is_legacy_owner) WHERE is_legacy_owner = 1;
login_tokens(token_hash TEXT PK, account_id TEXT NOT NULL, created_at REAL, expires_at REAL,
  used_at REAL, requester_ip TEXT);
sessions(token_hash TEXT PK, account_id TEXT NOT NULL, created_at REAL, expires_at REAL, last_seen REAL);
profiles(id TEXT PK /* = athletes.json athlete id a_xxxxxxxx */, birth_year INT, country TEXT NOT NULL,
  guardian_managed INT NOT NULL, created_by TEXT NOT NULL, created_at TEXT, deleted_at TEXT);
profile_access(id INTEGER PK, profile_id TEXT NOT NULL, account_id TEXT NOT NULL,
  relation TEXT NOT NULL CHECK(relation IN ('owner','guardian','coach')),
  granted_by TEXT, granted_at TEXT, revoked_at TEXT);
CREATE UNIQUE INDEX active_grant ON profile_access(profile_id, account_id) WHERE revoked_at IS NULL;
matches(id TEXT PK, uploaded_by TEXT NOT NULL, profile_id TEXT, original_filename TEXT NOT NULL,
  video_file TEXT NOT NULL, legacy INT NOT NULL DEFAULT 0, created_at TEXT, deleted_at TEXT);
consents(id INTEGER PK, account_id TEXT NOT NULL, profile_id TEXT,
  kind TEXT NOT NULL CHECK(kind IN ('terms','guardian')), version TEXT NOT NULL, given_at TEXT, withdrawn_at TEXT);
features(key TEXT PK, paid_only INT NOT NULL, enabled INT NOT NULL DEFAULT 1);
deletion_log(id INTEGER PK, account_id TEXT, profile_id TEXT, matches_deleted INT, at TEXT);  -- no names
schema_meta(version INT);
```

`athletes.json` stays the store for names, squads and match records (date, players, result, `part_of`) in
Phase 1. Moving it into SQLite would rewrite `library/athletes.py` and `insights/aggregate.py`; deferred to Phase 2.

### 4.1 Migration (re-runnable)

`python -m badminton_analysis.auth.migrate --owner-email <email>`:
1. Create the schema if missing; upsert the owner account (`is_admin = 1`, `is_legacy_owner = 1`, terms consent
   recorded with version `legacy-owner`).
2. For every athlete in `athletes.json`: insert a `profiles` row with the same id (`birth_year NULL`,
   `guardian_managed 0`) and an `owner` grant to the owner account, unless they exist.
3. For every video in `videos/` and every run folder in `outputs/`: insert a `matches` row (`legacy 1`,
   `uploaded_by` owner, `profile_id NULL`, `original_filename` = the file name) unless it exists.

Running it twice changes nothing (all inserts are `INSERT OR IGNORE` keyed on the id). A second
`--owner-email` different from the stored legacy owner is refused.

### 4.2 Plan flag

`features` rows seeded by the schema (proposal: `strategy_report` paid-only). `flags.is_enabled(feature, account)`:
unknown key -> `KeyError`; `enabled = 0` -> False (kill switch); else `not paid_only or account.plan == 'paid'`.
Payment is taken by hand; the owner sets `plan` with `python -m badminton_analysis.auth.cli set-plan <email> paid`.
The free-tier upload quota (proposal: 2 matches a month) is a constant checked at upload.

## 5. Access checks

### 5.1 Mechanism

- `badminton_analysis/auth/policies.py`: `POLICIES = {endpoint: Policy(level, target)}` for every endpoint, the
  25 blueprint routes included, so the whole security surface is one file to audit.
- `badminton_analysis/auth/enforce.py`: one `app.before_request`:
  1. Look up `request.endpoint`; no policy -> 500 and a log line (fail closed).
  2. `public` passes.
  3. No valid session -> **401** `{"error": "请先登录 / please sign in", "reason": "auth"}`.
  4. Terms not accepted -> 403 `reason: "terms"` for every level except `pre_terms`.
  5. Resolve the target; a missing **or** foreign match/profile -> the same **404** `{"error": "未找到 / not found"}`.
     A coach on a write route -> 403 `reason: "read_only"` (they can already see it, so nothing leaks).
  6. Set `g.account` and `g.match_id` / `g.profile_id`.
- Levels: `public`, `pre_terms`, `signed_in`, `match_read`, `match_write`, `profile_read`, `profile_write`, `admin`.
- Who can read/write a match: the uploader (read/write); an active `owner` or `guardian` grant on
  `matches.profile_id` (read/write); a `coach` grant (read only).
- Target extractors (all use the `_safe_stem` rules: reject `/`, `\`, `..`, padding):
  `url('video_name' | 'stem')` (a video extension is stripped), `json('video')` (stem of the filename),
  `job('job_id')` (training job ids need `admin`; otherwise strip `posture_` / `strategy_` and check the match),
  `url('athlete_id')` / `url('profile_id')` (a profile).
- **Listings** are filtered, not blocked: the insights and athletes blueprints' `register()` gain an optional
  `visible_stem(stem) -> bool` / `visible_profile(id) -> bool` getter (default `None` = no filter, so blueprint
  unit tests are unchanged; `app.py` always passes it and a test asserts that).

### 5.2 Route policy table (proposal)

| Endpoint (route) | Level | Target |
|---|---|---|
| `index` `/`, `kestrel` `/kestrel`, `static`, `auth_verify_page` `GET /auth/verify` | public | - |
| `POST /api/auth/link`, `POST /api/auth/verify` | public (rate-limited) | - |
| `GET /api/auth/me`, `POST /api/auth/logout`, `POST /api/consents` | pre_terms | - |
| `GET /api/videos`, `GET /api/stats` | signed_in, filtered | - |
| `GET /api/models` | signed_in | - (booleans only) |
| `POST /api/upload` | signed_in + profile_write on form `profile_id` + quota | profile |
| `PUT /api/videos/<video_name>/tags` | match_write | url |
| `POST /api/tags/rename`, `DELETE /api/tags/<tag>` | admin | - |
| `POST /api/detect`, `/api/manual-annotate`, `/api/analyze`, `/api/clip`, `/api/posture/analyze` | match_write | json `video` |
| `GET /api/status/<job_id>`, `GET /api/posture-analyze-status/<job_id>` | match_read | job |
| `POST /api/jobs/<job_id>/cancel` / `pause` / `resume` | match_write | job |
| `GET /api/jobs/slots` | signed_in, ids filtered | - |
| `GET /api/output/<video_name>/<path>`, `GET /api/template/<video_name>` | match_read | url |
| `DELETE /api/output/<video_name>/<path>`, `POST /api/delete/<video_name>`, `GET /api/delete-preview/<video_name>` | match_write | url |
| `GET /api/technique/<v>`, `GET /api/training-plan/<v>`, `GET /api/posture/<v>`, `GET /api/posture-plan/<v>`, `GET /api/posture-report/<v>` | match_read | url |
| `POST /api/training-plan/<v>`, `POST /api/posture-plan/<v>`, `POST /api/posture-rep-clip/<v>` | match_write | url |
| `GET /api/athletes` | signed_in, filtered (squads only for admin) | - |
| `POST /api/athletes`, `DELETE /api/athletes/<id>`, squads POST/PUT/DELETE | admin | - |
| `PUT /api/athletes/<athlete_id>` | profile_write | url |
| `GET /api/matches/<stem>` / `PUT` | match_read / match_write | url |
| `GET /api/insights/overview` | signed_in, filtered (an unseen `athlete` param -> 404) | - |
| `GET /api/insights/video/<stem>`, `.../landings` | match_read | url |
| `GET /api/jobs` | signed_in, filtered (training rows admin only) | - |
| `GET /api/rally-labels/<stem>`, `GET /api/stroke-labels/<stem>` | match_read | url |
| `PUT /api/rally-labels/<stem>`, `PUT /api/stroke-labels/<stem>` | admin + match_write | url |
| `GET /api/strategy/<stem>` / `POST .../regenerate` | match_read / match_write | url |
| stroke-model and rally-model GET / retrain / rollback | admin | - |
| `GET/POST /api/profiles`, `GET/POST /api/profiles/<id>/shares`, `DELETE .../shares/<account_id>` | signed_in / profile_write | profile |
| `GET /api/profiles/<id>/delete-preview`, `POST /api/profiles/<id>/delete` | profile_write | profile |
| `PUT /api/matches/<id>/profile` | match_write + profile_write | url + json |

Labels are admin-only writes so retraining only ever sees the owner's labels, with no change to the training code,
until there is a `training_use` consent (plan Phase 3). `is_admin` gives **no** data access by itself (plan
section 3: staff "cannot browse videos freely"); the owner sees legacy data as its uploader.

The two path-handling weaknesses found on the way are fixed in PR 1: `serve_output` joins `OUTPUTS / video_name /
subpath` with no containment check, and `/api/template` falls back to a prefix match.

### 5.3 Coverage test

`tests/test_auth_route_coverage.py`: every `app.url_map` endpoint is in `POLICIES` and every `POLICIES` key exists;
a POST/PUT/DELETE route never has a read level unless it is on a short allow-list (link, verify, logout, consents);
a parametrised test calls every route with placeholder arguments as anonymous (expects 401 or public) and as a
second account (expects 404 on match/profile targets).

## 6. Sign-in

- **Magic link:** 32-byte token, stored as sha256, 15 minutes, single use; using one voids the account's other
  open tokens. `GET /auth/verify?t=` renders a page whose button POSTs `/api/auth/verify`, so email link scanners
  cannot use up the token. The link base is `GB_PUBLIC_URL` (required when SMTP is on): a URL built from the Host
  header would let an attacker get a victim emailed a link to the attacker's domain.
- **Senders** (`badminton_analysis/auth/mail.py`): `LogSender` (default; dev and tests print the link) and
  `SmtpSender` (`smtplib`, `GB_SMTP_HOST/PORT/USER/PASSWORD/FROM`); `GB_MAIL_BACKEND=log|smtp`. A provider-API
  sender can be added behind the same `send(to, subject, text)` interface once the owner picks one.
- **Who can request a link:** emails that already have an account: created by the owner with
  `python -m badminton_analysis.auth.cli invite <email>`, or by a coach share. The response is always 200, so it
  does not reveal which emails exist.
- **Rate limits** (counted from `login_tokens`): 3 per email per 15 minutes (extra requests silently dropped),
  20 per IP per hour (429). Behind a proxy, `ProxyFix` with `GB_TRUSTED_PROXIES`.
- **Session:** server-side `sessions` table (revocable on logout, delete or abuse), cookie `kestrel_session` =
  `secrets.token_urlsafe(32)` stored as sha256; HttpOnly, `SameSite=Lax`, `Secure` when `GB_PUBLIC_URL` is https;
  30 days absolute; `last_seen` written at most every 5 minutes.
- **CSRF:** every unsafe method needs the header `X-Kestrel-Client: 1` (cross-origin JS cannot set it without CORS,
  including other ports on this `0.0.0.0` host, which count as same-site), and a mismatched `Origin` is refused.
  `api.js` and the legacy upload in `static/kestrel/legacy/kestrel-legacy.js` add the header. `<video src>` and CSS
  `url()` GETs carry the cookie on their own.

## 7. Profiles, age gate, consent

- `POST /api/profiles {for: 'self' | 'child', name, birth_year, guardian_consent_version?}` writes `athletes.json`
  first, SQLite second (a half-failed create leaves an orphan athlete no one can see; delete runs in reverse).
- Market rule as a code constant: `MARKETS = {'AU': {'guardian_under': 18}}`. Only the birth year is stored, so the
  rule is conservative: minor if `current_year - birth_year <= 18` (someone turning 18 this year counts as a minor
  until next year).
  - `self` + minor -> 400 (the terms consent includes "I am 18 or older").
  - `child` + minor -> `guardian_managed = 1`, relation `guardian`, and the request must carry the guardian consent
    version, stored as a `consents` row.
  - `child` + adult -> 400 ("adults sign in themselves").
- Terms consent: on first sign-in the UI shows the terms (placeholder text, version `pilot-1`) and posts
  `/api/consents {kind: 'terms', version}`; until then every non-`pre_terms` route returns 403 `reason: terms`.
- Name uniqueness in `library/athletes.py` is global today (`_name_taken`), so two users' "Tom" would 409; create
  and rename gain `among=<visible ids>`.
- `PUT /api/matches/<id>` rejects an `athlete_id` the writer cannot see (400) and a `part_of` target the writer
  cannot write (404). New users' opponents are free-text `{name}` only.

## 8. Share with my coach

- `POST /api/profiles/<id>/shares {email}` (profile_write): creates a free account for the email if none exists,
  adds a `coach` grant, and sends a sign-in link with a one-line "<name> shared a profile with you".
- `GET /api/profiles/<id>/shares` lists active coach grants; `DELETE /api/profiles/<id>/shares/<account_id>` sets
  `revoked_at`. Access stops on the next request (grants are read per request).
- Coaches are read-only: every write level returns 403 `reason: read_only`; the UI hides write controls when
  `access == 'read'`. A coach account with no grants sees an empty library. No messaging, no coach labels (plan
  section 3 and 10.1).

## 9. Delete my data

`GET /api/profiles/<id>/delete-preview` (counts) and `POST /api/profiles/<id>/delete {confirm: <profile name>}`:
1. One transaction: set `deleted_at` on the profile and on its matches (`profile_id = id`), revoke its grants.
   Everything is invisible at once (fails closed).
2. Refuse with 409 if any `<id>`, `posture_<id>` or `strategy_<id>` job is active (the UI offers to cancel).
3. Per match, reuse the scope-`all` path of `/api/delete`: `outputs/<id>/` (strategy, clips, posture inside it),
   the video file, `templates/_auto_<id>.png`, `data/rally_labels/<id>.json`, `data/stroke_labels/<id>.json`, the
   tags entry and the match record.
4. Remove the athlete from `athletes.json`; in other accounts' match records that name this profile as an opponent
   or partner, replace the reference with `None` (those matches stay).
5. Hard-delete the rows; keep a `deletion_log` row with no names. A start-up sweeper retries matches whose
   `deleted_at` is set but whose files are still on disk.

Deleting the whole account = delete each profile it owns or guards, then the account's consents, sessions and row.

## 10. UI (Kestrel, en + zh)

- **Login screen:** `main.js` renders it when `/api/auth/me` (or any call) returns 401: email field, "Email me a
  sign-in link", a neutral "If that email has an account, a link is on its way" message. `/auth/verify` page with
  one "Sign in" button.
- **Terms screen** on first sign-in (`needs_terms`).
- **Profile switcher** in the top bar: the account's profiles with their relation (me / child / shared with me);
  picking one filters the library (`/api/videos?profile=<id>`) and is remembered in prefs. "Add a child" form with
  birth year and the guardian consent checkbox.
- **Share-with-coach dialog** on a profile: email field, active coach list, Revoke.
- **Delete my data** in the profile menu: preview counts, type the profile name to confirm.
- Read-only state for coach views. All strings in `static/kestrel/core/i18n.js` for zh and en
  (`tests/js/i18n.test.mjs` enforces parity).

## 11. Tests (no production bypass)

- `conftest.py` autouse fixture: point `app.AUTH_DB_PATH` at `tmp_path`, seed an owner account (admin, legacy
  owner, terms accepted), and set `app.app.test_client_class` to a test-only `FlaskClient` subclass that sends that
  owner's session cookie and the `X-Kestrel-Client` header. Existing tests then see their fixture stems through the
  legacy-owner fallback and admin routes through `is_admin`.
- Blueprint tests that build their own Flask app have no enforcer; the new getters are optional, so they do not change.
- New tests use `anonymous_client` / `client_as(account)` fixtures for the done-means cases in section 1.

## 12. Stacked PRs

1. **Sign-in and enforcement:** schema, migration, sessions, magic link, senders, invite CLI, policy table,
   enforcer, coverage test, conftest client, login and terms screens, the two path fixes. Owner-only invites;
   the owner sees everything as today.
2. **Multi-tenant:** upload ids and `display_name`, filtered listings, profiles with the age gate and guardian
   consent, profile switcher, plan flag, admin-only labels, athlete-id validation, per-account name uniqueness.
3. **Coach and delete:** shares and revoke, read-only UI state, delete-my-data with the sweeper, their strings.

Each PR leaves the app working for the owner.

## 13. Risks and trade-offs

- Two stores (`athletes.json` and SQLite) with best-effort ordering instead of one transaction. SQLite decides
  access, so a failure leaves an orphan no one can see, not a leak.
- Legacy-owner fallback: any unregistered folder belongs to the owner, so uploads must always insert their row.
- Legacy profiles have no birth year: a junior in the owner's library counts as an adult until the owner sets one.
- One process on the 4090: no per-user fairness; one heavy pilot user can fill the queue.
- A session lookup on every request (video range requests included): one indexed SQLite read, fine for 20 users.
- Several open branches touch `app.py`, `badminton_analysis/web/` and `static/kestrel/core/i18n.js`
  (`python scripts/ai_overlap.py`); most look stale or already squash-merged. PR 1 adds `before_request` and
  new modules rather than editing route bodies, to keep merges small.

## 14. Open questions for the owner

Owner's answers so far (2026-12-03) to questions 1-3; still a draft plan:

1. Email provider and sender address: the owner's Outlook.com (Hotmail) address, kept in `.env`
   (`GB_SMTP_FROM`, `GB_SMTP_USER`), never in the repo. SMTP host `smtp-mail.outlook.com:587` with STARTTLS.
   Risk: Microsoft has been retiring password (basic) authentication for Outlook.com SMTP; if the server refuses
   the login, the options are an app password, OAuth2 (XOAUTH2, more work) or a transactional provider behind the
   same `send()` interface. Until SMTP works, the log sender stays the default and the owner forwards links by hand.
2. Admin rights: the owner's account is the only admin in the pilot.
3. How the pilot is reached: a tunnel for now. `GB_PUBLIC_URL` is the tunnel's https URL (so the cookie is
   `Secure`); the tunnel client connects from the host itself, so `GB_TRUSTED_PROXIES=1` makes `ProxyFix` trust one
   hop of `X-Forwarded-For` / `-Proto` / `-Host` for rate limits and the `Origin` check.

Still open:

4. Invite-only sign-up (proposed) or open sign-up?
5. Which features are paid (strategy report? stroke breakdown?) and the free quota (2 matches a month?).
6. May pilot users label strokes and rallies? Proposed: no, owner only, until there is a `training_use` consent.
7. Are any people in the existing `athletes.json` under 18? If so they need a birth year and a guardian.
8. Keep consent and deletion records after "delete my data" (proposed: a name-free `deletion_log` only; legal
   advice pending per plan section 9 Q7)?

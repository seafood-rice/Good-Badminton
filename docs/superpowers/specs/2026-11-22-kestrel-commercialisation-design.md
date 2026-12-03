# Kestrel commercialisation: accounts, roles, feature flags, phased plan

Status: draft from a product brainstorm (2026-11-22). Nothing here is built and nothing here is final.
Numbers marked **(proposal)** are starting points for the owner to confirm, not measurements.

## 1. Working assumptions (draft, not final)

| Topic | Current draft |
|---|---|
| Who pays | The player (consumer app). Coaches use it for free. |
| First customer | Both adult recreational/club players **and** parents of junior players. |
| Core modelling rule | **An account is not an athlete.** The account signs in and pays; the athlete profile is the person in the video, whose data it is. |
| Sequencing | Test willingness to pay with a small pilot before building the full role/billing system. |
| Launch market | **Australia first** (pilot and paid launch), then expand globally market by market (section 10). |

## 2. Where Kestrel is today (why this is more than "add a login")

- No authentication anywhere. About 58 HTTP routes (33 in `app.py`, 25 in `badminton_analysis/web/`), all open.
- State is JSON files under `data/` (athletes, tags, labels, settings) guarded by process locks
  (`_TAGS_LOCK`, `_ATHLETES_LOCK`, ... in `app.py`); results are folders `outputs/<stem>/`, keyed by
  video filename stem. Two users who upload `IMG_1270.mov` would collide.
- One RTX 4090 host, local Ollama (`qwen3.8:27b`) for the strategy report (a singles run took 832 s for en+zh).
- Source footage so far: 4K60 DJI clips of 5-10 min, filmed from behind a baseline; some needed manual court marking.
- Stroke and rally models retrain from the owner's labels and are kept only if they beat the live model
  (`badminton_analysis/models/store.py`). With many users, whose labels train the shared model becomes a policy question.

## 3. Roles

| Role | Who | Can |
|---|---|---|
| **Account owner** | An adult player | Upload; see and manage their own profile; share it with coaches; pay. |
| **Guardian** | A parent | Same as the account owner, for one or more child profiles (and their own profile if they play). Gives consent for the child. |
| **Coach** | Free account | Read-only access to profiles that were shared with them; can add notes/labels only if the profile's controller allows it. No in-app messaging with child profiles in v1. |
| **Platform admin** | Kestrel staff | Manage plans, flags and markets; handle deletion/export requests; support "view as user" only with a stated reason, recorded in an audit log the user can see. Cannot browse videos freely. |

Child profiles have **no login** in v1. In Australia every profile under 18 is guardian-managed (section 10.2
explains why 18 rather than 15 or 16). At 18 the athlete can claim the profile and keep its history (later phase);
other markets set their own age in `MarketConfig`.

## 4. Data model (sketch)

```
Account           id, email, country, locale, data_region, created_at, plan_id, deleted_at
MarketConfig      country, launched: bool, languages, currency, tax_rate, prices_include_tax,
                  guardian_managed_under_age, data_region, legal_doc_versions
AthleteProfile    id, display_name, birth_year, handedness, is_minor (derived), created_by_account
ProfileAccess     profile_id, account_id, relation: owner | guardian | coach,
                  granted_by, granted_at, revoked_at, can_label: bool
Consent           profile_id, account_id, kind (terms, guardian, training_use), version, given_at, withdrawn_at
Match             id, uploaded_by_account, profile_id ("me" in the video), side/slot of "me",
                  storage keys (raw video, derived outputs), retention_until
Plan              id, name, price, match_credits_per_month, profiles_included
Entitlement       plan_id, feature_key, limit (nullable)
CreditLedger      account_id, delta, reason, match_id, at
FeatureFlag       key, kind: release | market | kill, default, rules (json)
AuditLog          actor_account, action, target (profile/match), reason, at
```

Rules:
- Every read of match or profile data checks `ProfileAccess` (an active owner, guardian or coach grant). This is
  the multi-tenancy boundary; all ~58 routes have to go through it.
- `outputs/<stem>/` becomes `outputs/<match_id>/` (or object storage keyed by match id). Stems stop being identifiers.
- Only "me" is analysed and shown by default. Opponents and partners are not tracked into anyone's profile;
  other people in the frame are not linked to accounts.
- Move from JSON files to SQLite first (stdlib, boring, enough for the pilot), Postgres when there is more than one app host.

## 5. Feature flags: three different things

| Kind | Purpose | Example | Lifetime |
|---|---|---|---|
| **Entitlement** (plan) | What a paying plan includes | Strategy report and stroke breakdown on paid plans only; free = 2 matches/month | Permanent, tied to billing |
| **Market** | Where and in which language a feature is released | Australia only, English first (zh already built, offered as a second language); strategy report only in languages whose LLM output was reviewed | Long-lived |
| **Release / rollout** | Ship dark, then widen | New stroke model for 5 % of matches, compare, widen or roll back | Short-lived; delete after full release |
| **Kill switch** | Protect cost and quality | Turn off the strategy report if GPU queue > N minutes; hide a feature with a quality incident | Permanent, rarely flipped |

Check order for a feature on a request: kill switch -> market (account country) -> release rule
(per-account hash bucket, allowlist) -> entitlement (plan, credit balance). One table plus a small
`flags.is_enabled(feature, account)` helper, and a "Labs / beta" label shown in the UI for features whose
accuracy has not been measured yet (rally outcomes, stroke classifier, landing depth). No third-party flag service yet.

## 6. Phased plan

### Phase 0 - Measure (about 1-2 weeks, no user-facing build)

1. GPU seconds per minute of video for the full pipeline at 720p, 1080p and 4K, with and without the strategy report.
   This sets the price floor.
2. Run 5-10 phone-filmed matches (not DJI, not broadcast), including a few filmed from tournament stands.
   Measure: share analysed with no manual court marking, share usable at all.
3. Decide the minimum input resolution the pipeline needs (drives the client-side transcode and upload size).

Exit: a cost-per-match number and a usable-video rate for phone footage.

### Phase 1 - Paid pilot (about 20 users)

Goal: learn whether amateurs and parents will film properly, come back, and pay.

Build only:
- Email magic-link login (no passwords).
- Account + athlete profiles, with the owner and guardian relations, and the age gate at profile creation.
- `ProfileAccess` checks on every route; match ids instead of stems.
- "Share with my coach": a read-only link or free coach account for one profile, revocable.
- Consent capture (terms, guardian consent) and "delete my data".
- One flag: free vs paid. Payment taken by hand (payment link or invoice), no billing integration.
- A one-page filming guide (camera position, height, tripod/fence clamp).
- Processing stays on the 4090.

Cohort: about 10 adult players + about 10 parent-and-child pairs, measured separately.

Success bars **(proposal, per segment)**:
- Usable video as filmed (no re-shoot): >= 70 %.
- Third match uploaded without a reminder: >= 50 %.
- Paid after their second match: >= 30 %.

Exit: either segment clears its bars -> Phase 2 for that segment first. Neither -> fix filming/value before building more.

### Phase 2 - Paid launch

- Billing integration (subscription with match credits, family plan covering N profiles); `CreditLedger`.
- Full flag system: entitlements, markets, staged rollout, kill switches; admin screen to change them.
- Platform admin console: plans, flags, deletion/export requests, audited "view as".
- Upload pipeline: client-side transcode to the Phase 0 resolution, resumable uploads.
- Automatic court detection target from Phase 0, plus a "drag the four corners" fallback in the UI.
- Coach accounts with multiple shared profiles; optional coach labels if the profile allows.
- Legal for Australia (section 10.1): privacy policy and collection notice, Children's Online Privacy Code
  compliance, consumer-law-compliant subscription terms, GST; a privacy impact assessment (video and pose data of
  minors); retention (proposal: delete raw video after 90 days, keep derived results until the account is deleted).
- Hosting in Australia (storage and GPU processing) so no personal data leaves the country.
- Encrypted storage of raw video; keep personal data out of logs.

### Phase 3 - Scale

- GPU job queue across several machines or cloud GPUs; per-plan priority.
- Native mobile app (record with an on-screen court overlay, upload in the background).
- Child profile handover at 16/18.
- Club/academy tier (org admin, bulk coach seats) if coaches ask for it.
- Model training on customer labels, only with `training_use` consent; the owner's test sets stay the keep/reject
  judge, so a user's labels cannot make the shared model worse.

## 7. Parked (not now)

- Org/club tenancy as the primary model (revisit if coaches become buyers).
- Coach-child messaging, social feed, leaderboards.
- On-prem box for clubs (Docker image exists, but licensing and offline flags are a different product).
- Opponent claiming their own tracking from someone else's upload.
- Third-party auth or flag services; revisit when there are 2+ app hosts or a team.

## 8. Risks

1. **Riskiest assumption:** amateurs and parents will repeatedly film full matches from a usable position and pay for
   the result. Parents at tournaments often cannot choose where to stand.
2. GPU and LLM cost per match vs a consumer price (about AUD 12-18/month incl. GST **(proposal)** leaves about
   AUD 3 per match at 4 matches/month).
3. Accuracy claims: several bars are unmeasured (rally outcomes, stroke classifier, landing depth). Ship them as Labs.
4. Children's data: Australia's Children's Online Privacy Code is due to be registered by 10 Dec 2026 with its start
   date and final text not yet known; other markets differ (US 13; EU 13-16 by country). A breach would be serious.
5. Adding social features (public profiles, feeds, follows) could bring Kestrel under Australia's under-16
   social media minimum age law (section 10.1).
6. Large uploads from phones fail without client transcode and resume.

## 9. Open questions for the owner

1. Launch markets and languages. Current draft (2026-11-27): Australia first, then global (section 10).
2. Price model: subscription with credits, or pay per match.
3. Where raw video lives in Phase 2 (the GPU box's disk vs object storage) and for how long.
4. Build magic-link login in Flask or use a managed auth provider. Recommendation: build it for the pilot
   (small, no new dependency beyond an email sender), revisit in Phase 2.
5. Success bars in Phase 1: confirm or change the proposals.
6. Where the 4090 pilot host is. If it is outside Australia, pilot users' video is sent overseas and the
   collection notice has to say so (APP 8); Phase 2 moves processing to Australia either way.
7. Get Australian privacy/consumer legal advice before the paid launch (not needed to start Phase 0).

## 10. Australia first, then global

Not legal advice. Points to confirm with an Australian privacy lawyer before the paid launch.

### 10.1 What Australia changes

| Area | What applies | What Kestrel does |
|---|---|---|
| Privacy | Privacy Act 1988 and the Australian Privacy Principles: privacy policy (APP 1), collection notice (APP 5), overseas disclosure (APP 8), security (APP 11); Notifiable Data Breaches scheme. The small-business turnover exemption should not be relied on: health-like data and children's data make it risky, and the market expects compliance. | Privacy policy and in-app collection notice at sign-up and upload; store and process in Australia from Phase 2; a breach response runbook. |
| Children | **Children's Online Privacy Code** (OAIC): the exposure draft (31 Mar 2026) covers services likely to be accessed by children; registration is due by **10 Dec 2026**, start date not confirmed as of the last OAIC update found (Aug 2026). Australia has no fixed digital-consent age; OAIC guidance looks at a child's capacity. | Treat everyone under 18 as a child: guardian-managed profile, private by default, minimum data collected, no behavioural advertising, no data sold. Re-check the final Code text when it is registered and before Phase 1 starts. |
| Social media minimum age | Since 10 Dec 2025, age-restricted social media platforms (sole or significant purpose is social interaction between users) must stop under-16s having accounts. | Keep Kestrel an analysis tool: no public profiles, feeds, followers, likes or comments between users. Sharing is private, to named coaches only. Re-check before adding any social feature. |
| Consumer law | Australian Consumer Law: consumer guarantees, unfair contract terms, clear subscription and cancellation terms, prices shown as the total. | Easy cancel in-app; refund the credit automatically when a video cannot be analysed; prices shown in AUD including GST. |
| Tax | GST of 10 % on digital services once registered (turnover threshold AUD 75,000). | Prices include GST; billing provider handles tax invoices. |
| Coaching children | Coaches of children generally need a Working With Children Check (state-based). | Optional: coach profile shows a self-declared WWCC; the guardian decides whether to share. Kestrel does not verify in v1. |

Channels for the pilot: club and state badminton associations, junior development programmes, and the
Chinese-speaking badminton community (the zh UI already exists).

### 10.2 Why guardian-managed until 18 in Australia

There is no fixed digital-consent age, the Children's Code is not final, and pose and video data of minors is
sensitive. Guardian-managed until 18 is the cautious default and is simple to build (one rule). It can be relaxed to
16 or 15 later through `MarketConfig.guardian_managed_under_age` if the final Code and legal advice allow it, without
changing the data model.

### 10.3 Going global, one market at a time

Each new market is a row in `MarketConfig` plus legal work, not a code change:

1. Pick the market with demand (signups from the waitlist by country) and a legal path.
2. Set its consent age, languages, currency, tax and data region.
3. Publish its legal documents; flip `launched`.

Known differences to plan for: EU (GDPR, consent age 13-16 by country, likely an EU data region), UK (Age
Appropriate Design Code), US (COPPA under 13; state privacy laws), Asian markets with large badminton player bases
(their own privacy laws, zh UI already built). Store `data_region` on every account from day one so data for a later
region can be kept apart without a migration.

Sources: [OAIC Children's Online Privacy Code](https://www.oaic.gov.au/privacy/privacy-registers/privacy-codes/childrens-online-privacy-code),
[OAIC exposure draft release](https://www.oaic.gov.au/news/media-centre/oaic-releases-exposure-draft-of-the-childrens-online-privacy-code),
[eSafety: social media age restrictions FAQs](https://www.esafety.gov.au/about-us/industry-regulation/social-media-age-restrictions/faqs),
[eSafety: what the restrictions mean for sport organisations](https://www.esafety.gov.au/communities/sport/what-do-social-media-age-restrictions-mean-for-sport-organisations).

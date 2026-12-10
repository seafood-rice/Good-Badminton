# Good Badminton - Project State

The one file any AI tool (Claude, Codex, other) reads first. Facts here are a starting point:
Git and the filesystem win over this file if they disagree.

## How we work (5 rules)

1. **`main` is protected.** Work on a branch (`claude/<feature>` or `codex/<feature>`), open a PR
   against the fork's `main`; the owner merges. Never push or commit to `main`.
2. **One feature = one branch (+ worktree if others are active).** Nothing to claim or hand over:
   to take over, check out the branch and read its row below.
3. **Before editing, find overlap:** `python scripts/ai_overlap.py <path-prefix> ...`. It lists
   other unmerged branches and worktrees touching those paths. It only warns, never blocks. If
   it reports overlap, rebase on or coordinate with that branch (or pick other files).
4. **Keep your row current** in "Active work" below: feature, branch, paths, next action. Update
   it in the same commit as the work. Delete the row when the PR merges. Long detail goes in the
   feature's spec/plan under `docs/superpowers/`, not here.
5. **Record verification honestly:** command, result, commit. If not run, say so.

## Project

Badminton match video analysis (Flask app + Kestrel UI, `badminton_analysis/` package): court
detection, player/shuttle tracking, rally and stroke recognition, posture report.

- **Run the app:** `python app.py` (port 5050; `--host` defaults to `0.0.0.0`).
- **Tests:** `PYTHONUTF8=1 ./.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider --basetemp <unique>`
  (about 10 min; 1357 passed, 3 skipped at `33c86be`; the 3 skips need Windows symlink privilege).
- **Remotes:** `origin` = fork `seafood-rice/Good-Badminton` (push here); `upstream` =
  `qwpyyx/Good-Badminton` (fetch-only; nothing proposed upstream).
- **Never commit:** `BirdEye Prototype.html` (untracked, repo root); `data/` (gitignored).

## Direction

Per-player scoring of 7 techniques is the goal; detection comes first, full coverage, ranges
calibrated on pro footage. Sub-project B (full-match stroke recognition, spec
`docs/superpowers/specs/2026-07-29-match-stroke-recognition-b-design.md`): B1 and B11 (rally
detection) merged; B2-B10 not yet planned. Learned hit detection (part 1 of technique scoring)
merged as #13; its dead-time gap builder (`--gaps`) and the `/` -> Kestrel serving tweak are merged too; retraining continues on its branch.

## Active work

| Feature | Branch | Paths it touches | State / next action |
|---|---|---|---|
| learned-hit-detection | `claude/learned-hit-detection` | `badminton_analysis/stroke/`, `system.py`, `stroke_recog/recognizer.py`, `shuttle_track/tracknet.py`, `third_party/tracknet/`, `static/kestrel/legacy/kestrel-legacy.js`, `main.py`, `app.py`, `scripts/*hit*`, `scripts/shuttleset_labels.py`, `tests/test_hit_*` | First model on owner's Axelsen labels: recall 0.80, precision 0.67 (bar 0.60 / 0.70), hitter 0.88. Dead-time rebuild runs detached (`data/hit_dataset_gaps/build.log`; `stop_build.ps1` / `resume_build.ps1` there). Next: when it shows BUILD DONE, retrain on `data/hit_dataset` + `data/hit_dataset_gaps` (val Sindhu), re-score the 4 Axelsen stretches. Spec/plan: `docs/superpowers/*/2026-10-04-learned-hit-detection*`. `app.py` now serves `kestrel.html` at `/` and binds `0.0.0.0` (merged). Note: claude/stroke-timeline-mismatch-2bfb29 deletes stroke_recog/; rebase before touching it. |
| split-match-linking | `claude/match-split-side-change-58a409` | `badminton_analysis/library/athletes.py`, `insights/aggregate.py`, `web/athletes_routes.py`, `app.py` (`_forget_match_record`), `static/kestrel/views/matches.js`, `static/kestrel/core/i18n.js` | Spec `docs/superpowers/specs/2026-10-21-split-match-linking-design.md`. Built: link a video as part N of a match (manual, sides-swapped flag); one expandable Matches row. Verified 2026-10-21: full pytest 2047 passed / 2 skipped, `node --test tests/js/*.test.mjs` 280 passed, live UI + API check on seeded data. Next: owner review/merge of the PR; then delete this row. Follow-ups: explicit `{part_of: null}` unlink (stale-tab safety), `has_record` flag on overview rows (UI guesses today). |
| kestrel-design-review | `claude/kestral-design-review-1a26ab` | `static/kestrel/tokens.css`, `widgets.css`, `core/i18n.js`, `views/matches.js`, `views/workspace*.js`, `widgets/strokemodel.js`, `widgets/rallymodel.js`, spec `2026-10-19-kestrel-telemetry-ui-design.md` 6.3 | Design review fixes: day status colours darkened to >= 4.5:1 chip text (spec 6.3 updated), Chinese serif fallback, score/winner conflict flag, no-wrap score cells, tab strip scrollbar, copy (击球 not 笔画, plain tracking note, model date), confirm before model rollback. Verified 2026-11-14: `node --test tests/js/*.test.mjs` 555 passed; live check on a worktree server (port 5071). Not run: full pytest (no Python changed). Next: owner review/merge; then delete this row. |
| kestrel-commercialisation | `claude/kestrel-commercialization-plan-457099` | `docs/superpowers/specs/2026-11-22-kestrel-commercialisation-design.md` | Draft plan only, nothing built or final: player-paid consumer app for adults and parents, Australia first then global (spec section 10); account != athlete profile; owner/guardian/coach/platform-admin roles; entitlement/market/rollout/kill flags; phases 0 (measure GPU cost + phone-footage usable rate) -> 1 (20-user paid pilot) -> 2 (launch) -> 3 (scale). Next: owner answers spec section 9 (Q1 market has a draft answer) and runs Phase 0. |
| commercial-phase1-pilot | `claude/commercial-phase1-pilot-5d9777` | design `docs/superpowers/specs/2026-12-03-kestrel-phase1-pilot-foundation-design.md`, plan `docs/superpowers/plans/2026-12-03-kestrel-phase1-pilot-foundation.md`; when built: new `badminton_analysis/auth/`, `web/auth_routes.py`, `web/profiles_routes.py`, `app.py`, `web/insights_routes.py`, `web/athletes_routes.py`, `library/athletes.py`, `static/kestrel/core/api.js`, `core/i18n.js`, `main.js`, `shell/topbar.js`, `tests/conftest.py` | Draft plan, 3 stacked PRs. PR 1 built (sign-in + access check): magic-link login (log sender default, SMTP via env), server-side sessions in `<state>/data/kestrel.db`, fail-closed policy table on every route (`auth/policies.py`, coverage test), only the legacy owner sees match data, admin = owner only, `/healthz` public for the Docker healthcheck, login/terms UI. Verified 2026-12-04: full pytest 3032 passed / 1 skipped, `node --test tests/js/*.test.mjs` 574 passed, live check on port 5071 with a scratch state root (owner sign-in, video plays, second account: terms gate, empty library, 404 on owner matches). PR 1 merged (#52), live on 5050 since 2026-12-04 (owner migrated; links sent through Gmail SMTP, runbook `docs/runbooks/pilot-accounts.md`). Branch `claude/smtp-error-log`: a failed send logs the SMTP server's reply (was only `SMTPServerDisconnected`) and no longer counts towards the 3-per-email limit; verified 2026-12-05 with auth + app tests (591 passed; full suite not run); merged as #53. PR 2 (multi-tenant, #54) merged and live on 5050 as image gpu-67e472874a together with PR 1: each account sees only its own profiles and matches, uploads get `m_<hex>` ids, plan/quota flags (proposals in `auth/proposals.py`), schema v3 and v4 (verified 2026-12-08, full pytest 3139 passed / 1 skipped, live two-account check on port 5071). PR 3 on branch `claude/pilot-coach-delete` (built and verified, not merged): share a profile with a coach (`auth/shares.py`, read-only coach grants, share email), delete my data (`auth/deletion.py`, schema v5 `deletion_log.done_at`, start-up sweeper), coach read-only UI, share and delete dialogs. QA review fixes applied 2026-12-10 (share route no longer leaks account existence, per-IP and per-sharer caps, share email names only the sharer; delete refuses unsafe ids, matches files ignoring case, strict cleanup, sweeper trusts only soft-deleted profiles; read-only gating for labels, pipeline and players; private no-store file headers). Verified so far: second review fixes applied 2026-12-10 (caps refuse every address alike, shares in their own per-account rate bucket, job rows carry `access`); `pytest tests/test_app_*.py tests/test_auth_*.py tests/test_profiles_routes.py tests/test_library_*.py` 1069 passed, `node --test tests/js/*.test.mjs` 614 passed; verified 2026-12-10: full pytest 3202 passed / 1 skipped, node 614 passed, live check on a worktree server with a scratch `GB_STATE_DIR` upgraded from v4 (a guardian shares a child profile with a coach, the share email names only the sharer, the coach is held by the terms gate then sees only that profile read-only with 403 `read_only` on writes, revoke leaves the coach no profiles and 404, the guardian deletes the child profile: video, rows and names gone, name-free `deletion_log` row done, the owner's match untouched); the live check ran before the second review round, which is covered by tests only. Deferred: delete a whole account; read-only gating of the legacy `kestrel-legacy.js` screens (the server refuses their writes). Next: owner review and merge, deploy (back up `data/kestrel.db` first: PR 2 code refuses a v5 database), then delete this row. |
| commercialisation-phase0-measure | `claude/commercial-phase0-measure-d015bd` | `scripts/measure_pipeline_cost.py`, `docs/superpowers/plans/2026-12-03-commercialisation-phase0-results.md`, `docs/superpowers/plans/2026-12-03-phase0-data/` | Phase 0 of the draft commercialisation plan: GPU time per video minute at 720p/1080p/4K (+30 fps, nonoverlap, yolo-pose levers), strategy report cold/warm, auto court detection on every library video, cost per 40-min match vs the draft AUD 12-18/month. Timings run in the `kestrel` container on 60 s clips in `/tmp/phase0`, only when the job slots are empty and the GPU is idle. Measured 2026-12-03/04 (results doc, raw JSON in `docs/superpowers/plans/2026-12-03-phase0-data/`): 4K60 4244 s per video min, 720p30 635, 720p30 nonoverlap 393 (4.4 h per 40-min match); auto court wrong on all 19 library videos; no phone match footage exists. Verified: `py_compile` of the script and a corner-scaling smoke test; no pytest (no app code changed). Next: owner films 5-10 phone matches (checklist in the results doc), then re-run `measure_pipeline_cost.py court` and `run --court auto` on them. |
| docker-migration-compose | `claude/docker-migration-compose-a48190` | `Dockerfile`, `.dockerignore`, `docker-compose*.yml`, `README.md`, `README_EN.md` | Image + compose (GPU default, CPU override) and README Docker sections done. Verified on RTX 4090 host: both images build; GPU image sees CUDA (torch + onnxruntime CUDA session); stack healthy; `pytest` in GPU image 1936 passed, 3 skipped (`test_ai_overlap.py` excluded, needs `git`). Not run: `fetch-weights` download, a real analysis on a video with weights. Delete this row when merged. |
| strategy-report-export | `claude/strategy-report-export` | `badminton_analysis/strategy/export_html.py`, `web/strategy_routes.py`, `auth/policies.py` (`.html` suffix), `static/kestrel/widgets/strategy.js`, `core/i18n.js`, `tests/test_strategy_export_html.py` | Built from the owner's chosen "Game Plan First" template (Superdesign draft, 4 A4 parts: the match, how you played, your opponent, game plan + report integrity). `GET /api/strategy/<stem>.html` (`?lang`, `?download=1`, `?print=1` opens Save as PDF); fonts embedded; no model name or fact ids shown; training plan left out; EST tag on numbers/claims from `validated: false` facts. Verified 2026-12-10: full pytest 3169 passed / 1 skipped, `node --test tests/js/*.test.mjs` 594 passed; live check on port 5071 (scratch state root, match 0009, EN + ZH); headless Edge print of all 6 library reports in both languages gives 4 A4 pages each. Not checked: doubles live (no doubles report in the library). Next: owner review/merge; then delete this row. |

## Decisions that still matter

- Analyses (match + posture) share a concurrency cap: `GB_MAX_JOBS`, else sized from the host
  (`badminton_analysis/web/job_slots.py`: 2 on the RTX 4090 box); extra jobs queue FIFO, the same
  video twice is a 409, queued jobs can be cancelled from the Pipeline view.
- A running analysis can be paused from the Pipeline view: its process tree is frozen in place
  (`web/proc_control.py`, psutil) and its slot goes to the next job; resume continues from the same
  frame, ahead of the queue. A frozen job keeps its RAM/VRAM, so at most `max_jobs` can be paused;
  a container restart kills paused jobs like running ones.

- B11 owner decisions: spec `docs/superpowers/specs/2026-07-30-rally-play-detection-b11-design.md`
  section 12a, as built in section 15. Rally counts are only claimed when the signal supports
  them; with no usable signal, emit degraded coarse windows and withhold stroke labels.
- The court-view gate threshold is calibrated per video (median - 4 MAD, never stricter than 0.75).
- Library tags live in `data/library_tags.json` (gitignored); every read-modify-write holds
  `_TAGS_LOCK` in `app.py`.
- Hit detector: no weights present means output identical to before; weight-mode tracking is the
  inference default, nonoverlap is for dataset builds.

- Strategy report (spec `docs/superpowers/specs/2026-10-27-match-strategy-report-design.md`): every completed
  match queues `strategy_<stem>` in the shared job slots; local Ollama `qwen3.8:27b` writes en+zh from a facts
  pack; every claim cites fact ids and every number must be held by a cited fact, else retry then plain-text
  fallback. Config `GB_STRATEGY_*` env > `data/settings.json` `strategy` > defaults (`GB_STRATEGY_REPORT=off`).
- Stroke correction (spec `docs/superpowers/specs/2026-10-28-stroke-correction-and-rally-tactics-design.md`): owner
  labels in `data/stroke_labels/<stem>.json` overlay `strokes.json` reversibly (`stroke/owner_labels.py`; relabel and
  re-analysis keep them). Retrain (`train_strokes` job, Pipeline card) keeps a candidate only if its 7-group accuracy
  >= the live model's on the same owner test shots and unknown <= 15 %; history and roll back in `weights/`. The
  strategy report adds an effectiveness tally, openings and overview facts from `strategy/shots.py`.
- Rally models (spec `docs/superpowers/specs/2026-10-28-rally-winner-learning-design.md`): per-match `scoring`
  format on the match record (`outcomes/scoring.py`, default `bwf_21x3`); a learned point-end segmenter and a
  score-sequence winner decoder, each kept only when it beats today's swing segments / rule cascade leave-one-match-out
  (`outcomes/model_eval.py`, Rally model card, `train_rally`; a keep queues `resegment_rallies`). No kept model =
  output identical to before. Model store shared with the stroke model (`badminton_analysis/models/store.py`).

## Blockers and loose ends
- Storage (spec `docs/superpowers/specs/2026-11-29-kestrel-storage-compute-architecture-design.md`, #48): since
  2026-12-02 `videos/`, `outputs/`, `data/` live on the QNAP iSCSI LUN `K:\kestrel`; the main checkout keeps junctions
  and the SSD copies `*.ssd-backup-20261202T153103` (delete only on the owner's word). The container needs `.env`
  `GB_STATE_DIR=K:/kestrel` + `GB_WEIGHTS_DIR=<checkout>/weights` (runbook `docs/runbooks/nas-storage.md`).
  Not run: the runbook's disk-offline check. Spec Steps 2-6 need their own plans.
- Stroke correction: no owner stroke labels exist yet, so Retrain has never run on real labels (smoke-tested on
  placeholder labels: 90 s on the RTX 4090, reject path). Position check fails 0004 (both sides) and 0003's far side,
  so zone/rushed facts are thin; only 3 of 30 openings in 0003 are complete until missed shots are added. Doubles
  tactics untested live. Owner next: label strokes on 0003/0004 (one match as test), then Retrain.
- Rally models: not measurable yet. The owner's labels (0003 + 0004, 49 points) are two parts of ONE match, and
  leave-one-match-out needs >= 2 labelled matches, so a retrain rejects both models and nothing is kept (analyses
  unchanged). A per-video split (train on one part, test the other; leaks the match) gave segmenter F1 0.44 vs swing
  0.65 and no decoder claim at >= 0.90 precision. The 0003 record says 30-19 in one game with winner lower while the
  labels count lower ahead, so its sides look reversed and it needs the `one_game_30` format. Next: owner sets that
  format, checks the sides, and labels points on another match (0009 / 0010), then Retrain.
- To-do (owner, 2026-10-28; not planned): forehand/backhand detection; shuttle landing depth; a per-game split of
  rallies; feeding owner not-a-hit / added shots into hit-detector training; career-wide tactical report; classifier
  relabel for doubles.
- Strategy report: doubles not yet tried against the live model (no doubles run in `outputs/`). A live singles run
  took 832 s for en+zh (cold model load, full test suite running beside it); a first run timed out at 300 s, so the
  default timeout is 600 s per language.

- Rally outcomes (spec `docs/superpowers/specs/2026-10-27-rally-outcome-labelling-design.md`, merged #36):
  `outputs/<stem>/rally_outcomes.json` is the contract the LLM report reads. Auto labeller precision not yet
  measured: the owner labels 0009 + 0010 in the match details page (Point block), then run
  `python scripts/score_rally_outcomes.py outputs/DJI_20261024092943_0009_D outputs/DJI_20261024093729_0010_D`.
  Auto coverage on DJI runs was ~3-7 %, nearly all from a static object behind the baseline; with the M2 E2 filter it is ~0 on 0003/0004. Backfill older runs with `python -m badminton_analysis.outcomes.build
  outputs/<stem>`. Next step after labels: a score-sequence decoder (HMM).
- Stroke classifier (spec `docs/superpowers/specs/2026-10-22-unified-stroke-classifier-design.md`): owner
  accuracy bar not yet measured. Owner labels `outputs/dji-stroke-labels/LABELS.md` (0014 = test; add 1-2
  more test videos so every group has >= 20 test hits), then retrain with `--dji-labels`, relabel, and run
  `scripts/score_strokes.py --split test`. First model (`weights/stroke-classifier.pt`, ShuttleSet only): Sindhu
  group accuracy 0.867, drive recall 0.49. After merge, relabel existing results with
  `python -m badminton_analysis.stroke.relabel <result_dir>`.
- Shot landing (M2, spec `docs/superpowers/specs/2026-11-02-landing-position-depth-m2-design.md`): depth facts are
  `validated: false`; ShuttleSet depth-band agreement 0.718 vs 0.660 feet-only (`python scripts/score_landing.py`).
  No DJI ground truth: needs owner-marked landings. The shuttle track snaps to a still object behind the near
  baseline on DJI runs; it is filtered (floor landings and outcome E2), so terminal floor landings are rare.
- B11 shuttle-segmentation path is unvalidated on footage (needs an owner-run full Axelsen run).
- `stroke/shot_boundary.py` is standalone, not wired in; no real broadcast sample exists.
- B11 follow-ups: CLI flags in `main.py` for gate/signal pins; legacy `web_ui.html` clip button;
  clip padding 1.5 s vs recommended 2 s or more.

## History

Git log and merged PRs (#1-#13). Older ledger: `.superpowers/sdd/progress.md`. The previous
claim/handoff system (`.ai/WORKFLOW.md`, `.ai/workstreams/`, `scripts/ai-handoff.ps1`) was retired
because it blocked work; its files remain in Git history.

# Kestrel storage, compute and AI architecture: home NAS + GPU first, cloud-native later

Status: design walked through section by section with the owner in a brainstorm on 2026-11-29.
Builds on the **draft** commercialisation spec `2026-11-22-kestrel-commercialisation-design.md`
(session "Kestrel commercialization planning"; not yet on `main`). Items from that draft are
quoted as the draft's proposals, not as settled choices. Not legal advice.

## 1. Goal and success bar

Store and process Kestrel's data so that the same container image runs on the owner's home
equipment (RTX 4090 PC + QNAP NAS, both in Australia) and, later, on cloud GPU workers and a
managed platform in an Australian region, with only configuration changes.

Done means, for the architecture as a whole:

- Storage sits behind one small interface; analysis results are keyed by `match_id`, never by
  file name or absolute path.
- GPU work flows through a durable job queue that workers lease; a worker can be the home 4090
  or a cloud GPU without code changes.
- Every job records the GPU-seconds, models and LLM tokens it used (cost per match).
- Customer data stays in its region (`data_region`), encrypted, with stated retention.

## 2. Starting point (measured 2026-10-21 and 2026-11-29)

| Area | Size | Files | Access pattern |
|---|---|---|---|
| `outputs/` | 20.6 GB (20.3 GB of it mp4 renders) | 20.9k | about 1 GB of rendered clips per analysed match |
| `data/multisense` | 13.4 GB | 5.2k | training, read-only |
| `data/shuttleset` | 7.6 GB | 118 | training, read-only |
| `data/racketdb` | 4.5 GB | 45.7k (about 100 KB each) | training, random small reads |
| `videos/` | 3.2 GB | 14 | sequential reads (OpenCV) |
| `weights/` | 0.33 GB | 13 | read at start-up |
| `data/*.json`, label dirs | KB | few | rewritten often (temp file + `os.replace`) |

- 332 JSON/JSONL files under `outputs/` and `data/` embed absolute `D:\Dev\...` paths.
- One RTX 4090 (24 GB). The local LLM (`qwen3.8:27b` via Ollama) and the vision pipeline share
  it; 22 GB was in use at one check. A singles strategy report took 832 s.
- Jobs live in an in-memory dict in `app.py` (`jobs = {}`), capped by `GB_MAX_JOBS`.
- The `kestrel` Docker container bind-mounts `videos/ outputs/ data/ weights/` from
  `GB_STATE_DIR` (default: the checkout).
- QNAP found on the LAN at 10.5.5.200; this PC's link is 1 GbE; no iSCSI target configured yet.

## 3. Architecture (approach A: cloud control plane in Australia, GPU work at home)

```
 users ──HTTPS──> app (AU cloud cell) ──> metadata DB (SQLite pilot / Postgres later)
                       │  signed URLs            │ jobs table (leases)
                       v                         │
                 object storage (AU, encrypted) <─┘
                       ^   ^
     lease / heartbeat │   │ get raw, put analysis (signed URLs, outbound only)
                       │   │
            home worker: RTX 4090 + local NVMe scratch ── QNAP: training lake (iSCSI LUN),
                                                           model mirror, backups
            burst worker: cloud GPU in the same AU cell (same image)
```

Alternatives considered: everything at home behind a tunnel (cheapest, but users depend on home
uplink/uptime and children's video sits on an internet-exposed home NAS; Phase 2 becomes a live
migration), and fully cloud-native from day one (simplest to run, highest cost per match, 4090
idle for production).

## 4. Storage tiers and lifecycle

| Tier | Where | Holds | Lifetime |
|---|---|---|---|
| Metadata | cloud app host: SQLite in Phase 1, managed Postgres in Phase 2 | accounts, profiles, matches, jobs, credits, consent, audit | until account deletion |
| Raw video | object storage, AU region, encrypted: `raw/<match_id>/source.mp4` | the uploaded match after client transcode | 90 days (draft's proposal) |
| Analysis | same bucket: `analysis/<match_id>/<job_id>/` | JSON/JSONL/npz tracks, strokes, rallies, report text (about 1-10 MB) | until account deletion |
| Renders | same bucket: `renders/<match_id>/` | clips and overlays, cut from raw on first request | cache, expires after 30 days, regenerable while raw exists |
| Worker scratch | local NVMe on the GPU box | per-job working folder | wiped after upload |
| Training lake | QNAP iSCSI LUN mounted on the GPU box | public datasets, owner footage and labels, customer matches only with `training_use` consent | removed when consent is withdrawn |
| Model registry | bucket `models/<name>/<sha256>`, mirrored on the QNAP | every weights file, by content hash | kept |
| Backup | QNAP Hybrid Backup Sync pulls the bucket + a DB dump nightly to an encrypted volume with snapshots | copy of the cloud tiers | 35 days; the privacy policy states that deletions reach backups within 35 days |

Rules:

- Workers never touch the database; they use the job API and short-lived signed URLs.
- Renders are a cache, not data. The durable output is the compact analysis.
- The storage interface is small: `put`, `get`, `open`, `signed_url`, `list`, `delete`. Backends:
  local folder (dev, tests, single box) and S3 API (AWS S3, QNAP QuObjects, MinIO).
- Today's 50 GB is development data, not customer data: it moves to the QNAP lake, not the cloud.

## 5. Compute: queue, worker, GPU sharing, metering

- **Queue.** A `jobs` table (SQLite, then Postgres with `FOR UPDATE SKIP LOCKED`). No broker.
  `POST /worker/lease` hands out one job + signed URLs + a 2-minute lease; heartbeats carry
  progress (the existing `PROGRESS` lines) and extend the lease. An expired lease re-queues the
  job; after 3 failed attempts the job fails and the match credit is refunded. Lease order: plan
  priority, then age.
- **Worker.** The `kestrel:gpu` image with a `worker` entrypoint; outbound HTTPS only; one
  revocable token per worker; reports GPU, VRAM, region, accepted job types, cached model hashes.
  Job types: `analyze` (GPU), `report` (GPU or LLM API), `render` (CPU, ffmpeg), `train` (home
  only). Results go to `analysis/<match_id>/<job_id>/`; the app moves
  `match.current_analysis` only on completion, so retries and partial uploads are never visible.
  Cancel stays; pause/resume is dropped (it does not carry across machines).
- **GPU sharing on the 4090.** Up to 2 `analyze` jobs or 1 `report` job at a time, never both;
  Ollama unloads between report batches (`keep_alive`); reports are batched. Phase 0 measures a
  hosted LLM API's cost per report against about 14 GPU-minutes on the 4090; if the API is
  cheaper, reports move to it.
- **Scale-out.** Signal: age of the oldest queued job. Phase 2: a script starts a burst GPU worker
  (same image) in the AU cell, stopped after 15 idle minutes. Phase 3: autoscaling on the same
  signal. Home box offline: jobs wait with an ETA; a burst worker is the fallback.
- **Metering per job.** GPU-seconds, worker id, model hashes (release id), video length and
  resolution, LLM tokens. Feeds cost per match (the Phase 0 price floor), the draft's kill switch
  (turn off reports when the queue is older than N minutes) and a monthly cost-per-segment view.

## 6. Models and AI

- **Registry.** Weights are content-addressed objects with a card: source, training data, metrics,
  licence status `commercial_ok: yes | no | unknown`. A **release** is a row mapping model names to
  hashes; each job records its release. Workers pull by hash, verify, cache on NVMe. Promote and
  rollback move the active-release pointer; the draft's release flag can send a release to a
  share of matches first. `badminton_analysis/models/store.py` stays for the dev/home path; the
  registry wraps the same keep-only-if-better rule.
- **Training** runs only on the home worker from the QNAP lake. Customer labels only with
  `training_use` consent. A candidate enters the registry only if it beats the live model on the
  owner's test sets.
- **Licence gate.** The promote script refuses a production release containing any model not
  marked `commercial_ok: yes`.
- **LLM.** Keep the OpenAI-compatible seam (`GB_STRATEGY_LLM_URL`, `GB_STRATEGY_LLM_MODEL`), set
  per region. Send only match statistics with a pseudonymous profile id (no video, names or birth
  years). The provider processes in Australia, or the collection notice discloses the transfer
  (APP 8).

### 6.1 Licence preconditions for charging money (owner work, to verify)

| Item | Concern | Way out |
|---|---|---|
| Code from `qwpyyx/Good-Badminton` | README: that fork's added/modified code is CC BY-NC 4.0, no commercial use | that author's permission, or rewrite those parts (the original `yo-WASSUP` code is Apache 2.0) |
| `yolo11n-pose`, `yolo11s-ball`, `yolo11n-racket` | Ultralytics, AGPL-3.0 (network use) | Ultralytics Enterprise licence, or retrain on Apache detectors (RTMPose/RTMO for pose; YOLOX/RTMDet for ball and racket; RacketDB is CC-BY) |
| `motionbert.pt` | code Apache; pretrained weights likely from Human3.6M/AMASS (non-commercial) | check; or keep 3D lifting as a Labs feature off in production |
| `bst-shuttleset`, `stroke-classifier`, `hit-detector`, per-hit attributes | trained on ShuttleSet, terms unchecked | check; if non-commercial, retrain on own and consented labels |
| `tracknet`, `inpaintnet` | code MIT, weights' training data unknown | check |
| LLM weights | model licence unchecked | check |

These gate revenue, not building.

## 7. Regions, tenancy and building blocks

- **Cell per region.** Each `data_region` has its own bucket, DB, worker pool, KMS key and LLM
  endpoint. Phase 1-2: one cell, `au`. The only global piece maps sign-in email to region. Workers
  lease only from their own cell; the home 4090 belongs to `au`. Raw video and analysis never leave
  their cell; other regions' data does not enter the home training lake by default.
- **Tenancy in a cell.** `ProfileAccess` (draft spec) is the boundary. Private bucket keyed by
  `match_id`, no listing, 5-minute signed URLs issued after the access check, server-side
  encryption with a per-cell KMS key, no personal data in logs.
- **Building blocks.**

| Need | Phase 1 (pilot) | Phase 2-3 |
|---|---|---|
| App | one container on a small VM or PaaS container service in an AU region, SQLite on its disk | 2+ instances behind a load balancer, managed Postgres |
| Storage | one S3-compatible bucket | plus lifecycle rules (raw 90 d, renders 30 d) |
| GPU | home 4090 worker | plus burst cloud GPU workers, then autoscaling (Kubernetes only if needed) |
| LLM | home Ollama | hosted API or self-hosted, by Phase 0 cost |
| Images | OCI images from `main` (`scripts/docker_build.py`) | same, in the provider's registry |

- **Provider.** Not chosen. Recommendation: AWS Sydney (native S3 matches the storage interface).
  Azure Blob needs a second storage backend (about a day behind the interface); GCS works through
  S3-compatible HMAC keys. Check GPU instance and LLM API availability in the AU region before
  choosing.

## 8. Migration and sequencing

### Step 0 - today's data onto the QNAP (ops, no product code)

- QNAP: an iSCSI LUN `kestrel-lake` (about 500 GB, thin) mounted on the GPU PC as an NTFS drive
  `K:` with the lake root at `K:\kestrel` (a drive letter, not a folder mount point, because Docker
  Desktop bind mounts are reliable on drive letters); an encrypted volume `kestrel-backup` with a
  snapshot schedule.
- `videos/`, `outputs/`, `data/` move to the lake. The checkout keeps them as directory junctions,
  so the 332 absolute paths keep working for native runs.
- Docker: `.env` sets `GB_STATE_DIR=K:/kestrel` for the `kestrel` container (do not rely on
  Docker Desktop following junctions) and `GB_WEIGHTS_DIR` to the checkout's `weights/`, a new
  Compose variable defaulting to `${GB_STATE_DIR}/weights`, so `weights/` stays in one place.
- Copy with `robocopy` (multi-threaded), verify counts, sizes and a hash sample; the SSD copy is
  renamed, not deleted, and is removed only on the owner's word. Rollback restores it.
- Runbook: `docs/runbooks/nas-storage.md`; script: `scripts/nas_move_state.ps1` (dry run by default).

### Steps 1-6 - code, one branch each, each shippable with default behaviour unchanged

1. **State paths and start-up preflight.** One module resolves the state roots (`GB_STATE_DIR`,
   default the checkout; the same variable Docker Compose already uses). The app and CLIs read
   paths from it. Start-up refuses to run, with a clear message, when a root is missing, a dangling
   junction, or read-only, instead of crashing in `mkdir` or creating empty folders. The storage
   interface and its S3 backend land in Step 3, where the worker is their first user.
2. **Match ids.** A `matches` table; new uploads keyed by `match_id`; a migration script (dry-run
   report first) assigns ids to existing stems and rewrites the 332 absolute paths to relative keys.
3. **Storage interface + S3 backend, jobs table, lease API, worker entrypoint.** In local mode the
   app runs one in-process worker, so a single box behaves as today.
4. **Metering fields and the GPU sharing policy.**
5. **Model registry, releases, licence gate.**
6. **The AU pilot cell** (infrastructure as code: VM, bucket, KMS, lifecycle). Own spec, after
   Phase 0 numbers.

The first implementation plan covers Step 0 and Step 1 only.

## 9. Testing

- The existing suite runs on the local layout; Step 1 adds tests for root resolution, the
  preflight (missing root, dangling junction, read-only root, healthy root) and the app's
  start-up path.
- Step 0's script has a dry run that prints what it would copy and link; its verification
  compares counts and byte totals per root and hashes a sample.
- Later steps: S3 backend against MinIO in a container; lease expiry with a fake clock (a killed
  worker's job re-queued exactly once); migration dry run on a copy of `outputs/`; licence gate
  refuses a release with a `commercial_ok: unknown` model.

## 10. Open items

1. Cloud provider (recommendation: AWS Sydney).
2. The licence preconditions in 6.1.
3. Phase 0 numbers: GPU-seconds per video minute, LLM API vs local cost per report.
4. QNAP model, QTS or QuTS hero, disk type (HDD/SSD cache): decides whether training reads need
   staging to the local SSD.

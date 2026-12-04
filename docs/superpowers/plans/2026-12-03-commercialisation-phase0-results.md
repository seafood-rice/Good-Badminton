# Commercialisation Phase 0 (Measure): results

Spec: `docs/superpowers/specs/2026-11-22-kestrel-commercialisation-design.md` (draft), section 6 Phase 0 and
section 8 risk 2. Script: `scripts/measure_pipeline_cost.py`. Raw results: `docs/superpowers/plans/2026-12-03-phase0-data/`.

Status: measurements on existing footage only, 2026-12-03/04. Nothing here is a final choice; every price is an
estimate with its source and date. The phone-footage question is **not answered yet**: the library holds no phone
match footage (section 3), so the owner still needs to film 5-10 matches (checklist in section 7).

## 1. Summary

- **The full match pipeline is far slower than real time.** On the owner's RTX 4090 it takes about 71 min of
  wall time per minute of 4K60 video, 28 min at 1080p60, 20 min at 720p60 and 11 min at 720p30. A 40-minute
  match at 4K60 would take about 47 hours.
- **The GPU is not the bottleneck.** Mean GPU utilisation is 8-31 %. The time goes to the dense TrackNetV3
  shuttle pass (decode and resize bound; 50-80 % of wall time) and the per-frame Python analysis stage.
  "GPU seconds" in this doc therefore means wall time with the GPU held by the job, which is what a cloud GPU
  bills.
- **Per-match compute cost exceeds the draft price on every on-demand cloud option**, at every measured
  setting. The draft AUD 12-18/month at 4 matches/month is AUD 2.73-4.09 per match ex GST; 720p30 on an AWS L4
  in Sydney is about AUD 10.5 per match at the 4090's speed, and the fastest setting (720p30 nonoverlap) about
  AUD 6.6 (section 5). Only spot / community GPUs and the owner's own box come in under the draft price.
- **Two cheap levers are measured.** 30 fps instead of 60 halves the time (0.52x). TrackNet `nonoverlap`
  instead of `weight` cuts the shuttle stage 3.7-6.5x (0.54-0.64x total). Together (720p30 nonoverlap) they give
  393 s per video minute on 60 s clips (6.5x real time, about 4.4 h per 40-minute match) and 288 s on a 5-minute
  clip (about 3.2 h). Rallies are unchanged, but nonoverlap finds more hits (142 vs 102 on the 5-minute clip)
  and with no labels we cannot say which count is right.
- **Auto court detection does not work on any library video.** It reports a court in 27 of 38 checks but none
  is within 3 % of the frame diagonal of the owner's marking (median error 34 %). Every past analysis used a
  manual marking. A phone-first product needs a working auto court step or a guided manual marking in the app.
- **No phone match footage exists**, so the phone usable rate and the lowest usable phone resolution are open.

## 2. GPU time per video minute (Measure 1)

### Method

- Host: Windows 11, NVIDIA GeForce RTX 4090 (24 GB, driver 617.14, WDDM, so no per-process GPU stats).
  Kestrel runs in the docker container `kestrel` (image `kestrel:gpu`, 32 CPUs, about 30 GB RAM in the WSL VM).
- Each run: cut a 60 s clip (seconds 60-120) from the source with ffmpeg, scale it to the target height
  (libx264 veryfast crf 18; the 4K clips are stream copies of the DJI HEVC source, so 4K vs 720p also
  changes the codec), copy it into the container's `/tmp/phase0`, then time exactly what the app runs
  for a match: `court_detect.py`, `main.py` (rtmpose, accurate, `--analyze-technique`, racket, stroke,
  TrackNet, InpaintNet and hit weights) and the ffmpeg re-encode. Owner court corners scaled to the clip
  (auto detection is measured separately in section 4). Outputs go to `/tmp`, never to `outputs/`.
- One job at a time. Each run waited until the app's job slots were empty and the GPU was below 15 % for 60 s.
  The runs did not go through the job slots; `app_slots_during` in the JSON shows no app job ran during any
  run. Another project's containers (ComfyUI, Ollama, n8n) sometimes ran: the first 720p60 run on 0003 had them
  at up to 79 % CPU with about 20 GB of the GPU's memory held by their Ollama model, the 4K runs saw their Ollama
  at about 25 % CPU. Recorded per run as `other_containers_max_cpu`. The 0003 720p60 run was repeated on
  2026-12-04 with the GPU memory free (3 GB in use) and no other container busy: 1374 s per video minute vs
  1456 s contended, so the contention cost about 6 %. Table 1 uses the clean run.
- Sources: three DJI 4K60 club matches, `DJI_20261024090907_0003_D`, `DJI_20261010092251_0014_D`,
  `Dji 20260919095739 0002 D`. Cold vs warm does not apply: every run is a fresh `main.py` process that loads
  all models (load time is inside the first 7-15 s).
- Command: `python scripts/measure_pipeline_cost.py run --source <3 videos> --start 60 --duration 60 --heights 2160|1080|720 [--fps 30] [--tracknet-mode nonoverlap] [--pose-family yolo-pose] --out <json>`.
- The script times rtmpose, which the owner's past runs used. The app's own fallback pose family is
  yolo-pose, the one found unusable below. Doubles also re-encode a players video, which the script does not
  time (all runs here are singles).

### Table 1: wall seconds per video minute (mean of 3 clips, range in brackets)

| config | s per video min | x real time | 40-min match | shuttle stage share | GPU mean % | GPU energy Wh per video min |
|---|---|---|---|---|---|---|
| 4K60 (3840x2160) | 4244 (4107-4405) | 71 | 47.2 h | 80 % | 8.8 | 49.5 |
| 1080p60 | 1673 (1532-1873) | 28 | 18.6 h | 62 % | 16.6 | 25.6 |
| 720p60 | 1202 (1075-1374) | 20 | 13.4 h | 50 % | 22.2 | 21.0 |
| 720p30 | 635 (560-731) | 11 | 7.1 h | 52 % | 20.7 | 11.0 |
| 720p60 nonoverlap (0003 only) | 885 | 15 | 9.8 h | 14 % | 31.4 | 16.7 |
| 720p60 yolo-pose (0003 only) | 795 | 13 | 8.8 h | 78 % | 13.8 | 11.6 |
| **720p30 nonoverlap** | **393 (320-487)** | **6.5** | **4.4 h** | 22 % | 27.9 | 7.3 |

### Table 1b: 5-minute clip and fixed cost (0014, seconds 60-357, 720p30)

| config | clip | wall s | s per video min | 40-min match | shuttle stage share | GPU energy Wh per video min | hits |
|---|---|---|---|---|---|---|---|
| 720p30 weight | 10 s | 116 | 698 | - | 60 % | 10.9 | 2 |
| 720p30 weight | 297 s | 2628 | 531 | 5.9 h | 55 % | 9.1 | 102 |
| 720p30 nonoverlap | 297 s | 1426 | 288 | 3.2 h | 15 % | 5.5 | 142 |

- **Fixed cost per video is small.** A line through the 10 s and 297 s runs gives about 29 s fixed (model
  loads, court step, re-encode) plus 525 s per video minute. The per-minute rates in table 1 therefore
  extrapolate to a 40-minute match without a large fixed term.
- **The 60 s clips read 5-10 % high.** On 0014 the 5-minute clip ran at 531 s (60 s clip: 560) in weight mode
  and 288 s (60 s clip: 320) in nonoverlap. The 40-minute figures from table 1 are therefore upper bounds;
  only one clip was run at this length.
- With the shuttle stage cut, the per-frame analysis stage is now 82 % of wall time (1166 of 1426 s); it is the
  next thing to profile.

- The measured 4K60 rate (71x) agrees with the owner's past full analyses since October: 69-80x real time, and
  107-109x for two runs that probably shared the GPU with another job (section 6, table 6).
- The shuttle stage is nearly fixed per frame (about 590-640 s per minute at 720p60, 1000-1050 at 1080p60,
  3400 at 4K60), so it scales with frame count and decode cost. The analysis stage (450-920 s per minute)
  varies with the clip (0003 has more shots) and much less with resolution.
- **yolo-pose is not usable:** both players were found in only 17 % of frames (rtmpose: 98 %) and the hit
  detector fell back to the contact rule. Do not use it as a cost lever without fixing that.
- An early 10 s probe at 720p60 took 593 s while another project's Ollama model held the GPU; the clean 10 s
  probe at 720p30 (table 1b) took 116 s. Fixed cost is about 29 s per video, not minutes.
- Not counted in any figure: the downscale before analysis. Cutting 4K HEVC to 720p30 took 12-13 s per video
  minute here (60-63 s for the 297 s clip), about 2-4 % on top.

### Table 2: is the output usable at each resolution? (same 3 clips)

Proxies only (no ground truth for these clips): both players tracked, rallies found, learned hit detector
ran, shuttle track covers the rallies.

| config | both players in frame | rallies (0003 / 0014 / 0002) | hits (0003 / 0014 / 0002) | shuttle coverage in rallies |
|---|---|---|---|---|
| 4K60 | 0.92-0.98 | 7 / 3 / 3 | 31 / 31 / 19 | 0.94-1.00 |
| 1080p60 | 0.93-0.99 | 5 / 4 / 6 | 46 / 21 / 22 | 0.92-1.00 |
| 720p60 | 0.90-0.98 | 3 / 4 / 3 | 40 / 19 / 18 | 0.92-1.00 |
| 720p30 | 0.89-0.98 | 3 / 5 / 2 | 35 / 12 / 20 | 0.96-1.00 |
| 720p60 nonoverlap (0003 only) | 0.98 | 3 | 39 | 1.00 |
| 720p30 nonoverlap | 0.89-0.98 | 3 / 5 / 2 | 35 / 27 / 28 | 1.00 |
| 720p30, 5-min clip of 0014: weight / nonoverlap | 0.90 / 0.90 | 9 / 9 | 102 / 142 | 0.97 / 0.97 |

Every DJI config down to 720p30 produced tracked players, rallies (swing signal, not degraded) and learned
hits. The counts move between configs by more than noise (0003 rallies 3-7, 0014 hits 12-31; nonoverlap at
720p30 found 27 and 28 hits on 0014 and 0002 where weight mode found 12 and 20), and with no labels for these
clips we cannot say which is right. "Usable" here means "the pipeline produces a full
analysis", not "the analysis is as accurate as at 4K".

### Table 3: strategy report (local Ollama `qwen3.8:27b`, en + zh, on copies of existing outputs)

| match | run | Ollama model already loaded | status | wall s | GPU mean % | GPU energy Wh |
|---|---|---|---|---|---|---|
| DJI_20261024092943_0009_D | 1 | no (cold) | ok | 279 | 24 | 9.8 |
| DJI_20261024092943_0009_D | 2 | unknown (state read 6 min before the run, past Ollama's 5 min keep-alive) | ok | 247 | 20 | 7.5 |
| Dji 20260919100627 0004 D | 1 | yes | ok | 62 | 74 | 6.1 |
| Dji 20260919100627 0004 D | 2 | yes | ok | 42 | 68 | 3.8 |
| Dji 20260718111111 0010 D | 1 | yes | ok | 40 | 73 | 3.7 |
| Dji 20260718111111 0010 D | 2 | yes | ok | 42 | 72 | 3.9 |

- The report is small next to the pipeline: 40 s to 5 min per 5-10 minute video here, 149-1398 s for the past
  full reports in the logs (some of those timed out or came back partial). At 720p30 (about 7 h per match) it
  adds about 1-6 %.
- Cold vs warm was not cleanly measured: on 0009 the run 2 state is unknown (the script read it before a long
  idle wait; fixed since), and 0004/0010 started warm. Cold 279 s vs 247 s is the only pair.
- Ollama holds about 20 GB of VRAM while loaded (GPU memory rose to 23.0-23.2 GiB). On a 24 GB card it cannot
  share the GPU with a pipeline job (about 10 GB) at the same time; a cloud worker would need either a separate
  LLM host or to run the report after the pipeline with the vision models unloaded.

## 3. Phone footage (Measure 2)

The brief named `outputs/IMG_1270` and `outputs/IMG_9691`. Both are short portrait iPhone drill clips used for
posture reports, not matches.

| video | source | court auto-detected (2160 / 1080 / 720 / 480) | usable for match analysis | lowest usable resolution |
|---|---|---|---|---|
| IMG_1270.mov | 1080x1920 portrait, 30 fps, 46 s, iPhone | no / no / no / no | no: no court, no owner marking, `main.py` would stop | not answerable |
| IMG_9691.MOV | 2160x3840 portrait, 30 fps, 7 s, iPhone | no / no / no / no | no: same | not answerable |
| highclear1.mp4 | 576x1024 portrait, 30 fps, 22 s | no at 576; at 480 a court is reported but the preview shows it drawn around the player | no | not answerable |

So the phone usable rate is **not measured**: there is no phone match footage in the library. The only match
footage is DJI Osmo 4K60 from behind the baseline (15 videos) plus one broadcast clip. Section 7 is the filming
checklist for the 5-10 phone matches Phase 0 needs.

## 4. Auto court detection on every library video

`python scripts/measure_pipeline_cost.py court --video <all videos> --heights 1080 480`. For each video the
script picks the strongest-edged of 10 frames (15-60 % of the video), runs the app's `detect_court`, and
compares the four corners with the owner's manual marking from `outputs/<stem>/court_annotations.txt`.
"Matches" means every corner within 3 % of the frame diagonal. `court_detect.py` resizes to 1080x720 before
detecting, so input resolution matters little.

| video | source | owner marking | at 1080 | at 480 |
|---|---|---|---|---|
| DJI_20261010090046_0010_D | 3840x2160 | yes | found, wrong (0.35) | found, wrong (0.50) |
| DJI_20261010090508_0011_D | 3840x2160 | yes | found, wrong (0.33) | found, wrong (0.40) |
| DJI_20261010092251_0014_D | 3840x2160 | yes | found, wrong (0.33) | found, wrong (0.28) |
| DJI_20261010092944_0015_D | 3840x2160 | yes | found, wrong (0.35) | found, wrong (0.42) |
| DJI_20261024090907_0003_D | 3840x2160 | yes | found, wrong (0.28) | found, wrong (0.29) |
| DJI_20261024091506_0004_D | 3840x2160 | yes | no court | found, wrong (0.33) |
| DJI_20261024092943_0009_D | 3840x2160 | yes | no court | found, wrong (0.28) |
| DJI_20261024093729_0010_D | 3840x2160 | yes | found, wrong (0.29) | found, wrong (0.49) |
| Dji 20260718103918 0007 D | 3840x2160 | yes | no court | found, wrong (0.18) |
| Dji 20260718111111 0010 D | 3840x2160 | yes | found, wrong (0.53) | no court |
| Dji 20260801121114 0001 D | 3840x2160 | yes | found, wrong (0.44) | found, wrong (0.39) |
| Dji 20260919095739 0002 D | 3840x2160 | yes | found, wrong (0.52) | found, wrong (0.34) |
| Dji 20260919100627 0004 D | 3840x2160 | yes | no court | found, wrong (0.45) |
| Dji 20260919104815 0005 D | 3840x2160 | yes | found, wrong (0.27) | found, wrong (0.36) |
| Dji 20260919111119 0007 D | 3840x2160 | yes | found, wrong (0.40) | no court |
| IMG_1270.mov | 1080x1920 | no | no court | no court |
| IMG_9691.MOV | 2160x3840 | no | no court | no court |
| Axelsen broadcast (YTDown...1080p) | 1920x1080 | yes | found, wrong (0.14) | found, wrong (0.29) |
| highclear1.mp4 | 576x1024 | no | no court (at 576) | found; no marking, preview shows it wrong |

The number is the largest corner error as a fraction of the frame diagonal. 27 of 38 checks report a court;
0 match the owner (best 0.14, median 0.34, worst 0.53). The previews (kept in the scratchpad, not committed) show
the detector locking onto a neighbouring court, crowd rows or advertising boards in the multi-court hall and
the broadcast arena. A "found" flag is therefore not evidence of a correct court; any phone usable-rate
measurement must compare with a manual marking.

## 5. Cost per 40-minute match (Measure 3)

All prices are **estimates** from third-party price trackers and vendor pages, looked up on 2026-12-03, in USD
unless marked, converted at AUD 1 = USD 0.70 (XE, 27 Oct 2026, 0.7026; the latest rate the search found).
Cloud GPUs were not benchmarked: the "1x" column assumes they run the pipeline as fast as the 4090 box, which
is optimistic because the pipeline is CPU-bound and the small instances have 4-8 vCPUs against the box's 32. The
"2x" column is a sensitivity, not a measurement.

### Price per match the draft plan allows

Draft price AUD 12-18 per month incl. GST = AUD 10.91-16.36 ex GST; at 4 matches/month that is **AUD 2.73-4.09
per match** before app-store or payment fees (not sourced here), support, storage and the strategy report.

### Table 4: compute cost per 40-minute match, AUD

| option | AUD/h (estimate) | 720p30 nonoverlap: 4.4 h, 1x | 720p30: 7.1 h, 1x | 720p30, 2x | 720p60: 13.4 h, 1x | 4K60: 47.2 h, 1x |
|---|---|---|---|---|---|---|
| AWS g6.xlarge (L4, 4 vCPU), Sydney, on-demand | 1.49 | 6.6 | 10.5 | 21.0 | 20.0 | 70.5 |
| AWS g6.xlarge, Sydney, spot | 0.64-0.77 | 2.8-3.4 | 4.5-5.4 | 9.1-10.9 | 8.6-10.3 | 30-36 |
| AWS g6.2xlarge (L4, 8 vCPU), Sydney, on-demand | 1.81 | 8.0 | 12.8 | 25.6 | 24.3 | 85.6 |
| Azure NC4as T4 v3 (T4, 4 vCPU), Australia East, on-demand | 0.98 | 4.3 | 6.9 | 13.8 | 13.1 | 46.1 |
| Azure NC4as T4 v3, Australia East, spot | 0.28 | 1.2 | 2.0 | 4.0 | 3.8 | 13.3 |
| GCP g2-standard-8 (L4), us-central1 (no Sydney price found) | 1.22 | 5.4 | 8.6 | 17.2 | 16.3 | 57.5 |
| RunPod RTX 4090, Community Cloud (region not chosen) | 0.49 | 2.2 | 3.4 | 6.9 | 6.6 | 22.9 |
| RunPod RTX 4090, Secure Cloud | 0.99-1.27 | 4.4-5.6 | 7.0-9.0 | 13.9-17.9 | 13.3-17.0 | 47-60 |
| Owner's 4090, electricity only (see below) | - | 0.27-0.60 | 0.44-0.96 | - | 0.8-1.8 | 3-6 |

The hours come from the 60 s clips (table 1). The one 5-minute clip ran 5-10 % faster (table 1b), so these are
upper bounds at the 4090's speed; the downscale before analysis (2-4 %) is not included.

USD source prices: AWS g6.xlarge Sydney 1.046/h on-demand, 0.45-0.54/h spot; g6.2xlarge Sydney 1.27/h. Azure
NC4as T4 v3 Australia East 0.684/h, spot 0.198/h. GCP g2-standard-8 us-central1 0.8536/h. RunPod RTX 4090
Community about 0.34/h, Secure 0.69-0.89/h. RunPod Community hosts are not necessarily in Australia; storing
Australian users' video there raises the APP 8 cross-border question in spec section 7.

**Owner's 4090.** Measured GPU energy at 720p30 is 11.0 Wh per video minute, 0.44 kWh per match, about AUD 0.15
at AUD 0.33/kWh. Whole-box power was not measured. Assuming 200-350 W for the whole box while a job runs (an
assumption: CPU-heavy, 32 threads), a match is 1.4-2.5 kWh = AUD 0.44-0.96 at AUD 0.31-0.39/kWh (Australian
residential average range, sources below). At 720p30 nonoverlap (GPU 7.3 Wh per video minute, 4.4 h) the same
assumptions give 0.9-1.5 kWh = AUD 0.27-0.60 per match. Hardware is extra: one box running one job at a time does
about 100 matches per month at 720p30 (720 h / 7.1 h), or about 160 at 720p30 nonoverlap (720 h / 4.4 h), which
is about 25-40 users at 4 matches. Spread over that, a box costing AUD 6,000 over 3 years (an assumption, not a
quote) is about AUD 1.0-1.6 per match. Two jobs at once might raise throughput because the GPU is mostly idle;
that was not measured.

### What this says (draft reading, for the owner)

- At 720p30 nonoverlap (4.4 h) the owner's own box, AWS Sydney spot (AUD 2.8-3.4), Azure spot (1.2) and RunPod
  Community (2.2) come in under AUD 2.73-4.09 per match, and only if the cloud box is as fast as the 4090 host.
  Azure on-demand (4.3) and RunPod Secure (4.4-5.6) are just over; AWS Sydney on-demand (6.6) is well over. At
  plain 720p30 only the owner's box and Azure spot fit. If the cloud box is 2x slower, nothing but the owner's box
  and Azure spot fits at any setting.
- 4K60 does not fit at any measured price: 47 hours per match is also two days of waiting for the player.
- Turnaround is a product problem as much as cost: even the fastest setting is 3-4.4 hours per match on one 4090.
- Whether nonoverlap is good enough is open: it finds as many or more hits than weight mode on the same clips (0-125 % more).
  Scoring both against the owner's labels would show whether it can be the default.
- Further levers, not measured: decode once at 512x288 for TrackNet instead of resizing every full frame; drop
  the per-frame work outside rallies; run several jobs per GPU; profile the analysis stage, which is 82 % of
  wall time once the shuttle stage is cut.

### Sources (all looked up 2026-12-03 unless dated)

- AWS g6.xlarge ap-southeast-2: https://www.doit.com/compute/compute/aws/ap-southeast-2/g6.xlarge,
  https://compute.doit.com/spot/ap-southeast-2/g6.xlarge, https://sparecores.com/server/aws/g6.xlarge,
  https://gpuledger.dev/instances/aws/g6-xlarge/
- AWS g6.2xlarge ap-southeast-2: https://cloud-credits.org/prices/ec2/g6-2xlarge/ap-southeast-2
- Azure NC4as T4 v3: https://www.devzero.io/instances/azure/Standard_NC4as_T4_v3,
  https://sparecores.com/server/azure/Standard_NC4as_T4_v3, https://instances.vantage.sh/azure/vm/nc4ast4-v3
- GCP g2-standard-8: https://cloud.google.com/products/compute/pricing/accelerator-optimized,
  https://idlefy.com/cloud-costs/gcp/g2-standard-8/
- RunPod RTX 4090: https://www.synpixcloud.com/blog/rtx-4090-cloud-rental-worth-it,
  https://www.synpixcloud.com/blog/cloud-gpu-pricing-comparison-2026, https://www.layer3labs.io/guides/is-runpod-worth-it
- Australian electricity: https://mozo.com.au/energy/electricity.html (about 30-35 c/kWh),
  https://www.finder.com.au/energy/electricity/average-cost-of-electricity (about 31 c/kWh),
  https://www.energycouncil.com.au/analysis/oecd-price-comparison-how-do-we-stack-up/ and
  https://www.globalpetrolprices.com/Australia/electricity_prices/ (39 c/kWh, July 2025)
- AUD/USD: https://www.xe.com/currencycharts/?from=AUD&to=USD (0.7026 on 27 Oct 2026)

## 6. Gaps and how to close them

- **Phone footage:** none exists. Film per section 7, then run section 7's commands.
- **Cloud speed:** no cloud GPU was benchmarked. Before any cloud choice, run
  `measure_pipeline_cost.py run --container '' ...` on one L4 and one 4090 rental with the same three clips (the local mode, `--container ''`, has not been tried yet).
- **Accuracy vs resolution:** table 2 only shows the pipeline produces output. Comparing rally and hit counts
  with labels needs labelled clips (owner rally labels exist for 0003/0004/0009/0010; scoring them at 720p is a
  next step).
- **Whole-box power:** not measured (needs a wall meter); the electricity range rests on an assumed 200-350 W.
- **Parallel jobs:** only one job at a time was measured. The GPU is 70-90 % idle, so 2+ jobs per GPU may raise
  throughput; measure before planning capacity.
- **Contention:** another project's containers ran during some runs (recorded per run). The first 720p60 run on
  0003 shared the GPU with their Ollama model and read about 6 % high; it was re-run clean and table 1 uses the
  clean run. Other runs saw them at up to 25-44 % CPU with no GPU memory held.
- **Clip vs match:** 60 s clips from second 60, plus one 5-minute clip (table 1b). A 40-minute match was not
  run end to end; the past full runs (table 6) agree with the clip rate at 4K60, and the 5-minute clip ran
  5-10 % faster than its 60 s clip, so the per-match hours are upper bounds.
- **Downscale cost:** cutting the source down to the analysed resolution (12-13 s per video minute from 4K HEVC
  to 720p30) is not in the totals. A phone upload at 1080p would need a smaller transcode.
- **Hit counts by TrackNet mode:** nonoverlap finds more hits than weight mode; not yet scored against labels.
- **Strategy report on full matches:** measured on 5-10 minute videos; past full-match reports took up to 23 min.

### Table 6: past full analyses on this box (from `outputs/*/analyze.log`)

| run | res | pose | video min | wall h | x real time | dense TrackNet h | TrackNet share | log date |
|---|---|---|---|---|---|---|---|---|
| b11-e2e-dji0010 | 3840x2160@60 | yolo-pose | 4.8 | 0.77 | 10 | - | no dense pass | 2026-10-02 |
| b11-post7-dji0010 | 3840x2160@60 | yolo-pose | 4.8 | 1.20 | 15 | - | no dense pass | 2026-09-30 |
| Dji 20260718103918 0007 D | 3840x2160@60 | rtmpose | 1.9 | 2.25 | 71 | 1.73 | 77 % | 2026-10-28 |
| Dji 20260718111111 0010 D | 3840x2160@60 | rtmpose | 4.8 | 5.74 | 72 | 4.47 | 78 % | 2026-10-28 |
| Dji 20260801121114 0001 D | 3840x2160@60 | ? | 11.1 | 2.24 | 12 | - | no dense pass | 2026-08-08 |
| Dji 20260919095739 0002 D | 3840x2160@60 | rtmpose | 7.9 | 9.27 | 70 | 7.17 | 77 % | 2026-10-29 |
| Dji 20260919100627 0004 D | 3840x2160@60 | rtmpose | 9.3 | 11.62 | 75 | 8.46 | 73 % | 2026-10-29 |
| Dji 20260919104815 0005 D | 3840x2160@60 | rtmpose | 12.3 | 2.17 | 11 | - | no dense pass | 2026-09-22 |
| Dji 20260919111119 0007 D | 3840x2160@60 | rtmpose | 11.3 | 3.67 | 19 | - | no dense pass | 2026-09-30 |
| DJI_20261010090046_0010_D | 3840x2160@60 | rtmpose | 3.8 | 6.80 | 107 | 5.07 | 75 % | 2026-10-19 |
| DJI_20261010090508_0011_D | 3840x2160@60 | rtmpose | 4.6 | 8.35 | 109 | 6.24 | 75 % | 2026-10-19 |
| DJI_20261010092251_0014_D | 3840x2160@60 | rtmpose | 5.9 | 6.89 | 69 | 5.64 | 82 % | 2026-10-22 |
| DJI_20261010092944_0015_D | 3840x2160@60 | rtmpose | 6.1 | 7.26 | 71 | 5.70 | 78 % | 2026-10-23 |
| DJI_20261024090907_0003_D | 3840x2160@60 | rtmpose | 5.1 | 5.97 | 70 | 4.65 | 78 % | 2026-10-25 |
| DJI_20261024091506_0004_D | 3840x2160@60 | rtmpose | 6.7 | 8.89 | 80 | 6.45 | 73 % | 2026-10-26 |
| DJI_20261024092943_0009_D | 3840x2160@60 | rtmpose | 6.6 | 8.13 | 74 | 6.17 | 76 % | 2026-10-26 |
| DJI_20261024093729_0010_D | 3840x2160@60 | rtmpose | 5.2 | 6.64 | 77 | 4.87 | 73 % | 2026-10-26 |
| Axelsen broadcast (YTDown...1080p) | 1920x1080@60 | rtmpose | 17.8 | 4.54 | 15 | - | no dense pass | 2026-10-03 |

Runs before the dense TrackNet pass existed (August-September) took 10-19x real time at 4K60.

## 7. Filming checklist: 5-10 phone matches (owner)

Aim for 5-10 complete singles or doubles games, each at least 10 minutes, spread across these setups:

| # | setup | why |
|---|---|---|
| 2-3 | club, phone on a tripod behind one baseline, raised 1.5-2.5 m, centred | the setup the app would recommend |
| 2-3 | tournament stands, phone held still or clamped to a seat, side-on or end-on, as high as you sit | the parent / spectator case in the draft plan |
| 1-2 | handheld from courtside, no tripod | the worst realistic case |
| 1 | a multi-court hall with neighbouring courts in frame | the known auto-court failure |
| 1 | a junior match (with the guardian's consent) | the parent use case |

For every video:

- Landscape, phone's highest native resolution (4K if offered) at 30 or 60 fps, standard lens, no zoom, no
  digital stabilisation crop if it can be turned off. The script downscales afterwards, so one high-resolution
  recording answers every resolution question.
- All four court corners and the whole far baseline in frame for the whole video. Do not pan or zoom.
- Start recording before the first serve and keep going to the end of the game.
- Note in a text file next to it: who is near / far at the start, singles or doubles, final score, format
  (21x3, one game to 30, ...), venue, phone model, where the phone was, and whether other courts are in frame.
- Ask the players (and a guardian for anyone under 18) before filming, and say it is for testing the analysis.

Then, for each new video (put them in `K:/kestrel/videos/`):

```
GB_STATE_DIR=K:/kestrel python scripts/measure_pipeline_cost.py court --video <videos> --heights 1080 720 480 --out phase0_phone_court.json --keep-previews
GB_STATE_DIR=K:/kestrel python scripts/measure_pipeline_cost.py run --source <videos> --start 60 --duration 60 --heights 1080 720 --fps 30 --court auto --out phase0_phone_runs.json
```

Mark the court manually in the app for each video too, so the `court` check can tell a correct auto court from
a wrong one, then re-run the `court` command. A phone video counts as usable when the auto court matches the
manual one and the run shows both players in most frames and rallies found.

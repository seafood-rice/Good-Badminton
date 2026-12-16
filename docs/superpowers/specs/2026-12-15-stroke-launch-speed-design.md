# Stroke launch speed - design

Date: 2026-12-15. Branch: `claude/stroke-speed`. Status: spec for owner review; nothing built.

## 1. Goal

Every singles stroke a player hits carries an estimated shuttle **launch speed** (km/h, the speed
off the racket, as broadcasters quote it), and the match page's video player shows that speed over
the analysed video at each hit.

### Owner choices (2026-12-15)

| Question | Choice |
|---|---|
| Which speed | Launch speed from a physics fit (not average shot speed, not wrist speed) |
| Where shown | Overlay in the match page video player; the video file is not re-rendered |
| Strokes that cannot be fitted well | No speed shown; the JSON keeps `null` and a reason |
| Method | Approach A: endpoint drag fit (section 3) |
| Validation wording | Never shown to a customer at any point (section 7) |

### Done means

1. A completed singles analysis writes `outputs/<stem>/stroke_speeds.json` (section 4).
2. Saving owner stroke corrections, and the relabel job, rewrite it from the corrected strokes.
3. `python -m badminton_analysis.stroke.speed outputs/<stem> [...]` backfills older runs.
4. In the match page player, a rally strip in one fixed corner of the video shows a chip per hit
   of the rally being played (section 5.2), and a tick per hit with a speed sits above the seek
   bar. A toggle hides both, and the choice is kept.
5. The selected-stroke card and the stroke list show the speed for strokes that have one.
6. No customer-visible surface says the speed is unvalidated, estimated or experimental.
7. Unit tests for the solver, gates and file (Python) and for the rally strip and marks (node) pass. The
   full pytest suite and `node --test tests/js/*.test.mjs` pass.

### Out of scope (deferred)

- Doubles. A doubles run has no `strokes.json` today; speeds follow when doubles strokes exist.
- Burning speed into `detect_<stem>.mp4` or a download.
- Speed facts in the strategy report and its HTML/PDF export, per-player speed trends, and the
  athlete pages.
- Fitting the 2D shuttle track with a calibrated camera (approach B). It is a later upgrade for
  accuracy and checking. The JSON `model` field leaves room for it.
- Racket or wrist swing speed.

## 2. Why a fit, and what it rests on

One fixed camera sees the shuttle in the air, so the ground homography cannot place it in metres.
Shots from the near player travel mostly along the camera's line of sight, which hides most of
their motion on screen. Pixel speed is therefore unusable, but both ends of each shot are known on
the court plane:

- the **hitter's position** at the hit: feet in court metres from `detections.jsonl`, as
  `strategy/shots.build_shots` already looks them up (`where()`, within `POS_WINDOW` frames);
- the **receiving point**: `insights/landing.estimate` (receiver's feet moved `REACH_M` towards the
  net, width from the shuttle column), already set as `landing` on each linked shot row;
- the **flight time**: the next hit's frame minus this hit's frame, divided by fps.

A shuttle's flight follows a well-known model: gravity plus quadratic drag, with a terminal velocity
of about 6.7 m/s. With the start and end points in 3D and the flight time fixed, the launch velocity
(three unknowns) is fixed by three constraints. The only unknowns that are not measured are the
contact heights, which come from a table by stroke group (section 3.2).

## 3. Computation: `badminton_analysis/stroke/speed.py`

This is a pure module (no GPU, no video read; numpy only). Nothing in it raises for missing or
malformed input.

### 3.1 Flight model and solver

- State `(p, v)` in court metres (x across, y along, z up). `dv/dt = -g*z_hat - (g / VT**2) * |v| * v`,
  with `G = 9.81` and `VT = 6.7` (a named constant).
- Integrate with RK4 at `DT = 0.004` s up to `T`. Floating-point steps end exactly at `T`.
- `fit_launch(start, end, t_flight)` runs a Newton shooting solve on `v0`. It starts from
  `(end - start) / T` scaled by a drag factor, uses a finite-difference Jacobian, takes at most 30
  iterations, and converges when the endpoint error is under 0.02 m. It returns
  `(v0_vector, iterations)`, or `None` when it does not converge or the Jacobian is singular.
- Launch speed = `|v0|` in m/s times 3.6 km/h, rounded to the nearest whole km/h.

### 3.2 Contact heights (metres)

Each shot's start height comes from its own stroke group. Its end height comes from the **receiver's**
stroke group (the next stroke in the rally).

| Group | Height |
|---|---|
| smash | 2.6 |
| clear | 2.5 |
| drop | 2.4 |
| drive | 1.4 |
| serve | 1.0 |
| net | 1.0 |
| lift | 0.6 |
| floor landing (end of a rally's last shot) | 0.0 |

When the stroke is `unknown` (no group), the shot gets no speed (reason `unknown_stroke`). The table
is a named constant, and its values may be tuned in the plan from the distribution check (section 8).

### 3.3 Which shots get a fit

The input is `strategy/shots.build_shots(out_dir)`, which already applies the owner's corrections,
rally assignment, position checks, linking and landings. It gets one additive change: each row
carries `hitter_xy`, the hitter's court position at the hit (already computed for `zone`), or `None`.
No existing field changes.

- **Linked shot** (`link_broken` false, and the next row is the other side's hit): the start is
  `hitter_xy` with this group's height, the end is `landing` with the next row's group height, and
  `T = next.time - time`.
- **Rally's last shot** with a floor landing: the end is the floor point at height 0, and `T` comes
  from the landing frame. `_LandingInputs.floor` returns that frame alongside the point (another
  additive change). Floor landings are rare on DJI footage, so most last shots get reason `last_shot`.
- Every other row gets no speed, with the reason below.

### 3.4 Gates (only confident speeds are shown)

A speed is written only when every check passes. Otherwise `speed_kmh` is `null` and `reason` is the
first check that failed, in this order:

| reason | Condition |
|---|---|
| `doubles` | the run is doubles (no file is written at all; see 4.2) |
| `unknown_stroke` | this stroke or the receiver's stroke has no group |
| `owner_unsure` | the owner marked this hit or the next one unsure |
| `last_shot` | the last shot of a rally with no floor landing |
| `link_broken` | the same side hits twice, or the gap is over `BROKEN_GAP_SEC` |
| `no_position` | `hitter_xy` or `landing` is missing (position check failed for that side) |
| `off_court` | an end point lies more than 1.0 m outside the court |
| `flight_time` | `T` is under 0.15 s or over 3.0 s |
| `no_fit` | the solver did not converge |
| `implausible` | the speed is outside its group's band (below) |
| `no_rally` | the stroke lies outside every rally segment (no shot-table row) |

Plausible launch bands (km/h): smash 100-450, clear 80-320, drop 40-260, drive 60-320, lift
40-260, net 5-120, serve 20-220. These are named constants and may be tuned in the plan.

## 4. Output: `outputs/<stem>/stroke_speeds.json`

### 4.1 Schema 1

```json
{
  "schema": 1,
  "model": "drag_endpoint_v1",
  "fps": 59.94,
  "speeds": [
    {"frame": 469, "hitter": "lower", "speed_kmh": 172, "flight_s": 0.851, "reason": null},
    {"frame": 594, "hitter": "upper", "speed_kmh": null, "flight_s": null, "reason": "last_shot"}
  ]
}
```

- There is one entry per stroke in `strokes.json`, matched by `frame`, in frame order.
- The file has no `validated` field and no wording about estimates or accuracy (section 7).
  Internal-only diagnostics (contact heights, `v0` vector, solver iterations, distance) are not
  written. If they are needed for tuning, the CLI prints them with `--debug`.
- It is written atomically with `data.writer.write_json`.

### 4.2 When it is written

- **Analysis:** in `system.py`, right after `_run_stroke_classification` (which already applies the
  owner overlay) and before the technique analysis. It is never fatal: an error is printed and the
  run continues.
- **Doubles, or no `strokes.json`** (withheld because segmentation is degraded, or no hits): the
  file is removed if a previous run left one, and none is written. `_withhold_singles_outputs_for_doubles`
  adds `stroke_speeds.json` to its list.
- **Owner corrections and relabel:** `stroke/relabel.rescore_reports(result_dir)` is the shared
  point after every owner-label apply (`app.py` `_apply_stroke_labels_to`,
  `_reapply_owner_stroke_labels`, the relabel job, and `system.py` `_rescore_owner_stroke_reports`).
  It rewrites `stroke_speeds.json` too, so a corrected stroke type or an added/removed hit updates
  the speeds.
- **Backfill:** `python -m badminton_analysis.stroke.speed <result_dir> [...]` writes the file for
  each directory and prints a per-directory count (`n speeds of m strokes`).
- **Account data deletion:** `stroke_speeds.json` sits in the result directory, so the existing
  "delete my data" path removes it with the rest. The plan checks this against `auth/deletion.py`.

## 5. Display: match page (Kestrel workspace)

### 5.1 Loading

`views/workspace.js` fetches `stroke_speeds.json` from `endpoints.output(stem, ...)` alongside
`strokes.json`, softly (missing = no speeds, no error). It is re-read after a stroke-label save, in
the same place `strokes.json` is re-read today. The pure model (`workspace_model.js`) joins speeds
onto strokes by frame as `speedKmh` (number or `null`).

### 5.2 Rally strip and seek-bar marks

Revised 2026-12-16 (owner choice: rally strip plus timeline marks). The first design, one label
replaced at each hit, was hard to read in fast exchanges: on 0009 the median gap between shots is
1.0 s and 37 % of gaps are under 0.8 s, so one label in five was gone within 0.6 s, and it jumped
between the two halves of the video.

**Rally strip (in the video)**

- One fixed place: the bottom-right corner of the player stage (so it also shows in theater and full
  screen; the analysed video burns player stats into its left side), above a scrim, white text at
  least 4.5:1. The newest chip is at the right end.
- A pure helper `rallyStrip(strokes, rallies, timeSec)` (`workspace_model.js`) returns the hits of
  the rally being played, up to `timeSec`: the last hit's rally (`rallyId`), kept until 1.5 s after
  the later of the rally end and its last hit (`STRIP_KEEP_SEC`). A hit outside every rally groups
  with neighbours less than 3 s apart and clears 3 s after the last (`STRIP_GAP_SEC`).
- Each hit is a chip: the speed in a mono tabular face, the stroke name under it, a bottom edge in
  the hitter's colour (lower = accent, upper = cyan, as in the landing map). A hit with no speed
  shows `–`, so the order of the exchange stays readable. The newest chip is larger (22 px against
  15 px) and at full strength; earlier chips are dimmed. The newest chip with a speed carries the
  unit (`km/h · Smash`).
- The rally's fastest hit (the first on a tie) gets a thin outline, only when two or more hits have
  a speed.
- At most 6 chips (`STRIP_MAX`), with `+N` in front for earlier hits; 3 when the stage is under
  480 px wide.
- Motion: a new chip enters with opacity and a 4 px slide over 120 ms (strong ease-out), during
  play only. While paused or seeking, chips appear with no motion. Reduced motion keeps only the
  fade. Chips are kept by key across repaints, so only a new hit animates.
- Driven from the video's `timeupdate`, seek, play and pause events, and from
  `requestVideoFrameCallback` where the browser has it; the DOM changes only when the strip does.

**Seek-bar marks**

- A thin track above the seek bar with one tick per hit that has a speed (`speedMarks(strokes)`),
  height by speed (full at 300 km/h), colour by hitter. The track is inset 8 px to line up with the
  range thumb.
- Hovering a tick shows `214 km/h · Smash · 0:42`; clicking jumps to 0.4 s before the hit. Ticks
  are out of the Tab order (the stroke list already gives keyboard access to every hit).

**Toggle**

- A **Speed** toggle button in the player's control row has `aria-pressed`, is on by default and is
  stored under the pref key `speedOverlay: 'kestrel_speed_overlay'`. When off, neither the strip
  nor the marks are drawn.
- A doubles run, or a run with no file, shows no toggle, strip or marks.

### 5.3 Stroke card and list

- Selected-stroke card: a `Speed` row with `214 km/h`. The row is hidden when the stroke has no
  speed.
- Stroke list: a right-aligned mono `214` column (unit in the header). It is blank when the stroke
  has no speed.
- Speeds use `format.js` number formatting; no decimals.

### 5.4 Text (`core/i18n.js`, en + zh)

Only `ws.speed` (Speed / 速度), `ws.speed_unit` (km/h / 公里/小时), `ws.speed_toggle` (Show
shot speed / 显示击球速度) and `ws.speed_marks` (Shot speeds / 击球速度, the marks' group label). No text about accuracy, estimates or validation.

## 6. Access

The file is served by the same output route as `strokes.json`, with the same account checks
(owner, guardian, coach share). There is no new route. Speeds can't be edited from the UI.

## 7. Customer-facing wording

The owner's rule: no customer surface shows that the speed is unvalidated. This applies to the UI,
JSON served to accounts (`stroke_speeds.json`), tooltips, exports and the strategy report. So:

- `stroke_speeds.json` carries no `validated` field (section 4.1).
- The UI shows the number with no disclaimer, badge, `~` or tooltip about accuracy.
- Accuracy status is tracked **internally only**: in this spec (section 8), the plan's results
  section and the `.ai/STATE.md` row. None of these is served to accounts.

## 8. Testing and internal validation

### 8.1 Automated tests

- **Solver:** simulate forward from known `v0` values (smash, clear, drop, lift, net shot), then
  `fit_launch` on the simulated endpoint and `T` must recover `|v0|` within 1 %. It returns `None`
  for unreachable inputs (for example 6 m in 0.05 s).
- **Gates (and `no_rally`):** one test per `reason`, using a small synthetic `build_shots`-shaped table.
- **File:** schema, one entry per stroke, frame order, no `validated` key; removed on a doubles run;
  rewritten by `rescore_reports` after a label change (an owner-relabelled `drop` to `smash` changes
  the band check); CLI backfill.
- **`build_shots`:** `hitter_xy` is present and existing fields are unchanged (existing strategy
  tests keep passing).
- **JS (node):** `rallyStrip` (rally boundaries, the 1.5 s keep, a last hit after the rally end, the
  no-rally gap rule, the 6-chip cap, `–` chips, the fastest hit) and `speedMarks`; the player keeps
  chips by key, is still while paused or seeking, caps narrow stages at 3, places and seeks ticks;
  the model joins by frame; the toggle pref round-trips.

### 8.2 Internal validation (never shown to customers)

- No ground-truth shuttle speeds exist for the owner's footage.
- **Distribution check:** run the backfill on 0009 and 0010 (0009 carries 104 owner-labelled
  strokes). Record per-group medians and ranges and the share of strokes with a speed, in the plan's
  results section. Compare against published amateur launch ranges. Tune the heights and bands only
  if a group is clearly off, and record what was changed.
- **Accuracy check, when footage exists:** a clip with an independent speed reading (a broadcast
  clip that shows smash speed on screen, or a radar gun). Until then the speed's accuracy is unknown,
  and this is stated only in internal documents.
- **Known error sources:** hit-frame error (±1 frame at 30 fps is ±7-10 % of a smash's flight
  time, and more on the launch speed), contact-height guesses, and the receiving point (`REACH_M`)
  model.

## 9. Files

| File | Change |
|---|---|
| `badminton_analysis/stroke/speed.py` | new: model, solver, gates, writer, CLI |
| `badminton_analysis/strategy/shots.py` | additive: `hitter_xy` on rows; floor landing frame |
| `badminton_analysis/system.py` | write after classification; withhold list for doubles |
| `badminton_analysis/stroke/relabel.py` | `rescore_reports` rewrites speeds |
| `static/kestrel/views/workspace.js`, `workspace_model.js` | load, join, card row, list column |
| `static/kestrel/widgets/player.js` | rally strip, seek-bar marks and Speed toggle |
| `static/kestrel/core/prefs.js`, `core/i18n.js` | pref key; four strings |
| `tests/test_stroke_speed.py`, `tests/js/stroke_speed.test.mjs` | new tests |

Overlap (`scripts/ai_overlap.py`, 2026-12-15): `claude/stroke-timeline-mismatch-2bfb29` touches
`stroke/relabel.py`, and `claude/kestral-design-review-1a26ab` touches `views/workspace*.js` and
`i18n.js`. Rebase on whichever merges first.

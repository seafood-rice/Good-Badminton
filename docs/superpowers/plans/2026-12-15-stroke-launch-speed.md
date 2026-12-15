# Stroke Launch Speed Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every singles stroke gets an estimated shuttle launch speed (km/h), saved in
`outputs/<stem>/stroke_speeds.json` and shown over the video in the Kestrel match player.

**Architecture:** A pure module `badminton_analysis/stroke/speed.py` fits a drag model between the
hitter's court position and the receiving point (both from `strategy/shots.build_shots`), over the
flight time between hits. Confidence gates set `speed_kmh` to null with a reason. The file is written
after stroke classification and after every owner-label apply. The Kestrel workspace loads it, joins
it onto strokes by frame, and the player draws a timed label with an on/off toggle.

**Tech Stack:** Python 3 (stdlib `math` for the solver; existing numpy/cv2 untouched), pytest;
vanilla ES modules, `node --test`.

**Spec:** `docs/superpowers/specs/2026-12-15-stroke-launch-speed-design.md`

## Global Constraints

- Singles only. A doubles run, or a run with no `strokes.json`, has no `stroke_speeds.json` (a stale one is removed).
- No customer-facing surface says the speed is unvalidated, estimated or experimental. There is no `validated` key in `stroke_speeds.json`, and no disclaimer, `~`, badge or tooltip in the UI (spec section 7).
- Speeds are whole km/h. `model` is `"drag_endpoint_v1"`. `schema` is `1`.
- The file is never fatal to an analysis, a label save or a relabel. Errors are printed and the caller carries on.
- `build_shots` changes are additive only: new keys `hitter_xy`, `owner_unsure` and `landing_frame`. Existing keys and values are unchanged.
- New UI text goes only in `core/i18n.js`, in both `zh` and `en`. The keys are `ws.speed`, `ws.speed_unit` and `ws.speed_toggle`.
- Python tests use the main checkout's venv (the worktree has none):
  `PY=/d/Dev/Claude/Projects/good-badminton/Good-badminton/.venv/Scripts/python.exe`, run from the
  worktree root with `PYTHONUTF8=1 $PY -B -m pytest -q -p no:cacheprovider --basetemp <unique>`.
- JS tests: `node --test tests/js/*.test.mjs`, run from the worktree root.
- Commits never carry a `Co-Authored-By` or any AI attribution line (owner's global rule).

## Review Focus

1. **A label save that adds, removes, retypes or reassigns a hit.** The speeds must follow the corrected strokes, not the model's. Task 4 tests `rescore_reports` after the owner fixes a hitter, which turns a broken link into a linked shot.
2. **Strokes outside every rally segment, or a run whose `rally_segments.json` is missing.** Every stroke still gets an entry, with reason `no_rally`. Task 3 tests this.
3. **Duplicate stroke frames, or non-numeric frames in `strokes.json`.** Nothing raises. Duplicates get one entry each with the same result, and non-numeric frames are skipped. Task 3 tests this.
4. **A run analysed before this feature, with no `stroke_speeds.json`.** The workspace shows no toggle, no column values and no error. Task 6 tests this.
5. **Scrubbing backwards, or seeking into the middle of a 1.5 s window.** The label shows the stroke whose window contains the current time, never a stale one. Task 5 tests `activeSpeed`, and Task 6 tests the player's seek repaint.

---

## File Structure

| File | Responsibility |
|---|---|
| `badminton_analysis/stroke/speed.py` (new) | Flight model, solver, gates, payload, atomic writer, CLI |
| `badminton_analysis/outcomes/evidence.py` | `floor_point_at`: floor point plus the frame it starts |
| `badminton_analysis/strategy/shots.py` | Rows gain `hitter_xy`, `owner_unsure`, `landing_frame` |
| `badminton_analysis/system.py` | Write speeds after classification; remove on doubles |
| `badminton_analysis/stroke/relabel.py` | Rewrite speeds after an owner-label apply and a relabel |
| `static/kestrel/views/workspace_model.js` | `speedKmh` per stroke; `activeSpeed` |
| `static/kestrel/core/prefs.js`, `core/i18n.js` | `speedOverlay` pref key; three strings |
| `static/kestrel/widgets/player.js`, `widgets.css` | Overlay layer, Speed toggle |
| `static/kestrel/views/workspace.js` | Fetch, join, overlay text, list column, inspector row |
| `tests/test_stroke_speed.py` (new) | Solver, gates, file, CLI, hooks |
| `tests/test_strategy_shots.py`, `tests/test_landing.py` | Additive-field and floor-frame tests |
| `tests/js/stroke_speed.test.mjs` (new), `tests/js/player.test.mjs` | Model and overlay tests |

---

### Task 1: Flight model and launch solver

**Files:**
- Create: `badminton_analysis/stroke/speed.py`
- Test: `tests/test_stroke_speed.py`

**Interfaces:**
- Produces: `simulate(p0, v0, t) -> (x, y, z)`; `fit_launch(start, end, t) -> (v0_tuple, iterations) | None`;
  `launch_kmh(v0) -> int`; constants `G`, `VT`, `K`.

- [ ] **Step 1: Write the failing tests**

```python
"""Stroke launch speed (badminton_analysis/stroke/speed.py; spec 2026-12-15)."""
import json
import math
import random
import time

import pytest

from badminton_analysis.stroke import speed as SP


def _v(kmh, elev_deg, lateral=0.0):
    v = kmh / 3.6
    a = math.radians(elev_deg)
    return (lateral * v, -v * math.cos(a), v * math.sin(a))


@pytest.mark.parametrize("kmh,elev,t", [
    (300, -12, 0.35), (200, -10, 0.45), (180, 35, 1.6), (90, 10, 0.9),
    (110, 55, 1.4), (25, 20, 0.6), (150, 2, 0.45)])
def test_fit_recovers_known_launch_within_1_percent(kmh, elev, t):
    start = (3.0, 11.0, 2.5)
    v0 = _v(kmh, elev, lateral=0.08)
    end = SP.simulate(start, v0, t)
    got = SP.fit_launch(start, end, t)
    assert got is not None
    true = math.sqrt(sum(c * c for c in v0)) * 3.6
    assert abs(SP.launch_kmh(got[0]) - true) / true < 0.01


def test_simulate_has_drag_and_gravity():
    # with no drag the shuttle would travel 30 m in 1 s; drag keeps it far shorter, gravity pulls it down
    x, y, z = SP.simulate((0.0, 0.0, 2.0), (0.0, 30.0, 0.0), 1.0)
    assert 3.0 < y < 15.0
    assert z < 2.0


@pytest.mark.parametrize("t", [0, -0.3, float("nan"), None])
def test_fit_rejects_bad_time(t):
    assert SP.fit_launch((0, 0, 1), (0, 5, 1), t) is None


def test_fit_rejects_non_finite_points():
    assert SP.fit_launch((0, float("inf"), 1), (0, 5, 1), 0.5) is None
    assert SP.fit_launch((0, 0, 1), (0, None, 1), 0.5) is None


def test_fit_is_fast_enough_for_a_label_save():
    random.seed(3)
    t0 = time.perf_counter()
    for _ in range(300):
        start = (random.uniform(1, 5), random.uniform(9, 12), 2.5)
        v0 = _v(random.uniform(60, 300), random.uniform(-10, 40), random.uniform(-0.1, 0.1))
        t = random.uniform(0.35, 1.5)
        SP.fit_launch(start, SP.simulate(start, v0, t), t)
    assert time.perf_counter() - t0 < 5.0
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `PYTHONUTF8=1 $PY -B -m pytest -q -p no:cacheprovider --basetemp .pytest_tmp/t1 tests/test_stroke_speed.py`
Expected: FAIL with `ImportError: cannot import name 'speed'`.

- [ ] **Step 3: Write the minimal implementation**

```python
"""Shuttle launch speed per stroke (spec docs/superpowers/specs/2026-12-15-stroke-launch-speed-design.md).

A shuttle flies under gravity and quadratic drag. With the start (hitter) and end (receiver or
floor) points known in court metres and the flight time fixed, the launch velocity is the one that
reaches the end at that time: a three-unknown shooting problem solved by Newton's method. Pure
Python; nothing here raises for bad input.
"""
import math

G = 9.81                # m/s^2
VT = 6.7                # shuttle terminal velocity, m/s
K = G / (VT * VT)       # drag coefficient per metre: |a_drag| = K * |v|^2
STEP_S = 0.004          # integration step upper bound (RK4)
TOL_M = 0.02            # solver: endpoint error to accept
MAX_ITER = 30
FD = 0.01               # finite-difference step on v0, m/s
MAX_GUESS_MS = 200.0


def _finite(*values):
    return all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
               for v in values)


def _acc(vx, vy, vz):
    s = K * math.sqrt(vx * vx + vy * vy + vz * vz)
    return -s * vx, -s * vy, -G - s * vz


def simulate(p0, v0, t):
    """Position after ``t`` seconds from ``p0`` at launch velocity ``v0`` (court metres, z up)."""
    n = max(10, math.ceil(t / STEP_S))
    dt = t / n
    x, y, z = (float(c) for c in p0)
    vx, vy, vz = (float(c) for c in v0)
    for _ in range(n):
        a1 = _acc(vx, vy, vz)
        b = (vx + 0.5 * dt * a1[0], vy + 0.5 * dt * a1[1], vz + 0.5 * dt * a1[2])
        a2 = _acc(*b)
        c = (vx + 0.5 * dt * a2[0], vy + 0.5 * dt * a2[1], vz + 0.5 * dt * a2[2])
        a3 = _acc(*c)
        d = (vx + dt * a3[0], vy + dt * a3[1], vz + dt * a3[2])
        a4 = _acc(*d)
        x += dt / 6 * (vx + 2 * b[0] + 2 * c[0] + d[0])
        y += dt / 6 * (vy + 2 * b[1] + 2 * c[1] + d[1])
        z += dt / 6 * (vz + 2 * b[2] + 2 * c[2] + d[2])
        vx += dt / 6 * (a1[0] + 2 * a2[0] + 2 * a3[0] + a4[0])
        vy += dt / 6 * (a1[1] + 2 * a2[1] + 2 * a3[1] + a4[1])
        vz += dt / 6 * (a1[2] + 2 * a2[2] + 2 * a3[2] + a4[2])
    return (x, y, z)


def _guess(start, end, t):
    """Horizontal speed from the no-gravity drag solution, vertical from the no-drag one."""
    dx, dy, dz = (end[i] - start[i] for i in range(3))
    d = math.hypot(dx, dy)
    if d < 1e-6:
        return [0.0, 0.0, (dz + 0.5 * G * t * t) / t]
    vh = min((math.exp(min(K * d, 50.0)) - 1.0) / (K * t), MAX_GUESS_MS)
    return [vh * dx / d, vh * dy / d, (dz + 0.5 * G * t * t) / t]


def _det3(m):
    return (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
            - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
            + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))


def _solve3(j, r):
    """``x`` with ``j @ x = r`` by Cramer's rule, or None when ``j`` is singular."""
    det = _det3(j)
    if abs(det) < 1e-12:
        return None
    out = []
    for col in range(3):
        m = [row[:] for row in j]
        for i in range(3):
            m[i][col] = r[i]
        out.append(_det3(m) / det)
    return out


def _err(end, p):
    return math.sqrt(sum((end[i] - p[i]) ** 2 for i in range(3)))


def fit_launch(start, end, t):
    """``(v0, iterations)``: the launch velocity reaching ``end`` from ``start`` in ``t`` s, or None."""
    try:
        start = tuple(start)
        end = tuple(end)
    except TypeError:
        return None
    if len(start) != 3 or len(end) != 3 or not _finite(*start, *end) or not _finite(t) or t <= 0:
        return None
    v = _guess(start, end, t)
    for it in range(MAX_ITER):
        p = simulate(start, v, t)
        err = _err(end, p)
        if err < TOL_M:
            return tuple(v), it
        j = [[0.0] * 3 for _ in range(3)]
        for k in range(3):
            vk = list(v)
            vk[k] += FD
            pk = simulate(start, vk, t)
            for i in range(3):
                j[i][k] = (pk[i] - p[i]) / FD
        step = _solve3(j, [end[i] - p[i] for i in range(3)])
        if step is None or not _finite(*step):
            return None
        lam = 1.0
        cand = [v[i] + step[i] for i in range(3)]
        while lam > 1 / 64 and _err(end, simulate(start, cand, t)) >= err:
            lam /= 2
            cand = [v[i] + lam * step[i] for i in range(3)]
        v = cand
    return None


def launch_kmh(v0):
    """Launch speed of velocity ``v0`` (m/s components) in whole km/h."""
    return int(round(math.sqrt(sum(c * c for c in v0)) * 3.6))
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `PYTHONUTF8=1 $PY -B -m pytest -q -p no:cacheprovider --basetemp .pytest_tmp/t1 tests/test_stroke_speed.py`
Expected: PASS (all 14 tests). (A prototype of this solver recovered 280 random shots within 0.33 % at about 5 ms per shot.)

- [ ] **Step 5: Commit**

```bash
git add badminton_analysis/stroke/speed.py tests/test_stroke_speed.py
git commit -m "Stroke speed: drag flight model and launch-velocity solver"
```

---

### Task 2: Shot table gains hitter position, unsure flag and floor-landing frame

**Files:**
- Modify: `badminton_analysis/outcomes/evidence.py:92-144` (`find_landing`, `floor_point`)
- Modify: `badminton_analysis/strategy/shots.py` (`_LandingInputs.floor`, `_drop_repeated_floors`, `build_shots`)
- Test: `tests/test_landing.py`, `tests/test_strategy_shots.py`

**Interfaces:**
- Produces: `evidence.floor_point_at(trajectory, first_frame, last_frame, fps, frame_h, h, static_points=()) -> ((x, y), frame) | None`;
  `build_shots` rows gain `hitter_xy: [x, y] | None`, `owner_unsure: bool`, `landing_frame: int | None`
  (set only on a rally's last row when a floor landing was found).

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_landing.py` (it already defines `_h()` and imports `ev` and `pytest`):

```python
def test_floor_point_at_returns_the_still_run_start_frame():
    h = _h()
    traj = {f: [100 + 10 * f, 200] for f in range(10)}            # flying
    traj.update({f: [350, 1220] for f in range(10, 40)})          # still on the floor from frame 10
    xy, frame = ev.floor_point_at(traj, 0, 39, 30.0, 1080, h)
    assert xy == pytest.approx((3.0, 12.0))
    assert xy == ev.floor_point(traj, 0, 39, 30.0, 1080, h)
    assert frame == 10
    assert ev.floor_point_at(traj, 0, 9, 30.0, 1080, h) is None
    assert ev.floor_point_at(traj, 0, 39, 30.0, 1080, None) is None
```

Append to `tests/test_strategy_shots.py`:

```python
def test_rows_carry_hitter_xy_owner_unsure_and_landing_frame(tmp_path):
    out = make(tmp_path, [(seq(1.0, [(L, "long_serve"), (U, "clear"), (L, "smash")]), L)])
    doc = json.loads((out / "strokes.json").read_text())
    doc["strokes"][1]["owner_unsure"] = True
    (out / "strokes.json").write_text(json.dumps(doc))
    rows = build_shots(out)["shots"]
    assert rows[0]["hitter_xy"] == [3.0, 9.5]
    assert rows[1]["hitter_xy"] == [3.0, 4.0]
    assert [r["owner_unsure"] for r in rows] == [False, True, False]
    assert all(r["landing_frame"] is None for r in rows)    # no trajectory: no floor landing


def test_rows_hitter_xy_none_when_positions_unusable(tmp_path):
    out = make(tmp_path, [(seq(1.0, [(L, "long_serve"), (U, "clear")]), L)], positions=False)
    assert all(r["hitter_xy"] is None for r in build_shots(out)["shots"])
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `PYTHONUTF8=1 $PY -B -m pytest -q -p no:cacheprovider --basetemp .pytest_tmp/t2 tests/test_landing.py tests/test_strategy_shots.py`
Expected: the three new tests FAIL (`AttributeError: floor_point_at` / `KeyError: 'hitter_xy'`).

- [ ] **Step 3: Implement**

In `evidence.py`, split `find_landing` so the run's first frame is available:

```python
def _still_run(points, fps, frame_h):
    """``(first_frame, mean_x, mean_y)`` of the first still run of >= 0.25 s, or None."""
    if not points or not fps or fps <= 0:
        return None
    radius = STILL_RADIUS_FRAC * frame_h
    need = STILL_MIN_SEC * fps
    i = 0
    while i < len(points):
        f0, x0, y0 = points[i]
        j = i
        while j + 1 < len(points) and math.hypot(points[j + 1][1] - x0, points[j + 1][2] - y0) <= radius:
            j += 1
        span = points[j][0] - f0
        if span >= need and (j - i + 1) >= STILL_MIN_FILL * (span + 1):
            run = points[i:j + 1]
            return (int(f0), sum(p[1] for p in run) / len(run), sum(p[2] for p in run) / len(run))
        i += 1
    return None


def find_landing(points, fps, frame_h):
    """Mean image point of the first still run of >= 0.25 s, or None."""
    run = _still_run(points, fps, frame_h)
    return (run[1], run[2]) if run else None
```

Replace `floor_point` with:

```python
def floor_point_at(trajectory, first_frame, last_frame, fps, frame_h, h, static_points=()):
    """``(court_xy, first_frame_of_the_still_run)`` over ``first_frame..last_frame``, or None."""
    if h is None or not frame_h:
        return None
    try:
        frames = range(int(first_frame), int(last_frame) + 1)
    except (TypeError, ValueError, OverflowError):
        return None
    points = clean_track(trajectory, frames, frame_h, static_points)
    run = _still_run(points, fps, frame_h)
    if not run:
        return None
    xy = to_court(h, (run[1], run[2]))
    return (xy, run[0]) if xy else None


def floor_point(trajectory, first_frame, last_frame, fps, frame_h, h, static_points=()):
    """Court metres of the first still run of the cleaned track over ``first_frame..last_frame``, or None."""
    got = floor_point_at(trajectory, first_frame, last_frame, fps, frame_h, h, static_points)
    return got[0] if got else None
```

In `shots.py`, replace `_LandingInputs.floor` with `floor_at` and keep `floor` as a wrapper:

```python
    def floor_at(self, frame, end_sec, fps):
        """``(landing, frame)`` of the terminal floor landing after the hit at ``frame``, or (None, None)."""
        if not self.trajectory or not self.frame_h:
            return None, None
        last = int((end_sec + ev.LANDING_AFTER_END_SEC) * fps)
        got = ev.floor_point_at(self.trajectory, frame + 1, last, fps, self.frame_h, self.h, self.static)
        if not got or not ev.floor_plausible(got[0]):
            return None, None
        xy, at = got
        return land.make(xy[0], xy[1], "floor"), at

    def floor(self, frame, end_sec, fps):
        """The terminal floor landing after the hit at ``frame`` (outcome E2), or None."""
        return self.floor_at(frame, end_sec, fps)[0]
```

In `_drop_repeated_floors`, clear the frame with the landing:

```python
    for i in ev.repeated([(r["landing"]["x"], r["landing"]["y"]) for r in floors]):
        floors[i]["landing"] = None
        floors[i]["landing_frame"] = None
```

In `build_shots`, add the three keys to each row dict (after `"landing": None,`):

```python
                "landing": None,
                "hitter_xy": [float(xy[0]), float(xy[1])] if xy else None,
                "owner_unsure": s.get("owner_unsure") is True,
                "landing_frame": None,
```

and replace the last-row floor line:

```python
        if rows:
            rows[-1]["landing"], rows[-1]["landing_frame"] = li.floor_at(hits[-1][1], seg["end_sec"], fps)
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `PYTHONUTF8=1 $PY -B -m pytest -q -p no:cacheprovider --basetemp .pytest_tmp/t2 tests/test_landing.py tests/test_strategy_shots.py tests/test_strategy_facts.py tests/test_rally_learned_segments.py`
Expected: PASS. All existing tests are unchanged, which shows the additive-only constraint holds. If
`tests/test_strategy_facts.py` does not exist, run `tests/ -k "strategy or landing or outcome"` instead.

- [ ] **Step 5: Commit**

```bash
git add badminton_analysis/outcomes/evidence.py badminton_analysis/strategy/shots.py tests/test_landing.py tests/test_strategy_shots.py
git commit -m "Shot table: hitter position, owner-unsure flag and floor-landing frame per row"
```

---

### Task 3: Gates, payload, atomic writer and backfill CLI

**Files:**
- Modify: `badminton_analysis/stroke/speed.py`
- Modify: `docs/superpowers/specs/2026-12-15-stroke-launch-speed-design.md` (section 3.4: add `no_rally`)
- Test: `tests/test_stroke_speed.py`

**Interfaces:**
- Consumes: `fit_launch`, `launch_kmh` (Task 1); `build_shots` rows (Task 2).
- Produces: `CONTACT_HEIGHT_M: dict`, `BANDS_KMH: dict`, `shot_speed(row, nxt, fps) -> {"speed_kmh", "flight_s", "reason"}`,
  `build_payload(table, strokes) -> dict`, `write_speeds(result_dir) -> dict | None` (the payload
  written, or None when the file was removed or not written), `FILE = "stroke_speeds.json"`, `main(argv) -> int`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_stroke_speed.py`:

```python
from badminton_analysis.stroke.speed import shot_speed, build_payload, write_speeds

FPS = 100.0


def row(frame, hitter, group, xy, *, landing=None, last=False, broken=False, unsure=False,
        landing_frame=None, stroke=None):
    return {"frame": frame, "time": frame / FPS, "hitter": hitter, "group": group,
            "stroke": stroke or group, "hitter_xy": list(xy) if xy else None,
            "landing": landing, "last": last, "link_broken": broken, "owner_unsure": unsure,
            "landing_frame": landing_frame}


def lnd(x, y):
    return {"x": x, "y": y, "side": "upper" if y < 6.7 else "lower", "depth": "rear",
            "source": "feet", "out": False}


def smash_pair(dt_frames=40):
    a = row(100, "lower", "smash", (3.0, 11.5), landing=lnd(3.5, 3.0))
    b = row(100 + dt_frames, "upper", "lift", (3.5, 2.4))
    return a, b


def test_linked_smash_gets_a_plausible_speed():
    a, b = smash_pair()
    got = shot_speed(a, b, FPS)
    assert got["reason"] is None
    assert 100 <= got["speed_kmh"] <= 450
    assert got["flight_s"] == 0.4


@pytest.mark.parametrize("mutate,reason", [
    (lambda a, b: a.update(group=None), "unknown_stroke"),
    (lambda a, b: b.update(group=None), "unknown_stroke"),
    (lambda a, b: a.update(owner_unsure=True), "owner_unsure"),
    (lambda a, b: b.update(owner_unsure=True), "owner_unsure"),
    (lambda a, b: a.update(link_broken=True), "link_broken"),
    (lambda a, b: a.update(hitter_xy=None), "no_position"),
    (lambda a, b: a.update(landing=None), "no_position"),
    (lambda a, b: a.update(landing=lnd(9.5, 3.0)), "off_court"),
    (lambda a, b: b.update(frame=110, time=1.10), "flight_time"),     # 0.10 s
    (lambda a, b: b.update(frame=450, time=4.50), "flight_time"),     # 3.5 s
    (lambda a, b: b.update(frame=300, time=3.0), "implausible"),      # a "smash" taking 2 s
])
def test_each_gate_sets_its_reason(mutate, reason):
    a, b = smash_pair()
    mutate(a, b)
    got = shot_speed(a, b, FPS)
    assert got == {"speed_kmh": None, "flight_s": got["flight_s"], "reason": reason}


def test_last_shot_without_floor_landing():
    a = row(100, "lower", "smash", (3.0, 11.5), last=True)
    assert shot_speed(a, None, FPS)["reason"] == "last_shot"


def test_last_shot_with_floor_landing_uses_its_frame_and_zero_height():
    a = row(100, "lower", "smash", (3.0, 11.5), last=True, landing=lnd(3.2, 2.0), landing_frame=140)
    got = shot_speed(a, None, FPS)
    assert got["reason"] is None and got["flight_s"] == 0.4


def test_no_fit_reason(monkeypatch):
    monkeypatch.setattr(SP, "fit_launch", lambda *a: None)
    a, b = smash_pair()
    assert shot_speed(a, b, FPS)["reason"] == "no_fit"


def test_payload_one_entry_per_stroke_in_frame_order_without_validated_key():
    a, b = smash_pair()
    b["last"] = True
    table = {"fps": FPS, "shots": [a, b]}
    strokes = [{"frame": 140, "hitter": "upper"}, {"frame": 100, "hitter": "lower"},
               {"frame": 999, "hitter": "lower"}, {"frame": "x", "hitter": "lower"},
               {"frame": 100, "hitter": "lower"}]
    p = build_payload(table, strokes)
    assert p["schema"] == 1 and p["model"] == "drag_endpoint_v1" and p["fps"] == FPS
    assert "validated" not in json.dumps(p)
    assert [e["frame"] for e in p["speeds"]] == [100, 100, 140, 999]
    assert p["speeds"][0] == p["speeds"][1]
    assert p["speeds"][2]["reason"] == "last_shot"        # b is the rally's last row in this table
    assert p["speeds"][3] == {"frame": 999, "hitter": "lower", "speed_kmh": None,
                              "flight_s": None, "reason": "no_rally"}


def test_payload_without_segments_marks_every_stroke_no_rally():
    p = build_payload({"fps": None, "shots": []}, [{"frame": 5, "hitter": "upper"}])
    assert p["speeds"][0]["reason"] == "no_rally"
```

Add the result-directory tests. They build a run with the same `make` helper style as
`tests/test_strategy_shots.py`, with real group names:

```python
def make_run(tmp_path, shots, fmt="singles", name="run"):
    """shots: [(time_sec, hitter, stroke, group)], one rally spanning 0-19 s, positions per side."""
    out = tmp_path / name
    out.mkdir(parents=True, exist_ok=True)
    (out / "rally_segments.json").write_text(json.dumps({"fps": FPS, "rallies": [
        {"id": 1, "start_frame": 0, "end_frame": 1900, "start_sec": 0.0, "end_sec": 19.0,
         "degraded": False}]}))
    (out / "strokes.json").write_text(json.dumps({"schema": 2, "strokes": [
        {"frame": round(t * FPS), "hitter": h, "stroke": s, "group": g, "confidence": 0.9}
        for t, h, s, g in shots]}))
    (out / "metadata.json").write_text(json.dumps({"match_format": fmt}))
    pos = {"upper": [3.0, 2.4], "lower": [3.0, 11.5]}
    (out / "detections.jsonl").write_text("\n".join(
        json.dumps({"frame": f, "players": {s: {"court": pos[s]} for s in pos}})
        for f in range(0, 1900, 5)) + "\n")
    return out


RALLY = [(1.0, "lower", "long_serve", "serve"), (2.2, "upper", "clear", "clear"),
         (3.6, "lower", "smash", "smash"), (4.0, "upper", "lift", "lift")]


def test_write_speeds_writes_file(tmp_path):
    out = make_run(tmp_path, RALLY)
    p = write_speeds(out)
    disk = json.loads((out / "stroke_speeds.json").read_text(encoding="utf-8"))
    assert disk == p
    assert len(disk["speeds"]) == 4
    assert any(e["speed_kmh"] for e in disk["speeds"])


def test_write_speeds_removes_file_for_doubles_and_missing_strokes(tmp_path):
    out = make_run(tmp_path, RALLY, fmt="doubles")
    (out / "stroke_speeds.json").write_text("{}")
    assert write_speeds(out) is None
    assert not (out / "stroke_speeds.json").exists()
    out2 = make_run(tmp_path, RALLY, name="r2")
    (out2 / "stroke_speeds.json").write_text("{}")
    (out2 / "strokes.json").unlink()
    assert write_speeds(out2) is None
    assert not (out2 / "stroke_speeds.json").exists()


def test_write_speeds_never_raises_on_garbage(tmp_path):
    out = make_run(tmp_path, RALLY)
    (out / "strokes.json").write_text("{not json")
    assert write_speeds(out) is None


def test_cli_backfills_and_reports(tmp_path, capsys):
    a = make_run(tmp_path, RALLY, name="a")
    b = make_run(tmp_path, RALLY, name="b")
    assert SP.main([str(a), str(b)]) == 0
    assert (a / "stroke_speeds.json").exists() and (b / "stroke_speeds.json").exists()
    assert "speeds of 4 strokes" in capsys.readouterr().out
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `PYTHONUTF8=1 $PY -B -m pytest -q -p no:cacheprovider --basetemp .pytest_tmp/t3 tests/test_stroke_speed.py`
Expected: FAIL with `ImportError: cannot import name 'shot_speed'`.

- [ ] **Step 3: Implement** (append to `speed.py`)

```python
import argparse
import json
import os
import sys

FILE = "stroke_speeds.json"
SCHEMA = 1
MODEL = "drag_endpoint_v1"

CONTACT_HEIGHT_M = {"smash": 2.6, "clear": 2.5, "drop": 2.4, "drive": 1.4, "serve": 1.0,
                    "net": 1.0, "lift": 0.6}
FLOOR_HEIGHT_M = 0.0
BANDS_KMH = {"smash": (100, 450), "clear": (80, 320), "drop": (40, 260), "drive": (60, 320),
             "lift": (40, 260), "net": (5, 120), "serve": (20, 220)}
MIN_FLIGHT_S = 0.15
MAX_FLIGHT_S = 3.0
COURT_W, COURT_L, COURT_SLACK_M = 6.1, 13.4, 1.0


def _none(reason, flight_s=None):
    return {"speed_kmh": None, "flight_s": flight_s, "reason": reason}


def _on_court(x, y):
    return (-COURT_SLACK_M <= x <= COURT_W + COURT_SLACK_M
            and -COURT_SLACK_M <= y <= COURT_L + COURT_SLACK_M)


def shot_speed(row, nxt, fps):
    """Launch speed of one ``build_shots`` row; ``nxt`` is the next row in its rally (None if last).

    Gates run in the spec's order (section 3.4); the first that fails names the reason."""
    group = row.get("group")
    last = bool(row.get("last")) or nxt is None
    if group not in CONTACT_HEIGHT_M or (not last and nxt.get("group") not in CONTACT_HEIGHT_M):
        return _none("unknown_stroke")
    if row.get("owner_unsure") or (not last and nxt.get("owner_unsure")):
        return _none("owner_unsure")
    landing = row.get("landing")
    if last:
        if not landing or row.get("landing_frame") is None:
            return _none("last_shot")
        end_frame, end_h = row["landing_frame"], FLOOR_HEIGHT_M
    else:
        if row.get("link_broken"):
            return _none("link_broken")
        end_frame, end_h = nxt.get("frame"), CONTACT_HEIGHT_M[nxt["group"]]
    xy = row.get("hitter_xy")
    if not xy or not landing or not _finite(xy[0], xy[1], landing.get("x"), landing.get("y")):
        return _none("no_position")
    if not _on_court(xy[0], xy[1]) or not _on_court(landing["x"], landing["y"]):
        return _none("off_court")
    if not fps or not _finite(end_frame, row.get("frame")):
        return _none("flight_time")
    flight = round((end_frame - row["frame"]) / fps, 3)
    if not MIN_FLIGHT_S <= flight <= MAX_FLIGHT_S:
        return _none("flight_time", flight)
    fit = fit_launch((xy[0], xy[1], CONTACT_HEIGHT_M[group]),
                     (landing["x"], landing["y"], end_h), flight)
    if fit is None:
        return _none("no_fit", flight)
    kmh = launch_kmh(fit[0])
    lo, hi = BANDS_KMH[group]
    if not lo <= kmh <= hi:
        return _none("implausible", flight)
    return {"speed_kmh": kmh, "flight_s": flight, "reason": None}


def build_payload(table, strokes):
    """``stroke_speeds.json`` for ``strokes`` (the strokes.json list) from a ``build_shots`` table."""
    fps = table.get("fps")
    shots = table.get("shots") or []
    by_frame = {}
    for k, r in enumerate(shots):
        nxt = None if r.get("last") or k + 1 >= len(shots) else shots[k + 1]
        by_frame.setdefault(r.get("frame"), shot_speed(r, nxt, fps))
    rows = []
    for s in strokes if isinstance(strokes, list) else []:
        if not isinstance(s, dict) or not _finite(s.get("frame")):
            continue
        frame = int(s["frame"])
        res = by_frame.get(frame) or _none("no_rally")
        rows.append({"frame": frame, "hitter": s.get("hitter"), **res})
    rows.sort(key=lambda e: e["frame"])
    return {"schema": SCHEMA, "model": MODEL, "fps": fps, "speeds": rows}


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _remove(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def write_speeds(result_dir):
    """Write ``stroke_speeds.json`` for one result dir; the payload, or None (removed / not written).

    Never raises: a doubles run or a missing / unreadable strokes.json removes a stale file."""
    result_dir = str(result_dir)
    path = os.path.join(result_dir, FILE)
    try:
        meta = _read(os.path.join(result_dir, "metadata.json")) or {}
        doc = _read(os.path.join(result_dir, "strokes.json"))
        strokes = doc.get("strokes") if isinstance(doc, dict) else None
        if meta.get("match_format") == "doubles" or not isinstance(strokes, list):
            _remove(path)
            return None
        from ..strategy.shots import build_shots
        payload = build_payload(build_shots(result_dir), strokes)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
        return payload
    except Exception as exc:
        print(f"{result_dir}: stroke speeds not written ({exc!r})")
        return None


def main(argv=None):
    p = argparse.ArgumentParser(description="Write stroke_speeds.json for analysed result dirs.")
    p.add_argument("results", nargs="+")
    p.add_argument("--debug", action="store_true", help="print every stroke's result")
    a = p.parse_args(argv)
    for d in a.results:
        payload = write_speeds(d)
        if payload is None:
            print(f"{d}: no stroke speeds (doubles, no strokes.json, or an error)")
            continue
        n = sum(1 for e in payload["speeds"] if e["speed_kmh"] is not None)
        print(f"{d}: {n} speeds of {len(payload['speeds'])} strokes")
        if a.debug:
            for e in payload["speeds"]:
                print(json.dumps(e))
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

Spec edit: in section 3.4's table, add a last row
``| `no_rally` | the stroke lies outside every rally segment (no shot-table row) |``. In section 8.1
"Gates", add "and `no_rally`".

- [ ] **Step 4: Run the tests to verify they pass**

Run: `PYTHONUTF8=1 $PY -B -m pytest -q -p no:cacheprovider --basetemp .pytest_tmp/t3 tests/test_stroke_speed.py`
Expected: PASS. If `test_write_speeds_writes_file` finds no speed at all, print the payload with
`SP.main([str(out), "--debug"])` and check the reasons. The fixture players stand at y 11.5 and 2.4,
so the smash's flight of 0.4 s should fit within its band.

- [ ] **Step 5: Commit**

```bash
git add badminton_analysis/stroke/speed.py tests/test_stroke_speed.py docs/superpowers/specs/2026-12-15-stroke-launch-speed-design.md
git commit -m "Stroke speed: confidence gates, stroke_speeds.json writer and backfill CLI"
```

---

### Task 4: Write speeds during analysis, label saves and relabel

**Files:**
- Modify: `badminton_analysis/system.py` (`process_video` after `_run_stroke_classification`; `_withhold_singles_outputs_for_doubles`)
- Modify: `badminton_analysis/stroke/relabel.py` (`rescore_reports`, `relabel`)
- Test: `tests/test_stroke_speed.py`

**Interfaces:**
- Consumes: `speed.write_speeds(result_dir)` (Task 3).
- Produces: `rescore_reports` and `relabel` refresh `stroke_speeds.json` as a side effect. Their
  return values are unchanged.

- [ ] **Step 1: Write the failing tests**

```python
from badminton_analysis.stroke import relabel


def test_rescore_reports_rewrites_speeds_after_a_retype(tmp_path):
    out = make_run(tmp_path, [(1.0, "lower", "long_serve", "serve"),
                              (2.2, "upper", "drop", "drop"),
                              (3.4, "upper", "lift", "lift")])   # same side twice: link broken
    write_speeds(out)
    before = json.loads((out / "stroke_speeds.json").read_text(encoding="utf-8"))
    doc = json.loads((out / "strokes.json").read_text())
    doc["strokes"][2]["hitter"] = "lower"                       # owner fixes the hitter
    (out / "strokes.json").write_text(json.dumps(doc))
    relabel.rescore_reports(out)                                # no posture reports: returns 0
    after = json.loads((out / "stroke_speeds.json").read_text(encoding="utf-8"))
    assert before["speeds"][1]["reason"] == "link_broken"
    assert after["speeds"][1]["reason"] != "link_broken"


def test_rescore_reports_survives_a_speed_error(tmp_path, monkeypatch):
    out = make_run(tmp_path, RALLY)
    monkeypatch.setattr(SP, "build_payload", lambda *a: 1 / 0)
    assert relabel.rescore_reports(out) == 0
    assert not (out / "stroke_speeds.json").exists()


def test_relabel_doubles_removes_speeds(tmp_path):
    out = make_run(tmp_path, RALLY, fmt="doubles")
    (out / "stroke_speeds.json").write_text("{}")
    relabel.relabel(str(out), weights=None, labels_dir=None)
    assert not (out / "stroke_speeds.json").exists()
```

For the system hook, add to `tests/test_stroke_speed.py` a test that calls the helper on a bare instance:

```python
def test_system_withhold_list_includes_speeds(tmp_path):
    from badminton_analysis.system import BadmintonAnalysisSystem
    sysobj = BadmintonAnalysisSystem.__new__(BadmintonAnalysisSystem)
    sysobj.save_dir = str(tmp_path)
    (tmp_path / "stroke_speeds.json").write_text("{}")
    sysobj._withhold_singles_outputs_for_doubles()
    assert not (tmp_path / "stroke_speeds.json").exists()
```

(`BadmintonAnalysisSystem` is the class at `system.py:285` that defines `_withhold_singles_outputs_for_doubles`.)

- [ ] **Step 2: Run the tests to verify they fail**

Run: `PYTHONUTF8=1 $PY -B -m pytest -q -p no:cacheprovider --basetemp .pytest_tmp/t4 tests/test_stroke_speed.py -k "rescore or relabel or withhold"`
Expected: FAIL. The speeds file is unchanged, still present, or never written.

- [ ] **Step 3: Implement**

`relabel.py`: add a helper near the top (after the imports) and call it in three places.

```python
def _refresh_speeds(result_dir):
    """Rewrite stroke_speeds.json from the current strokes.json; never raises."""
    try:
        from . import speed
        speed.write_speeds(result_dir)
    except Exception as exc:
        print(f"{result_dir}: stroke speeds not refreshed ({exc!r})")
```

- In `rescore_reports`, call `_refresh_speeds(result_dir)` as the first statement after
  `result_dir = str(result_dir)`, before the early `return 0`s, so runs without posture reports
  still get speeds.
- In `relabel`, in the doubles branch, call `_refresh_speeds(result_dir)` before its `return`
  (it removes the file).
- In `relabel`, after `n_reports = ...`, call `_refresh_speeds(result_dir)` (the strokes were just
  rewritten, and `rescore_reports` is not on this path).

`system.py`:
- In `_withhold_singles_outputs_for_doubles`, add `"stroke_speeds.json"` to the tuple of names.
- In `process_video`, change the singles branch to:

```python
        else:
            labels = self._run_stroke_classification()
            self._write_stroke_speeds()
            if self.analyze_technique:
                self._run_technique_analysis(labels)
```

and add the method next to `_apply_owner_stroke_labels`:

```python
    def _write_stroke_speeds(self):
        """stroke_speeds.json from the classified (owner-corrected) strokes; never fatal."""
        try:
            from .stroke import speed
            payload = speed.write_speeds(self.save_dir)
            if payload is not None:
                n = sum(1 for e in payload["speeds"] if e["speed_kmh"] is not None)
                print(f"Stroke speeds: {n} of {len(payload['speeds'])} strokes -> {speed.FILE}")
        except Exception as exc:
            print(f"Stroke speeds could not be written: {exc!r}")
```

`_run_stroke_classification` already removes `strokes.json` when labels are withheld, so
`write_speeds` then removes a stale speeds file too. `_rescore_owner_stroke_reports` calls
`rescore_reports`, which refreshes speeds again after the technique pass. That is harmless and idempotent.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `PYTHONUTF8=1 $PY -B -m pytest -q -p no:cacheprovider --basetemp .pytest_tmp/t4 tests/test_stroke_speed.py tests/test_relabel*.py tests/test_stroke_labels*.py tests/test_owner_labels*.py`
Expected: PASS (skip any glob that matches no file).

- [ ] **Step 5: Commit**

```bash
git add badminton_analysis/system.py badminton_analysis/stroke/relabel.py tests/test_stroke_speed.py
git commit -m "Write stroke speeds after classification, owner label applies and relabel"
```

---

### Task 5: Workspace model, pref key and strings

**Files:**
- Modify: `static/kestrel/views/workspace_model.js` (`buildWorkspaceModel`; new `activeSpeed`, `speedByFrame`)
- Modify: `static/kestrel/views/workspace.js` (re-export the two helpers next to the existing re-exports)
- Modify: `static/kestrel/core/prefs.js` (`PREF_KEYS.speedOverlay`)
- Modify: `static/kestrel/core/i18n.js` (zh + en)
- Test: `tests/js/stroke_speed.test.mjs` (new)

**Interfaces:**
- Produces: `buildWorkspaceModel({..., speeds})`. Each stroke gains `speedKmh: number | null`.
  `speedByFrame(doc) -> Map<frame, kmh>`. `activeSpeed(strokes, timeSec, windowSec = SPEED_SHOW_SEC) -> stroke | null`.
  `SPEED_SHOW_SEC = 1.5`. `PREF_KEYS.speedOverlay === 'kestrel_speed_overlay'`. i18n keys `ws.speed`,
  `ws.speed_unit`, `ws.speed_toggle`.

- [ ] **Step 1: Write the failing tests** (`tests/js/stroke_speed.test.mjs`)

```js
import test from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../../static/kestrel/views/workspace_model.js';
import { PREF_KEYS } from '../../static/kestrel/core/prefs.js';
import { STRINGS } from '../../static/kestrel/core/i18n.js';

const strokes = { schema: 2, strokes: [
  { frame: 30, hitter: 'lower', stroke: 'smash', group: 'smash' },
  { frame: 60, hitter: 'upper', stroke: 'lift', group: 'lift' },
  { frame: 90, hitter: 'lower', stroke: 'clear', group: 'clear' },
] };
const speeds = { schema: 1, model: 'drag_endpoint_v1', fps: 30, speeds: [
  { frame: 30, hitter: 'lower', speed_kmh: 214, flight_s: 1.0, reason: null },
  { frame: 60, hitter: 'upper', speed_kmh: null, flight_s: null, reason: 'link_broken' },
] };

test('speedByFrame: numbers only, bad docs give an empty map', () => {
  assert.deepEqual([...M.speedByFrame(speeds)], [[30, 214]]);
  assert.equal(M.speedByFrame(null).size, 0);
  assert.equal(M.speedByFrame({ speeds: 'x' }).size, 0);
  assert.equal(M.speedByFrame({ speeds: [{ frame: 'a', speed_kmh: 3 }] }).size, 0);
});

test('buildWorkspaceModel: joins speedKmh by frame; missing file = all null', () => {
  const m = M.buildWorkspaceModel({ strokes, speeds, fps: 30 });
  assert.deepEqual(m.strokes.map((s) => s.speedKmh), [214, null, null]);
  const bare = M.buildWorkspaceModel({ strokes, fps: 30 });
  assert.deepEqual(bare.strokes.map((s) => s.speedKmh), [null, null, null]);
});

test('activeSpeed: window [hit, hit + 1.5 s), latest hit wins, null speeds skipped', () => {
  const list = [
    { i: 1, time: 1.0, speedKmh: 214 },
    { i: 2, time: 2.0, speedKmh: null },
    { i: 3, time: 2.2, speedKmh: 150 },
  ];
  assert.equal(M.SPEED_SHOW_SEC, 1.5);
  assert.equal(M.activeSpeed(list, 0.99), null);
  assert.equal(M.activeSpeed(list, 1.0).i, 1);
  assert.equal(M.activeSpeed(list, 2.1).i, 1);   // stroke 2 has no speed
  assert.equal(M.activeSpeed(list, 2.3).i, 3);   // overlaps stroke 1's window: latest wins
  assert.equal(M.activeSpeed(list, 3.69).i, 3);
  assert.equal(M.activeSpeed(list, 3.7), null);
  assert.equal(M.activeSpeed(list, 1.2, 0), null);
  assert.equal(M.activeSpeed(null, 1.0), null);
  assert.equal(M.activeSpeed(list, NaN), null);
});

test('pref key and strings exist in both languages, with no validation wording', () => {
  assert.equal(PREF_KEYS.speedOverlay, 'kestrel_speed_overlay');
  for (const k of ['ws.speed', 'ws.speed_unit', 'ws.speed_toggle']) {
    for (const lang of ['zh', 'en']) {
      assert.ok(STRINGS[lang][k], `${lang} ${k}`);
      assert.doesNotMatch(STRINGS[lang][k], /valid|estimat|approx|约|估|验证/i);
    }
  }
});
```

(Check how `i18n.test.mjs` imports `STRINGS` and use the same import.)

- [ ] **Step 2: Run the tests to verify they fail**

Run: `node --test tests/js/stroke_speed.test.mjs`
Expected: FAIL (`M.speedByFrame is not a function`).

- [ ] **Step 3: Implement**

`workspace_model.js`:

```js
/** How long the player shows a stroke's speed after its hit, seconds. */
export const SPEED_SHOW_SEC = 1.5;

/** stroke_speeds.json -> Map(frame -> km/h) of the strokes that have a speed. */
export function speedByFrame(doc) {
  const out = new Map();
  const list = doc && typeof doc === 'object' && Array.isArray(doc.speeds) ? doc.speeds : [];
  for (const e of list) {
    if (e && isNum(e.frame) && isNum(e.speed_kmh)) out.set(e.frame, e.speed_kmh);
  }
  return out;
}

/** The stroke whose speed shows at `timeSec`: hit <= t < hit + windowSec, latest hit first; else null. */
export function activeSpeed(strokes, timeSec, windowSec = SPEED_SHOW_SEC) {
  if (!Array.isArray(strokes) || !isNum(timeSec) || !(windowSec > 0)) return null;
  let best = null;
  for (const s of strokes) {
    if (!s || !isNum(s.speedKmh) || !isNum(s.time)) continue;
    if (s.time <= timeSec && timeSec < s.time + windowSec && (!best || s.time > best.time)) best = s;
  }
  return best;
}
```

In `buildWorkspaceModel`, destructure `speeds` from the input
(`const { rallies, strokes, techReports, fps, insights, athleteSide, speeds } = obj(input);`). Before
`const list = ...`, add `const kmh = speedByFrame(speeds);`, and add to the returned stroke object
(after `rallyId`): `speedKmh: frame !== null && kmh.has(frame) ? kmh.get(frame) : null,`. Update the
JSDoc's input/return lines to mention `speeds` and `speedKmh`.

`workspace.js`: add `speedByFrame`, `activeSpeed` and `SPEED_SHOW_SEC` to the existing import and
re-export from `./workspace_model.js` (follow how `buildWorkspaceModel` is imported and re-exported).

`prefs.js`: add `speedOverlay: 'kestrel_speed_overlay',` to `PREF_KEYS`.

`i18n.js`: in the `zh` table, next to `'ws.video'`:

```js
    'ws.speed': '速度',
    'ws.speed_unit': '公里/小时',
    'ws.speed_toggle': '显示击球速度',
```

and in the `en` table:

```js
    'ws.speed': 'Speed',
    'ws.speed_unit': 'km/h',
    'ws.speed_toggle': 'Show shot speed',
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `node --test tests/js/stroke_speed.test.mjs tests/js/workspace_model.test.mjs tests/js/i18n.test.mjs tests/js/prefs.test.mjs`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add static/kestrel/views/workspace_model.js static/kestrel/views/workspace.js static/kestrel/core/prefs.js static/kestrel/core/i18n.js tests/js/stroke_speed.test.mjs
git commit -m "Workspace model: per-stroke speed, active-speed window, pref key and strings"
```

---

### Task 6: Player overlay, toggle, list column and inspector row

**Files:**
- Modify: `static/kestrel/widgets/player.js` (`setOverlay`, Speed toggle)
- Modify: `static/kestrel/widgets.css` (`.ws-speed`, `.ws-speed-btn`)
- Modify: `static/kestrel/views/workspace.js` (`fetchStem`, `applyStem`, `onStrokesSaved`, `buildVideo`, `renderRows` header and row, `buildInspector`)
- Test: `tests/js/player.test.mjs`, `tests/js/workspace_mount.test.mjs`

**Interfaces:**
- Consumes: `activeSpeed`, `speedByFrame`, `PREF_KEYS.speedOverlay`, i18n keys (Task 5).
- Produces: `player.setOverlay(fn | null)`, where `fn(timeSec) -> { text: string, side: 'upper' | 'lower' } | null`.
  The toggle is shown only while `fn` is set. The pref value is `'1'` or `'0'`, and missing means on.

- [ ] **Step 1: Write the failing tests** (append to `tests/js/player.test.mjs`)

```js
test('player overlay: hidden without a function; shows text on the hitter half; toggle saves', () => {
  installEnv();
  try {
    const prefs = memPrefs();
    const p = createPlayer({ files: ['/a.mp4'], lang: 'en', prefs });
    const find = (cls) => everything(p.el).find((e) => e.classList && e.classList.contains(cls));
    const label = find('ws-speed');
    const btn = find('ws-speed-btn');
    assert.equal(btn.hidden, true, 'no overlay function: no toggle');
    assert.equal(label.hidden, true);
    p.setOverlay((t) => (t >= 1 && t < 2.5 ? { text: '214 km/h · SMASH', side: 'lower' } : null));
    assert.equal(btn.hidden, false);
    assert.equal(btn.getAttribute('aria-pressed'), 'true', 'on by default');
    p.video.currentTime = 1.2;
    p.video.dispatch('timeupdate');
    assert.equal(label.hidden, false);
    assert.equal(label.textContent, '214 km/h · SMASH');
    assert.ok(label.classList.contains('lower'));
    p.video.currentTime = 0.5;                 // scrub back before the hit
    p.video.dispatch('seeked');
    assert.equal(label.hidden, true);
    p.video.currentTime = 1.5;
    p.video.dispatch('seeked');
    btn.dispatch('click');
    assert.equal(label.hidden, true, 'toggled off');
    assert.equal(prefs.m.get('kestrel_speed_overlay'), '0');
    assert.equal(btn.getAttribute('aria-pressed'), 'false');
    p.setOverlay(null);
    assert.equal(btn.hidden, true);
    p.destroy();
  } finally { removeEnv(); }
});

test('player overlay: a saved "off" is restored', () => {
  installEnv();
  try {
    const p = createPlayer({ files: ['/a.mp4'], lang: 'en', prefs: memPrefs({ kestrel_speed_overlay: '0' }) });
    p.setOverlay(() => ({ text: '100 km/h', side: 'upper' }));
    const label = everything(p.el).find((e) => e.classList && e.classList.contains('ws-speed'));
    p.video.dispatch('timeupdate');
    assert.equal(label.hidden, true);
    p.destroy();
  } finally { removeEnv(); }
});
```

If `fake_dom.mjs` does not let a test set `video.currentTime` or dispatch `seeked`, extend the
fake element minimally (a plain writable property and a generic `dispatch`) and note it in the commit.

Then append to `tests/js/workspace_mount.test.mjs`, which already has the `singles()` routes,
`withPage`, `out` and `everything`. This covers Review Focus 4 and the happy path. The first stroke
(frame 30, rally 1) is selected on load.

```js
const SPEEDS = { schema: 1, model: 'drag_endpoint_v1', fps: 30, speeds: [
  { frame: 30, hitter: 'lower', speed_kmh: 214, flight_s: 1.0, reason: null },
  { frame: 60, hitter: 'upper', speed_kmh: null, flight_s: null, reason: 'last_shot' },
] };
const rowsOf = (c) => everything(c.querySelector('.ws-list')).filter((e) => e.classList && e.classList.contains('ws-row'));

test('shot speed: list column, inspector row and player toggle from stroke_speeds.json', async () => {
  const routes = singles();
  routes[out('s', 'stroke_speeds.json')] = SPEEDS;
  await withPage(async ({ container, calls }) => {
    assert.ok(calls.fetched.includes(out('s', 'stroke_speeds.json')));
    assert.match(container.querySelector('.ws-list').textContent, /Speed \(km\/h\)/);
    const rows = rowsOf(container);
    assert.match(rows[0].textContent, /214/);
    assert.doesNotMatch(rows[1].textContent, /km\/h/);
    assert.match(container.querySelector('.ws-insp .ws-speed-row').textContent, /214 km\/h/);
    assert.equal(container.querySelector('.ws-speed-btn').hidden, false);
    assert.doesNotMatch(container.textContent, /validat|estimat/i);
  }, { routes });
});

test('shot speed: a run without stroke_speeds.json shows no speeds, no toggle and no error', async () => {
  await withPage(async ({ container }) => {
    assert.ok(container.querySelector('.ws-top'), 'the page renders');
    assert.equal(container.querySelector('.ws-insp .ws-speed-row'), null);
    assert.equal(container.querySelector('.ws-speed-btn').hidden, true);
    for (const r of rowsOf(container)) assert.doesNotMatch(r.textContent, /\b214\b/);
  });
});
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `node --test tests/js/player.test.mjs tests/js/workspace_mount.test.mjs`
Expected: FAIL (`p.setOverlay is not a function`, missing speed column).

- [ ] **Step 3: Implement**

`player.js`. Inside `createPlayer`, after `msg`:

```js
  // Shot speed overlay: a label on the hitter's half, painted from a caller-given function of the time.
  const speedEl = h('div', { class: 'mono ws-speed', hidden: true, 'aria-hidden': 'true' });
  stage.appendChild(speedEl);
  let overlayFn = null;
  let speedOn = store.get(PREF_KEYS.speedOverlay, '1') !== '0';
  const speedBtn = h('button', {
    type: 'button', class: 'ws-ibtn ws-speed-btn', hidden: true,
    'aria-pressed': speedOn ? 'true' : 'false',
    'aria-label': t('ws.speed_toggle', lang), title: t('ws.speed_toggle', lang),
    onclick: () => {
      speedOn = !speedOn;
      store.set(PREF_KEYS.speedOverlay, speedOn ? '1' : '0');
      setAttr(speedBtn, 'aria-pressed', speedOn ? 'true' : 'false');
      paintSpeed();
    },
  }, 'km/h');

  function paintSpeed() {
    const cur = isNum(video.currentTime) ? video.currentTime : 0;
    const v = overlayFn && speedOn ? overlayFn(cur) : null;
    if (!v || !v.text) {
      speedEl.hidden = true;
      return;
    }
    setText(speedEl, v.text);
    speedEl.classList.toggle('upper', v.side === 'upper');
    speedEl.classList.toggle('lower', v.side !== 'upper');
    speedEl.hidden = false;
  }

  function setOverlay(fn) {
    overlayFn = typeof fn === 'function' ? fn : null;
    speedBtn.hidden = !overlayFn;
    paintSpeed();
  }
```

Put `speedBtn` in `ctlRow` right before `theaterBtn`. Repaint on time changes. Next to the existing
`timeupdate` listener:

```js
  video.addEventListener('timeupdate', paintSpeed);
  video.addEventListener('seeked', paintSpeed);
  // Frame-accurate repaint while playing, where the browser has it.
  if (typeof video.requestVideoFrameCallback === 'function') {
    const onFrame = () => { if (destroyed) return; paintSpeed(); video.requestVideoFrameCallback(onFrame); };
    video.requestVideoFrameCallback(onFrame);
  }
```

Add `setOverlay` to the returned object. `isNum`, `setText`, `setAttr` and `t` are already imported
in `player.js`. If one is not, import it from the module the file already uses for the others.

`widgets.css`, after `.ws-tag-r[hidden]`:

```css
.ws-speed{position:absolute;left:14px;background:rgba(10,12,15,.72);color:#fff;font-size:15px;font-weight:600;padding:6px 12px;border-radius:8px;pointer-events:none;transition:opacity 120ms ease;}
.ws-speed.upper{top:52px;}
.ws-speed.lower{bottom:14px;}
.ws-speed[hidden]{display:none;}
@media (prefers-reduced-motion: reduce){.ws-speed{transition:none;}}
.ws-speed-btn{font-family:var(--font-mono);font-size:11px;}
```

White on `rgba(10,12,15,.72)` is the same pair `.ws-tag` already uses, which passes 4.5:1 over any frame.

`workspace.js`:
- `fetchStem`: add `out('stroke_speeds.json')` as a ninth parallel fetch named `speeds`. Add it to
  the `isAborted` check, **not** to `fileish`, and to the returned object (`..., outcomes, speeds }`).
- `applyStem`: `state.speedsDoc = d.speeds && d.speeds.ok && d.speeds.data && typeof d.speeds.data === 'object' ? d.speeds.data : null;`
  and change the model build to `buildWorkspaceModel({ ...state.modelInput, strokes: state.strokesDoc, speeds: state.speedsDoc })`.
  Also add `speedsDoc: null` to the initial `state` object next to `strokesDoc`.
- `onStrokesSaved`: fetch `stroke_speeds.json` alongside `strokes.json`
  (`const [r, sp] = await Promise.all([soft(getJSON(endpoints.output(s, 'strokes.json'), LONG)), soft(getJSON(endpoints.output(s, 'stroke_speeds.json'), LONG))]);`).
  Set `state.speedsDoc = sp.ok && sp.data && typeof sp.data === 'object' ? sp.data : null;` and pass
  `speeds: state.speedsDoc` to its `buildWorkspaceModel` call. After the repaints, call `paintSpeedOverlay()`.
- New function, called at the end of `buildVideo` (before `return player.el`) and from `onStrokesSaved`:

```js
  /** The player's speed label: the stroke whose speed window holds the video time (singles only). */
  function paintSpeedOverlay() {
    if (!refs.player) return;
    const any = !state.dbl && state.model && state.model.strokes.some((x) => isNum(x.speedKmh));
    refs.player.setOverlay(any ? (sec) => {
      const st = activeSpeed(state.model.strokes, sec);
      if (!st) return null;
      const name = st.uncertain ? '' : ' · ' + strokeName(st, lang).toUpperCase();
      return { text: `${fmtNumber(st.speedKmh)} ${t('ws.speed_unit', lang)}${name}`, side: st.hitter };
    } : null);
  }
```

  (`isNum` is imported in `workspace.js` already. If not, import it from where `workspace_model.js` gets it.)
- `renderRows`: add a header cell after the score header (line ~966):
  `h('th', { scope: 'col', class: 'kw-num' }, `${t('ws.speed', lang)} (${t('ws.speed_unit', lang)})`)`.
  Add a row cell after `scoreCell(...)`:
  `h('td', { class: 'mono kw-num' }, isNum(s.speedKmh) ? fmtNumber(s.speedKmh) : ''),`.
- `buildInspector`: after the `card-sub` line, add:

```js
    if (isNum(st.speedKmh)) {
      sec.appendChild(h('div', { class: 'ws-speed-row' }, [
        h('span', { class: 'k-label' }, t('ws.speed', lang)),
        h('span', { class: 'mono' }, `${fmtNumber(st.speedKmh)} ${t('ws.speed_unit', lang)}`),
      ]));
    }
```

  and in `widgets.css`: `.ws-speed-row{display:flex;gap:10px;align-items:baseline;margin:6px 0;}`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `node --test tests/js/*.test.mjs`
Expected: PASS, with no regressions in `workspace_mount`, `workspace_parts` or `views_import`.

- [ ] **Step 5: Commit**

```bash
git add static/kestrel/widgets/player.js static/kestrel/widgets.css static/kestrel/views/workspace.js tests/js/player.test.mjs tests/js/workspace_mount.test.mjs
git commit -m "Match player: shot speed overlay with toggle, speed column and inspector row"
```

---

### Task 7: Full verification, internal distribution check, live check, STATE.md

**Files:**
- Modify: this plan (append a "Results (internal)" section)
- Modify: `.ai/STATE.md` (the `stroke-launch-speed` row)

- [ ] **Step 1: Full test suites**

Run in the background (about 10 minutes): `PYTHONUTF8=1 $PY -B -m pytest -q -p no:cacheprovider --basetemp .pytest_tmp/full`
and `node --test tests/js/*.test.mjs`.
Expected: all pass. The STATE.md baseline is 1357 passed / 3 skipped at `33c86be` (more tests exist
now). Record the exact counts and the commit.

- [ ] **Step 2: Backfill and distribution check on copies of real runs (internal only)**

Copy (never write into the live `K:/kestrel/outputs`) the two runs:

```bash
mkdir -p .speedcheck && cp -r "K:/kestrel/outputs/DJI_20261024092943_0009_D" "K:/kestrel/outputs/DJI_20261024093729_0010_D" .speedcheck/
PYTHONUTF8=1 $PY -B -m badminton_analysis.stroke.speed .speedcheck/DJI_20261024092943_0009_D .speedcheck/DJI_20261024093729_0010_D
```

Then summarise per group (median, 10th-90th percentile, count with a speed, count per reason) with a
throwaway script in the scratchpad. Compare against published amateur launch ranges: smash roughly
150-300 km/h, clear 100-200, drop 50-120, net under 50. If a group's median is clearly outside its
range, adjust only `CONTACT_HEIGHT_M` or `BANDS_KMH` for that group, re-run, and record the change
and its reason. If anything changes, re-run `tests/test_stroke_speed.py`. Do not commit `.speedcheck/`
(add it to `.git/info/exclude`).

- [ ] **Step 3: Live UI check on a worktree server**

Start the app from the worktree on port 5071 (see memory "Worktree preview server": `::1` via
`localhost`, junctions for `outputs`/`data`). Point it at the `.speedcheck` copy, or junction
`outputs` to a folder that holds it. Open 0009's match page and check:
- the overlay label appears after a smash with a speed, on the correct half, and hides after 1.5 s;
- scrubbing backwards clears it;
- the toggle hides it and stays off after a reload;
- the list column and the inspector row show the same number;
- a run with no `stroke_speeds.json` shows no toggle, no column values and no error;
- no customer-visible text says "validated", "estimate" or similar (in en and zh).

Take a screenshot of the overlay.

- [ ] **Step 4: Confirm data deletion covers the file**

`auth/deletion.py` removes the whole outputs folder per match (`hooks.purge_match`), so
`stroke_speeds.json` goes with it. Confirm with `grep -n "purge_match" -A15 badminton_analysis/auth/deletion.py app.py`
that no per-file allow-list exists. If one does, add `stroke_speeds.json` to it, with a test next
to that list's existing test.

- [ ] **Step 5: Record the results and update STATE.md**

Append to this plan a `## Results (internal)` section with: the test counts and commit, the per-group
table from Step 2, any constant changes, the live-check outcome, and the line "Accuracy against a
reference speed: not measured (no footage with a speed reading)". Update the STATE.md row: built,
verified (counts), next = owner review/merge; internal accuracy note as above.

- [ ] **Step 6: Commit**

```bash
git add docs/superpowers/plans/2026-12-15-stroke-launch-speed.md .ai/STATE.md
git commit -m "Stroke speed: verification results and STATE.md"
```

## Results (internal)

Internal only: nothing here appears on a customer surface.

**Tests (HEAD `47f7d1f`):** full pytest 3286 passed, 2 skipped, 0 failed (502 s); `node --test tests/js/*.test.mjs`
624 passed, 0 failed.

**Backfill on copies of 0009 and 0010** (`.speedcheck/`, read from `K:/kestrel/outputs`, nothing written there):

| Group | 0009 strokes | With speed | Median km/h | p10-p90 | Published amateur range |
|---|---|---|---|---|---|
| smash | 10 | 4 | 120 | 109-130 | 150-300 |
| clear | 21 | 13 | 169 | 123-270 | 100-200 |
| drop | 23 | 17 | 87 | 55-171 | 50-120 |
| net | 28 | 11 | 57 | 38-92 | under 50 |
| lift | 19 | 8 | 116 | 91-167 | - |
| serve | 23 | 8 | 142 | 110-186 | - |
| drive | 2 | 0 | - | - | - |

- 0009: 61 of 127 strokes have a speed (48 %). Most withheld strokes are `no_rally` (mainly serves before a
  segment starts) and `last_shot`.
- 0010: 0 of 105. The existing position check in `strategy/shots.py` (`positions_usable`) fails 0010's upper
  side, so every shot lacks either the hitter's or the receiver's position (`no_position`). This is the same
  limitation that thins the zone facts on 0003/0004.
- Clear and drop medians sit inside their ranges; net is slightly high. Smash reads low (median 120 on 4
  samples, and 3 more smashes fell below the 100 km/h band floor). The sample is too small to name a cause,
  so no constant was changed. Candidates to look at with more labelled matches: smash hit-frame timing and the
  receiver reach offset.
- Accuracy against a reference speed: not measured (no footage with a speed reading).

**Live check** (worktree server on port 5071, a scratch state folder with the `.speedcheck` copies and a local
test account): on 0009 the label appears on the hitter's half after a hit with a speed (for example
`272 公里/小时 · 高远球` on the lower half at 0:30) and hides outside every window; scrubbing backwards shows the
stroke whose window holds the time; a new hit replaces the previous label; the toggle hides it and stays off after
a reload; the list column and the stroke card show the same number. With 0010's file moved away the page shows no
toggle, no column values and no speed row, and no error. No speed text in en or zh says validated, estimated or
experimental (the words found on the page belong to the existing segment, landing and shuttle-path cards).

**Deletion:** `app.py` `_delete_groups` removes every file in a match's outputs folder except `posture/` and
`thumb.jpg` (both handled separately), so `stroke_speeds.json` goes with the match. No allow-list to change.

**Changes made during execution (beyond the plan text):**
- `activeSpeed` takes the latest stroke whose window holds the time and returns nothing when that stroke has no
  speed, so a reply always clears the previous shot's label.
- `.ws-speed-btn[hidden]{display:none;}` added: `.ws-ibtn` sets `display:grid`, which otherwise keeps the toggle
  visible on runs without speeds.
- The toggle's text comes from `ws.speed_unit`.
- The floor-landing test expects frame 15, not 10: the track cleaner drops the first 5 points after a large
  image jump, so `landing_frame` can lag a true touchdown by up to 5 frames on abrupt tracks.
- After the whole-branch review (`f7447c3`, `b038aee`): a failed rewrite removes the old file instead of leaving it;
  re-segmenting rallies refreshes speeds on every touched match; the detection writer is flushed before speeds
  are written; relabel refreshes speeds before the posture rescore; the label shows and hides instantly (the fade
  was dropped from spec 5.2); the toggle is wide enough for `公里/小时`. Re-verified at `b038aee`: pytest 3289
  passed / 2 skipped, JS 624 passed. Not run: a fresh end-to-end analysis (every check used backfilled copies).

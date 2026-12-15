"""Shuttle launch speed per stroke (spec docs/superpowers/specs/2026-12-15-stroke-launch-speed-design.md).

A shuttle flies under gravity and quadratic drag. With the start (hitter) and end (receiver or
floor) points known in court metres and the flight time fixed, the launch velocity is the one that
reaches the end at that time: a three-unknown shooting problem solved by Newton's method. Pure
Python; ``fit_launch``, ``shot_speed`` and ``write_speeds`` never raise for bad input (``simulate`` and
``launch_kmh`` expect finite numbers).
"""
import math

G = 9.81                # m/s^2
VT = 6.7                # shuttle terminal velocity, m/s
K = G / (VT * VT)       # drag coefficient per metre: |a_drag| = K * |v|^2
STEP_S = 0.004          # integration step upper bound (RK4); spec 3.1's 0.002 s was relaxed to 0.004 s (RK4 stays within 1 % in tests)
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
    tmp = path + ".tmp"
    try:
        meta = _read(os.path.join(result_dir, "metadata.json")) or {}
        doc = _read(os.path.join(result_dir, "strokes.json"))
        strokes = doc.get("strokes") if isinstance(doc, dict) else None
        if meta.get("match_format") == "doubles" or not isinstance(strokes, list):
            _remove(path)
            return None
        from ..strategy.shots import build_shots
        payload = build_payload(build_shots(result_dir), strokes)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
        return payload
    except Exception as exc:
        print(f"{result_dir}: stroke speeds not written ({exc!r})")
        for stale in (path, tmp):          # never leave a speed that may no longer match strokes.json
            try:
                os.remove(stale)
            except Exception:
                pass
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

"""Per-rally evidence for the automatic labeller (spec 5.3).

E1 ``last_hitter``: the side of the last learned hit in the rally.
E2 landing: the cleaned shuttle track after the last hit, its first still run
(the shuttle on the floor) projected to court metres, judged in / out / net.
E3 ``next_server``: the side of the next rally's first hit after a pause.

Pure functions on already-loaded data (``load_trajectory`` reads one file); nothing here raises for
bad input.
"""
import json
import math
from pathlib import Path

NET_Y = 6.7
COURT = (6.1, 13.4)
SINGLES_SIDELINE_M = 0.46    # the singles sidelines are 0.46 m inside the doubles ones
LINE_MARGIN_M = 0.3
RALLY_PAD_SEC = 0.5
LANDING_AFTER_END_SEC = 2.0
STATIC_RADIUS_FRAC = 0.015   # of the frame height: a point this close to a static artefact is dropped
JUMP_FRAC = 0.08             # a point this far from the previous kept one is dropped
JUMP_RESET = 5               # ...unless this many in a row were: then the kept one was the outlier
STILL_MIN_FILL = 0.5         # a still run needs points on at least half of its frames
STILL_RADIUS_FRAC = 0.006    # a landed shuttle stays within this of the run's first point
STILL_MIN_SEC = 0.25
NEXT_SERVE_PAUSE_SEC = 3.0
FLOOR_SLACK_M = 1.5          # a floor point further than this outside the court is a static object
REPEAT_M = 0.2               # floor points this close together ...
REPEAT_RALLIES = 3           # ... in this many rallies of one run are one static object, not landings


def other(side):
    return {"upper": "lower", "lower": "upper"}.get(side)


def side_of_y(y):
    return "upper" if y < NET_Y else "lower"


def _in_window(t, start_sec, end_sec):
    return start_sec - RALLY_PAD_SEC <= t <= end_sec + RALLY_PAD_SEC


def rally_hits(hits, start_sec, end_sec):
    """The ``(time_sec, frame, hitter)`` hits inside the padded rally window, in time order."""
    return sorted((h for h in hits or [] if _in_window(h[0], start_sec, end_sec)), key=lambda h: h[0])


def last_hitter(hits, start_sec, end_sec):
    inside = rally_hits(hits, start_sec, end_sec)
    return inside[-1][2] if inside else None


def next_server(hits, this_last_hit_sec, next_start_sec, next_end_sec, min_pause=NEXT_SERVE_PAUSE_SEC):
    """The side of the next rally's first hit when a real pause precedes it, else None."""
    inside = rally_hits(hits, next_start_sec, next_end_sec)
    if not inside or this_last_hit_sec is None:
        return None
    first = inside[0]
    return first[2] if first[0] - this_last_hit_sec >= min_pause else None


def clean_track(trajectory, frames, frame_h, static_points=()):
    """``[(frame, x, y)]`` of the usable image points over ``frames``.

    Drops missing points, points near a known static artefact, and points that
    jump implausibly far from the previous kept point.
    """
    static_r = STATIC_RADIUS_FRAC * frame_h
    jump = JUMP_FRAC * frame_h
    kept = []
    rejected = 0   # consecutive jump rejects; after JUMP_RESET of them the anchor was the outlier
    for f in frames:
        p = trajectory.get(f) if isinstance(trajectory, dict) else None
        if not isinstance(p, (list, tuple)) or len(p) != 2:
            continue
        x, y = p
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                   for v in (x, y)):
            continue
        if any(math.hypot(x - sx, y - sy) <= static_r for sx, sy in static_points):
            continue
        if kept and math.hypot(x - kept[-1][1], y - kept[-1][2]) > jump and rejected < JUMP_RESET:
            rejected += 1
            continue
        rejected = 0
        kept.append((f, float(x), float(y)))
    return kept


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


def load_trajectory(out_dir):
    """``{frame: [x, y]}`` from ``shuttle_trajectory.json``, or {} when absent / unusable."""
    path = Path(out_dir) / "shuttle_trajectory.json"
    if not path.is_file():
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError, RecursionError, MemoryError):
        return {}
    traj = doc.get("trajectory") if isinstance(doc, dict) else None
    if not isinstance(traj, dict):
        return {}
    out = {}
    for key, point in traj.items():
        try:
            out[int(key)] = point
        except (TypeError, ValueError):
            continue
    return out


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


def floor_plausible(xy):
    """False for a floor point more than ``FLOOR_SLACK_M`` outside the court."""
    x, y = xy
    return (-FLOOR_SLACK_M <= x <= COURT[0] + FLOOR_SLACK_M
            and -FLOOR_SLACK_M <= y <= COURT[1] + FLOOR_SLACK_M)


def repeated(points):
    """Indices of the floor points (one per rally, None = no point) that sit within ``REPEAT_M`` of
    each other in ``REPEAT_RALLIES`` or more rallies: a still object the track snaps to (landing spec
    2026-11-02 section 3), not where a shuttle landed."""
    out = set()
    for i, p in enumerate(points):
        if p is None:
            continue
        near = sum(1 for q in points if q is not None and math.hypot(q[0] - p[0], q[1] - p[1]) <= REPEAT_M)
        if near >= REPEAT_RALLIES:
            out.add(i)
    return out


def court_homography(corners):
    """Image -> court metres from corners TL, TR, BR, BL; None when unusable."""
    try:
        import cv2
        import numpy as np
        src = np.array(corners, dtype=np.float32).reshape(4, 2)
        dst = np.array([[0, 0], [COURT[0], 0], [COURT[0], COURT[1]], [0, COURT[1]]], dtype=np.float32)
        h = cv2.getPerspectiveTransform(src, dst)
    except Exception:   # malformed corners, degenerate quad (cv2.error)
        return None
    if not np.all(np.isfinite(h)) or abs(float(np.linalg.det(h))) < 1e-12:
        return None   # a degenerate quad gives a singular matrix, not an error
    return h


def to_court(h, xy):
    x, y = xy
    w = h[2][0] * x + h[2][1] * y + h[2][2]
    if not w:
        return None
    cx = (h[0][0] * x + h[0][1] * y + h[0][2]) / w
    cy = (h[1][0] * x + h[1][1] * y + h[1][2]) / w
    return (float(cx), float(cy)) if math.isfinite(cx) and math.isfinite(cy) else None


def sidelines(match_format):
    """``(left_x, right_x)`` of the in-play court: singles uses the inner sidelines."""
    if match_format == "doubles":
        return 0.0, COURT[0]
    return SINGLES_SIDELINE_M, COURT[0] - SINGLES_SIDELINE_M


def landing_verdict(court_xy, hitter, match_format="singles"):
    """``{"winner", "ending", "point", "reason"}`` for a landed shuttle at ``court_xy``.

    Inside the court on side X: X lost (``net`` when X also hit last, ``in`` when
    the other side did, unknown ending without E1). Outside beyond side X's half:
    the other side hit it out, so X won. Within 0.3 m of a boundary or the net
    line: no verdict. The back boundary is the baseline in both formats (the long
    service line only applies to the serve, which is not judged here).
    """
    x, y = court_xy
    point = [round(x, 2), round(y, 2)]
    left, right = sidelines(match_format)
    near = (abs(x - left) <= LINE_MARGIN_M or abs(x - right) <= LINE_MARGIN_M
            or abs(y) <= LINE_MARGIN_M or abs(y - COURT[1]) <= LINE_MARGIN_M
            or abs(y - NET_Y) <= LINE_MARGIN_M)
    if near:
        return {"winner": None, "ending": None, "point": point, "reason": "near_line"}
    side = side_of_y(y)
    inside = left <= x <= right and 0 <= y <= COURT[1]
    if inside:
        ending = None if hitter is None else ("net" if hitter == side else "in")
        return {"winner": other(side), "ending": ending, "point": point, "reason": "inside"}
    return {"winner": side, "ending": "out", "point": point, "reason": "outside"}

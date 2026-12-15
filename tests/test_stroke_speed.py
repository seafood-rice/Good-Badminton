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

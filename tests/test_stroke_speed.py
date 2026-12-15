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
    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(SP, "write_speeds", boom)
    assert relabel.rescore_reports(out) == 0


def test_write_speeds_error_removes_stale_file_and_tmp(tmp_path, monkeypatch):
    out = make_run(tmp_path, RALLY)
    (out / "stroke_speeds.json").write_text("{}")
    (out / "stroke_speeds.json.tmp").write_text("{}")
    monkeypatch.setattr(SP, "build_payload", lambda *a: 1 / 0)
    assert SP.write_speeds(out) is None
    assert not (out / "stroke_speeds.json").exists()
    assert not (out / "stroke_speeds.json.tmp").exists()


def test_system_write_stroke_speeds_flushes_writes_and_swallows(tmp_path, monkeypatch):
    from badminton_analysis.system import BadmintonAnalysisSystem
    out = make_run(tmp_path, RALLY)
    calls = []

    class W:
        def flush(self):
            calls.append("flush")
    s = BadmintonAnalysisSystem.__new__(BadmintonAnalysisSystem)
    s.save_dir = str(out)
    s.detection_writer = W()
    s._write_stroke_speeds()
    assert calls == ["flush"] and (out / "stroke_speeds.json").is_file()
    monkeypatch.setattr(SP, "write_speeds", lambda d: 1 / 0)
    s._write_stroke_speeds()          # must not raise


def test_relabel_doubles_removes_speeds(tmp_path):
    out = make_run(tmp_path, RALLY, fmt="doubles")
    (out / "stroke_speeds.json").write_text("{}")
    relabel.relabel(str(out), weights=None, labels_dir=None)
    assert not (out / "stroke_speeds.json").exists()


def test_system_withhold_list_includes_speeds(tmp_path):
    from badminton_analysis.system import BadmintonAnalysisSystem
    sysobj = BadmintonAnalysisSystem.__new__(BadmintonAnalysisSystem)
    sysobj.save_dir = str(tmp_path)
    (tmp_path / "stroke_speeds.json").write_text("{}")
    sysobj._withhold_singles_outputs_for_doubles()
    assert not (tmp_path / "stroke_speeds.json").exists()

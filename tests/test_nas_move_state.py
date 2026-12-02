"""scripts/nas_move_state.ps1 on throwaway folders: dry run, move, idempotence, refusal, rollback."""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "nas_move_state.ps1"
pytestmark = pytest.mark.skipif(sys.platform != "win32" or shutil.which("pwsh") is None,
                                reason="Windows + PowerShell 7 only (junctions, robocopy)")
NAMES = ("videos", "outputs", "data")


def run(*args):
    return subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-File", str(SCRIPT), *args],
                          capture_output=True, text=True, timeout=300)


def _make_tree(base):
    base = Path(base)
    checkout, lake = base / "checkout", base / "lake"
    (checkout / "videos").mkdir(parents=True)
    (checkout / "videos" / "a.mp4").write_bytes(os.urandom(200_000))
    (checkout / "outputs" / "m1" / "clips").mkdir(parents=True)
    (checkout / "outputs" / "m1" / "result.json").write_text('{"path": "D:\\\\x"}', encoding="utf-8")
    (checkout / "outputs" / "m1" / "clips" / "c.mp4").write_bytes(os.urandom(5_000))
    (checkout / "data").mkdir()
    (checkout / "data" / "athletes.json").write_text("{}", encoding="utf-8")
    (checkout / "data" / "empty-dir").mkdir()
    (checkout / "runs").mkdir()                      # an empty root (passed via -Names in a test)
    lake.mkdir()
    return checkout, lake


@pytest.fixture
def tree(tmp_path):
    return _make_tree(tmp_path)


@pytest.fixture
def temp_tree():
    """A tree under the real temp folder (the corruption hook only works there), whatever --basetemp is."""
    base = Path(tempfile.mkdtemp(prefix="nasmove-"))
    checkout, lake = _make_tree(base)
    yield checkout, lake
    for child in checkout.iterdir():                 # unlink junctions first so rmtree never follows them
        if os.path.isjunction(child):
            os.rmdir(child)
    shutil.rmtree(base, ignore_errors=True)


def _args(checkout, lake, *extra):
    return ["-Lake", str(lake), "-Checkout", str(checkout), "-IgnoreRunning", *extra]


def _stamp(result):
    return next(l.split()[1] for l in result.stdout.splitlines() if l.startswith("STAMP "))


def test_dry_run_changes_nothing(tree):
    checkout, lake = tree
    r = run(*_args(checkout, lake))
    assert r.returncode == 0, r.stdout + r.stderr
    for n in NAMES:
        assert not os.path.isjunction(checkout / n)
    assert list(lake.iterdir()) == []


def test_execute_moves_and_links(tree):
    checkout, lake = tree
    r = run(*_args(checkout, lake, "-Execute"))
    assert r.returncode == 0, r.stdout + r.stderr
    stamp = _stamp(r)
    for n in NAMES:
        assert os.path.isjunction(checkout / n)
        assert (checkout / f"{n}.ssd-backup-{stamp}").is_dir()
    assert (checkout / "videos" / "a.mp4").read_bytes() == (lake / "videos" / "a.mp4").read_bytes()
    assert (checkout / "outputs" / "m1" / "result.json").read_text(encoding="utf-8").startswith('{"path"')
    assert (lake / "data" / "empty-dir").is_dir()
    manifest = json.loads((lake / "_migration" / f"{stamp}.json").read_text(encoding="utf-8"))
    assert {e["name"] for e in manifest["entries"]} == set(NAMES)
    assert next(e for e in manifest["entries"] if e["name"] == "outputs")["files"] == 2


def test_second_run_skips_moved_roots(tree):
    checkout, lake = tree
    first = run(*_args(checkout, lake, "-Execute"))
    assert first.returncode == 0, first.stdout + first.stderr
    second = run(*_args(checkout, lake, "-Execute"))
    assert second.returncode == 0, second.stdout + second.stderr
    assert "already a link" in second.stdout
    backups = [p for p in checkout.iterdir() if ".ssd-backup-" in p.name]
    assert len(backups) == 3
    assert not (lake / "videos" / "videos").exists()


def test_refuses_non_empty_lake_target_and_leaves_source(tree):
    checkout, lake = tree
    (lake / "videos").mkdir()
    (lake / "videos" / "stray.txt").write_text("x")
    r = run(*_args(checkout, lake, "-Execute", "-Names", "videos"))
    assert r.returncode != 0
    assert not os.path.isjunction(checkout / "videos")
    assert (checkout / "videos" / "a.mp4").is_file()


def test_empty_root_moves(tree):
    checkout, lake = tree
    r = run(*_args(checkout, lake, "-Execute", "-Names", "runs"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert os.path.isjunction(checkout / "runs") and (lake / "runs").is_dir()


def test_rollback_restores_real_folders(tree):
    checkout, lake = tree
    r = run(*_args(checkout, lake, "-Execute"))
    assert r.returncode == 0, r.stdout + r.stderr
    stamp = _stamp(r)
    rb = run(*_args(checkout, lake, "-Rollback", "-Stamp", stamp, "-Execute"))
    assert rb.returncode == 0, rb.stdout + rb.stderr
    for n in NAMES:
        assert (checkout / n).is_dir() and not os.path.isjunction(checkout / n)
        assert not (checkout / f"{n}.ssd-backup-{stamp}").exists()
    assert (checkout / "videos" / "a.mp4").is_file()
    assert (lake / "videos" / "a.mp4").is_file()          # the lake copy is never deleted


def test_verification_failure_leaves_source_and_no_junction(temp_tree):
    checkout, lake = temp_tree
    env = dict(os.environ, GB_NAS_MOVE_TEST_CORRUPT="videos")   # test-only hook: flips a byte in that root's lake copy
    r = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-File", str(SCRIPT),
                        *_args(checkout, lake, "-Execute", "-Names", "videos")],
                       capture_output=True, text=True, timeout=300, env=env)
    assert r.returncode != 0
    assert "Hash mismatch" in r.stdout + r.stderr
    assert not os.path.isjunction(checkout / "videos")
    assert (checkout / "videos" / "a.mp4").is_file()
    assert not [p for p in checkout.iterdir() if ".ssd-backup-" in p.name]


def _run_env(env_extra, *args):
    return subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-File", str(SCRIPT), *args],
                          capture_output=True, text=True, timeout=300, env=dict(os.environ, **env_extra))


def test_partial_failure_keeps_manifest_and_rolls_back(temp_tree):
    checkout, lake = temp_tree
    r = _run_env({"GB_NAS_MOVE_TEST_CORRUPT": "outputs"},
                 *_args(checkout, lake, "-Execute", "-Names", "videos,outputs"))
    assert r.returncode != 0
    assert "WARNING" in r.stdout + r.stderr
    assert os.path.isjunction(checkout / "videos")
    assert (checkout / "outputs").is_dir() and not os.path.isjunction(checkout / "outputs")
    stamp = _stamp(r)
    manifest = json.loads((checkout / ".nas-move" / f"{stamp}.json").read_text(encoding="utf-8"))
    assert [e["name"] for e in manifest["entries"]] == ["videos"]
    rb = run(*_args(checkout, lake, "-Rollback", "-Stamp", stamp, "-Execute", "-Names", "videos"))
    assert rb.returncode == 0, rb.stdout + rb.stderr
    assert (checkout / "videos").is_dir() and not os.path.isjunction(checkout / "videos")
    assert (checkout / "videos" / "a.mp4").is_file()


def test_rollback_with_nas_down(tree):
    checkout, lake = tree
    r = run(*_args(checkout, lake, "-Execute"))
    assert r.returncode == 0, r.stdout + r.stderr
    stamp = _stamp(r)
    away = lake.with_name("lake-away")
    lake.rename(away)
    rb = run(*_args(checkout, lake, "-Rollback", "-Stamp", stamp, "-Execute"))
    assert rb.returncode == 0, rb.stdout + rb.stderr
    assert "lake unreachable" in rb.stdout + rb.stderr
    for n in NAMES:
        assert (checkout / n).is_dir() and not os.path.isjunction(checkout / n)
    assert (checkout / "videos" / "a.mp4").is_file()
    assert (away / "videos" / "a.mp4").is_file()


def test_refuses_when_port_busy_without_force(tree):
    checkout, lake = tree
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        port = s.getsockname()[1]
        r = run("-Lake", str(lake), "-Checkout", str(checkout), "-Execute", "-Port", str(port))
    assert r.returncode != 0
    assert "Stop Kestrel first" in r.stdout + r.stderr
    for n in NAMES:
        assert not os.path.isjunction(checkout / n)
    assert list(lake.iterdir()) == []


def test_short_8_3_paths(tree):
    import ctypes
    checkout, lake = tree

    def short(p):
        buf = ctypes.create_unicode_buffer(1024)
        ctypes.windll.kernel32.GetShortPathNameW(str(p), buf, 1024)
        return buf.value
    sc, sl = short(checkout), short(lake)
    if sc.lower() == str(checkout).lower() and sl.lower() == str(lake).lower():
        pytest.skip("8.3 names unavailable here")
    r = run("-Lake", sl, "-Checkout", sc, "-IgnoreRunning", "-Execute")
    assert r.returncode == 0, r.stdout + r.stderr
    stamp = _stamp(r)
    manifest = json.loads((lake / "_migration" / f"{stamp}.json").read_text(encoding="utf-8"))
    assert all("~" not in e["source"] and "~" not in e["lake"] for e in manifest["entries"])
    assert (lake / "videos" / "a.mp4").is_file()


def test_rollback_rerun_after_partial_manual_restore(tree):
    checkout, lake = tree
    r = run(*_args(checkout, lake, "-Execute"))
    stamp = _stamp(r)
    os.rmdir(checkout / "videos")                       # removes the junction only
    (checkout / f"videos.ssd-backup-{stamp}").rename(checkout / "videos")
    rb = run(*_args(checkout, lake, "-Rollback", "-Stamp", stamp, "-Execute"))
    assert rb.returncode == 0, rb.stdout + rb.stderr
    assert "already rolled back" in rb.stdout
    for n in NAMES:
        assert (checkout / n).is_dir() and not os.path.isjunction(checkout / n)


def test_rollback_refuses_new_lake_data_without_force(tree):
    checkout, lake = tree
    r = run(*_args(checkout, lake, "-Execute"))
    stamp = _stamp(r)
    (lake / "videos" / "new.mp4").write_bytes(b"new")
    base = ["-Lake", str(lake), "-Checkout", str(checkout), "-Rollback", "-Stamp", stamp]
    refused = run(*base)                                # dry run is enough, no -Force
    assert refused.returncode != 0
    assert "new.mp4" in refused.stdout + refused.stderr
    assert os.path.isjunction(checkout / "videos")
    forced = run(*base, "-Force", "-IgnoreRunning", "-Execute")
    assert forced.returncode == 0, forced.stdout + forced.stderr
    assert (lake / "videos" / "new.mp4").is_file()


def test_rollback_refuses_foreign_junction(tree):
    checkout, lake = tree
    r = run(*_args(checkout, lake, "-Execute", "-Names", "videos"))
    stamp = _stamp(r)
    other = checkout.parent / "other"
    other.mkdir()
    os.rmdir(checkout / "videos")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(checkout / "videos"), str(other)], check=True, capture_output=True)
    rb = run(*_args(checkout, lake, "-Rollback", "-Stamp", stamp, "-Execute"))
    assert rb.returncode != 0
    assert os.path.isjunction(checkout / "videos") and other.is_dir()


def test_rejects_bad_names_and_nested_lake(tree):
    checkout, lake = tree
    assert run(*_args(checkout, lake, "-Names", "../x")).returncode != 0
    inner = checkout / "inner-lake"
    inner.mkdir()
    r = run(*_args(checkout, inner))
    import re
    text = " ".join(re.sub(r"\[[0-9;]*m|\|", " ", r.stdout + r.stderr).split())
    assert r.returncode != 0 and "must not contain" in text


def _free_letter():
    for L in "ZYXWVUTSRQP":
        if not os.path.exists(f"{L}:\\"):
            return L
    return None


def test_rollback_with_lake_drive_gone(tree, tmp_path):
    letter = _free_letter()
    if letter is None:
        pytest.skip("no free drive letter")
    root = tmp_path / "substroot"
    (root / "lake").mkdir(parents=True)
    checkout, _ = tree
    if subprocess.run(["subst", f"{letter}:", str(root)], capture_output=True).returncode != 0:
        pytest.skip("subst failed")
    attached = True
    try:
        lk = f"{letter}:\\lake"
        r = run("-Lake", lk, "-Checkout", str(checkout), "-IgnoreRunning", "-Execute")
        assert r.returncode == 0, r.stdout + r.stderr
        stamp = _stamp(r)
        subprocess.run(["subst", f"{letter}:", "/D"], check=True, capture_output=True)
        attached = False
        rb = run("-Lake", lk, "-Checkout", str(checkout), "-IgnoreRunning", "-Rollback", "-Stamp", stamp, "-Execute")
        assert rb.returncode == 0, rb.stdout + rb.stderr
        assert "lake unreachable" in rb.stdout + rb.stderr
        for n in NAMES:
            assert (checkout / n).is_dir() and not os.path.isjunction(checkout / n)
        assert (root / "lake" / "videos" / "a.mp4").is_file()
    finally:
        if attached:
            subprocess.run(["subst", f"{letter}:", "/D"], capture_output=True)


def test_lake_manifest_write_failure_undoes_rename(tree):
    import datetime
    checkout, lake = tree
    mig = lake / "_migration"
    mig.mkdir()
    now = datetime.datetime.now()
    blocked = []
    for i in range(-2, 40):                              # read-only placeholders for the next stamps
        f = mig / f"{(now + datetime.timedelta(seconds=i)).strftime('%Y%m%dT%H%M%S')}.json"
        f.write_text("x")
        os.chmod(f, 0o444)
        blocked.append(f)
    try:
        r = run(*_args(checkout, lake, "-Execute", "-Names", "videos"))
        out = r.stdout + r.stderr
        stamp = _stamp(r)                                # STAMP is printed even when something failed
        backups = [p for p in checkout.iterdir() if ".ssd-backup-" in p.name]
        assert (checkout / "videos").exists() or not backups      # never only a backup
        if os.path.isjunction(checkout / "videos"):
            manifest = json.loads((checkout / ".nas-move" / f"{stamp}.json").read_text(encoding="utf-8"))
            assert [e["name"] for e in manifest["entries"]] == ["videos"]
            assert "could not write the manifest copy on the lake" in " ".join(out.split())
        else:
            assert (checkout / "videos" / "a.mp4").is_file() and not backups
    finally:
        for f in blocked:
            os.chmod(f, 0o666)


def test_rollback_rename_failure_keeps_junction(tree):
    checkout, lake = tree
    r = run(*_args(checkout, lake, "-Execute", "-Names", "videos"))
    assert r.returncode == 0, r.stdout + r.stderr
    stamp = _stamp(r)
    backup = checkout / f"videos.ssd-backup-{stamp}"
    with open(backup / "a.mp4", "rb"):                   # an open handle blocks the directory rename
        rb = run(*_args(checkout, lake, "-Rollback", "-Stamp", stamp, "-Execute"))
        assert rb.returncode != 0
        assert os.path.isjunction(checkout / "videos")
        assert (backup / "a.mp4").is_file()
        assert not [p for p in checkout.iterdir() if ".rollback-" in p.name]
    again = run(*_args(checkout, lake, "-Rollback", "-Stamp", stamp, "-Execute"))
    assert again.returncode == 0, again.stdout + again.stderr
    assert (checkout / "videos").is_dir() and not os.path.isjunction(checkout / "videos")
    assert not [p for p in checkout.iterdir() if ".rollback-" in p.name]


def test_rollback_offline_without_force(tree):
    checkout, lake = tree
    r = run(*_args(checkout, lake, "-Execute"))
    stamp = _stamp(r)
    lake.rename(lake.with_name("lake-away"))
    rb = run("-Lake", str(lake), "-Checkout", str(checkout), "-IgnoreRunning", "-Rollback", "-Stamp", stamp, "-Execute")
    assert rb.returncode == 0, rb.stdout + rb.stderr
    for n in NAMES:
        assert (checkout / n).is_dir() and not os.path.isjunction(checkout / n)


def test_inner_junction_refused_without_force(tree):
    checkout, lake = tree
    other = checkout.parent / "other"
    other.mkdir()
    subprocess.run(["cmd", "/c", "mklink", "/J", str(checkout / "videos" / "inner"), str(other)], check=True, capture_output=True)
    refused = run("-Lake", str(lake), "-Checkout", str(checkout), "-IgnoreRunning")
    assert refused.returncode != 0 and "inner" in " ".join((refused.stdout + refused.stderr).split())
    ok = run("-Lake", str(lake), "-Checkout", str(checkout), "-IgnoreRunning", "-Force")
    assert ok.returncode == 0, ok.stdout + ok.stderr
    os.rmdir(checkout / "videos" / "inner")


def test_duplicate_names_are_moved_once(tree):
    checkout, lake = tree
    r = run(*_args(checkout, lake, "-Execute", "-Names", "videos,videos,VIDEOS"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert len([p for p in checkout.iterdir() if ".ssd-backup-" in p.name]) == 1


def test_local_manifest_write_failure_touches_nothing(tree):
    checkout, lake = tree
    (checkout / ".nas-move").write_text("not a folder")          # the required local manifest cannot be written
    r = run(*_args(checkout, lake, "-Execute", "-Names", "videos"))
    assert r.returncode != 0
    assert (checkout / "videos" / "a.mp4").is_file() and not os.path.isjunction(checkout / "videos")
    assert not [p for p in checkout.iterdir() if ".ssd-backup-" in p.name]

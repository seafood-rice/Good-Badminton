"""Start-up preflight: a missing NAS must stop the app with a clear message, not crash in mkdir
or create empty folders in the checkout."""
import io
import os
import sys
from pathlib import Path

import pytest

from badminton_analysis.storage import preflight


def _roots(base):
    return {n: Path(base) / n for n in ("videos", "outputs", "data")}


def _link_dir(link, target):
    """A directory junction on Windows (no privilege needed), a symlink elsewhere."""
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def test_healthy_creates_missing_roots(tmp_path):
    problems = preflight.check(roots=_roots(tmp_path), root=tmp_path, configured=True)
    assert problems == []
    for name in ("videos", "outputs", "data"):
        assert (tmp_path / name).is_dir()
    assert not any(p.name.startswith(".gb-preflight") for p in (tmp_path / "data").iterdir())


def test_configured_root_missing_is_reported_once(tmp_path):
    root = tmp_path / "not-mounted"
    problems = preflight.check(roots=_roots(root), root=root, configured=True)
    assert [(p.reason, p.path) for p in problems] == [("root_missing", root)]
    assert not root.exists()


def test_unconfigured_checkout_root_is_not_required_to_be_configured(tmp_path):
    problems = preflight.check(roots=_roots(tmp_path), root=tmp_path, configured=False)
    assert problems == []


def test_dangling_junction_is_reported_and_left_alone(tmp_path):
    target = tmp_path / "lake" / "videos"
    target.mkdir(parents=True)
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    _link_dir(checkout / "videos", target)
    target.rmdir()                      # the NAS drive went away
    problems = preflight.check(roots=_roots(checkout), root=checkout, configured=False)
    reasons = {p.name: p.reason for p in problems}
    assert reasons == {"videos": "dangling_link"}
    assert os.path.lexists(checkout / "videos") and not (checkout / "videos").exists()


def test_file_in_place_of_root(tmp_path):
    (tmp_path / "outputs").write_text("not a folder")
    problems = preflight.check(roots=_roots(tmp_path), root=tmp_path, configured=True)
    assert [(p.name, p.reason) for p in problems] == [("outputs", "not_a_directory")]


def test_not_writable_root(tmp_path, monkeypatch):
    def deny(directory):
        raise PermissionError(13, "Access is denied", str(directory))
    monkeypatch.setattr(preflight, "_probe_write", deny)
    problems = preflight.check(roots=_roots(tmp_path), root=tmp_path, configured=True)
    assert {p.reason for p in problems} == {"not_writable"}
    assert len(problems) == 3


def test_ensure_or_exit_prints_and_exits_2(tmp_path):
    root = tmp_path / "not-mounted"
    out = io.StringIO()
    with pytest.raises(SystemExit) as exc:
        preflight.ensure_or_exit(stream=out, roots=_roots(root), root=root, configured=True)
    assert exc.value.code == 2
    text = out.getvalue()
    assert str(root) in text and "GB_STATE_DIR" in text and "docs/runbooks/nas-storage.md" in text


def test_ensure_or_exit_silent_when_healthy(tmp_path):
    out = io.StringIO()
    preflight.ensure_or_exit(stream=out, roots=_roots(tmp_path), root=tmp_path, configured=True)
    assert out.getvalue() == ""

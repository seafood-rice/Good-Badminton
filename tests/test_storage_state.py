"""State roots: GB_STATE_DIR moves videos/, outputs/ and data/; unset keeps the checkout."""
import sys
from pathlib import Path

import pytest

from badminton_analysis.storage import state


def test_unset_uses_checkout(monkeypatch):
    monkeypatch.delenv("GB_STATE_DIR", raising=False)
    assert not state.is_configured()
    assert state.state_root() == state.PROJECT_ROOT
    assert state.videos_dir() == state.PROJECT_ROOT / "videos"
    assert state.roots() == {n: state.PROJECT_ROOT / n for n in ("videos", "outputs", "data")}


def test_blank_counts_as_unset(monkeypatch):
    monkeypatch.setenv("GB_STATE_DIR", "  ''  ")
    assert not state.is_configured()
    assert state.state_root() == state.PROJECT_ROOT


def test_absolute_path_with_quotes_and_forward_slashes(monkeypatch, tmp_path):
    raw = '"' + str(tmp_path).replace("\\", "/") + '"'
    monkeypatch.setenv("GB_STATE_DIR", raw)
    assert state.is_configured()
    assert state.state_root() == tmp_path
    assert state.outputs_dir() == tmp_path / "outputs"
    assert state.data_dir() == tmp_path / "data"


def test_relative_path_is_relative_to_checkout(monkeypatch):
    monkeypatch.setenv("GB_STATE_DIR", "lake")
    assert state.state_root() == state.PROJECT_ROOT / "lake"


@pytest.mark.skipif(sys.platform != "win32", reason="drive letters are Windows-only")
def test_bare_drive_letter_means_drive_root(monkeypatch):
    monkeypatch.setenv("GB_STATE_DIR", "K:")
    assert state.state_root() == Path("K:\\")


def test_reads_environment_on_every_call(monkeypatch, tmp_path):
    monkeypatch.delenv("GB_STATE_DIR", raising=False)
    assert state.state_root() == state.PROJECT_ROOT
    monkeypatch.setenv("GB_STATE_DIR", str(tmp_path))
    assert state.state_root() == tmp_path

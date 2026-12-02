"""app.py and the CLI defaults follow GB_STATE_DIR; python app.py refuses a missing NAS."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(code, env_extra, timeout=120):
    env = dict(os.environ, PYTHONUTF8="1", **env_extra)
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=timeout)


def test_app_constants_follow_state_dir(tmp_path):
    code = ("import app;"
            "print(app.VIDEOS); print(app.OUTPUTS); print(app.DATA); print(app.TAGS_PATH);"
            "print(app.ATHLETES_PATH); print(app.RALLY_LABELS_DIR); print(app.STROKE_LABELS_DIR);"
            "print(app.WEIGHTS)")
    r = _run(code, {"GB_STATE_DIR": str(tmp_path)})
    assert r.returncode == 0, r.stderr
    lines = r.stdout.strip().splitlines()[-8:]
    assert lines[:7] == [str(tmp_path / "videos"), str(tmp_path / "outputs"), str(tmp_path / "data"),
                         str(tmp_path / "data" / "library_tags.json"),
                         str(tmp_path / "data" / "athletes.json"),
                         str(tmp_path / "data" / "rally_labels"),
                         str(tmp_path / "data" / "stroke_labels")]
    assert lines[7] == str(ROOT / "weights")


def test_import_does_not_raise_when_state_dir_is_missing(tmp_path):
    missing = tmp_path / "not-mounted"
    r = _run("import app; print('imported')", {"GB_STATE_DIR": str(missing)})
    assert r.returncode == 0, r.stderr
    assert "imported" in r.stdout
    assert not missing.exists()


def test_app_main_exits_2_when_state_dir_is_missing(tmp_path):
    missing = tmp_path / "not-mounted"
    env = dict(os.environ, PYTHONUTF8="1", GB_STATE_DIR=str(missing))
    r = subprocess.run([sys.executable, "app.py", "--port", "5999", "--host", "127.0.0.1"],
                       cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 2
    assert "Kestrel cannot start" in r.stderr and str(missing) in r.stderr
    assert not missing.exists()


def test_cli_defaults_follow_state_dir(tmp_path):
    code = ("from badminton_analysis.outcomes import build as b;"
            "from badminton_analysis.stroke import relabel as r;"
            "import main_strategy as m;"
            "a = m._parser().parse_args(['x']);"
            "print(b.DEFAULT_LABELS_DIR); print(b.DEFAULT_ATHLETES); print(r.DEFAULT_LABELS_DIR);"
            "print(a.athletes); print(a.settings)")
    r = _run(code, {"GB_STATE_DIR": str(tmp_path)})
    assert r.returncode == 0, r.stderr
    data = tmp_path / "data"
    assert r.stdout.strip().splitlines()[-5:] == [
        str(data / "rally_labels"), str(data / "athletes.json"), str(data / "stroke_labels"),
        str(data / "athletes.json"), str(data / "settings.json")]


def test_stroke_train_args_use_state_data_dir(tmp_path, monkeypatch):
    from badminton_analysis.stroke import model_eval
    (tmp_path / "data" / "hit_dataset").mkdir(parents=True)
    monkeypatch.setenv("GB_STATE_DIR", str(tmp_path))
    args = model_eval.train_args(ROOT, tmp_path / "labels", tmp_path / "outputs", tmp_path / "out.pt")
    assert args[:2] == ["--dataset", str(tmp_path / "data" / "hit_dataset")]


def test_stroke_train_args_unconfigured_keep_project_root(tmp_path, monkeypatch):
    from badminton_analysis.stroke import model_eval
    monkeypatch.delenv("GB_STATE_DIR", raising=False)
    (tmp_path / "data" / "hit_dataset").mkdir(parents=True)
    args = model_eval.train_args(tmp_path, tmp_path / "labels", tmp_path / "outputs", tmp_path / "o.pt")
    assert args[:2] == ["--dataset", str(tmp_path / "data" / "hit_dataset")]


def test_stroke_train_args_pass_shuttleset_dir(tmp_path, monkeypatch):
    from badminton_analysis.stroke import model_eval
    (tmp_path / "data" / "hit_dataset").mkdir(parents=True)
    monkeypatch.setenv("GB_STATE_DIR", str(tmp_path))
    args = model_eval.train_args(ROOT, tmp_path / "labels", tmp_path / "outputs", tmp_path / "o.pt")
    assert args[args.index("--shuttleset-data") + 1] == str(tmp_path / "data" / "shuttleset")
    monkeypatch.delenv("GB_STATE_DIR")
    proj = tmp_path / "proj"
    (proj / "data" / "hit_dataset").mkdir(parents=True)
    args = model_eval.train_args(proj, tmp_path / "labels", tmp_path / "outputs", tmp_path / "o.pt")
    assert args[args.index("--shuttleset-data") + 1] == str(proj / "data" / "shuttleset")


def test_default_save_dir_follows_state_dir(tmp_path, monkeypatch):
    from badminton_analysis.storage import state
    monkeypatch.setenv("GB_STATE_DIR", str(tmp_path))
    assert state.default_save_dir("m1") == str(tmp_path / "outputs" / "m1")
    assert state.default_save_dir("m1", "posture") == str(tmp_path / "outputs" / "m1" / "posture")


def test_systems_use_state_helpers_not_cwd_or_file_paths():
    """Constructing the analysis systems loads models, so check the wiring in the source."""
    system = (ROOT / "badminton_analysis" / "system.py").read_text(encoding="utf-8")
    posture = (ROOT / "badminton_analysis" / "posture" / "system.py").read_text(encoding="utf-8")
    assert 'state.data_dir() / "stroke_labels"' in system
    assert "state.default_save_dir(self.video_name)" in system
    assert 'state.default_save_dir(self.video_name, "posture")' in posture
    assert "os.path.join('outputs'" not in system and 'os.path.join("outputs"' not in posture


def test_main_video_default_follows_state_dir(tmp_path):
    code = "import main; print(main.build_parser().parse_args([]).video_path)"
    r = _run(code, {"GB_STATE_DIR": str(tmp_path)})
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip().splitlines()[-1] == str(tmp_path / "videos" / "demo1.mp4")


def test_gitignore_covers_ssd_backups():
    import shutil
    import pytest
    if shutil.which("git") is None:
        pytest.skip("git not available")
    r = subprocess.run(["git", "check-ignore", "-q", "videos.ssd-backup-20260101T000000/x"],
                       cwd=ROOT, capture_output=True)
    assert r.returncode == 0


def test_app_main_exits_2_on_dangling_root_link_and_leaves_it(tmp_path):
    target = tmp_path / "gone"
    target.mkdir()
    state = tmp_path / "state"
    state.mkdir()
    link = state / "videos"
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)
    target.rmdir()
    env = dict(os.environ, PYTHONUTF8="1", GB_STATE_DIR=str(state))
    r = subprocess.run([sys.executable, "app.py", "--port", "5999", "--host", "127.0.0.1"],
                       cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 2
    assert "videos" in r.stderr and "Kestrel cannot start" in r.stderr
    assert os.path.lexists(link) and not os.path.exists(link)

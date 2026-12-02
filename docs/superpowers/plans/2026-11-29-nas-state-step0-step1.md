# NAS state move (Step 0) and state roots + start-up preflight (Step 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let Kestrel's `videos/`, `outputs/` and `data/` live on a QNAP iSCSI drive, moved safely by a script, with the app refusing to start (clearly) when that drive is missing.

**Architecture:** A tiny `badminton_analysis/storage/` package resolves the three state roots from `GB_STATE_DIR` (default: the checkout) and checks them at start-up. A PowerShell script copies each root to the lake, verifies it, renames the original to a backup and leaves a directory junction, so the 332 stored absolute paths keep working. Docker gets the lake through `GB_STATE_DIR` and keeps `weights/` in the checkout through a new `GB_WEIGHTS_DIR`.

**Tech Stack:** Python 3.12 stdlib, Flask app (`app.py`), pytest 9, PowerShell 7 + robocopy, Docker Compose v5.

**Spec:** `docs/superpowers/specs/2026-11-29-kestrel-storage-compute-architecture-design.md` (section 8, Step 0 and Step 1).

## Global Constraints

- Env var name: `GB_STATE_DIR` (same name `docker-compose.yml` already uses). Unset = the checkout, behaviour identical to today.
- State root names: `videos`, `outputs`, `data`. `weights/` is NOT a state root and stays in the checkout.
- No new Python dependencies. Stdlib only.
- The migration script never deletes anything. Dry run is the default; `-Execute` makes changes.
- Lake root on the NAS: `K:\kestrel` (drive letter, not a folder mount point).
- Tests run with: `PYTHONUTF8=1 "D:/Dev/Claude/Projects/good-badminton/Good-badminton/.venv/Scripts/python.exe" -B -m pytest -q -p no:cacheprovider --basetemp <unique dir>` from the worktree root (the worktree has no `.venv` of its own).
- Commit messages: no `Co-Authored-By` or other AI attribution lines (owner's global rule).

## Review Focus

1. `GB_STATE_DIR` written with quotes, forward slashes, a bare drive (`K:`) or a relative path -> resolves to the intended absolute folder (Task 1 tests).
2. NAS drive not connected at boot, so the checkout's `videos` junction dangles -> `python app.py` exits with code 2 and a message naming the root and the runbook, and creates no empty folder in its place (Task 2 + Task 3 tests).
3. Copy or verification fails part-way -> the original folder is untouched and no junction exists (Task 5: the non-empty-target refusal test plus robocopy exit-code check).
4. Script run twice -> the second run skips roots already moved; no second backup, no nested copy (Task 5 test).
5. Kestrel (port 5050 or the `kestrel` container) running during the move -> the script refuses unless `-Force` (Task 5: code path; tests always pass `-Force` because the dev host runs Kestrel).

---

### Task 1: State roots module

**Files:**
- Create: `badminton_analysis/storage/__init__.py` (empty docstring module)
- Create: `badminton_analysis/storage/state.py`
- Test: `tests/test_storage_state.py`

**Interfaces:**
- Produces: `state.ENV_VAR == "GB_STATE_DIR"`, `state.PROJECT_ROOT: Path`, `state.ROOT_NAMES == ("videos", "outputs", "data")`, `state.is_configured() -> bool`, `state.state_root() -> Path`, `state.videos_dir() -> Path`, `state.outputs_dir() -> Path`, `state.data_dir() -> Path`, `state.roots() -> dict[str, Path]`. All read the environment on every call (no caching).

- [ ] **Step 1: Write the failing tests**

```python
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
```

- [ ] **Step 2: Run to verify they fail**

Run: `... -m pytest tests/test_storage_state.py -q`
Expected: FAIL (`ModuleNotFoundError: badminton_analysis.storage`).

- [ ] **Step 3: Implement**

`badminton_analysis/storage/__init__.py`:

```python
"""Where Kestrel keeps its state (videos, outputs, data) and the start-up check of it."""
```

`badminton_analysis/storage/state.py`:

```python
"""Where Kestrel's mutable state lives: ``videos/``, ``outputs/`` and ``data/``.

One environment variable, ``GB_STATE_DIR`` (the name ``docker-compose.yml`` already uses for its
bind mounts), moves all three; unset, they sit in the checkout as before. ``weights/`` is not
state and stays in the checkout. Read on every call, never cached, so tests and subprocesses
see the current environment.
"""
import os
import re
from pathlib import Path

ENV_VAR = "GB_STATE_DIR"
PROJECT_ROOT = Path(__file__).resolve().parents[2]
ROOT_NAMES = ("videos", "outputs", "data")
_BARE_DRIVE = re.compile(r"^[A-Za-z]:$")


def _raw():
    return os.environ.get(ENV_VAR, "").strip().strip("\"'").strip()


def is_configured():
    """True when ``GB_STATE_DIR`` names a folder (blank or quotes only count as unset)."""
    return bool(_raw())


def state_root():
    """The folder holding ``videos/``, ``outputs/`` and ``data/``. Relative values are taken
    against the checkout (as Compose does with ``.``); a bare ``K:`` means the drive root."""
    raw = _raw()
    if not raw:
        return PROJECT_ROOT
    if _BARE_DRIVE.match(raw):
        raw += os.sep
    path = Path(raw).expanduser()
    return path if path.is_absolute() else PROJECT_ROOT / path


def videos_dir():
    return state_root() / "videos"


def outputs_dir():
    return state_root() / "outputs"


def data_dir():
    return state_root() / "data"


def roots():
    """``{"videos": Path, "outputs": Path, "data": Path}``."""
    base = state_root()
    return {name: base / name for name in ROOT_NAMES}
```

- [ ] **Step 4: Run to verify they pass**

Run: `... -m pytest tests/test_storage_state.py -q` — Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add badminton_analysis/storage/__init__.py badminton_analysis/storage/state.py tests/test_storage_state.py
git commit -m "feat(storage): resolve videos/outputs/data roots from GB_STATE_DIR"
```

---

### Task 2: Start-up preflight

**Files:**
- Create: `badminton_analysis/storage/preflight.py`
- Test: `tests/test_storage_preflight.py`

**Interfaces:**
- Consumes: `state.roots()`, `state.state_root()`, `state.is_configured()` (Task 1).
- Produces: `preflight.Problem(name: str, path: Path, reason: str, detail: str = "")` with reason one of `"root_missing" | "dangling_link" | "not_a_directory" | "not_writable"`; `preflight.check(roots=None, root=None, configured=None) -> list[Problem]` (creates a missing root folder when its parent exists); `preflight.format_problems(problems) -> str`; `preflight.ensure_or_exit(stream=None, **check_kwargs) -> None` (prints and raises `SystemExit(2)` on any problem).

- [ ] **Step 1: Write the failing tests**

```python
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
```

- [ ] **Step 2: Run to verify they fail**

Run: `... -m pytest tests/test_storage_preflight.py -q` — Expected: FAIL (`ImportError`).

- [ ] **Step 3: Implement**

```python
"""Start-up check of the state roots (``videos/``, ``outputs/``, ``data/``).

When the roots live on the NAS (``GB_STATE_DIR`` or junctions in the checkout) and the drive is
not connected, the app must stop with a message that says so, instead of crashing in ``mkdir``
or quietly creating empty folders and splitting the data. Runbook: docs/runbooks/nas-storage.md.
"""
import os
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import state

RUNBOOK = "docs/runbooks/nas-storage.md"

_HINTS = {
    "root_missing": "does not exist. Check GB_STATE_DIR and that the NAS drive is connected.",
    "dangling_link": "is a link whose target is unreachable. Is the NAS (iSCSI) drive connected?",
    "not_a_directory": "is a file, not a folder.",
    "not_writable": "cannot be written to (read-only drive or no permission).",
}


@dataclass(frozen=True)
class Problem:
    name: str
    path: Path
    reason: str
    detail: str = ""


def _probe_write(directory):
    probe = Path(directory) / f".gb-preflight-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    with open(probe, "wb") as fh:
        fh.write(b"ok")
    probe.unlink()


def check(roots=None, root=None, configured=None):
    """Problems with the state roots; ``[]`` when all are usable. A missing root folder is
    created when its parent exists. A configured ``GB_STATE_DIR`` must already exist."""
    roots = state.roots() if roots is None else roots
    root = Path(state.state_root() if root is None else root)
    configured = state.is_configured() if configured is None else configured
    if configured and not os.path.isdir(root):
        reason = "dangling_link" if os.path.lexists(root) else "root_missing"
        return [Problem("state root", root, reason)]
    problems = []
    for name, path in roots.items():
        path = Path(path)
        if os.path.lexists(path) and not os.path.exists(path):
            problems.append(Problem(name, path, "dangling_link"))
            continue
        if os.path.exists(path) and not os.path.isdir(path):
            problems.append(Problem(name, path, "not_a_directory"))
            continue
        if not os.path.exists(path):
            try:
                path.mkdir()
            except OSError as exc:
                problems.append(Problem(name, path, "root_missing", str(exc)))
                continue
        try:
            _probe_write(path)
        except OSError as exc:
            problems.append(Problem(name, path, "not_writable", str(exc)))
    return problems


def format_problems(problems):
    lines = ["Kestrel cannot start: its data folders are not usable."]
    for p in problems:
        line = f"  - {p.name}: {p.path} {_HINTS.get(p.reason, p.reason)}"
        if p.detail:
            line += f" ({p.detail})"
        lines.append(line)
    lines.append(f"GB_STATE_DIR={os.environ.get(state.ENV_VAR, '') or '(unset: the checkout)'}")
    lines.append(f"See {RUNBOOK}.")
    return "\n".join(lines)


def ensure_or_exit(stream=None, **check_kwargs):
    """Run :func:`check`; on any problem print it and exit with code 2."""
    problems = check(**check_kwargs)
    if problems:
        print(format_problems(problems), file=stream or sys.stderr)
        raise SystemExit(2)
```

- [ ] **Step 4: Run to verify they pass**

Run: `... -m pytest tests/test_storage_preflight.py tests/test_storage_state.py -q` — Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add badminton_analysis/storage/preflight.py tests/test_storage_preflight.py
git commit -m "feat(storage): start-up preflight refuses missing, dangling or read-only state roots"
```

---

### Task 3: Wire the app and CLIs to the state roots

**Files:**
- Modify: `app.py:19-47` (path constants and import-time `mkdir`), `app.py` `if __name__ == '__main__':` block (around line 2692)
- Modify: `badminton_analysis/outcomes/build.py:33-35` (`DEFAULT_LABELS_DIR`, `DEFAULT_ATHLETES`)
- Modify: `badminton_analysis/stroke/relabel.py:29-31` (`DEFAULT_LABELS_DIR`)
- Modify: `badminton_analysis/stroke/model_eval.py:428-431` (`train_args` dataset folder)
- Modify: `main_strategy.py:26-27` (`--athletes`, `--settings` defaults)
- Test: `tests/test_app_state_roots.py`

**Interfaces:**
- Consumes: `state.videos_dir()`, `state.outputs_dir()`, `state.data_dir()`, `state.state_root()`, `state.is_configured()`, `preflight.ensure_or_exit(...)`.
- Produces: new module constants in `app.py`: `STATE_ROOT`, `DATA` (alongside existing `VIDEOS`, `OUTPUTS`, `TAGS_PATH`, `ATHLETES_PATH`, `RALLY_LABELS_DIR`, `STROKE_LABELS_DIR`, all now under the state root). `WEIGHTS`, `TEMPLATES`, `PROJECT_ROOT` unchanged.

- [ ] **Step 1: Write the failing tests**

```python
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
```

- [ ] **Step 2: Run to verify they fail**

Run: `... -m pytest tests/test_app_state_roots.py -q` — Expected: FAIL (`app` has no `DATA`; exit code is not 2; defaults point at the checkout).

- [ ] **Step 3: Implement**

`app.py`, add to the imports block:

```python
from badminton_analysis.storage import preflight as state_preflight
from badminton_analysis.storage import state as state_roots
```

Replace lines 19-47 (keep every existing comment, only the values change):

```python
PROJECT_ROOT = Path(__file__).resolve().parent
# videos/, outputs/ and data/ live under GB_STATE_DIR (default: this checkout); see
# badminton_analysis/storage/state.py and docs/runbooks/nas-storage.md.
STATE_ROOT = state_roots.state_root()
VIDEOS = state_roots.videos_dir()
OUTPUTS = state_roots.outputs_dir()
DATA = state_roots.data_dir()
# Library tags live outside outputs/: ... (existing comment unchanged)
TAGS_PATH = DATA / 'library_tags.json'
...
ATHLETES_PATH = DATA / 'athletes.json'
...
RALLY_LABELS_DIR = DATA / 'rally_labels'
...
STROKE_LABELS_DIR = DATA / 'stroke_labels'
_STROKE_LABELS_LOCK = threading.Lock()
TEMPLATES = PROJECT_ROOT / 'templates'
WEIGHTS = PROJECT_ROOT / 'weights'

# Best effort only: a dangling junction or an unmounted GB_STATE_DIR must not crash the
# import (tests import app); `python app.py` runs the real check in __main__.
for _state_dir in (VIDEOS, OUTPUTS):
    if not os.path.lexists(_state_dir):
        try:
            _state_dir.mkdir()
        except OSError:
            pass
TEMPLATES.mkdir(exist_ok=True)
```

In `if __name__ == '__main__':`, directly after `args = p.parse_args()`:

```python
    state_preflight.ensure_or_exit(roots={'videos': VIDEOS, 'outputs': OUTPUTS, 'data': DATA},
                                   root=STATE_ROOT)
```

`badminton_analysis/outcomes/build.py` lines 34-35:

```python
DEFAULT_LABELS_DIR = state.data_dir() / "rally_labels"
DEFAULT_ATHLETES = state.data_dir() / "athletes.json"
```

with `from ..storage import state` added to its imports (`PROJECT_ROOT` stays: `DEFAULT_DECODER` uses it).

`badminton_analysis/stroke/relabel.py` line 31:

```python
DEFAULT_LABELS_DIR = str(state.data_dir() / "stroke_labels")
```

with `from ..storage import state` added to its imports.

`badminton_analysis/stroke/model_eval.py` in `train_args`, replace the `dataset = ...` line:

```python
    data_dir = state.data_dir() if state.is_configured() else Path(project_root) / "data"
    dataset = data_dir / "hit_dataset"
```

with `from ..storage import state` added to its imports.

`main_strategy.py` lines 26-27:

```python
    ap.add_argument("--athletes", default=str(state_roots.data_dir() / "athletes.json"))
    ap.add_argument("--settings", default=str(state_roots.data_dir() / "settings.json"))
```

with `from badminton_analysis.storage import state as state_roots` added to its imports.

- [ ] **Step 4: Run to verify they pass, then the app and outcome/stroke suites**

Run: `... -m pytest tests/test_app_state_roots.py -q` — Expected: all pass.
Run: `... -m pytest tests/test_app_*.py tests/test_outcome* tests/test_stroke* tests/test_strategy* -q` — Expected: no new failures compared with `main`.

- [ ] **Step 5: Commit**

```bash
git add app.py main_strategy.py badminton_analysis/outcomes/build.py badminton_analysis/stroke/relabel.py badminton_analysis/stroke/model_eval.py tests/test_app_state_roots.py
git commit -m "feat(app): state roots follow GB_STATE_DIR; python app.py stops on a missing NAS"
```

---

### Task 4: Compose keeps weights in the checkout when state moves

**Files:**
- Modify: `docker-compose.yml` (header comment, `app.volumes` weights line, `fetch-weights.volumes`)

**Interfaces:**
- Produces: Compose variable `GB_WEIGHTS_DIR` (default `${GB_STATE_DIR:-.}/weights`).

- [ ] **Step 1: Check the current rendering**

Run: `GB_STATE_DIR=K:/kestrel GB_WEIGHTS_DIR=D:/w docker compose -f docker-compose.yml config | grep -i -A1 "target: /app/weights\|target: /weights"`
Expected: weights source is `K:\kestrel\weights` (the bug: weights would move with the state).

- [ ] **Step 2: Implement**

Header comment, after the `GB_STATE_DIR` lines:

```yaml
# GB_WEIGHTS_DIR (default: $GB_STATE_DIR/weights) keeps weights/ elsewhere, e.g. in the checkout
# when GB_STATE_DIR points at the NAS (docs/runbooks/nas-storage.md).
```

`app.volumes`: `- ${GB_WEIGHTS_DIR:-${GB_STATE_DIR:-.}/weights}:/app/weights`
`fetch-weights.volumes`: `- ${GB_WEIGHTS_DIR:-${GB_STATE_DIR:-.}/weights}:/weights`

- [ ] **Step 3: Verify both cases**

Run: `GB_STATE_DIR=K:/kestrel GB_WEIGHTS_DIR=D:/w docker compose -f docker-compose.yml config` — Expected: weights source `D:\w`, videos source `K:\kestrel\videos`.
Run: `docker compose -f docker-compose.yml config` (neither set) — Expected: every source under the checkout, weights `<checkout>\weights`, same as before.

- [ ] **Step 4: Commit**

```bash
git add docker-compose.yml
git commit -m "chore(compose): GB_WEIGHTS_DIR keeps weights in place when GB_STATE_DIR moves"
```

---

### Task 5: Migration script (copy, verify, junction, rollback)

**Files:**
- Create: `scripts/nas_move_state.ps1`
- Test: `tests/test_nas_move_state.py`

**Interfaces:**
- Produces: CLI `pwsh -File scripts/nas_move_state.ps1 -Lake <dir> [-Checkout <dir>] [-Names videos,outputs,data] [-Execute] [-Rollback -Stamp <stamp>] [-Force] [-SampleSize 50]`. Writes `<Lake>\_migration\<stamp>.json` (`{"stamp", "checkout", "lake", "entries": [{"name","source","lake","backup","files","bytes"}]}`) and `<Lake>\_migration\robocopy-<stamp>.log`. Prints `STAMP <stamp>` on a line of its own after a successful `-Execute`.

- [ ] **Step 1: Write the failing tests**

```python
"""scripts/nas_move_state.ps1 on throwaway folders: dry run, move, idempotence, refusal, rollback."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "nas_move_state.ps1"
pytestmark = pytest.mark.skipif(sys.platform != "win32" or shutil.which("pwsh") is None,
                                reason="Windows + PowerShell 7 only (junctions, robocopy)")
NAMES = ("videos", "outputs", "data")


def run(*args):
    return subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-File", str(SCRIPT), *args],
                          capture_output=True, text=True, timeout=300)


@pytest.fixture
def tree(tmp_path):
    checkout, lake = tmp_path / "checkout", tmp_path / "lake"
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


def _args(checkout, lake, *extra):
    return ["-Lake", str(lake), "-Checkout", str(checkout), "-Force", *extra]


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
```

- [ ] **Step 2: Run to verify they fail**

Run: `... -m pytest tests/test_nas_move_state.py -q` — Expected: FAIL (script not found, non-zero exit).

- [ ] **Step 3: Implement `scripts/nas_move_state.ps1`**

```powershell
<#
.SYNOPSIS
Move Kestrel's videos/, outputs/ and data/ from the checkout to the NAS lake, leaving junctions.

.DESCRIPTION
Dry run by default: prints what it would do. With -Execute, for each root it copies with
robocopy, verifies file count, byte total and a SHA-256 sample, renames the original folder to
<name>.ssd-backup-<stamp> and creates a junction <name> -> <Lake>\<name>. Nothing is deleted.
-Rollback -Stamp <stamp> -Execute puts the backups back (the lake copy is kept).
Runbook: docs/runbooks/nas-storage.md.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Lake,
    [string]$Checkout = (Split-Path -Parent $PSScriptRoot),
    [string[]]$Names = @('videos', 'outputs', 'data'),
    [switch]$Execute,
    [switch]$Rollback,
    [string]$Stamp,
    [switch]$Force,
    [int]$SampleSize = 50
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$Checkout = (Resolve-Path -LiteralPath $Checkout).Path
if (-not (Test-Path -LiteralPath $Lake -PathType Container)) { throw "Lake folder not found: $Lake (is the NAS drive connected?)" }
$Lake = (Resolve-Path -LiteralPath $Lake).Path
$MigDir = Join-Path $Lake '_migration'
$mode = if ($Execute) { 'EXECUTE' } else { 'DRY RUN' }
Write-Host "[$mode] checkout=$Checkout lake=$Lake"

function Test-IsLink([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    return ($null -ne $item) -and [bool]($item.Attributes -band [IO.FileAttributes]::ReparsePoint)
}

function Get-Tree([string]$Path) {
    $files = @(Get-ChildItem -LiteralPath $Path -Recurse -File -Force)
    $bytes = [int64](($files | Measure-Object -Property Length -Sum).Sum ?? 0)
    [pscustomobject]@{ Count = $files.Count; Bytes = $bytes; Files = $files }
}

function Assert-Idle {
    if ($Force) { return }
    $busy = @()
    if (Get-NetTCPConnection -LocalPort 5050 -State Listen -ErrorAction SilentlyContinue) { $busy += 'something listens on port 5050' }
    if (Get-Command docker -ErrorAction SilentlyContinue) {
        $running = @(docker ps --format '{{.Names}}' 2>$null)
        if ($running -contains 'kestrel') { $busy += "the 'kestrel' container is running" }
    }
    if ($busy.Count) { throw "Stop Kestrel first, or pass -Force: $($busy -join '; ')" }
}

if ($Rollback) {
    if (-not $Stamp) { throw "-Rollback needs -Stamp (see $MigDir\*.json)" }
    $manifestPath = Join-Path $MigDir "$Stamp.json"
    $manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
    if ($Execute) { Assert-Idle }
    foreach ($e in $manifest.entries) {
        if (-not (Test-Path -LiteralPath $e.backup -PathType Container)) { throw "Backup missing: $($e.backup)" }
        if ((Test-Path -LiteralPath $e.source) -and -not (Test-IsLink $e.source)) { throw "$($e.source) is a real folder, not the junction; not touching it" }
        $now = Get-Tree $e.lake
        if ($now.Count -ne $e.files -or $now.Bytes -ne $e.bytes) {
            Write-Warning "$($e.lake) changed since the move ($($e.files) -> $($now.Count) files). Copy anything new back by hand before deleting the lake copy."
        }
        Write-Host "rollback $($e.name): junction -> $($e.backup)"
        if ($Execute) {
            if (Test-IsLink $e.source) { [IO.Directory]::Delete($e.source) }   # removes the link only
            Rename-Item -LiteralPath $e.backup -NewName $e.name
        }
    }
    exit 0
}

if ($Execute) { Assert-Idle }
$Stamp = Get-Date -Format 'yyyyMMddTHHmmss'
$log = Join-Path $MigDir "robocopy-$Stamp.log"
$entries = @()
$planned = @()
foreach ($name in $Names) {
    $src = Join-Path $Checkout $name
    $dst = Join-Path $Lake $name
    if (Test-IsLink $src) { Write-Host "skip ${name}: already a link"; continue }
    if (-not (Test-Path -LiteralPath $src -PathType Container)) { Write-Host "skip ${name}: no folder at $src"; continue }
    if ((Test-Path -LiteralPath $dst) -and @(Get-ChildItem -LiteralPath $dst -Force).Count) {
        throw "$dst is not empty; refusing to merge into it. Nothing was changed for $name."
    }
    $tree = Get-Tree $src
    Write-Host ("plan {0}: {1} files, {2:N2} GB -> {3}" -f $name, $tree.Count, ($tree.Bytes / 1GB), $dst)
    $planned += [pscustomobject]@{ Name = $name; Src = $src; Dst = $dst; Tree = $tree }
}
if (-not $Execute) { Write-Host 'Dry run: nothing changed. Re-run with -Execute.'; exit 0 }
if (-not $planned.Count) { Write-Host 'Nothing to move.'; exit 0 }

$need = [int64](($planned | ForEach-Object { $_.Tree.Bytes } | Measure-Object -Sum).Sum * 1.05)
$free = ([IO.DriveInfo]::new([IO.Path]::GetPathRoot($Lake))).AvailableFreeSpace
if ($free -lt $need) { throw ("Not enough space on the lake: need {0:N1} GB, free {1:N1} GB" -f ($need / 1GB), ($free / 1GB)) }
New-Item -ItemType Directory -Force -Path $MigDir | Out-Null

foreach ($p in $planned) {
    Write-Host "copy $($p.Name) ..."
    robocopy $p.Src $p.Dst /E /COPY:DAT /DCOPY:T /MT:16 /R:1 /W:1 /XJ /NP /NFL /NDL "/LOG+:$log" | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "robocopy failed for $($p.Name) (exit $LASTEXITCODE), see $log. $($p.Src) is untouched." }
    $copy = Get-Tree $p.Dst
    if ($copy.Count -ne $p.Tree.Count -or $copy.Bytes -ne $p.Tree.Bytes) {
        throw "Verify failed for $($p.Name): source $($p.Tree.Count) files/$($p.Tree.Bytes) bytes, copy $($copy.Count)/$($copy.Bytes). $($p.Src) is untouched."
    }
    $sample = if ($p.Tree.Count -gt 0) { @($p.Tree.Files | Get-Random -Count ([Math]::Min($SampleSize, $p.Tree.Count))) } else { @() }
    foreach ($f in $sample) {
        $rel = $f.FullName.Substring($p.Src.Length).TrimStart('\')
        $a = (Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash
        $b = (Get-FileHash -LiteralPath (Join-Path $p.Dst $rel) -Algorithm SHA256).Hash
        if ($a -ne $b) { throw "Hash mismatch for $rel. $($p.Src) is untouched." }
    }
    $backup = "$($p.Src).ssd-backup-$Stamp"
    Rename-Item -LiteralPath $p.Src -NewName (Split-Path -Leaf $backup)
    New-Item -ItemType Junction -Path $p.Src -Target $p.Dst | Out-Null
    Write-Host "moved $($p.Name): $($p.Src) -> $($p.Dst) (backup $backup)"
    $entries += [ordered]@{ name = $p.Name; source = $p.Src; lake = $p.Dst; backup = $backup; files = $p.Tree.Count; bytes = $p.Tree.Bytes }
}
[ordered]@{ stamp = $Stamp; checkout = $Checkout; lake = $Lake; entries = $entries } |
    ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $MigDir "$Stamp.json") -Encoding utf8
Write-Host "STAMP $Stamp"
```

- [ ] **Step 4: Run to verify they pass**

Run: `... -m pytest tests/test_nas_move_state.py -q` — Expected: 6 passed.

- [ ] **Step 5: Commit**

```bash
git add scripts/nas_move_state.ps1 tests/test_nas_move_state.py
git commit -m "feat(scripts): nas_move_state.ps1 copies state to the NAS lake, verifies, links, rolls back"
```

---

### Task 6: Runbook and state

**Files:**
- Create: `docs/runbooks/nas-storage.md`
- Modify: `.ai/STATE.md` (this feature's row: built / verified / next)

The runbook covers, in order: what moves and what stays; QNAP side (iSCSI target + thin LUN `kestrel-lake`, about 500 GB, restricted to this PC's initiator IQN, CHAP recommended; encrypted backup volume with snapshots); Windows side (`MSiSCSI` service to Automatic, `New-IscsiTargetPortal -TargetPortalAddress 10.5.5.200`, `Connect-IscsiTarget -IsPersistent $true`, initialise GPT, NTFS, drive letter `K:`, create `K:\kestrel`); stop Kestrel (container and any detached builds writing to `data/`); dry run then `-Execute`; Docker `.env` (`GB_STATE_DIR=K:/kestrel`, `GB_WEIGHTS_DIR=<checkout>/weights`) and `docker compose -p kestrel up -d --force-recreate app`; checks (app opens, a match result loads, preflight message when `K:` is offline); rollback; deleting the `*.ssd-backup-*` folders only after the owner says so; one-host rule for the LUN.

- [ ] **Step 1: Write the runbook** (content as listed above; commands exact).
- [ ] **Step 2: Update the STATE row** with what was built, the verification commands and results, and the next action (owner creates the LUN; then run the move).
- [ ] **Step 3: Commit**

```bash
git add docs/runbooks/nas-storage.md .ai/STATE.md
git commit -m "docs(runbook): moving Kestrel state to the QNAP iSCSI lake"
```

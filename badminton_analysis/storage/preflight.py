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

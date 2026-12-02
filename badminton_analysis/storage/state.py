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


def default_save_dir(video_name, *sub):
    """``<outputs>/<video_name>[/sub...]`` as a string: the default result folder of a hand-run
    CLI, under the state root rather than the current directory."""
    return str(outputs_dir().joinpath(video_name, *sub))


def roots():
    """``{"videos": Path, "outputs": Path, "data": Path}``."""
    base = state_root()
    return {name: base / name for name in ROOT_NAMES}

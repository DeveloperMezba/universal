"""XDG paths and install-layout detection.

Everything Universal Send writes lives under the user's XDG directories or, for
the installed program itself, under /usr.  No path is hard-coded to a home
directory.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_ID = "universal-send"
APP_NAME = "Universal Send"
NEMO_ACTION_BASENAME = "usend"
NEMO_TREE_NAME = "actions-tree.json"


def _xdg(env: str, home: Path, fallback: str) -> Path:
    value = os.environ.get(env)
    if value and os.path.isabs(value):
        return Path(value)
    return home / fallback


def home() -> Path:
    return Path(os.path.expanduser("~"))


def config_dir() -> Path:
    return _xdg("XDG_CONFIG_HOME", home(), ".config") / APP_ID


def config_file() -> Path:
    return config_dir() / "config.json"


def cache_dir() -> Path:
    return _xdg("XDG_CACHE_HOME", home(), ".cache") / APP_ID


def data_dir() -> Path:
    return _xdg("XDG_DATA_HOME", home(), ".local/share") / APP_ID


def state_dir() -> Path:
    return _xdg("XDG_STATE_HOME", home(), ".local/state") / APP_ID


def log_file() -> Path:
    return state_dir() / "usend.log"


def lock_file() -> Path:
    return cache_dir() / "lock"


def runtime_dir() -> Path:
    """Per-user runtime dir, used for the GUI single-instance lock."""
    value = os.environ.get("XDG_RUNTIME_DIR")
    if value and os.path.isabs(value):
        return Path(value) / APP_ID
    return cache_dir() / "run"


# --- Nemo -----------------------------------------------------------------

def nemo_user_actions_dir() -> Path:
    return _xdg("XDG_DATA_HOME", home(), ".local/share") / "nemo" / "actions"


def nemo_config_dir() -> Path:
    return _xdg("XDG_CONFIG_HOME", home(), ".config") / "nemo"


def nemo_tree_file() -> Path:
    return nemo_config_dir() / NEMO_TREE_NAME


# --- installed program ----------------------------------------------------

def program_root() -> Path:
    """Directory containing the ``usend`` Python package (the installed tree)."""
    return Path(__file__).resolve().parent.parent


def libexec_dir() -> Path:
    return program_root() / "bin"


def bundled_icon_dir() -> Path:
    return program_root() / "data" / "icons"


def icon_install_dir() -> Path:
    return _xdg("XDG_DATA_HOME", home(), ".local/share") / "icons" / "hicolor"


# --- system -----------------------------------------------------------------

def flatpak_exports() -> list[Path]:
    dirs: list[Path] = []
    for base in ("/var/lib/flatpak/exports/share",):
        p = Path(base)
        if p.is_dir():
            dirs.append(p)
    user = _xdg("XDG_DATA_HOME", home(), ".local/share") / "flatpak" / "exports" / "share"
    if user.is_dir():
        dirs.append(user)
    return dirs


def xdg_data_dirs() -> list[Path]:
    dirs: list[Path] = []
    seen: set[str] = set()
    raw = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    for entry in raw.split(":"):
        if not entry or not os.path.isabs(entry):
            continue
        p = Path(entry)
        if str(p) not in seen:
            seen.add(str(p))
            dirs.append(p)
    user = _xdg("XDG_DATA_HOME", home(), ".local/share")
    if str(user) not in seen:
        dirs.insert(0, user)
        seen.add(str(user))
    for p in flatpak_exports():
        if str(p) not in seen:
            seen.add(str(p))
            dirs.append(p)
    return dirs


def application_dirs() -> list[Path]:
    dirs: list[Path] = []
    for base in xdg_data_dirs():
        d = base / "applications"
        if d.is_dir():
            dirs.append(d)
    return dirs


def is_flatpak() -> bool:
    return Path("/.flatpak-info").exists()


def ensure_dirs() -> None:
    for d in (config_dir(), cache_dir(), state_dir(), runtime_dir()):
        d.mkdir(parents=True, exist_ok=True)
    try:
        runtime_dir().chmod(0o700)
    except OSError:
        pass


def which(program: str) -> str | None:
    from shutil import which as _which

    return _which(program)


def executable_exists(program: str) -> bool:
    if os.path.isabs(program):
        return os.access(program, os.X_OK)
    return which(program) is not None


def python_executable() -> str:
    return sys.executable or "/usr/bin/python3"

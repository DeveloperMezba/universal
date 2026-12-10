"""Versioned, validated, atomically persisted configuration.

Design notes
------------
* One JSON document at ``~/.config/universal-send/config.json``.
* ``version`` is checked on load.  A newer version is refused rather than
  silently mangled; an older one is migrated forward.
* Unknown keys are preserved so that a downgrade does not destroy data.
* All writes go through ``atomic_write_json`` under an exclusive ``flock``,
  because a Nemo action and the GUI can write at the same time.
"""

from __future__ import annotations

import contextlib
import copy
import errno
import fcntl
import os
from pathlib import Path
from typing import Any, Iterator

from . import log, paths, util

log = log.get("config")

CONFIG_VERSION = 1

VIRTUAL_USB = "usb"
VIRTUAL_BLUETOOTH = "bluetooth"
VIRTUAL_MORE = "more"
VIRTUAL_IDS = (VIRTUAL_USB, VIRTUAL_BLUETOOTH, VIRTUAL_MORE)

CONFLICT_MODES = ("rename", "skip", "ask")

DEFAULT_CONFIG: dict[str, Any] = {
    "version": CONFIG_VERSION,
    "general": {
        "notify": True,
        "conflict": "rename",
        "quick_limit": 0,          # 0 = show every quick-access entry
        "show_more": True,
        "menu_label": "Send to",
        "menu_icon": "document-send-symbolic",
        "bluetooth_submenu": True,
        "usb_submenu": True,
    },
    "quick_access": [VIRTUAL_USB, VIRTUAL_BLUETOOTH, VIRTUAL_MORE],
    "library": {},
    "hidden": [],
    "first_run": True,
}


class ConfigError(Exception):
    """Configuration could not be read or understood."""


@contextlib.contextmanager
def _locked() -> Iterator[None]:
    """Serialise read-modify-write cycles across processes."""
    paths.cache_dir().mkdir(parents=True, exist_ok=True)
    lock_path = paths.lock_file()
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _deep_merge(base: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    """Fill in missing defaults while keeping unknown keys from ``incoming``."""
    result = copy.deepcopy(base)
    for key, value in incoming.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _migrate(raw: dict[str, Any]) -> dict[str, Any]:
    version = raw.get("version", 0)
    if not isinstance(version, int):
        version = 0
    if version > CONFIG_VERSION:
        raise ConfigError(
            f"Configuration version {version} is newer than this build "
            f"supports ({CONFIG_VERSION}). Please update Universal Send."
        )
    # v0 -> v1: no structural change yet, defaults fill the gaps.
    if version < 1:
        raw = dict(raw)
        raw["version"] = CONFIG_VERSION
    return raw


def validate(cfg: dict[str, Any]) -> dict[str, Any]:
    """Coerce the document into a shape the rest of the program can trust."""
    cfg = _deep_merge(DEFAULT_CONFIG, cfg if isinstance(cfg, dict) else {})
    cfg["version"] = CONFIG_VERSION

    general = cfg.get("general")
    if not isinstance(general, dict):
        general = dict(DEFAULT_CONFIG["general"])
    general["notify"] = bool(general.get("notify", True))
    if general.get("conflict") not in CONFLICT_MODES:
        general["conflict"] = "rename"
    try:
        limit = int(general.get("quick_limit", 0))
    except (TypeError, ValueError):
        limit = 0
    general["quick_limit"] = max(0, limit)
    general["show_more"] = bool(general.get("show_more", True))
    general["bluetooth_submenu"] = bool(general.get("bluetooth_submenu", True))
    general["usb_submenu"] = bool(general.get("usb_submenu", True))
    label = general.get("menu_label")
    general["menu_label"] = label.strip() if isinstance(label, str) and label.strip() else "Send to"
    icon = general.get("menu_icon")
    general["menu_icon"] = icon if isinstance(icon, str) and icon else "document-send-symbolic"
    cfg["general"] = general

    library = cfg.get("library")
    if not isinstance(library, dict):
        library = {}
    cleaned: dict[str, Any] = {}
    for key, entry in library.items():
        if not isinstance(key, str) or not isinstance(entry, dict):
            continue
        if not isinstance(entry.get("kind"), str):
            continue
        cleaned[key] = entry
    cfg["library"] = cleaned

    quick = cfg.get("quick_access")
    if not isinstance(quick, list):
        quick = []
    seen: set[str] = set()
    ordered: list[str] = []
    for item in quick:
        if isinstance(item, str) and item not in seen:
            ordered.append(item)
            seen.add(item)
    cfg["quick_access"] = ordered

    hidden = cfg.get("hidden")
    if not isinstance(hidden, list):
        hidden = []
    cfg["hidden"] = [h for h in hidden if isinstance(h, str)]

    cfg["first_run"] = bool(cfg.get("first_run", True))
    return cfg


def load_raw() -> dict[str, Any]:
    path = paths.config_file()
    raw = util.read_json(path)
    if raw is None:
        if path.exists():
            # A corrupt file should not brick the integration; keep a copy.
            try:
                backup = path.with_suffix(".corrupt.json")
                path.replace(backup)
                log.warning("Corrupt configuration moved to %s", backup)
            except OSError:
                log.warning("Corrupt configuration at %s", path)
        return copy.deepcopy(DEFAULT_CONFIG)
    if not isinstance(raw, dict):
        return copy.deepcopy(DEFAULT_CONFIG)
    return _migrate(raw)


def load() -> dict[str, Any]:
    return validate(load_raw())


def save(cfg: dict[str, Any]) -> dict[str, Any]:
    cfg = validate(cfg)
    with _locked():
        util.atomic_write_json(paths.config_file(), cfg, mode=0o600)
    return cfg


def update(mutator) -> dict[str, Any]:
    """Read-modify-write under one lock."""
    with _locked():
        cfg = validate(load_raw())
        mutator(cfg)
        cfg = validate(cfg)
        util.atomic_write_json(paths.config_file(), cfg, mode=0o600)
    return cfg


def ensure_exists() -> dict[str, Any]:
    cfg = load()
    if not paths.config_file().exists():
        with _locked():
            util.atomic_write_json(paths.config_file(), cfg, mode=0o600)
    return cfg


# --- library helpers --------------------------------------------------------

def library(cfg: dict[str, Any]) -> dict[str, Any]:
    return cfg.get("library", {})


def is_hidden(cfg: dict[str, Any], dest_id: str) -> bool:
    return dest_id in cfg.get("hidden", [])


def add_to_library(cfg: dict[str, Any], entry: dict[str, Any]) -> str:
    dest_id = entry["id"]
    cfg.setdefault("library", {})[dest_id] = entry
    hidden = cfg.get("hidden", [])
    if dest_id in hidden:
        hidden.remove(dest_id)
    return dest_id


def remove_from_library(cfg: dict[str, Any], dest_id: str) -> None:
    cfg.get("library", {}).pop(dest_id, None)
    quick = cfg.get("quick_access", [])
    if dest_id in quick:
        quick.remove(dest_id)


def add_quick(cfg: dict[str, Any], dest_id: str, index: int | None = None) -> None:
    quick = cfg.setdefault("quick_access", [])
    if dest_id in quick:
        if index is not None:
            quick.remove(dest_id)
            quick.insert(max(0, min(index, len(quick))), dest_id)
        return
    if index is None:
        quick.append(dest_id)
    else:
        quick.insert(max(0, min(index, len(quick))), dest_id)


def remove_quick(cfg: dict[str, Any], dest_id: str) -> None:
    quick = cfg.get("quick_access", [])
    if dest_id in quick:
        quick.remove(dest_id)


def move_quick(cfg: dict[str, Any], dest_id: str, new_index: int) -> None:
    quick = cfg.get("quick_access", [])
    if dest_id not in quick:
        return
    quick.remove(dest_id)
    quick.insert(max(0, min(new_index, len(quick))), dest_id)


def restore_default_quick(cfg: dict[str, Any]) -> None:
    defaults = [VIRTUAL_USB, VIRTUAL_BLUETOOTH, VIRTUAL_MORE]
    cfg["quick_access"] = list(defaults)


def set_enabled(cfg: dict[str, Any], dest_id: str, enabled: bool) -> None:
    hidden = cfg.setdefault("hidden", [])
    if enabled:
        if dest_id in hidden:
            hidden.remove(dest_id)
    else:
        if dest_id not in hidden:
            hidden.append(dest_id)

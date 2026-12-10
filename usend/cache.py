"""Tiny JSON cache with TTL, used for discovery results.

The cache exists so that opening the menu, or reopening the Hub, does not repeat
``.desktop`` parsing or ``lsblk`` calls.  It is a plain file, never a process,
and it is invalidated by explicit refresh or by TTL expiry.
"""

from __future__ import annotations

import os
import time
from typing import Any, Callable

from . import paths, util


def _path(name: str):
    return paths.cache_dir() / f"{name}.json"


def get(name: str, ttl: float, producer: Callable[[], Any]) -> Any:
    """Return cached data when younger than ``ttl`` seconds, else regenerate."""
    path = _path(name)
    raw = util.read_json(path)
    if isinstance(raw, dict) and "time" in raw and "data" in raw:
        age = time.time() - float(raw["time"])
        if 0 <= age < ttl:
            return raw["data"]
    data = producer()
    put(name, data)
    return data


def put(name: str, data: Any) -> None:
    try:
        paths.cache_dir().mkdir(parents=True, exist_ok=True)
        util.atomic_write_json(_path(name), {"time": time.time(), "data": data}, mode=0o600)
    except OSError:
        pass


def invalidate(name: str | None = None) -> None:
    if name is None:
        try:
            for entry in paths.cache_dir().iterdir():
                if entry.suffix == ".json":
                    entry.unlink(missing_ok=True)
        except OSError:
            pass
        return
    try:
        os.unlink(_path(name))
    except OSError:
        pass

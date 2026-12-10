"""Small, dependency-free helpers shared by every module."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Iterable, Sequence


# --- small formatting -------------------------------------------------------

def human_size(num: int | float | None) -> str:
    if num is None:
        return "—"
    value = float(num)
    if value < 0:
        return "—"
    units = ("B", "kB", "MB", "GB", "TB", "PB")
    idx = 0
    while value >= 1000.0 and idx < len(units) - 1:
        value /= 1000.0
        idx += 1
    if idx == 0:
        return f"{int(value)} {units[idx]}"
    if value >= 100:
        return f"{value:.0f} {units[idx]}"
    if value >= 10:
        return f"{value:.1f} {units[idx]}"
    return f"{value:.2f} {units[idx]}"


def ellipsize(text: str, limit: int = 60) -> str:
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)].rstrip() + "…"


def plural(count: int, singular: str, plural_form: str | None = None) -> str:
    if count == 1:
        return f"{count} {singular}"
    return f"{count} {plural_form or singular + 's'}"


# --- filesystem -------------------------------------------------------------

def expand(path: str) -> str:
    """Expand ``~`` and environment variables without touching the shell."""
    return os.path.expandvars(os.path.expanduser(path))


def is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except (ValueError, OSError):
        return False


def free_space(path: os.PathLike[str] | str) -> int | None:
    """Bytes available to an unprivileged writer, or None if unknown."""
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return int(usage.free)


def tree_size(paths: Iterable[os.PathLike[str] | str]) -> int:
    """Total size of the given paths (recursively for directories)."""
    total = 0
    for raw in paths:
        p = Path(raw)
        try:
            if p.is_dir() and not p.is_symlink():
                for root, dirs, files in os.walk(p, onerror=lambda _e: None):
                    for name in files:
                        try:
                            total += os.stat(os.path.join(root, name), follow_symlinks=False).st_size
                        except OSError:
                            continue
            else:
                try:
                    total += p.stat(follow_symlinks=False).st_size
                except OSError:
                    pass
        except OSError:
            continue
    return total


def atomic_write_text(path: Path, text: str, mode: int = 0o644) -> None:
    """Write ``text`` to ``path`` atomically.

    A rename inside the same directory means readers never observe a partial
    file - important because Nemo watches these files and may parse them at any
    moment.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, payload: Any, mode: int = 0o644) -> None:
    atomic_write_text(path, json.dumps(payload, indent=2, ensure_ascii=False) + "\n", mode)


def read_json(path: Path, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


# --- processes --------------------------------------------------------------

def run(
    argv: Sequence[str],
    *,
    timeout: float | None = 10.0,
    check: bool = False,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a command directly (never through a shell)."""
    return subprocess.run(
        list(argv),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=check,
        input=input_text,
        errors="replace",
    )


def run_ok(argv: Sequence[str], *, timeout: float | None = 10.0) -> str | None:
    try:
        proc = run(argv, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout


def spawn_detached(argv: Sequence[str], *, log_path: Path | None = None) -> bool:
    """Start a program and return immediately; never block the caller.

    The child is fully detached so that a Nemo action cannot be held open by a
    long transfer application.
    """
    if not argv:
        return False
    fh = None
    try:
        out = subprocess.DEVNULL
        if log_path is not None:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            fh = open(log_path, "ab")
            out = fh
        subprocess.Popen(
            list(argv),
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=out,
            start_new_session=True,
            close_fds=True,
        )
        return True
    except OSError:
        return False
    finally:
        try:
            if fh is not None:
                fh.close()
        except Exception:
            pass

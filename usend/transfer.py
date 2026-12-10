"""Filesystem transfer engine used by storage-like destinations.

Universal Send deliberately does *not* reimplement transfer applications.  This
module only covers destinations that are plain directories: USB drives, local
folders, cloud-synced folders and mounted network shares.

Guarantees
----------
* Never overwrites silently: every conflict is resolved by policy
  (``rename`` / ``skip`` / ``ask``) and ``ask`` maps to ``rename`` when no GUI is
  attached, because losing data is worse than a duplicate name.
* Free space is checked with ``statvfs`` before the first byte is copied.
* A copy that fails part-way is removed, so no truncated file is left behind.
* Errors are translated into human sentences.
"""

from __future__ import annotations

import errno
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Sequence

from . import log, util

log = log.get("transfer")

CHUNK = 1024 * 1024  # 1 MiB: small enough to stay responsive, large enough to be fast


class TransferError(Exception):
    """A transfer failed with a message suitable for a notification."""

    def __init__(self, message: str, *, detail: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail


@dataclass
class TransferResult:
    copied: list[Path] = field(default_factory=list)
    skipped: list[Path] = field(default_factory=list)
    renamed: list[tuple[Path, Path]] = field(default_factory=list)
    failed: list[tuple[Path, str]] = field(default_factory=list)
    destination: Path | None = None

    @property
    def ok(self) -> bool:
        return not self.failed

    @property
    def nothing_done(self) -> bool:
        return not self.copied and not self.renamed

    def summary(self) -> str:
        parts: list[str] = []
        if self.copied:
            parts.append(f"{len(self.copied)} copied")
        if self.renamed:
            parts.append(f"{len(self.renamed)} renamed to avoid overwrite")
        if self.skipped:
            parts.append(f"{len(self.skipped)} skipped")
        if self.failed:
            parts.append(f"{len(self.failed)} failed")
        return ", ".join(parts) if parts else "Nothing to do"


def _errno_message(exc: OSError, path: Path) -> str:
    code = exc.errno
    if code == errno.ENOSPC:
        return "Not enough free space on the destination."
    if code in (errno.EACCES, errno.EPERM):
        return f"Permission denied writing to {path.name}."
    if code in (errno.EROFS,):
        return "The destination is read-only."
    if code in (errno.ENAMETOOLONG,):
        return f"The name is too long for the destination filesystem: {path.name}."
    if code in (errno.ENOENT, errno.ENOTDIR):
        return "The destination disappeared. Was the device unplugged?"
    if code in (errno.EIO, errno.ENODEV):
        return "The device reported an I/O error and may have been disconnected."
    if code in (errno.EXDEV,):
        return "Cross-device link is not supported by the destination."
    return exc.strerror or "Unknown filesystem error."


def _unique_target(directory: Path, name: str) -> Path:
    """Return a non-existing path in ``directory`` based on ``name``."""
    candidate = directory / name
    if not candidate.exists() and not candidate.is_symlink():
        return candidate
    stem = Path(name).stem
    suffix = Path(name).suffix
    for index in range(1, 10000):
        candidate = directory / f"{stem} ({index}){suffix}"
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
    raise TransferError(f"Could not find a free name for “{name}”.")


def _copy_file(src: Path, dst: Path) -> None:
    """Copy a single file, cleaning up the partial target on failure."""
    try:
        with open(src, "rb") as fsrc, open(dst, "xb") as fdst:
            shutil.copyfileobj(fsrc, fdst, CHUNK)
            fdst.flush()
            os.fsync(fdst.fileno())
        shutil.copystat(src, dst, follow_symlinks=False)
    except BaseException:
        try:
            dst.unlink()
        except OSError:
            pass
        raise


def _copy_tree(src: Path, dst: Path) -> None:
    """Recursive directory copy that never merges into an existing tree."""
    try:
        dst.mkdir(parents=False, exist_ok=False)
    except FileExistsError:
        raise TransferError(f"“{dst.name}” already exists.")
    try:
        for entry in os.scandir(src):
            source = Path(entry.path)
            target = dst / entry.name
            if entry.is_symlink():
                link = os.readlink(source)
                os.symlink(link, target)
            elif entry.is_dir(follow_symlinks=False):
                _copy_tree(source, target)
            else:
                _copy_file(source, target)
        shutil.copystat(src, dst, follow_symlinks=False)
    except BaseException:
        shutil.rmtree(dst, ignore_errors=True)
        raise


def _copy_one(src: Path, dst: Path) -> None:
    if src.is_symlink():
        # Copy the link itself to preserve structure rather than following it.
        os.symlink(os.readlink(src), dst)
    elif src.is_dir():
        _copy_tree(src, dst)
    elif src.is_file():
        _copy_file(src, dst)
    else:
        raise TransferError(f"“{src.name}” is not a regular file or folder.")


def check_space(sources: Iterable[Path], destination: Path) -> None:
    """Raise ``TransferError`` when the destination is too small."""
    free = util.free_space(destination)
    if free is None:
        return
    needed = util.tree_size(sources)
    if needed <= 0:
        return
    # Keep a small margin so we do not fill the device to the last block.
    margin = 1024 * 1024
    if needed + margin > free:
        raise TransferError(
            f"Not enough free space on “{destination.name}”. "
            f"Needs {util.human_size(needed)}, {util.human_size(free)} available."
        )


def copy_into(
    sources: Sequence[os.PathLike[str] | str],
    destination: os.PathLike[str] | str,
    *,
    conflict: str = "rename",
    progress: Callable[[int, int, Path], None] | None = None,
) -> TransferResult:
    """Copy ``sources`` into the ``destination`` directory.

    ``conflict`` is one of ``rename``, ``skip`` or ``ask``.  ``ask`` behaves as
    ``rename`` here; the GUI asks before calling and passes an explicit policy.
    """
    dest_dir = Path(destination)
    if not dest_dir.is_dir():
        raise TransferError(
            f"“{dest_dir.name}” is not available. It may have been unmounted or disconnected."
        )
    if not os.access(dest_dir, os.W_OK | os.X_OK):
        raise TransferError(f"Permission denied writing to “{dest_dir.name}”.")

    src_paths = [Path(util.expand(os.fspath(p))) for p in sources]
    missing = [p for p in src_paths if not p.exists()]
    if missing:
        raise TransferError(
            "Some files no longer exist: "
            + ", ".join(p.name for p in missing[:3])
            + ("…" if len(missing) > 3 else "")
        )

    # Refuse to copy a directory into itself.
    for src in src_paths:
        if src.is_dir() and util.is_within(dest_dir, src):
            raise TransferError(f"Cannot copy “{src.name}” into itself.")

    check_space(src_paths, dest_dir)

    result = TransferResult(destination=dest_dir)
    total = len(src_paths)

    for index, src in enumerate(src_paths):
        if progress is not None:
            try:
                progress(index, total, src)
            except Exception:
                pass
        target = dest_dir / src.name
        try:
            exists = target.exists() or target.is_symlink()
            if exists:
                if conflict == "skip":
                    result.skipped.append(src)
                    continue
                target = _unique_target(dest_dir, src.name)
                result.renamed.append((src, target))
            _copy_one(src, target)
            result.copied.append(target)
        except TransferError as exc:
            result.failed.append((src, exc.message))
        except OSError as exc:
            log.warning("Copy failed for %s: %s", src, exc)
            result.failed.append((src, _errno_message(exc, src)))

    if result.failed and not result.copied:
        src_name, message = result.failed[0]
        raise TransferError(message, detail=f"Failed to copy {src_name.name}")

    return result

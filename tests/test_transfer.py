"""Transfer engine: conflicts, spaces, Unicode, space checks, cleanup."""

from __future__ import annotations

import os
from pathlib import Path

try:
    import pytest  # noqa: F401
    from pytest import fixture, mark, raises
except ImportError:
    from run_tests import fixture, mark, raises  # bundled runner

from usend import transfer, util

UNICODE_NAMES = [
    "日本語 ファイル.txt",
    "Ünïcode  file — test.txt",
    "emoji 🚀.txt",
    "with spaces.txt",
    "quote'and\"double.txt",
    "semicolon;and&amp.txt",
]


@fixture
def workspace(tmp_path: Path):
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    return src, dst


def test_simple_copy(workspace):
    src, dst = workspace
    (src / "a.txt").write_text("hello")
    result = transfer.copy_into([str(src / "a.txt")], dst)
    assert result.ok
    assert (dst / "a.txt").read_text() == "hello"


def test_unicode_and_special_names(workspace):
    src, dst = workspace
    for name in UNICODE_NAMES:
        (src / name).write_text("payload", encoding="utf-8")
    result = transfer.copy_into([str(src / n) for n in UNICODE_NAMES], dst)
    assert result.ok, result.failed
    for name in UNICODE_NAMES:
        assert (dst / name).exists()
        assert (dst / name).read_text(encoding="utf-8") == "payload"


def test_never_overwrites_by_default(workspace):
    src, dst = workspace
    (src / "same.txt").write_text("new")
    (dst / "same.txt").write_text("original")
    result = transfer.copy_into([str(src / "same.txt")], dst)
    assert (dst / "same.txt").read_text() == "original"
    assert len(result.renamed) == 1
    renamed_to = result.renamed[0][1]
    assert renamed_to.read_text() == "new"


def test_skip_conflict_mode(workspace):
    src, dst = workspace
    (src / "same.txt").write_text("new")
    (dst / "same.txt").write_text("original")
    result = transfer.copy_into([str(src / "same.txt")], dst, conflict="skip")
    assert result.skipped
    assert (dst / "same.txt").read_text() == "original"


def test_directory_copy(workspace):
    src, dst = workspace
    folder = src / "project"
    folder.mkdir()
    (folder / "inner.txt").write_text("x")
    (folder / "nested").mkdir()
    (folder / "nested" / "deep.txt").write_text("y")
    result = transfer.copy_into([str(folder)], dst)
    assert result.ok
    assert (dst / "project" / "nested" / "deep.txt").read_text() == "y"


def test_directory_merge_is_refused(workspace):
    src, dst = workspace
    (src / "proj").mkdir()
    (src / "proj" / "a.txt").write_text("a")
    (dst / "proj").mkdir()
    (dst / "proj" / "b.txt").write_text("b")
    result = transfer.copy_into([str(src / "proj")], dst)
    # Must not merge into the existing directory.
    assert (dst / "proj" / "b.txt").read_text() == "b"
    assert result.renamed


def test_copy_into_itself_is_refused(workspace):
    src, _dst = workspace
    with raises(transfer.TransferError, match="into itself"):
        transfer.copy_into([str(src)], src)


def test_missing_destination(workspace, tmp_path):
    src, _dst = workspace
    (src / "a.txt").write_text("x")
    with raises(transfer.TransferError, match="not available"):
        transfer.copy_into([str(src / "a.txt")], tmp_path / "gone")


def test_missing_source(workspace):
    _src, dst = workspace
    with raises(transfer.TransferError, match="no longer exist"):
        transfer.copy_into(["/definitely/not/here.txt"], dst)


def test_insufficient_space_is_detected(workspace, monkeypatch):
    src, dst = workspace
    big = src / "big.bin"
    big.write_bytes(b"x" * 4096)
    monkeypatch.setattr(util, "free_space", lambda _p: 1024)
    with raises(transfer.TransferError, match="Not enough free space"):
        transfer.copy_into([str(big)], dst)
    # Nothing may have been written.
    assert not any(dst.iterdir())


def test_permission_denied_is_reported(workspace):
    src, dst = workspace
    (src / "a.txt").write_text("x")
    if os.geteuid() == 0:
        mark.skip("root ignores permission bits")
    os.chmod(dst, 0o500)
    try:
        with raises(transfer.TransferError, match="Permission denied"):
            transfer.copy_into([str(src / "a.txt")], dst)
    finally:
        os.chmod(dst, 0o755)


def test_no_partial_file_left_on_failure(workspace, monkeypatch):
    """A copy that fails midway must not leave a truncated target."""
    src, dst = workspace
    (src / "a.txt").write_text("hello")

    def boom(_src, _dst):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(transfer, "_copy_file", boom)
    with raises(transfer.TransferError):
        transfer.copy_into([str(src / "a.txt")], dst)
    assert not (dst / "a.txt").exists()


def test_duplicate_selection_is_copyable(workspace):
    src, dst = workspace
    (src / "a.txt").write_text("x")
    result = transfer.copy_into([str(src / "a.txt"), str(src / "a.txt")], dst)
    assert result.ok
    # The second copy collides and is renamed rather than overwritten.
    assert len(result.renamed) == 1


def test_empty_selection_errors(workspace):
    _src, dst = workspace
    result = transfer.copy_into([], dst)
    assert result.nothing_done


def test_symlink_is_preserved_not_followed(workspace):
    src, dst = workspace
    target = src / "real.txt"
    target.write_text("content")
    link = src / "link.txt"
    link.symlink_to(target)
    result = transfer.copy_into([str(link)], dst)
    assert result.ok
    assert (dst / "link.txt").is_symlink()

"""End-to-end tests through the real command line.

These cover the contract between Nemo and the backend: exit codes, argument
handling, and the two bugs that only surfaced when running the real binary:

* ``log`` was the module, not a logger, so an error path crashed;
* the dispatch command imported ``registry`` from the wrong package.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import pytest  # noqa: F401
    from pytest import fixture, mark, raises
except ImportError:
    from run_tests import fixture, mark, raises  # bundled runner

from usend import config, paths

ROOT = paths.program_root()
USEND = ROOT / "bin" / "usend"


def cli(*args: str, timeout: float = 90.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(USEND), *args],
        capture_output=True, text=True, timeout=timeout, cwd=str(ROOT),
    )


@fixture
def send_target():
    base = Path(os.environ["USEND_TEST_BASE"]) / "e2e-target"
    shutil.rmtree(base, ignore_errors=True)
    base.mkdir(parents=True, exist_ok=True)
    yield base
    shutil.rmtree(base, ignore_errors=True)


@fixture
def configured(send_target):
    cfg = config.load()
    cfg["library"] = {
        "e2e": {
            "id": "e2e", "kind": "folder", "name": "E2E",
            "path": str(send_target), "icon": "folder-symbolic", "custom": True,
        }
    }
    cfg["quick_access"] = ["e2e"]
    cfg["hidden"] = []
    config.save(cfg)
    return send_target


@fixture
def sample_files():
    base = Path(os.environ["USEND_TEST_BASE"]) / "e2e-src"
    shutil.rmtree(base, ignore_errors=True)
    base.mkdir(parents=True, exist_ok=True)
    names = ["plain.txt", "with space.txt", "日本語 ファイル.txt", "emoji 🚀.txt"]
    made = []
    for name in names:
        path = base / name
        path.write_text("payload-" + name, encoding="utf-8")
        made.append(str(path))
    yield made
    shutil.rmtree(base, ignore_errors=True)


def test_dispatch_succeeds_and_copies(configured, sample_files):
    proc = cli("dispatch", "--id", "e2e", *sample_files)
    assert proc.returncode == 0, proc.stderr
    for source in sample_files:
        target = configured / Path(source).name
        assert target.exists(), target
        assert target.read_text(encoding="utf-8") == Path(source).read_text(encoding="utf-8")


def test_dispatch_unknown_destination_has_specific_exit_code(sample_files):
    proc = cli("dispatch", "--id", "no-such-destination", *sample_files)
    assert proc.returncode == 2, proc.stderr


def test_dispatch_missing_file_fails_cleanly(configured):
    proc = cli("dispatch", "--id", "e2e", "/definitely/not/here.txt")
    assert proc.returncode == 1
    assert "Traceback" not in proc.stderr, "users must never see a traceback"
    assert "Traceback" not in proc.stdout


def test_dispatch_no_traceback_on_error(configured):
    proc = cli("dispatch", "--id", "e2e", "/nope/x")
    combined = proc.stdout + proc.stderr
    assert "Traceback" not in combined
    assert "AttributeError" not in combined


def test_detect_emits_valid_json():
    proc = cli("detect")
    assert proc.returncode == 0
    data = json.loads(proc.stdout)
    assert isinstance(data, list)
    for item in data:
        assert "id" in item and "kind" in item and "name" in item


def test_menu_status_emits_preview():
    proc = cli("menu", "status")
    assert proc.returncode == 0
    data = json.loads(proc.stdout)
    assert isinstance(data, list)
    assert any(item.get("type") == "submenu" for item in data)


def test_menu_sync_creates_tree():
    proc = cli("menu", "sync", "--force")
    assert proc.returncode == 0
    assert paths.nemo_tree_file().exists()
    payload = json.loads(paths.nemo_tree_file().read_text(encoding="utf-8"))
    assert payload["toplevel"][0]["user-label"] == "Send to"


def test_doctor_runs():
    proc = cli("doctor", "--json")
    assert proc.returncode in (0, 1)
    report = json.loads(proc.stdout)
    assert "checks" in report and "ok" in report


def test_reset_restores_defaults():
    cfg = config.load()
    cfg["quick_access"] = ["weird"]
    config.save(cfg)
    proc = cli("reset")
    assert proc.returncode == 0
    assert config.load()["quick_access"] == ["usb", "bluetooth", "more"]


def test_double_dispatch_never_overwrites(configured, sample_files):
    first = cli("dispatch", "--id", "e2e", *sample_files)
    assert first.returncode == 0
    second = cli("dispatch", "--id", "e2e", *sample_files)
    assert second.returncode == 0
    names = sorted(p.name for p in configured.iterdir())
    # Every original file plus a renamed copy.
    assert len(names) == len(sample_files) * 2
    assert any("(1)" in name for name in names)


def test_notify_command_does_not_crash():
    proc = cli("notify", "--id", "usb-empty")
    assert proc.returncode == 0

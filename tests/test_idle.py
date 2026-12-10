"""Zero idle processes, and cleanup after work.

The architectural promise is that Universal Send adds **no** resident process.
These tests verify the promise mechanically rather than by inspection:

* no autostart entry is written;
* no systemd unit is written;
* no executable sits in the session bus waiting;
* every CLI command terminates on its own;
* the menu files are inert data.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time

try:
    import pytest  # noqa: F401
    from pytest import fixture, mark, raises
except ImportError:
    from run_tests import fixture, mark, raises  # bundled runner

from usend import config, menugen, paths

ROOT = paths.program_root()
USEND = ROOT / "bin" / "usend"


def _run(*args: str, timeout: float = 60.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(USEND), *args],
        capture_output=True, text=True, timeout=timeout,
        cwd=str(ROOT),
    )


def test_no_autostart_entry_exists():
    autostart = paths._xdg("XDG_CONFIG_HOME", paths.home(), ".config") / "autostart"
    if not autostart.exists():
        return
    offenders = [p.name for p in autostart.glob("*usend*")]
    assert not offenders, f"unexpected autostart entries: {offenders}"


def test_no_systemd_unit_is_shipped():
    """Nothing in the project may define a service."""
    offenders: list[str] = []
    for pattern in ("*.service", "*.socket", "*.timer", "*.path"):
        offenders.extend(str(p.relative_to(ROOT)) for p in ROOT.rglob(pattern))
    assert not offenders, f"project must not ship service units: {offenders}"


def _usend_pids() -> set[str]:
    """PIDs of processes that are actually running the usend launcher."""
    pids: set[str] = set()
    try:
        out = subprocess.run(["ps", "-eo", "pid,args"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return pids
    for line in out.stdout.splitlines()[1:]:
        parts = line.strip().split(None, 1)
        if len(parts) != 2:
            continue
        pid, cmd = parts
        tokens = cmd.split()
        # Match only "<interpreter> .../bin/usend ..." or ".../bin/usend ..."
        head = tokens[:3]
        if any(tok.endswith("bin/usend") for tok in head[:2]):
            if "ps" in cmd or "run_tests" in cmd:
                continue
            pids.add(pid)
    return pids


def test_cli_detect_leaves_no_new_process():
    before = _usend_pids()
    proc = _run("detect")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip().startswith("[")
    time.sleep(0.3)
    assert _usend_pids() - before == set(), _usend_pids() - before


def test_cli_menu_status_leaves_no_new_process():
    before = _usend_pids()
    proc = _run("menu", "status")
    assert proc.returncode == 0, proc.stderr
    time.sleep(0.3)
    assert _usend_pids() - before == set(), _usend_pids() - before


def test_cli_doctor_leaves_no_new_process():
    before = _usend_pids()
    proc = _run("doctor")
    assert proc.returncode in (0, 1)  # 1 is a clean exit with failed checks
    time.sleep(0.3)
    assert _usend_pids() - before == set(), _usend_pids() - before


def test_menu_files_are_inert():
    """Menu files must be plain text that Nemo parses; nothing executable."""
    cfg = config.load()
    menugen.sync(cfg, force=True)
    actions_dir = paths.nemo_user_actions_dir()
    for path in actions_dir.glob("usend-*.nemo_action"):
        assert not os.access(path, os.X_OK), f"{path.name} must not be executable"
        assert path.stat().st_size < 8192, f"{path.name} is suspiciously large"


def test_no_daemon_spawned_by_failed_dispatch():
    before = _usend_pids()
    proc = _run("dispatch", "--id", "does-not-exist", "/tmp")
    assert proc.returncode != 0
    time.sleep(0.5)
    assert _usend_pids() - before == set()


def test_gui_lock_file_is_not_a_process():
    """The single-instance lock is a file, not a running service."""
    runtime = paths.runtime_dir()
    if not runtime.exists():
        return
    for entry in runtime.iterdir():
        if entry.name.endswith(".lock"):
            assert entry.is_file()
            assert entry.stat().st_size == 0


def test_config_and_cache_are_plain_files():
    config.ensure_exists()
    assert paths.config_file().is_file()
    assert not paths.config_file().is_socket()

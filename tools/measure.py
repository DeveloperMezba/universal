#!/usr/bin/env python3
"""Measure Universal Send's real resource usage.

Reports the numbers the project promises to keep low:

* Nemo action overhead (the wrapper that Nemo spawns),
* CLI process peak RSS and wall time,
* Hub GUI RSS while open,
* installed disk footprint,
* whether anything survives after the GUI closes.

Run:  python3 tools/measure.py
"""

from __future__ import annotations

import os
import resource
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
USEND = ROOT / "bin" / "usend"


def _run_measured(argv: list[str], runs: int = 3) -> tuple[float, int]:
    """Return (median wall seconds, peak RSS KiB) for a short-lived command."""
    best_times: list[float] = []
    peaks: list[int] = []
    for _ in range(runs):
        before = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        start = time.perf_counter()
        proc = subprocess.run(
            argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            cwd=str(ROOT), timeout=120,
        )
        elapsed = time.perf_counter() - start
        after = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        best_times.append(elapsed)
        peaks.append(max(0, after - before) if after > before else after)
        if proc.returncode != 0:
            pass
    best_times.sort()
    return best_times[len(best_times) // 2], max(peaks)


def _pss_kib(pid: int) -> int:
    """Proportional set size: the fair way to attribute shared libraries."""
    try:
        data = Path(f"/proc/{pid}/smaps_rollup").read_text()
        for line in data.splitlines():
            if line.startswith("Pss:"):
                return int(line.split()[1])
    except OSError:
        pass
    try:
        status = Path(f"/proc/{pid}/status").read_text()
        for line in status.splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except OSError:
        pass
    return -1


def measure_gui() -> tuple[int, int]:
    """Launch the Hub, sample its memory, close it. Returns (peak KiB, final)."""
    import signal

    env = dict(os.environ)
    env.setdefault("DISPLAY", ":0")
    proc = subprocess.Popen(
        [sys.executable, str(USEND), "hub", "/etc/hostname"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        cwd=str(ROOT), env=env, start_new_session=True,
    )
    peak = 0
    samples = 0
    # Sample for a few seconds while discovery runs.
    for _ in range(40):
        time.sleep(0.15)
        if proc.poll() is not None:
            break
        value = _pss_kib(proc.pid)
        if value > 0:
            peak = max(peak, value)
            samples += 1
    if samples == 0:
        return -1, -1

    # Close the window via SIGTERM: the harness has no way to click.
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except OSError:
        proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)

    time.sleep(0.4)
    still = _find_usend()
    return peak, len(still)


def _find_usend() -> list[int]:
    found = []
    try:
        out = subprocess.run(["ps", "-eo", "pid,args"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return found
    for line in out.stdout.splitlines()[1:]:
        parts = line.strip().split(None, 1)
        if len(parts) != 2:
            continue
        pid, cmd = parts
        tokens = cmd.split()
        if any(t.endswith("bin/usend") for t in tokens[:2]):
            if "ps" in cmd or "measure" in cmd:
                continue
            found.append(int(pid))
    return found


def disk_footprint() -> tuple[int, int]:
    """(project size bytes, user data bytes)."""
    size = 0
    for path in ROOT.rglob("*"):
        if path.is_file() and "__pycache__" not in path.parts and ".git" not in path.parts:
            try:
                size += path.stat().st_size
            except OSError:
                pass
    config_dir = Path.home() / ".config" / "universal-send"
    data = 0
    if config_dir.exists():
        for path in config_dir.rglob("*"):
            if path.is_file():
                data += path.stat().st_size
    return size, data


def main() -> int:
    print("Universal Send — resource measurement")
    print("=" * 58)
    print(f"python: {sys.version.split()[0]}")

    # Baseline: no usend process should exist before we start.
    baseline = _find_usend()
    print(f"\nIdle processes before interaction: {len(baseline)}  "
          f"{'OK' if not baseline else 'UNEXPECTED: ' + str(baseline)}")

    print("\nCommand timings (median of 3):")
    for label, args in (
        ("usend detect", ["detect"]),
        ("usend menu check", ["menu", "check"]),
        ("usend doctor", ["doctor"]),
    ):
        elapsed, peak = _run_measured([sys.executable, str(USEND), *args], runs=3)
        print(f"  {label:22s} {elapsed*1000:7.1f} ms   peak RSS "
              f"{peak/1024:6.1f} MiB" if peak else
              f"  {label:22s} {elapsed*1000:7.1f} ms")

    print("\nNemo action overhead:")
    elapsed, peak = _run_measured([sys.executable, str(USEND), "menu", "check"], runs=5)
    print(f"  menu check (runs on context-menu open) {elapsed*1000:.1f} ms, "
          f"{peak/1024:.1f} MiB peak")

    print("\nHub GUI:")
    gui_peak, survivors = measure_gui()
    if gui_peak > 0:
        print(f"  peak PSS while open: {gui_peak/1024:.1f} MiB")
        print(f"  processes after close: {survivors} "
              f"{'OK' if survivors == 0 else 'LEAK'}")
    else:
        print("  could not measure (no display?)")

    project, user = disk_footprint()
    print("\nDisk footprint:")
    print(f"  source tree: {project/1024/1024:.2f} MiB "
          f"(excluding __pycache__ and .git)")
    print(f"  user config: {user/1024:.1f} KiB")

    print("\nZero-idle verification:")
    final = _find_usend()
    print(f"  usend processes now: {len(final)}  {'OK' if not final else final}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

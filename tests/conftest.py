"""Shared test fixtures.

Tests run against the real system APIs but never touch the user's real
configuration: ``XDG_*`` is redirected to a temporary directory for every test
session.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def pytest_configure(config):
    """Isolate XDG state before any ``usend`` module is imported."""
    base = Path(tempfile.mkdtemp(prefix="usend-tests-"))
    os.environ["XDG_CONFIG_HOME"] = str(base / "config")
    os.environ["XDG_DATA_HOME"] = str(base / "data")
    os.environ["XDG_CACHE_HOME"] = str(base / "cache")
    os.environ["XDG_STATE_HOME"] = str(base / "state")
    os.environ["XDG_RUNTIME_DIR"] = str(base / "run")
    for key in ("config", "data", "cache", "state", "run"):
        (base / key).mkdir(parents=True, exist_ok=True)
    os.environ["USEND_TEST_BASE"] = str(base)

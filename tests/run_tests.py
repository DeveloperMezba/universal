"""A tiny pytest-compatible test runner.

Universal Send targets a stock Debian 13 machine, where ``pytest`` is not
installed by default and installing it needs root.  Rather than making the test
suite optional, this module implements the small subset of pytest that the tests
actually use: ``fixture``, ``mark.skip``, ``raises``, ``monkeypatch`` and
``tmp_path``.

Usage::

    python3 tests/run_tests.py            # run everything
    python3 tests/run_tests.py transfer   # only tests/test_transfer.py
"""

from __future__ import annotations

import importlib
import importlib.util
import inspect
import io
import os
import shutil
import sys
import tempfile
import traceback
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# --- isolation --------------------------------------------------------------

_BASE = Path(tempfile.mkdtemp(prefix="usend-tests-"))
for key in ("config", "data", "cache", "state", "run"):
    ( _BASE / key).mkdir(parents=True, exist_ok=True)
os.environ["XDG_CONFIG_HOME"] = str(_BASE / "config")
os.environ["XDG_DATA_HOME"] = str(_BASE / "data")
os.environ["XDG_CACHE_HOME"] = str(_BASE / "cache")
os.environ["XDG_STATE_HOME"] = str(_BASE / "state")
os.environ["XDG_RUNTIME_DIR"] = str(_BASE / "run")
os.environ["USEND_TEST_BASE"] = str(_BASE)


# --- pytest shims -----------------------------------------------------------

class _Skip(Exception):
    pass


class _MarkSkip:
    def skip(self, reason: str = ""):
        raise _Skip(reason)


class _Mark:
    skip = _MarkSkip()


mark = _Mark()


def fixture(func=None, **kwargs):
    if func is None:
        def wrapper(inner):
            inner._is_fixture = True
            return inner

        return wrapper
    func._is_fixture = True
    return func


class MonkeyPatch:
    def __init__(self):
        self._undo: list[tuple] = []

    def setattr(self, target, name, value):
        if isinstance(target, str):
            module_name, _, attr = target.rpartition(".")
            target = importlib.import_module(module_name)
            name = attr
        self._undo.append((target, name, getattr(target, name, None)))
        setattr(target, name, value)

    def setenv(self, name, value):
        self._undo.append((os.environ, name, os.environ.get(name)))
        os.environ[name] = value

    def delenv(self, name, raising=True):
        self._undo.append((os.environ, name, os.environ.get(name)))
        os.environ.pop(name, None)

    def undo(self):
        for target, name, old in reversed(self._undo):
            if old is None:
                try:
                    delattr(target, name) if not isinstance(target, dict) else target.pop(name, None)
                except Exception:
                    pass
            else:
                setattr(target, name, old) if not isinstance(target, dict) else target.__setitem__(name, old)
        self._undo.clear()


@contextmanager
def raises(exc_type, match: str | None = None):
    import re

    try:
        yield
    except exc_type as exc:
        if match is not None and not re.search(match, str(exc)):
            raise AssertionError(f"{exc!r} does not match {match!r}")
        return
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(f"expected {exc_type.__name__}, got {type(exc).__name__}: {exc}")
    raise AssertionError(f"expected {exc_type.__name__} to be raised")


# --- discovery and execution ------------------------------------------------

def _load_module(path: Path):
    name = f"usend_test_{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = spec.loader.load_module if False else module
    spec.loader.exec_module(module)
    return module


def _fixtures(module) -> dict[str, callable]:
    found: dict[str, callable] = {}
    for name, obj in vars(module).items():
        if callable(obj) and getattr(obj, "_is_fixture", False):
            found[name] = obj
    return found


def _resolve(name: str, fixtures: dict[str, callable], cache: dict, cleanup: list):
    if name in cache:
        return cache[name]
    if name == "tmp_path":
        path = Path(tempfile.mkdtemp(prefix="usend-case-"))
        cleanup.append(lambda: shutil.rmtree(path, ignore_errors=True))
        cache[name] = path
        return path
    if name == "monkeypatch":
        mp = MonkeyPatch()
        cleanup.append(mp.undo)
        cache[name] = mp
        return mp
    func = fixtures.get(name)
    if func is None:
        raise KeyError(f"unknown fixture {name!r}")
    kwargs = {}
    for param in inspect.signature(func).parameters:
        kwargs[param] = _resolve(param, fixtures, cache, cleanup)
    if inspect.isgeneratorfunction(func):
        gen = func(**kwargs)
        value = next(gen)
        cleanup.append(lambda g=gen: _close_gen(g))
        cache[name] = value
        return value
    value = func(**kwargs)
    cache[name] = value
    return value


def _close_gen(gen) -> None:
    try:
        next(gen)
    except StopIteration:
        pass
    except Exception:
        pass


def run_module(path: Path) -> tuple[int, int, list[str]]:
    module = _load_module(path)
    fixtures = _fixtures(module)
    failures: list[str] = []
    passed = 0
    skipped = 0

    # Module-level autouse fixtures are not needed; tests declare what they use.
    for name, func in sorted(vars(module).items()):
        if not name.startswith("test_") or not callable(func):
            continue
        cleanup: list = []
        cache: dict = {}
        try:
            kwargs = {}
            for param in inspect.signature(func).parameters:
                kwargs[param] = _resolve(param, fixtures, cache, cleanup)
            func(**kwargs)
            passed += 1
            print(f"  PASS {path.stem}::{name}")
        except _Skip as exc:
            skipped += 1
            print(f"  SKIP {path.stem}::{name} ({exc})")
        except Exception:
            failures.append(f"{path.stem}::{name}")
            print(f"  FAIL {path.stem}::{name}")
            print("       " + traceback.format_exc().strip().replace("\n", "\n       "))
        finally:
            for undo in reversed(cleanup):
                try:
                    undo()
                except Exception:
                    pass

    return passed, skipped, failures


def main(argv: list[str]) -> int:
    tests_dir = Path(__file__).resolve().parent
    pattern = argv[1] if len(argv) > 1 else ""
    files = sorted(p for p in tests_dir.glob("test_*.py") if pattern in p.name)
    if not files:
        print("No test files matched.")
        return 2

    total_pass = total_skip = 0
    all_failures: list[str] = []
    for path in files:
        print(f"\n{path.name}")
        passed, skipped, failures = run_module(path)
        total_pass += passed
        total_skip += skipped
        all_failures.extend(failures)

    print()
    print(f"{total_pass} passed, {total_skip} skipped, {len(all_failures)} failed")
    if all_failures:
        for name in all_failures:
            print(f"  failed: {name}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

"""Dispatch safety: argument handling, custom commands, and no shell execution.

The central guarantee under test is that a filename can never become shell
syntax — no ``$(...)``, no backticks, no ``;``, no option injection.
"""

from __future__ import annotations

import os
import subprocess

try:
    import pytest  # noqa: F401
    from pytest import fixture, mark, raises
except ImportError:
    from run_tests import fixture, mark, raises  # bundled runner

from usend import dispatch, paths, util
from usend.destinations import custom
from usend.destinations.base import Destination, KIND_COMMAND, KIND_FOLDER, KIND_SCRIPT

HOSTILE_NAMES = [
    "normal.txt",
    "with space.txt",
    "quote'single.txt",
    'quote"double.txt',
    "semi;colon.txt",
    "dollar$(id).txt",
    "backtick`id`.txt",
    "newline\nname.txt",
    "unicode-日本語-🚀.txt",
    "dash-starting-arg.txt",
    "amp&amp;and.txt",
    "pipe|and>redirect.txt",
]


@fixture
def hostile_files(tmp_path):
    made = []
    for name in HOSTILE_NAMES:
        path = tmp_path / name
        path.write_text("payload", encoding="utf-8")
        made.append(str(path))
    return made


def test_normalise_preserves_hostile_names(hostile_files):
    result = dispatch.normalise_files(hostile_files)
    assert len(result) == len(hostile_files)
    for original, normalised in zip(hostile_files, result):
        assert os.path.basename(normalised) == os.path.basename(original)


def test_normalise_deduplicates(tmp_path):
    path = tmp_path / "a.txt"
    path.write_text("x")
    result = dispatch.normalise_files([str(path), str(path), str(path)])
    assert len(result) == 1


def test_normalise_makes_absolute(tmp_path, monkeypatch):
    path = tmp_path / "a.txt"
    path.write_text("x")
    monkeypatch.setenv("HOME", str(tmp_path))
    result = dispatch.normalise_files(["a.txt"])
    assert os.path.isabs(result[0])


def test_expand_command_keeps_files_as_separate_argv(hostile_files):
    argv = custom.expand_command("myprog {files}", hostile_files)
    assert argv[0] == "myprog"
    assert argv[1:] == hostile_files
    # Nothing was joined into one shell string.
    assert len(argv) == len(hostile_files) + 1


def test_expand_command_single_placeholder(hostile_files):
    first = hostile_files[0]
    argv = custom.expand_command("prog --file {file}", hostile_files)
    assert argv == ["prog", "--file", first]


def test_expand_command_dir_and_name(hostile_files):
    first = hostile_files[0]
    argv = custom.expand_command("prog {dir} {name}", hostile_files)
    assert argv[1] == os.path.dirname(first)
    assert argv[2] == os.path.basename(first)


def test_expand_command_does_not_split_inside_token(hostile_files):
    """'{files}' embedded in a flag must not expand to many arguments."""
    argv = custom.expand_command("prog --out={files}", hostile_files)
    assert len(argv) == 2
    assert argv[1].startswith("--out=")


def test_shell_metacharacters_are_not_interpreted(hostile_files, tmp_path):
    """A crafted filename must not execute anything when used as argv."""
    canary = tmp_path / "pwned"
    malicious = tmp_path / ("$(touch " + canary.name + ").txt")
    malicious.write_text("x", encoding="utf-8")
    argv = custom.expand_command("echo {files}", [str(malicious)])
    # Run without a shell, exactly as the dispatcher does.
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=10, cwd=tmp_path)
    assert not canary.exists(), "shell metacharacters were interpreted"
    assert str(malicious) in proc.stdout


def test_backtick_is_not_executed(tmp_path):
    canary = tmp_path / "backtick-pwned"
    evil = tmp_path / ("`touch " + canary.name + "`.txt")
    evil.write_text("x", encoding="utf-8")
    argv = custom.expand_command("echo {files}", [str(evil)])
    subprocess.run(argv, capture_output=True, text=True, timeout=10, cwd=tmp_path)
    assert not canary.exists()


def test_validate_rejects_command_without_placeholder():
    ok, message = custom.validate({"name": "X", "kind": KIND_COMMAND, "command": "echo hi"})
    assert not ok
    assert "{files}" in message


def test_validate_rejects_missing_folder():
    ok, message = custom.validate({"name": "X", "kind": KIND_FOLDER, "path": "/nope/nowhere"})
    assert not ok


def test_validate_rejects_non_executable_script(tmp_path):
    script = tmp_path / "s.sh"
    script.write_text("#!/bin/sh\n")
    ok, _message = custom.validate({"name": "X", "kind": KIND_SCRIPT, "path": str(script)})
    assert not ok, "a non-executable script must be rejected"
    script.chmod(0o755)
    ok2, _ = custom.validate({"name": "X", "kind": KIND_SCRIPT, "path": str(script)})
    assert ok2


def test_validate_rejects_unknown_executable():
    ok, message = custom.validate(
        {"name": "X", "kind": KIND_COMMAND, "command": "definitely-not-a-real-binary {files}"}
    )
    assert not ok


def test_validate_accepts_real_command():
    ok, message = custom.validate({"name": "X", "kind": KIND_COMMAND, "command": "cp {files} /tmp/"})
    assert ok, message


def test_script_runs_without_shell(tmp_path):
    script = tmp_path / "recorder.sh"
    marker = tmp_path / "args.txt"
    script.write_text(f'#!/bin/sh\nfor a in "$@"; do echo "$a" >> "{marker}"; done\n')
    script.chmod(0o755)
    weird = tmp_path / "a b$(id)'c.txt"
    weird.write_text("x")
    ok, message = custom.run_script({"path": str(script)}, [str(weird)])
    assert ok, message
    import time

    for _ in range(60):
        if marker.exists() and marker.read_text().strip():
            break
        time.sleep(0.05)
    assert marker.exists()
    assert str(weird) in marker.read_text(), "the path was mangled by shell handling"


def test_dispatch_unknown_kind_is_explained():
    dest = Destination(id="x", kind="banana", name="Banana")
    outcome = dispatch.dispatch(dest, ["/tmp"])
    assert not outcome.ok
    assert "Unsupported" in outcome.message


def test_dispatch_empty_selection():
    dest = Destination(id="x", kind=KIND_FOLDER, name="F", target="/tmp")
    outcome = dispatch.dispatch(dest, [])
    assert not outcome.ok
    assert "No files" in outcome.message


def test_build_exec_argv_tokens():
    argv = dispatch._build_exec_argv("app %F --flag", ["/a.txt", "/b.txt"])
    assert argv == ["app", "/a.txt", "/b.txt", "--flag"]


def test_build_exec_argv_single_token():
    argv = dispatch._build_exec_argv("app %f", ["/a.txt", "/b.txt"])
    assert argv == ["app", "/a.txt"]


def test_build_exec_argv_rejects_shell_wrapper():
    assert dispatch._build_exec_argv("sh -c something", ["/a.txt"]) is None


def test_build_exec_argv_strips_field_codes():
    argv = dispatch._build_exec_argv("app %i %c %k %F", ["/a.txt"])
    assert argv == ["app", "/a.txt"]

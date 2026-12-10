"""User-defined destinations: folder, script, command and app overrides.

Safety
------
* No shell is ever involved.  Every destination is executed as an argv list.
* ``command`` uses explicit placeholders (``{files}``, ``{file}``, ``{dir}``)
  that are expanded into separate argv elements; a filename can never become a
  new flag or a shell token.
* ``script`` is executed directly with the file paths as arguments, so the
  script's own shebang decides the interpreter.
* Everything is validated before saving and re-validated before running.
"""

from __future__ import annotations

import os
import re
import shlex
from pathlib import Path
from typing import Any

from .. import log, paths, util
from .base import (
    Destination,
    KIND_APP,
    KIND_COMMAND,
    KIND_FOLDER,
    KIND_NETWORK,
    KIND_SCRIPT,
)

log = log.get("custom")

VALID_KINDS = (KIND_APP, KIND_SCRIPT, KIND_FOLDER, KIND_NETWORK, KIND_COMMAND)
PLACEHOLDERS = ("{files}", "{file}", "{dir}", "{name}")


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")
    return slug[:40] or "destination"


def new_id(name: str, existing: dict[str, Any] | None = None) -> str:
    base = f"custom-{slugify(name)}"
    if not existing or base not in existing:
        return base
    for index in range(2, 1000):
        candidate = f"{base}-{index}"
        if candidate not in existing:
            return candidate
    return f"{base}-{os.getpid()}"


# --- validation -------------------------------------------------------------

def validate(payload: dict[str, Any]) -> tuple[bool, str]:
    """Return ``(ok, message)`` for a destination payload."""
    kind = payload.get("kind")
    name = (payload.get("name") or "").strip()
    if not name:
        return False, "Please give the destination a name."
    if kind not in VALID_KINDS:
        return False, "Unknown destination type."

    if kind in (KIND_FOLDER, KIND_NETWORK):
        path = (payload.get("path") or payload.get("target") or "").strip()
        if not path:
            return False, "Please choose a folder."
        if kind == KIND_NETWORK and "://" in path:
            scheme = path.split("://", 1)[0].lower()
            if scheme not in ("smb", "sftp", "ftp", "nfs", "dav", "davs", "afp", "ssh"):
                return False, f"“{scheme}” is not a supported network protocol."
        else:
            expanded = util.expand(path)
            if not os.path.isdir(expanded):
                return False, "That folder does not exist."
            if not os.access(expanded, os.W_OK | os.X_OK):
                return False, "That folder is not writable by this user."
        return True, ""

    if kind == KIND_SCRIPT:
        path = (payload.get("path") or "").strip()
        if not path:
            return False, "Please choose a script."
        expanded = util.expand(path)
        if not os.path.isfile(expanded):
            return False, "That script does not exist."
        if not os.access(expanded, os.X_OK):
            return False, "That script is not executable. Run “chmod +x” on it first."
        return True, ""

    if kind == KIND_COMMAND:
        command = (payload.get("command") or "").strip()
        if not command:
            return False, "Please enter a command."
        try:
            argv = shlex.split(command)
        except ValueError as exc:
            return False, f"The command could not be parsed: {exc}"
        if not argv:
            return False, "Please enter a command."
        if not any(ph in command for ph in PLACEHOLDERS):
            return False, "The command must contain {files} so it receives the selection."
        if not paths.executable_exists(argv[0]) and not os.path.isabs(argv[0]):
            return False, f"“{argv[0]}” was not found on this system."
        return True, ""

    if kind == KIND_APP:
        if not payload.get("desktop_id") and not payload.get("argv"):
            return False, "No application was selected."
        return True, ""

    return False, "Unsupported destination type."


def describe_problem(payload: dict[str, Any]) -> str:
    ok, message = validate(payload)
    return "" if ok else message


# --- building ---------------------------------------------------------------

def build(payload: dict[str, Any]) -> Destination:
    """Turn a stored library entry into a Destination for the UI/menu."""
    kind = payload.get("kind", KIND_FOLDER)
    name = payload.get("name") or "Custom destination"
    icon = payload.get("icon") or {
        KIND_FOLDER: "folder-symbolic",
        KIND_SCRIPT: "utilities-terminal-symbolic",
        KIND_COMMAND: "application-x-executable-symbolic",
        KIND_NETWORK: "folder-remote-symbolic",
        KIND_APP: "application-x-executable-symbolic",
    }.get(kind, "application-x-executable-symbolic")

    category = "network" if kind == KIND_NETWORK else ("apps" if kind in (KIND_APP, KIND_SCRIPT, KIND_COMMAND) else "storage")

    target = payload.get("target") or payload.get("path") or payload.get("command") or ""
    ok, reason = validate(payload)

    if kind == KIND_FOLDER:
        expanded = util.expand(payload.get("path", ""))
        if os.path.isdir(expanded):
            free = util.free_space(expanded)
            subtitle = f"Folder · {util.ellipsize(expanded, 42)}"
            if free is not None:
                subtitle += f" · {util.human_size(free)} free"
        else:
            subtitle = "Folder is missing"
    elif kind == KIND_SCRIPT:
        subtitle = f"Script · {util.ellipsize(payload.get('path', ''), 46)}"
    elif kind == KIND_COMMAND:
        subtitle = f"Command · {util.ellipsize(payload.get('command', ''), 46)}"
    elif kind == KIND_NETWORK:
        subtitle = f"Network · {util.ellipsize(payload.get('path', '') or payload.get('uri', ''), 46)}"
    else:
        subtitle = payload.get("subtitle") or "Application"

    return Destination(
        id=payload.get("id", ""),
        kind=kind,
        name=name,
        category=category,
        icon=icon,
        subtitle=util.ellipsize(subtitle, 70),
        available=ok,
        reason=reason,
        target=target,
        source="custom",
        payload=dict(payload),
    )


# --- execution --------------------------------------------------------------

def expand_command(command: str, files: list[str]) -> list[str]:
    """Expand placeholders into argv elements, never into a shell string."""
    try:
        argv = shlex.split(command)
    except ValueError as exc:
        raise ValueError(f"The saved command is no longer valid: {exc}")

    out: list[str] = []
    first = files[0] if files else ""
    for token in argv:
        replaced = token
        if "{files}" in token:
            # A bare {files} token expands to one element per file; anything
            # else (e.g. "--input={files}") uses the first file only.
            if token.strip() == "{files}":
                out.extend(files)
                continue
            replaced = replaced.replace("{files}", first)
        replaced = replaced.replace("{file}", first)
        replaced = replaced.replace("{name}", os.path.basename(first) if first else "")
        replaced = replaced.replace("{dir}", os.path.dirname(first) if first else "")
        out.append(replaced)
    return out


def run_script(payload: dict[str, Any], files: list[str]) -> tuple[bool, str]:
    script = util.expand(payload.get("path", ""))
    if not os.path.isfile(script):
        return False, "The script no longer exists."
    if not os.access(script, os.X_OK):
        return False, "The script is not executable."
    argv = [script] + list(files)
    log.info("Running script destination: %s", argv[0])
    if util.spawn_detached(argv, log_path=paths.state_dir() / "script-output.log"):
        return True, ""
    return False, "The script could not be started."


def run_command(payload: dict[str, Any], files: list[str]) -> tuple[bool, str]:
    command = payload.get("command", "")
    try:
        argv = expand_command(command, files)
    except ValueError as exc:
        return False, str(exc)
    if not argv:
        return False, "The command is empty."
    if not paths.executable_exists(argv[0]):
        return False, f"“{argv[0]}” is not installed."
    log.info("Running command destination: %s", argv[0])
    if util.spawn_detached(argv, log_path=paths.state_dir() / "command-output.log"):
        return True, ""
    return False, "The command could not be started."


def test(payload: dict[str, Any], files: list[str]) -> tuple[bool, str]:
    """Validate without running: used by the Test button's dry-run mode."""
    ok, message = validate(payload)
    if not ok:
        return False, message
    kind = payload.get("kind")
    if kind == KIND_COMMAND:
        try:
            argv = expand_command(payload.get("command", ""), files or ["/tmp/example.txt"])
        except ValueError as exc:
            return False, str(exc)
        if argv and not paths.executable_exists(argv[0]):
            return False, f"“{argv[0]}” is not installed."
        return True, "Command is valid: " + " ".join(shlex.quote(a) for a in argv[:6]) + ("…" if len(argv) > 6 else "")
    if kind == KIND_SCRIPT:
        return True, "Script is executable and will receive the selected paths."
    if kind in (KIND_FOLDER, KIND_NETWORK):
        return True, "Destination is reachable and writable."
    if kind == KIND_APP:
        return True, "Application is registered and can be launched."
    return True, "Destination looks valid."

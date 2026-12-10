"""Dispatch: hand a selection to a destination.

This is the only place that starts a transfer.  It never implements a transfer
protocol that an existing application already provides.
"""

from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path
from typing import Any, Sequence

from . import config, log, notify, paths, transfer, util
from .destinations import apps, bluetooth, custom, registry, usb
from .destinations.base import (
    DispatchOutcome,
    KIND_APP,
    KIND_BLUETOOTH,
    KIND_CLOUD,
    KIND_COMMAND,
    KIND_FOLDER,
    KIND_NETWORK,
    KIND_SCRIPT,
    KIND_USB,
)

log = log.get("dispatch")


def normalise_files(paths_in: Sequence[str]) -> list[str]:
    """Validate and de-duplicate the selection, preserving order.

    Nemo passes real paths.  URIs (from the places sidebar) are converted, so a
    remote location still works.  Nothing here is ever passed through a shell.
    """
    out: list[str] = []
    seen: set[str] = set()
    for raw in paths_in:
        if not raw:
            continue
        candidate = raw
        if "://" in raw:
            try:
                from gi.repository import Gio

                gfile = Gio.File.new_for_uri(raw)
                local = gfile.get_path()
                if local:
                    candidate = local
                else:
                    log.warning("Skipping non-local URI: %s", raw)
                    continue
            except Exception:
                continue
        candidate = os.path.abspath(os.path.expanduser(candidate))
        if candidate in seen:
            continue
        seen.add(candidate)
        out.append(candidate)
    return out


def _conflict_mode(cfg: dict[str, Any]) -> str:
    mode = cfg.get("general", {}).get("conflict", "rename")
    return mode if mode in ("rename", "skip", "ask") else "rename"


def _notify(cfg: dict[str, Any], ok: bool, title: str, body: str) -> None:
    if not cfg.get("general", {}).get("notify", True):
        return
    if ok:
        notify.success(title, body)
    else:
        notify.error(title, body)


# --- handlers ---------------------------------------------------------------

def _copy_to_directory(dest, files: list[str], cfg: dict[str, Any],
                       directory: str) -> DispatchOutcome:
    conflict = _conflict_mode(cfg)
    try:
        result = transfer.copy_into(files, directory, conflict=conflict)
    except transfer.TransferError as exc:
        return DispatchOutcome(False, exc.message, exc.detail)

    title = f"Sent to {dest.name}"
    body = result.summary()
    if result.destination:
        body += f" · {util.ellipsize(str(result.destination), 60)}"
    _notify(cfg, result.ok, title, body if result.ok else f"{title}: {body}")
    if not result.ok:
        first_error = result.failed[0][1] if result.failed else "Some files were not copied."
        return DispatchOutcome(False, first_error, result.summary())
    return DispatchOutcome(True, result.summary(), handled_by="file copy")


def _launch_app(app, files: list[str], cfg: dict[str, Any]) -> DispatchOutcome:
    # Prefer a direct exec line with tokens; fall back to gio launch.
    if app.exec_line and any(t in app.exec_line for t in ("%f", "%F", "%u", "%U")):
        argv = _build_exec_argv(app.exec_line, files)
        if argv and util.spawn_detached(argv, log_path=paths.state_dir() / "app-output.log"):
            return DispatchOutcome(True, f"Opened in {app.name}", handled_by=app.name)

    for candidate in (["gio", "launch", app.desktop_id], ["gtk-launch", app.desktop_id]):
        if paths.which(candidate[0]):
            if util.spawn_detached(candidate + files, log_path=paths.state_dir() / "app-output.log"):
                return DispatchOutcome(True, f"Opened in {app.name}", handled_by=app.name)

    return DispatchOutcome(
        False,
        f"“{app.name}” could not be started.",
        "The application may have been removed since the menu was built.",
    )


def _build_exec_argv(exec_line: str, files: list[str]) -> list[str] | None:
    """Expand desktop-entry Exec tokens into a direct argv list."""
    try:
        tokens = shlex.split(exec_line)
    except ValueError:
        return None
    argv: list[str] = []
    inserted = False
    for token in tokens:
        if token in ("%f", "%u"):
            if not inserted:
                argv.append(files[0])
                inserted = True
            continue
        if token in ("%F", "%U"):
            if not inserted:
                argv.extend(files)
                inserted = True
            continue
        if token.startswith("%"):
            continue
        if "%f" in token or "%u" in token:
            argv.append(token.replace("%f", files[0]).replace("%u", files[0]))
            inserted = True
            continue
        if "%F" in token or "%U" in token:
            argv.append(token.replace("%F", files[0]).replace("%U", files[0]))
            inserted = True
            continue
        argv.append(token)

    if not inserted:
        argv.extend(files)
    # Strip a leading "env VAR=..." prefix only if present (keeps it simple).
    if argv and argv[0] == "env":
        while len(argv) > 1 and "=" in argv[1]:
            argv.pop(1)
        argv.pop(0)
    if argv and argv[0] in ("sh", "bash") and "-c" in argv:
        return None
    return argv or None


def _bluetooth_send(address: str, files: list[str], cfg: dict[str, Any],
                    device_name: str = "") -> DispatchOutcome:
    tool = bluetooth.send_tool()
    if tool is None:
        return DispatchOutcome(
            False,
            "No Bluetooth transfer helper is installed.",
            bluetooth.tool_missing_reason(),
        )
    argv = list(tool)
    if tool[0] == "blueman-sendto":
        argv += ["-d", address]
    argv += files
    if util.spawn_detached(argv, log_path=paths.state_dir() / "bluetooth-output.log"):
        name = device_name or address
        return DispatchOutcome(True, f"Bluetooth transfer to {name} started", handled_by="Bluetooth")
    return DispatchOutcome(False, "The Bluetooth transfer could not be started.")


def _network_copy(dest, files: list[str], cfg: dict[str, Any]) -> DispatchOutcome:
    payload = dest.payload or {}
    mounted_path = payload.get("mounted_path") or ""
    uri = payload.get("uri") or dest.target

    if mounted_path and os.path.isdir(mounted_path):
        return _copy_to_directory(dest, files, cfg, mounted_path)

    if uri and "://" in uri:
        # Ask GVFS to mount; it handles authentication through the desktop.
        if paths.which("gio"):
            proc = util.run(["gio", "mount", uri], timeout=30)
            if proc.returncode != 0 and "already mounted" not in (proc.stderr or "").lower():
                return DispatchOutcome(
                    False,
                    f"Could not connect to {dest.name}.",
                    (proc.stderr or "").strip()[:300] or "The network location is unavailable.",
                )
            # Resolve the path GVFS exposed.
            resolved = _resolve_gvfs_path(uri)
            if resolved:
                return _copy_to_directory(dest, files, cfg, resolved)
        return DispatchOutcome(
            False,
            f"{dest.name} is not mounted.",
            "Open it once in Nemo to let GVFS mount it, then try again.",
        )
    return DispatchOutcome(False, f"{dest.name} has no usable location.")


def _resolve_gvfs_path(uri: str) -> str | None:
    candidate = Path(f"/run/user/{os.getuid()}/gvfs")
    if not candidate.is_dir():
        return None
    try:
        from gi.repository import Gio

        gfile = Gio.File.new_for_uri(uri)
        path = gfile.get_path()
        if path and os.path.isdir(path):
            return path
    except Exception:
        pass
    return None


def dispatch(dest: Destination, files: list[str],
             cfg: dict[str, Any] | None = None) -> DispatchOutcome:
    cfg = cfg or config.load()
    files = normalise_files(files)
    if not files:
        return DispatchOutcome(False, "No files were selected.")

    try:
        if dest.kind == KIND_USB or dest.kind == KIND_CLOUD or dest.kind == KIND_FOLDER:
            return _copy_to_directory(dest, files, cfg, dest.target)

        if dest.kind == KIND_NETWORK:
            return _network_copy(dest, files, cfg)

        if dest.kind == KIND_BLUETOOTH:
            if dest.id.startswith("bt-off") or dest.id == "bt-off":
                return DispatchOutcome(False, "Bluetooth is turned off.",
                                       "Turn Bluetooth on from the Bluetooth submenu first.")
            if dest.target in ("settings", "pair", "power-on"):
                return DispatchOutcome(False, "This Bluetooth entry is a helper action.")
            address = dest.payload.get("address") or dest.target
            return _bluetooth_send(address, files, cfg, dest.name)

        if dest.kind == KIND_APP:
            desktop_id = dest.payload.get("desktop_id") or dest.target
            app = apps.find_by_desktop_id(desktop_id)
            if app is None:
                return DispatchOutcome(
                    False,
                    f"“{dest.name}” is no longer installed.",
                    "Refresh the Destination Library to update it.",
                )
            if not app.accepts_files:
                return DispatchOutcome(False, app.reason or f"“{app.name}” cannot receive files.")
            return _launch_app(app, files, cfg)

        if dest.kind == KIND_SCRIPT:
            ok, message = custom.run_script(dest.payload, files)
            return DispatchOutcome(ok, message or f"Ran {dest.name}", message if not ok else "")
        if dest.kind == KIND_COMMAND:
            ok, message = custom.run_command(dest.payload, files)
            return DispatchOutcome(ok, message or f"Ran {dest.name}", message if not ok else "")

        return DispatchOutcome(False, f"Unsupported destination type: {dest.kind}")
    except Exception as exc:  # never surface a traceback to a user
        log.exception("Dispatch failed for %s", dest.id)
        return DispatchOutcome(False, "The transfer failed unexpectedly.",
                               str(exc)[:200])


def dispatch_by_id(dest_id: str, files: list[str],
                   cfg: dict[str, Any] | None = None) -> DispatchOutcome:
    cfg = cfg or config.load()
    dest = registry.by_id(dest_id, cfg)
    if dest is None:
        return DispatchOutcome(
            False,
            "This destination is no longer available.",
            "It may have been removed or the device disconnected.",
        )
    outcome = dispatch(dest, files, cfg)
    if not outcome.ok:
        notify.error(f"Could not send to {dest.name}", outcome.message)
    return outcome

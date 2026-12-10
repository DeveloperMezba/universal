"""Installation and environment checks (``usend doctor``).

Every check returns a dict so the same data can be printed for humans, shown in
the GUI, or consumed by tests.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from .. import config, menugen, paths, util


def _check(name: str, ok: bool, detail: str, *, required: bool = True,
           hint: str = "") -> dict:
    return {
        "name": name,
        "ok": bool(ok),
        "required": required,
        "detail": detail,
        "hint": hint,
    }


def run_checks() -> dict:
    checks: list[dict] = []

    checks.append(_check(
        "Nemo installed",
        bool(paths.which("nemo")),
        _nemo_version(),
        hint="Install Nemo: sudo apt install nemo",
    ))

    checks.append(_check(
        "Nemo action support",
        _nemo_supports_tree(),
        "actions-tree.json submenu support",
        required=False,
        hint="Nemo 5.6+ supports nested submenus. On older versions the menu is flat.",
    ))

    actions_dir = paths.nemo_user_actions_dir()
    checks.append(_check(
        "User action directory",
        actions_dir.is_dir() and os.access(actions_dir, os.W_OK),
        str(actions_dir),
        hint="Nemo creates this automatically; run usend install if it is missing.",
    ))

    tree = paths.nemo_tree_file()
    tree_ok = tree.exists()
    tree_detail = str(tree)
    tree_hint = "Run: usend menu sync"
    if tree_ok:
        data = util.read_json(tree, None)
        if not isinstance(data, dict) or "toplevel" not in data:
            tree_ok = False
            tree_detail += " (invalid JSON)"
            tree_hint = "Run: usend menu sync --force"
    checks.append(_check("Menu tree file", tree_ok, tree_detail, required=False, hint=tree_hint))

    generated = _generated_actions()
    checks.append(_check(
        "Generated menu entries",
        len(generated) > 0,
        f"{len(generated)} action file(s)",
        required=False,
        hint="Run: usend menu sync",
    ))

    cfg_path = paths.config_file()
    cfg = config.load()
    checks.append(_check(
        "Configuration",
        cfg_path.exists() or True,
        f"version {cfg.get('version')} · {len(config.library(cfg))} custom destination(s)",
        required=False,
        hint=f"Expected at: {cfg_path}",
    ))

    quick = cfg.get("quick_access", [])
    checks.append(_check(
        "Quick Access configured",
        bool(quick),
        f"{len(quick)} entr{'y' if len(quick) == 1 else 'ies'}",
        required=False,
        hint="Add destinations in Settings → Quick Access.",
    ))

    checks.append(_check(
        "Python GI bindings",
        _gi_available(),
        "PyGObject available",
        hint="Install: sudo apt install python3-gi",
    ))

    checks.append(_check(
        "GTK 3 for the interface",
        _gtk_available(),
        _gtk_version(),
        hint="Install: sudo apt install gir1.2-gtk-3.0",
    ))

    notify_ok = bool(paths.which("notify-send")) or _gi_available()
    checks.append(_check(
        "Desktop notifications",
        notify_ok,
        "libnotify or notify-send",
        required=False,
        hint="Install: sudo apt install libnotify-bin",
    ))

    lsblk = bool(paths.which("lsblk"))
    checks.append(_check(
        "Storage detection (lsblk)",
        lsblk,
        lsblk and (util.run_ok(["lsblk", "--version"], timeout=4) or "").strip(),
        hint="Install: sudo apt install util-linux",
    ))

    bt_state = _bluetooth_summary()
    checks.append(_check(
        "Bluetooth stack",
        bt_state[0],
        bt_state[1],
        required=False,
        hint="Install: sudo apt install bluez",
    ))

    bt_tool = _bluetooth_tool()
    checks.append(_check(
        "Bluetooth transfer helper",
        bool(bt_tool),
        bt_tool or "not installed",
        required=False,
        hint="Install Blueman: sudo apt install blueman",
    ))

    gio = bool(paths.which("gio"))
    checks.append(_check(
        "GIO virtual filesystem",
        gio,
        "for network and cloud locations",
        required=False,
        hint="Install: sudo apt install libglib2.0-bin",
    ))

    desktop_count = len(list(_desktop_files()))
    checks.append(_check(
        "Desktop applications",
        desktop_count > 0,
        f"{desktop_count} .desktop entries visible",
        required=False,
    ))

    required_failed = [c for c in checks if c["required"] and not c["ok"]]
    return {
        "ok": not required_failed,
        "checks": checks,
        "version": __import__("usend").__version__,
    }


def _nemo_version() -> str:
    out = util.run_ok(["nemo", "--version"], timeout=5) or ""
    return out.strip() or "installed"


def _nemo_supports_tree() -> bool:
    """Detect submenu support by inspecting the binary for the layout feature."""
    try:
        with open(shutil.which("nemo") or "", "rb") as fh:
            data = fh.read()
        return b"actions-tree.json" in data or b"Layout submenu is missing" in data
    except OSError:
        return False


def _generated_actions() -> list[Path]:
    out: list[Path] = []
    try:
        for entry in paths.nemo_user_actions_dir().iterdir():
            if entry.name.startswith(menugen.ACTION_PREFIX) and entry.suffix == ".nemo_action":
                out.append(entry)
    except OSError:
        pass
    return out


def _gi_available() -> bool:
    try:
        import gi  # noqa: F401

        return True
    except Exception:
        return False


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk  # noqa: F401

        return True
    except Exception:
        return False


def _gtk_version() -> str:
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk

        return f"{Gtk.get_major_version()}.{Gtk.get_minor_version()}.{Gtk.get_micro_version()}"
    except Exception:
        return "unavailable"


def _bluetooth_summary() -> tuple[bool, str]:
    if not shutil.which("bluetoothctl"):
        return False, "bluetoothctl not found"
    try:
        from ..destinations import bluetooth

        state = bluetooth.get_state(refresh=True)
        return state.state != bluetooth.STATE_UNAVAILABLE, f"adapter state: {state.state}"
    except Exception:
        return False, "could not query BlueZ"


def _bluetooth_tool() -> str:
    for name in ("blueman-sendto", "bluetooth-sendto"):
        found = shutil.which(name)
        if found:
            return found
    return ""


def _desktop_files():
    for directory in paths.application_dirs():
        try:
            for entry in directory.iterdir():
                if entry.suffix == ".desktop":
                    yield entry
        except OSError:
            continue


def print_report(report: dict) -> None:
    width = max(len(c["name"]) for c in report["checks"]) + 2
    for check in report["checks"]:
        if check["ok"]:
            mark = "OK  "
        elif check["required"]:
            mark = "FAIL"
        else:
            mark = "WARN"
        print(f"[{mark}] {check['name']:<{width}} {check['detail']}")
        if not check["ok"] and check["hint"]:
            print(f"         → {check['hint']}")
    print()
    if report["ok"]:
        print("Universal Send is ready to use. Right-click a file in Nemo → Send to.")
    else:
        print("Some required checks failed. Fix the items marked FAIL above.")

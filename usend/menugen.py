"""Generate Nemo menu files (``.nemo_action`` + ``actions-tree.json``).

Hard-won constraints (verified against Nemo 6.4.5 source and by experiment):

1. Every entry that can appear in the tree needs its **own** action file.  Nemo
   keys actions by file basename; adding the same action twice to the action
   group triggers ``Refusing to add non-unique action`` and, in 6.4.5, a
   ``double free`` abort.  So ``usend-<slug>-<hash>.nemo_action`` is written per
   entry, and no uuid is repeated inside the tree.

2. Labels are escaped for GTK markup semantics by Nemo, but ``_`` would be read
   as a mnemonic, so underscores in dynamic labels are escaped by Nemo itself
   for labels.  We keep labels free of ``_`` to stay predictable.

3. Paths are passed with ``Quote=single``.  Nemo implements that as POSIX
   ``'``-escaping (``'`` -> ``'\''``), which is safe for ``$()``, backticks,
   spaces, quotes and Unicode.  ``Quote=double`` is *not* safe and is never used.

4. The tree file is replaced atomically.  Nemo monitors the directory and reloads
   without a restart.
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import re
import shlex
from pathlib import Path
from typing import Any

from . import config, log, paths, util
from .destinations import registry
from .destinations.base import (
    KIND_APP,
    KIND_BLUETOOTH,
    KIND_CLOUD,
    KIND_COMMAND,
    KIND_FOLDER,
    KIND_NETWORK,
    KIND_SCRIPT,
    KIND_USB,
    Destination,
)

log = log.get("menugen")

ACTION_PREFIX = "usend-"
TREE_ROOT_UUID = "usend-sendto"
MAX_LABEL = 64
CONDITION_SCRIPT = "usend-condition"


def _python() -> str:
    return paths.python_executable()


def _cli_argv(*args: str) -> list[str]:
    """Argv that runs the CLI, working both from the repo and when installed."""
    root = paths.program_root()
    entry = root / "bin" / "usend"
    if entry.exists():
        return [str(entry), *args]
    return [_python(), "-m", "usend", *args]


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")
    return (slug or "item")[:40]


def _unique_uuid(dest: Destination, index: int) -> str:
    digest = hashlib.sha1(f"{dest.id}|{dest.target}|{index}".encode("utf-8")).hexdigest()[:10]
    return f"{ACTION_PREFIX}{_slug(dest.name)}-{digest}"


def _clean_label(text: str) -> str:
    text = " ".join(str(text).split())
    if not text:
        return "Untitled"
    if len(text) > MAX_LABEL:
        text = text[: MAX_LABEL - 1].rstrip() + "…"
    # Nemo treats '_' in labels as a mnemonic marker.
    return text.replace("_", "__")


def _exec_line(*args: str) -> str:
    return " ".join(shlex.quote(a) for a in _cli_argv(*args))


def _action_body(
    dest: Destination,
    uuid: str,
    *,
    label: str,
    icon: str,
    exec_args: list[str],
    selection: str = "notnone",
    condition: bool = False,
) -> str:
    lines = [
        "[Nemo Action]",
        f"Name={label}",
        f"Comment={_clean_label(dest.subtitle or dest.name)}",
        f"Exec={_exec_line(*exec_args)}",
        f"Icon-Name={icon}",
        f"Selection={selection}",
        "Extensions=any;",
        "Quote=single",
        "Active=true",
    ]
    if condition:
        # Nemo evaluates this synchronously at menu-build time. The helper is a
        # small shell script that only compares a device fingerprint, so it
        # cannot stall the right-click menu.
        lines.append(f"Conditions=exec <{CONDITION_SCRIPT}>")
    return "\n".join(lines) + "\n"


def _write_action(path: Path, body: str) -> None:
    util.atomic_write_text(path, body, mode=0o644)


# --- tree -------------------------------------------------------------------

def _action_item(uuid: str, label: str | None = None, icon: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"uuid": f"{uuid}.nemo_action", "type": "action"}
    if label:
        item["user-label"] = label
    if icon:
        item["user-icon"] = icon
    return item


def _submenu(uuid: str, label: str, icon: str, children: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "uuid": uuid,
        "type": "submenu",
        "user-label": label,
        "user-icon": icon,
        "children": children,
    }


def build_menu(cfg: dict[str, Any] | None = None, *, refresh: bool = False) -> dict[str, Any]:
    """Compute the menu model without touching disk."""
    cfg = cfg or config.load()
    general = cfg.get("general", {})
    hidden = set(cfg.get("hidden", []))
    limit = int(general.get("quick_limit", 0) or 0)

    finalize: list[dict[str, Any]] = []
    writes: dict[str, str] = {}
    counter = 0

    def register(dest: Destination, label: str | None = None, icon: str | None = None,
                 args: list[str] | None = None, selection: str = "notnone",
                 condition: bool = False) -> dict[str, Any]:
        nonlocal counter
        counter += 1
        uuid = _unique_uuid(dest, counter)
        path = paths.nemo_user_actions_dir() / f"{uuid}.nemo_action"
        body = _action_body(
            dest, uuid,
            label=_clean_label(label or dest.name),
            icon=icon or dest.icon,
            exec_args=args or ["dispatch", "--id", dest.id],
            selection=selection,
            condition=condition,
        )
        writes[path.name] = body
        return _action_item(uuid, label, icon)

    known = {d.id: d for d in registry.discover_all(cfg, refresh=refresh)}

    quick = registry.quick_access_view(cfg, refresh=False)
    if limit:
        quick = quick[:limit]

    has_more = False

    for index, dest in enumerate(quick):
        if dest.id == config.VIRTUAL_USB and general.get("usb_submenu", True):
            children = _usb_children(cfg, register)
            if children:
                finalize.append(
                    _submenu("usend-sub-usb", "USB", "drive-removable-media-symbolic", children)
                )
            continue
        if dest.id == config.VIRTUAL_BLUETOOTH and general.get("bluetooth_submenu", True):
            children = _bluetooth_children(cfg, register)
            if children:
                finalize.append(
                    _submenu("usend-sub-bluetooth", "Bluetooth", "bluetooth-active-symbolic", children)
                )
            continue
        if dest.id == config.VIRTUAL_MORE:
            if general.get("show_more", True):
                finalize.append(
                    register(
                        dest,
                        label="More Destinations…",
                        icon="view-app-grid-symbolic",
                        args=["hub"],
                        condition=True,
                    )
                )
                has_more = True
            continue
        # Real destination
        finalize.append(register(dest))

    if not finalize:
        return {"toplevel": []}

    if general.get("show_more", True) and not has_more:
        more = registry.virtual_more()
        finalize.append({"uuid": "usend-sep-final", "type": "separator"})
        finalize.append(
            register(more, label="More Destinations…", icon="view-app-grid-symbolic",
                     args=["hub"], condition=True)
        )

    # A separator before the trailing "More Destinations…" entry reads better.
    if has_more and len(finalize) > 1:
        finalize.insert(len(finalize) - 1, {"uuid": "usend-sep-more", "type": "separator"})

    root = _submenu(
        TREE_ROOT_UUID,
        _clean_label(general.get("menu_label", "Send to")),
        general.get("menu_icon", "document-send-symbolic"),
        finalize,
    )
    return {"toplevel": [root], "_writes": writes}


def _usb_children(cfg: dict[str, Any], register) -> list[dict[str, Any]]:
    """Submenu contents for USB: each mounted storage device, or a hint."""
    from .destinations import usb

    children: list[dict[str, Any]] = []
    devices = usb.destinations()
    for dest in devices:
        free = dest.payload.get("mountpoint")
        label = dest.name
        if dest.subtitle:
            label = dest.name
        children.append(
            register(
                dest,
                label=label,
                icon=dest.icon,
                args=["dispatch", "--id", dest.id, "--kind", KIND_USB],
            )
        )
    if not children:
        hint = Destination(
            id="usb-empty",
            kind=KIND_USB,
            name="No storage devices found",
            category="storage",
            icon="drive-removable-media-symbolic",
            subtitle="Connect a USB drive or SD card",
            available=False,
        )
        children.append(
            register(hint, label="No storage devices found", args=["notify", "--id", "usb-empty"], selection="any")
        )
    return children


def _bluetooth_children(cfg: dict[str, Any], register) -> list[dict[str, Any]]:
    from .destinations import bluetooth

    children: list[dict[str, Any]] = []
    state = bluetooth.get_state()
    tool = bluetooth.send_tool()

    if state.state == bluetooth.STATE_DISABLED:
        dest = bluetooth.status_destination(state)
        children.append(
            register(
                dest,
                label="Turn Bluetooth On",
                icon="bluetooth-disabled-symbolic",
                args=["bluetooth", "power-on"],
            )
        )
        children.append(
            register(
                Destination(id="bt-settings", kind=KIND_BLUETOOTH, name="Bluetooth Settings",
                            icon="preferences-system-symbolic", category="network"),
                label="Bluetooth Settings",
                args=["bluetooth", "settings"],
            )
        )
        return children

    if state.state == bluetooth.STATE_UNAVAILABLE:
        dest = bluetooth.status_destination(state)
        children.append(
            register(
                dest,
                label="Bluetooth is not available",
                icon="bluetooth-disabled-symbolic",
                args=["notify", "--bluetooth-unavailable"],
            )
        )
        return children

    if state.state == bluetooth.STATE_CONNECTED:
        for device in state.connected_devices:
            if device.can_receive:
                dest = next(
                    (d for d in bluetooth.destinations(state) if d.target == device.address),
                    None,
                )
                if dest is not None:
                    children.append(
                        register(
                            dest,
                            label=device.name,
                            icon="bluetooth-active-symbolic",
                            args=["bluetooth", "send", "--address", device.address],
                        )
                    )
            else:
                children.append(
                    register(
                        Destination(
                            id=f"bt-norecv-{device.address}",
                            kind=KIND_BLUETOOTH,
                            name=device.name,
                            icon="bluetooth-active-symbolic",
                            category="network",
                            subtitle="This device cannot receive files",
                            available=False,
                        ),
                        label=device.name,
                        args=["bluetooth", "no-service", "--name", device.name],
                    )
                )

    if tool is None:
        children.append(
            register(
                Destination(id="bt-missing-tool", kind=KIND_BLUETOOTH, name="Install Bluetooth transfer helper",
                            icon="dialog-warning-symbolic", category="network",
                            subtitle="Blueman provides the OBEX client"),
                label="Bluetooth transfer helper missing…",
                args=["bluetooth", "missing-tool"],
            )
        )
        return children

    if children:
        children.append({"uuid": "usend-sep-bt", "type": "separator"})
    children.append(
        register(
            Destination(id="bt-pair", kind=KIND_BLUETOOTH, name="Pair New Device",
                        icon="bluetooth-active-symbolic", category="network"),
            label="Pair New Device",
            args=["bluetooth", "pair"],
        )
    )
    return children


# --- writing ----------------------------------------------------------------

def sync(cfg: dict[str, Any] | None = None, *, force: bool = False) -> dict[str, Any]:
    """Regenerate menu files.  Returns a small summary dict.

    Serialised with an exclusive lock: the freshness hook may request a rebuild
    while the GUI is saving settings, and two writers must not interleave.
    """
    cfg = cfg or config.load()

    # The live extension replaces the generated actions; having both would show
    # two "Send to" menus.
    if extension_active():
        remove_all()
        return {"items": 0, "written": 0, "removed": 0, "skipped": True}

    paths.cache_dir().mkdir(parents=True, exist_ok=True)
    lock_path = paths.cache_dir() / "menu.lock"
    lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            # Another sync is already running; it will produce the same result.
            log.debug("Menu sync skipped: another instance holds the lock")
            return {"items": 0, "written": 0, "removed": 0, "skipped": True}
        return _sync_locked(cfg, force=force)
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)


def _sync_locked(cfg: dict[str, Any], *, force: bool) -> dict[str, Any]:
    model = build_menu(cfg)
    writes: dict[str, str] = model.pop("_writes", {})
    tree = {"toplevel": model.get("toplevel", [])}

    actions_dir = paths.nemo_user_actions_dir()
    actions_dir.mkdir(parents=True, exist_ok=True)

    # The Conditions= hook is resolved relative to the actions directory, so the
    # helper must live there. It is a shell script, deliberately: Nemo runs it
    # synchronously while building the menu.
    _install_condition_helper(actions_dir)

    written: list[str] = []
    for name, body in writes.items():
        path = actions_dir / name
        if force or not path.exists() or path.read_text(encoding="utf-8", errors="replace") != body:
            _write_action(path, body)
            written.append(name)

    # Remove stale action files that this program owns and no longer uses.
    keep = set(writes)
    removed: list[str] = []
    try:
        for entry in actions_dir.iterdir():
            if not entry.name.startswith(ACTION_PREFIX) or entry.suffix != ".nemo_action":
                continue
            if entry.name in keep:
                continue
            entry.unlink()
            removed.append(entry.name)
    except OSError:
        log.debug("Could not prune stale actions", exc_info=True)

    tree_path = paths.nemo_tree_file()
    tree_path.parent.mkdir(parents=True, exist_ok=True)
    util.atomic_write_json(tree_path, tree)

    # Persist a snapshot for the "doctor" command and for the GUI preview.
    util.atomic_write_json(paths.cache_dir() / "menu.json", {
        "generated": __import__("time").time(),
        "items": _flatten_for_preview(tree, writes),
    })

    summary = {
        "items": len(writes),
        "written": len(written),
        "removed": len(removed),
        "skipped": False,
    }
    log.info("Menu synced: %s", summary)
    return summary


def _install_condition_helper(actions_dir: Path) -> None:
    """Copy the fast freshness hook next to the action files.

    Kept as an exact copy rather than a symlink so that a relocated install
    cannot leave a dangling hook.
    """
    source = paths.program_root() / "bin" / CONDITION_SCRIPT
    if not source.exists():
        return
    target = actions_dir / CONDITION_SCRIPT
    try:
        if target.exists():
            if target.read_bytes() == source.read_bytes():
                return
        target.write_bytes(source.read_bytes())
        target.chmod(0o755)
    except OSError:
        log.debug("Could not install the freshness hook", exc_info=True)


def _flatten_for_preview(tree: dict[str, Any], writes: dict[str, str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def walk(items: list[dict[str, Any]], depth: int = 0) -> None:
        for item in items:
            kind = item.get("type")
            if kind == "submenu":
                out.append({
                    "type": "submenu",
                    "label": item.get("user-label", ""),
                    "depth": depth,
                })
                walk(item.get("children", []), depth + 1)
            elif kind == "separator":
                out.append({"type": "separator", "depth": depth})
            else:
                uuid = item.get("uuid", "").removesuffix(".nemo_action")
                name = item.get("user-label", "")
                if not name:
                    body = writes.get(item.get("uuid", ""), "")
                    match = re.search(r"^Name=(.*)$", body, re.MULTILINE)
                    name = match.group(1) if match else uuid
                out.append({"type": "action", "label": name, "depth": depth})

    walk(tree.get("toplevel", []))
    return out


def menu_fingerprint() -> str:
    """Cheap signature of things that change the menu contents."""
    from .destinations import bluetooth, usb

    try:
        return f"{usb.fingerprint()}#{bluetooth.fingerprint()}"
    except Exception:
        return ""


def needs_refresh(cfg: dict[str, Any] | None = None) -> bool:
    cfg = cfg or config.load()
    stored = util.read_json(paths.cache_dir() / "menu-fingerprint.json", {}) or {}
    current = menu_fingerprint()
    if not current:
        return True
    if stored.get("fingerprint") != current:
        return True
    quick = stored.get("quick")
    if quick != cfg.get("quick_access", []):
        return True
    return False


def remember_fingerprint(cfg: dict[str, Any]) -> None:
    util.atomic_write_json(paths.cache_dir() / "menu-fingerprint.json", {
        "fingerprint": menu_fingerprint(),
        "quick": cfg.get("quick_access", []),
    })


def sync_if_needed(cfg: dict[str, Any] | None = None) -> bool:
    cfg = cfg or config.load()
    if needs_refresh(cfg):
        sync(cfg, force=True)
        remember_fingerprint(cfg)
        return True
    return False


def remove_all() -> None:
    """Remove every menu file this program created (used on uninstall)."""
    actions_dir = paths.nemo_user_actions_dir()
    try:
        for entry in actions_dir.iterdir():
            if entry.name.startswith(ACTION_PREFIX) and entry.suffix == ".nemo_action":
                entry.unlink()
    except OSError:
        pass
    helper = actions_dir / CONDITION_SCRIPT
    try:
        if helper.exists():
            helper.unlink()
    except OSError:
        pass
    # Take out only our own entry: the file may hold the user's other actions.
    tree_path = paths.nemo_tree_file()
    tree = util.read_json(tree_path)
    if not isinstance(tree, dict):
        return
    items = tree.get("toplevel", [])
    keep = [i for i in items if i.get("uuid") != TREE_ROOT_UUID]
    if len(keep) == len(items):
        return
    try:
        if keep:
            util.atomic_write_json(tree_path, {**tree, "toplevel": keep})
        else:
            tree_path.unlink()
    except OSError:
        pass


def extension_file() -> Path:
    return paths.data_dir().parent / "nemo-python" / "extensions" / "usend_extension.py"


def nemo_python_present() -> bool:
    return any(Path("/usr/lib").glob("*/nemo/extensions-3.0/libnemo-python.so"))


def extension_active() -> bool:
    return extension_file().exists() and nemo_python_present()

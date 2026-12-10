"""Live "Send to" model and actions, shared by the Nemo extension and the Hub."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from . import config, dispatch, notify, util
from .destinations import bluetooth, usb

DATA_FS = {"ext2", "ext3", "ext4", "ntfs", "vfat", "exfat", "btrfs", "xfs", "hfsplus", "udf", "iso9660"}
EFI_PARTTYPE = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"
SYSTEM_LABELS = ("efi", "recovery", "system reserved", "winre")

# key, menu label, words searched for in the desktop id / application name
SHARING_APPS = (
    ("localsend", "LocalSend", ("localsend",)),
    ("whatsapp", "WhatsApp", ("whatsapp", "zapzap", "whatsie", "whatsdesk")),
    ("blip", "Blip", ("blip",)),
)


# --- storage ----------------------------------------------------------------

def _unmounted_from(tree: dict) -> list[dict]:
    """Data partitions that exist but are not mounted."""
    out: list[dict] = []

    def walk(node: dict, parent: dict) -> None:
        tran = (node.get("tran") or parent.get("tran") or "").lower()
        hot = bool(node.get("rm") or node.get("hotplug") or parent.get("rm") or parent.get("hotplug"))
        removable = hot or tran in ("usb", "mmc", "sdio")
        children = node.get("children") or []
        label = (node.get("label") or "").strip()
        size = int(node.get("size") or 0)
        if (
            not children
            and node.get("type") in ("part", "disk")
            and (node.get("fstype") or "").lower() in DATA_FS
            and not node.get("mountpoint")
            and (node.get("parttype") or "").lower() != EFI_PARTTYPE
            and not label.lower().startswith(SYSTEM_LABELS)
            # small hidden partitions on internal disks are not user drives
            and (removable or size >= 1_000_000_000)
        ):
            out.append({
                "device": node.get("path") or f"/dev/{node.get('name')}",
                "name": label or f"{util.human_size(size)} drive ({node.get('name')})",
                "removable": removable,
            })
        for child in children:
            walk(child, {"tran": tran, "rm": node.get("rm"), "hotplug": hot})

    for node in tree.get("blockdevices", []):
        walk(node, {})
    return out


def storage() -> tuple[list[dict], list[dict]]:
    """Return (usb_entries, drive_entries)."""
    entries: list[dict] = []
    for dest in usb.destinations(refresh=True):
        entries.append({
            "action": "copy", "arg": dest.target, "label": dest.name,
            "tip": dest.subtitle, "removable": dest.removable,
        })
    raw = util.run_ok(
        ["lsblk", "-J", "-b", "-o", "NAME,PATH,TYPE,TRAN,FSTYPE,LABEL,MOUNTPOINT,SIZE,RM,HOTPLUG,PARTTYPE"],
        timeout=4,
    )
    try:
        tree = json.loads(raw) if raw else {}
    except ValueError:
        tree = {}
    for item in _unmounted_from(tree):
        entries.append({
            "action": "mount-copy", "arg": item["device"],
            "label": f"{item['name']} (not mounted)",
            "tip": "Mounts the drive, then copies", "removable": item["removable"],
        })
    return ([e for e in entries if e["removable"]],
            [e for e in entries if not e["removable"]])


# --- bluetooth --------------------------------------------------------------

def bluetooth_model() -> dict:
    state = bluetooth.get_state(refresh=True)
    # A phone that does not advertise its services yet is still worth listing
    # when it is connected; blueman-sendto reports a refusal itself.
    connected = [d for d in state.devices if d.connected and (d.can_receive or not d.uuids)]
    # Phones are usually paired but "not connected" until a transfer starts.
    paired = [d for d in state.devices if d.paired and not d.connected and d.can_receive]
    return {
        "state": state.state,
        "connected": [(d.name, d.address) for d in connected],
        "paired": [(d.name, d.address) for d in paired],
        "audio_only": [d.name for d in state.devices
                       if d.connected and d.uuids and not d.can_receive],
    }


# --- actions ----------------------------------------------------------------

def _mount(device: str) -> str | None:
    proc = util.run(["udisksctl", "mount", "-b", device], timeout=120)
    where = util.run_ok(["lsblk", "-n", "-o", "MOUNTPOINT", device], timeout=6) or ""
    mountpoint = where.strip().splitlines()[0] if where.strip() else ""
    if not mountpoint:
        notify.error("Could not mount the drive", (proc.stderr or "").strip()[:200])
    return mountpoint or None


def copy_to_clipboard(files: list[str]) -> bool:
    """Put the files on the clipboard so an app can receive them with Ctrl+V."""
    uris = "".join(Path(f).as_uri() + "\r\n" for f in files)
    try:
        # xclip stays alive to serve the clipboard: do not wait on its pipes.
        proc = subprocess.run(
            ["xclip", "-selection", "clipboard", "-t", "text/uri-list"],
            input=uris.encode(), stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def share_with_app(key: str, desktop_id: str, files: list[str]) -> int:
    from gi.repository import Gio

    app = Gio.DesktopAppInfo.new(desktop_id)
    if app is None:
        notify.error("Application not found", desktop_id)
        return 1
    takes_files = app.supports_files() or app.supports_uris()
    if key != "localsend":
        if copy_to_clipboard(files):
            notify.success(f"{app.get_name()}: files copied",
                           "Choose the chat or device, then press Ctrl+V.")
        else:
            notify.error("Could not copy the files", "Install xclip: sudo apt install xclip")
    # A WhatsApp wrapper treats arguments as links, so never pass it paths.
    send_paths = takes_files and key != "whatsapp"
    gfiles = [Gio.File.new_for_path(f) for f in files] if send_paths else []
    return 0 if app.launch(gfiles, None) else 1


def run(action: str, arg: str, files: list[str]) -> int:
    cfg = config.load()
    files = dispatch.normalise_files(files)
    if action == "pair":
        return 0 if bluetooth.open_pairing() else 1
    if action == "power-on":
        return 0 if bluetooth.power_on() else 1
    if not files:
        notify.error("No files were selected")
        return 1

    if action in ("copy", "mount-copy"):
        directory = arg if action == "copy" else _mount(arg)
        if not directory:
            return 1
        from .destinations.base import Destination, KIND_FOLDER

        dest = Destination(id="drive", kind=KIND_FOLDER,
                           name=os.path.basename(directory) or directory, target=directory)
        outcome = dispatch.dispatch(dest, files, cfg)
    elif action == "bluetooth":
        if any(os.path.isdir(f) for f in files):
            notify.error("Bluetooth cannot send folders", "Compress the folder first.")
            return 1
        outcome = dispatch._bluetooth_send(arg, files, cfg)
    elif action == "app":
        key, _, desktop_id = arg.partition(":")
        return share_with_app(key, desktop_id, files)
    elif action == "dest":
        outcome = dispatch.dispatch_by_id(arg, files, cfg)
        return 0 if outcome.ok else 1
    else:
        return 2
    if not outcome.ok:
        notify.error("Could not send", outcome.message)
    return 0 if outcome.ok else 1

"""Removable and external storage detection.

Source of truth is ``lsblk -J`` (partition tree, ``rm``/``hotplug`` flags,
transport, label, mount point) cross-checked with GIO volumes so that devices
mounted outside udisks (e.g. by hand) are still found.

Rules
-----
* Only filesystems that are actually mounted and writable are offered.
* The root and ``/boot``-style system partitions are never offered.
* A physical drive with several mounted partitions yields one entry per
  partition, each naming its parent device so the relationship is visible.
* Nothing here formats, mounts, or writes to a device node; only the mounted
  directory is used.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from .. import cache, log, paths, util
from .base import Destination, KIND_USB

log = log.get("usb")

CACHE_NAME = "storage"
CACHE_TTL = 20  # seconds: short, because the menu regenerates on open

PSEUDO_FS = {
    "proc", "sysfs", "tmpfs", "devtmpfs", "devpts", "cgroup", "cgroup2",
    "overlay", "squashfs", "ramfs", "autofs", "mqueue", "hugetlbfs",
    "debugfs", "tracefs", "securityfs", "pstore", "bpf", "configfs",
    "fusectl", "efivarfs", "binfmt_misc", "rpc_pipefs", "nsfs", "zfs",
}

# Mount points that must never be offered as a "send to" target.
PROTECTED_PREFIXES = (
    "/", "/boot", "/boot/efi", "/home", "/usr", "/var", "/etc", "/opt",
    "/root", "/srv", "/tmp", "/run", "/snap", "/var/lib",
)


@dataclass
class StorageDevice:
    device: str
    mountpoint: str
    label: str
    size: int | None
    fstype: str
    removable: bool
    transport: str
    model: str
    parent_model: str = ""
    partition: str = ""
    can_eject: bool = False

    @property
    def display_name(self) -> str:
        if self.label:
            return self.label
        if self.parent_model and self.partition:
            return f"{self.parent_model} ({self.partition})"
        if self.model:
            return self.model
        return Path(self.device).name

    @property
    def subtitle(self) -> str:
        bits: list[str] = []
        if self.size:
            free = util.free_space(self.mountpoint)
            if free is not None:
                bits.append(f"{util.human_size(free)} free of {util.human_size(self.size)}")
            else:
                bits.append(util.human_size(self.size))
        bits.append(self.mountpoint)
        return " · ".join(bits)

    def to_dict(self) -> dict:
        return {
            "device": self.device,
            "mountpoint": self.mountpoint,
            "label": self.label,
            "size": self.size,
            "fstype": self.fstype,
            "removable": self.removable,
            "transport": self.transport,
            "model": self.model,
            "parent_model": self.parent_model,
            "partition": self.partition,
            "can_eject": self.can_eject,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "StorageDevice":
        return cls(**data)


def _is_protected(mountpoint: str) -> bool:
    resolved = os.path.realpath(mountpoint)
    if resolved == "/":
        return True
    for prefix in PROTECTED_PREFIXES:
        if prefix == "/":
            continue
        if resolved == prefix or resolved == os.path.realpath(prefix):
            return True
    # Anything directly on the root filesystem that is not under /media,
    # /mnt, /run/media or the user's home is treated as system storage.
    allowed_roots = ("/media/", "/mnt/", "/run/media/")
    home = str(paths.home())
    if resolved.startswith(home + os.sep):
        return True
    if resolved.startswith(allowed_roots):
        return False
    if resolved in ("/boot", "/boot/efi"):
        return True
    return False


def _parse_size(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _walk(node: dict, parent: dict | None = None) -> list[StorageDevice]:
    out: list[StorageDevice] = []
    tran = (node.get("tran") or (parent or {}).get("tran") or "").lower()
    model = (node.get("model") or "").strip()
    parent_model = (parent or {}).get("model") or ""
    rm = bool(node.get("rm")) or bool((parent or {}).get("rm"))
    hotplug = bool(node.get("hotplug")) or bool((parent or {}).get("hotplug"))

    mountpoint = (node.get("mountpoint") or "").strip()
    fstype = (node.get("fstype") or "").strip()
    node_type = node.get("type")

    if mountpoint and node_type in ("part", "disk", "loop", "crypt"):
        if fstype and fstype not in PSEUDO_FS and not _is_protected(mountpoint):
            device = node.get("path") or f"/dev/{node.get('name')}"
            removable = rm or hotplug or tran in ("usb", "mmc", "sdio")
            size = _parse_size(node.get("size")) or (int(node.get("bytes") or 0) if node.get("bytes") else None)
            out.append(
                StorageDevice(
                    device=device,
                    mountpoint=mountpoint,
                    label=(node.get("label") or "").strip(),
                    size=size if size and size > 0 else None,
                    fstype=fstype,
                    removable=removable,
                    transport=tran,
                    model=model,
                    parent_model=parent_model,
                    partition=(node.get("name") or ""),
                    can_eject=rm or hotplug,
                )
            )

    for child in node.get("children") or []:
        out.extend(_walk(child, node))
    return out


def _lsblk_devices() -> list[StorageDevice]:
    raw = util.run_ok(
        [
            "lsblk", "-J", "-b",
            "-o", "NAME,PATH,TYPE,TRAN,FSTYPE,LABEL,MOUNTPOINT,SIZE,MODEL,RM,HOTPLUG",
        ],
        timeout=6,
    )
    if not raw:
        return []
    try:
        payload = json.loads(raw)
    except ValueError:
        return []
    devices: list[StorageDevice] = []
    for node in payload.get("blockdevices", []):
        devices.extend(_walk(node))
    return devices


def _gio_devices() -> list[StorageDevice]:
    """Devices GIO knows about that lsblk may not have reported."""
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio
    except Exception:
        return []

    found: list[StorageDevice] = []
    try:
        monitor = Gio.VolumeMonitor.get()
        for mount in monitor.get_mounts():
            root = mount.get_root()
            if root is None:
                continue
            path = root.get_path()
            if not path or _is_protected(path):
                continue
            try:
                info = root.query_filesystem_info("filesystem::type, filesystem::size, filesystem::free", None)
                fstype = info.get_attribute_string("filesystem::type") or ""
            except Exception:
                fstype = ""
            if fstype in PSEUDO_FS:
                continue
            volume = mount.get_volume()
            label = mount.get_name()
            device = ""
            removable = False
            if volume is not None:
                if not label:
                    label = volume.get_name() or ""
                device = volume.get_identifier("unix-device") or ""
                drive = volume.get_drive()
                if drive is not None:
                    removable = drive.is_removable() or drive.is_media_removable()
            if not device:
                continue
            found.append(
                StorageDevice(
                    device=device,
                    mountpoint=path,
                    label=label or "",
                    size=None,
                    fstype=fstype,
                    removable=removable,
                    transport="",
                    model="",
                    partition=Path(device).name,
                    can_eject=True,
                )
            )
    except Exception:
        log.debug("GIO volume scan failed", exc_info=True)
    return found


def _dedupe(devices: list[StorageDevice]) -> list[StorageDevice]:
    seen: dict[str, StorageDevice] = {}
    for device in devices:
        key = os.path.realpath(device.mountpoint)
        existing = seen.get(key)
        if existing is None:
            seen[key] = device
            continue
        # Merge: prefer the richer record (label, size, model).
        if not existing.label and device.label:
            existing.label = device.label
        if existing.size is None and device.size is not None:
            existing.size = device.size
        if not existing.parent_model and device.parent_model:
            existing.parent_model = device.parent_model
        existing.removable = existing.removable or device.removable
        existing.can_eject = existing.can_eject or device.can_eject
    return sorted(seen.values(), key=lambda d: (not d.removable, d.display_name.casefold()))


def scan() -> list[StorageDevice]:
    devices = _lsblk_devices()
    devices.extend(_gio_devices())
    return _dedupe(devices)


def get_devices(refresh: bool = False) -> list[StorageDevice]:
    if refresh:
        devices = scan()
        cache.put(CACHE_NAME, [d.to_dict() for d in devices])
        return devices
    data = cache.get(CACHE_NAME, CACHE_TTL, lambda: [d.to_dict() for d in scan()])
    return [StorageDevice.from_dict(item) for item in (data or [])]


def destinations(refresh: bool = False) -> list[Destination]:
    out: list[Destination] = []
    for device in get_devices(refresh=refresh):
        if not os.path.isdir(device.mountpoint):
            continue
        if not os.access(device.mountpoint, os.W_OK | os.X_OK):
            continue
        out.append(
            Destination(
                id=f"storage-{device.device.strip('/').replace('/', '-')}",
                kind=KIND_USB,
                name=device.display_name,
                category="storage",
                icon="drive-removable-media-symbolic" if device.removable else "drive-harddisk-symbolic",
                subtitle=device.subtitle,
                available=True,
                target=device.mountpoint,
                removable=device.removable,
                payload=device.to_dict(),
            )
        )
    return out


def fingerprint() -> str:
    """Cheap signature used to decide whether the menu needs regenerating."""
    parts: list[str] = []
    for device in get_devices():
        parts.append(f"{device.device}@{device.mountpoint}")
    return "|".join(sorted(parts))

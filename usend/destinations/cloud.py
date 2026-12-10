"""Cloud-synced folder detection.

Nothing here talks to a cloud API.  A provider is offered only when a local
folder already exists, and the copy is a plain filesystem copy into that folder.
The UI labels this honestly: the folder then syncs by itself, if the provider
client is running.

Google Drive is discovered both as a synced folder and through GNOME Online
Accounts mounts (``/run/user/*/gvfs/google-drive:...``), which is what Cinnamon
uses on Debian.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .. import log, paths, util
from .base import Destination, KIND_CLOUD

log = log.get("cloud")


@dataclass
class CloudFolder:
    provider: str
    path: str
    label: str
    icon: str
    synced: bool = True


# (provider id, display name, icon, candidate paths relative to home)
KNOWN_FOLDERS: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    ("nextcloud", "Nextcloud", "folder-cloud", ("Nextcloud",)),
    ("owncloud", "ownCloud", "folder-cloud", ("ownCloud",)),
    ("dropbox", "Dropbox", "dropbox", ("Dropbox",)),
    ("onedrive", "OneDrive", "folder-cloud", ("OneDrive", "OneDrive - Personal")),
    ("mega", "MEGA", "folder-cloud", ("MEGA",)),
    ("gdrive", "Google Drive", "folder-cloud", ("Google Drive", "GoogleDrive", "My Drive")),
    ("pcloud", "pCloud", "folder-cloud", ("pCloudDrive", "pCloud Drive")),
    ("seafile", "Seafile", "folder-cloud", ("Seafile",)),
    ("insync", "Insync", "folder-cloud", ("Insync",)),
    ("cozy", "Cozy Drive", "folder-cloud", ("Cozy Drive",)),
)


def _home_candidates(relatives: tuple[str, ...]) -> list[Path]:
    home = paths.home()
    out: list[Path] = []
    for rel in relatives:
        candidate = home / rel
        if candidate.is_dir():
            out.append(candidate)
    return out


def _gvfs_mounts() -> list[CloudFolder]:
    """GOA / gvfs mounts, e.g. Google Drive and OneDrive through GNOME accounts."""
    base = Path(f"/run/user/{os.getuid()}/gvfs")
    if not base.is_dir():
        return []
    found: list[CloudFolder] = []
    provider_map = (
        ("google-drive", "Google Drive", "folder-cloud"),
        ("onedrive", "OneDrive", "folder-cloud"),
        ("dropbox", "Dropbox", "dropbox"),
        ("nextcloud", "Nextcloud", "folder-cloud"),
        ("sftp", None, ""),
    )
    for entry in sorted(base.iterdir()):
        name = entry.name
        for prefix, label, icon in provider_map:
            if prefix in name and label:
                found.append(
                    CloudFolder(
                        provider=prefix,
                        path=str(entry),
                        label=label,
                        icon=icon,
                    )
                )
                break
    return found


def _custom_folders() -> list[CloudFolder]:
    """Folders the user registered by hand as cloud destinations."""
    from .. import config

    try:
        cfg = config.load()
    except Exception:
        return []
    out: list[CloudFolder] = []
    for dest_id, entry in config.library(cfg).items():
        if entry.get("kind") != KIND_CLOUD:
            continue
        path = entry.get("path") or entry.get("target") or ""
        if not path or not os.path.isdir(util.expand(path)):
            continue
        out.append(
            CloudFolder(
                provider=dest_id,
                path=util.expand(path),
                label=entry.get("name") or Path(path).name,
                icon=entry.get("icon") or "folder-cloud",
            )
        )
    return out


def scan() -> list[CloudFolder]:
    found: list[CloudFolder] = []
    seen: set[str] = set()

    for provider, label, icon, relatives in KNOWN_FOLDERS:
        for path in _home_candidates(relatives):
            key = os.path.realpath(path)
            if key in seen:
                continue
            seen.add(key)
            found.append(CloudFolder(provider=provider, path=str(path), label=label, icon=icon))

    for folder in _gvfs_mounts():
        key = os.path.realpath(folder.path)
        if key in seen:
            continue
        seen.add(key)
        found.append(folder)

    for folder in _custom_folders():
        key = os.path.realpath(folder.path)
        if key in seen:
            continue
        seen.add(key)
        found.append(folder)

    return found


def destinations(refresh: bool = False) -> list[Destination]:
    out: list[Destination] = []
    for index, folder in enumerate(scan()):
        if not os.path.isdir(folder.path):
            continue
        writable = os.access(folder.path, os.W_OK | os.X_OK)
        slug = Path(folder.path).name.lower().replace(" ", "-")
        out.append(
            Destination(
                id=f"cloud-{folder.provider}-{slug}-{index}",
                kind=KIND_CLOUD,
                name=folder.label,
                category="cloud",
                icon=folder.icon,
                subtitle=f"Sync folder · {util.ellipsize(folder.path, 48)}",
                available=writable,
                reason="" if writable else "The folder is not writable by this user.",
                target=folder.path,
                payload={"provider": folder.provider, "path": folder.path},
            )
        )
    return out

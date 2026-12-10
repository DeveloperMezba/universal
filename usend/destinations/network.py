"""Network location detection.

Discovery is deliberately conservative and *never* runs in the background:

1. Network mounts GIO already knows about (SMB, SFTP, NFS, FTP, WebDAV) are
   listed read-only from ``gio mount -l``.
2. ``~/.config/gtk-3.0/bookmarks`` entries with network schemes are listed.
3. Servers saved by Nemo's "Connect to Server" are listed.
4. Custom locations added by the user in Settings are listed.

Universal Send never scans the LAN, never probes hosts, and never stores a
password.  Authentication is handled by GVFS at mount time, exactly as Nemo
does it.
"""

from __future__ import annotations

import os
import re
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

from .. import log, paths, util
from .base import Destination, KIND_NETWORK

log = log.get("network")

NETWORK_SCHEMES = ("smb", "sftp", "ftp", "nfs", "dav", "davs", "afp", "ssh")


@dataclass
class NetworkLocation:
    uri: str
    name: str
    scheme: str
    mounted_path: str = ""
    server: str = ""
    share: str = ""


def _bookmarks() -> list[NetworkLocation]:
    file = paths._xdg("XDG_CONFIG_HOME", paths.home(), ".config") / "gtk-3.0" / "bookmarks"
    out: list[NetworkLocation] = []
    try:
        lines = file.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for line in lines:
        if "://" not in line:
            continue
        uri, _, label = line.partition(" ")
        scheme = uri.split("://", 1)[0].lower()
        if scheme not in NETWORK_SCHEMES:
            continue
        out.append(
            NetworkLocation(
                uri=uri,
                name=label.strip() or uri,
                scheme=scheme,
                server=urllib.parse.urlparse(uri).hostname or "",
                share=urllib.parse.urlparse(uri).path.strip("/"),
            )
        )
    return out


def _gio_mounts() -> list[NetworkLocation]:
    out: list[NetworkLocation] = []
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio
    except Exception:
        return out

    try:
        monitor = Gio.VolumeMonitor.get()
        for mount in monitor.get_mounts():
            root = mount.get_root()
            if root is None:
                continue
            uri = root.get_uri() or ""
            scheme = uri.split("://", 1)[0].lower() if "://" in uri else ""
            if scheme not in NETWORK_SCHEMES:
                continue
            parsed = urllib.parse.urlparse(uri)
            out.append(
                NetworkLocation(
                    uri=uri,
                    name=mount.get_name() or uri,
                    scheme=scheme,
                    mounted_path=root.get_path() or "",
                    server=parsed.hostname or "",
                    share=parsed.path.strip("/"),
                )
            )
    except Exception:
        log.debug("GIO network mount scan failed", exc_info=True)
    return out


def _from_mount_command() -> list[NetworkLocation]:
    """Parse ``gio mount -l`` for locations that are not local volumes."""
    raw = util.run_ok(["gio", "mount", "-l"], timeout=6) or ""
    out: list[NetworkLocation] = []
    for line in raw.splitlines():
        if "://" not in line:
            continue
        for token in line.split():
            if "://" not in token:
                continue
            scheme = token.split("://", 1)[0].lower()
            if scheme not in NETWORK_SCHEMES:
                continue
            out.append(
                NetworkLocation(
                    uri=token,
                    name=urllib.parse.unquote(token),
                    scheme=scheme,
                    server=urllib.parse.urlparse(token).hostname or "",
                )
            )
    return out


def _custom_locations() -> list[NetworkLocation]:
    from .. import config

    try:
        cfg = config.load()
    except Exception:
        return []
    out: list[NetworkLocation] = []
    for dest_id, entry in config.library(cfg).items():
        if entry.get("kind") != KIND_NETWORK:
            continue
        uri = entry.get("uri") or entry.get("target") or ""
        if not uri:
            continue
        scheme = uri.split("://", 1)[0].lower()
        out.append(
            NetworkLocation(
                uri=uri,
                name=entry.get("name") or uri,
                scheme=scheme,
                mounted_path=entry.get("path", ""),
                server=urllib.parse.urlparse(uri).hostname or "",
            )
        )
    return out


def scan() -> list[NetworkLocation]:
    combined = _gio_mounts() + _bookmarks() + _from_mount_command() + _custom_locations()
    seen: set[str] = set()
    unique: list[NetworkLocation] = []
    for location in combined:
        key = location.uri.rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        unique.append(location)
    return unique


def destinations(refresh: bool = False) -> list[Destination]:
    out: list[Destination] = []
    for index, location in enumerate(scan()):
        mounted = bool(location.mounted_path and os.path.isdir(location.mounted_path))
        icon = "network-server-symbolic" if location.scheme in ("smb", "nfs") else "folder-remote-symbolic"
        if location.scheme in ("sftp", "ssh"):
            icon = "network-server-symbolic"
        subtitle = location.uri
        if mounted:
            subtitle = f"Mounted · {util.ellipsize(location.mounted_path, 44)}"
        out.append(
            Destination(
                id=f"net-{index}-{re.sub(r'[^a-z0-9]+', '-', location.uri.lower())[:40]}",
                kind=KIND_NETWORK,
                name=location.name,
                category="network",
                icon=icon,
                subtitle=util.ellipsize(subtitle, 70),
                available=True,
                target=location.uri,
                payload={
                    "uri": location.uri,
                    "scheme": location.scheme,
                    "mounted_path": location.mounted_path,
                    "server": location.server,
                    "share": location.share,
                },
            )
        )
    return out

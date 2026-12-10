"""Discovery and launching of installed applications.

Applications are found through XDG ``.desktop`` files, which covers APT,
Flatpak and most AppImage registrations.  An application is only offered as a
send target when there is real evidence that it accepts file arguments:

* the ``Exec`` line contains a file token (``%f %F %u %U``), or
* the entry declares a ``MimeType`` it can open.

A desktop entry with neither is shown as *not usable* with an explanation, never
silently added.
"""

from __future__ import annotations

import configparser
import os
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .. import cache, log, paths, util
from .base import Destination, KIND_APP

log = log.get("apps")

FILE_TOKENS = ("%f", "%F", "%u", "%U")
SINGLE_TOKENS = ("%f", "%u")
MULTI_TOKENS = ("%F", "%U")

CATEGORY_BLURBS = {
    "AudioVideo": "Media application",
    "Audio": "Audio player",
    "Video": "Video player",
    "Graphics": "Graphics application",
    "Office": "Office application",
    "Network": "Network application",
    "FileTransfer": "File transfer",
    "Development": "Development tool",
    "Utility": "Utility",
    "TextEditor": "Text editor",
    "Education": "Educational application",
}


def _category_blurb(categories: list[str]) -> str:
    for category in categories:
        if category in CATEGORY_BLURBS:
            return CATEGORY_BLURBS[category]
    return ""

# Categories that make no sense as a "send file to" target.
EXCLUDED_CATEGORIES = {
    "Settings",
    "System",
    "PackageManager",
    "DesktopSettings",
    "HardwareSettings",
    "ConsoleOnly",
    "Screensaver",
    "Documentation",
    "Core",
    "Shell",
}

# Executables that are known *not* to accept files even if a token is present.
NON_TRANSFER_BINARIES = {
    "sh", "bash", "zsh", "dash", "env", "xterm", "gnome-terminal",
    "cinnamon-settings", "gnome-control-center", "systemsettings",
}

CACHE_NAME = "applications"
CACHE_TTL = 6 * 60 * 60  # six hours; explicit refresh bypasses it


@dataclass
class DesktopApp:
    desktop_id: str
    name: str
    comment: str
    icon: str
    exec_line: str
    categories: list[str]
    mime_types: list[str]
    terminal: bool
    path: Path
    accepts_files: bool
    multi_file: bool
    reason: str = ""

    @property
    def id(self) -> str:
        return f"app-{self.desktop_id}"

    def destination(self) -> Destination:
        subtitle = self.comment or _category_blurb(self.categories) or "Application"
        return Destination(
            id=self.id,
            kind=KIND_APP,
            name=self.name,
            category="apps",
            icon=self.icon or "application-x-executable-symbolic",
            subtitle=util.ellipsize(subtitle, 70),
            available=self.accepts_files,
            reason=self.reason,
            target=self.desktop_id,
            payload={
                "desktop_id": self.desktop_id,
                "desktop_path": str(self.path),
                "exec": self.exec_line,
                "multi": self.multi_file,
                "terminal": self.terminal,
            },
        )


def _unescape(value: str) -> str:
    """Undo the escaping used inside .desktop values."""
    return (
        value.replace("\\\\", "\x00")
        .replace("\\s", " ")
        .replace("\\n", "\n")
        .replace("\\t", "\t")
        .replace("\\r", "\r")
        .replace("\\;", ";")
        .replace("\x00", "\\")
    )


def _split_list(value: str) -> list[str]:
    items: list[str] = []
    current: list[str] = []
    escaped = False
    for ch in value:
        if escaped:
            current.append(ch)
            escaped = False
        elif ch == "\\":
            current.append(ch)
            escaped = True
        elif ch == ";":
            items.append("".join(current).strip())
            current = []
        else:
            current.append(ch)
    tail = "".join(current).strip()
    if tail:
        items.append(tail)
    return [_unescape(i) for i in items if i]


def _base_executable(exec_line: str) -> str:
    try:
        parts = shlex.split(exec_line)
    except ValueError:
        return ""
    for part in parts:
        if part.startswith("%"):
            continue
        return os.path.basename(part)
    return ""


def parse_desktop_file(path: Path) -> DesktopApp | None:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str  # keep key case: we look up exact XDG names
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            parser.read_file(fh)
    except (OSError, configparser.Error):
        return None

    if not parser.has_section("Desktop Entry"):
        return None
    entry = parser["Desktop Entry"]

    if entry.get("Type", "Application") != "Application":
        return None
    if entry.get("NoDisplay", "").strip().lower() == "true":
        return None
    if entry.get("Hidden", "").strip().lower() == "true":
        return None

    name = _unescape(entry.get("Name", "").strip())
    if not name:
        return None

    exec_line = entry.get("Exec", "").strip()
    if not exec_line:
        return None

    categories = _split_list(entry.get("Categories", ""))
    mime_types = _split_list(entry.get("MimeType", ""))
    icon = entry.get("Icon", "").strip()
    comment = _unescape(entry.get("Comment", "").strip())
    terminal = entry.get("Terminal", "").strip().lower() == "true"

    has_token = any(token in exec_line for token in FILE_TOKENS)
    multi = any(token in exec_line for token in MULTI_TOKENS)
    onlyfiles = entry.get("X-GNOME-OnlyShownIn", "").strip()

    binary = _base_executable(exec_line)

    accepts = True
    reason = ""
    if categories and set(categories) & EXCLUDED_CATEGORIES:
        accepts = False
        reason = "This is a system settings application, not a file transfer target."
    elif binary in NON_TRANSFER_BINARIES and not mime_types:
        accepts = False
        reason = "This entry launches a generic shell or terminal, so it cannot receive files."
    elif not has_token and not mime_types:
        accepts = False
        reason = "Its desktop entry declares no file arguments, so it cannot receive files."
    elif onlyfiles.lower() == "true":
        accepts = False
        reason = "This application is not shown as a file handler."

    return DesktopApp(
        desktop_id=path.name,
        name=name,
        comment=comment,
        icon=icon,
        exec_line=exec_line,
        categories=categories,
        mime_types=mime_types,
        terminal=terminal,
        path=path,
        accepts_files=accepts,
        multi_file=multi,
        reason=reason,
    )


def _iter_desktop_files() -> Iterable[Path]:
    seen: set[str] = set()
    # User data dirs first: a user override shadows the system entry.
    for directory in paths.application_dirs():
        try:
            entries = sorted(directory.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for entry in entries:
            if entry.suffix != ".desktop" or not entry.is_file():
                continue
            if entry.name in seen:
                continue
            seen.add(entry.name)
            yield entry


def scan() -> list[DesktopApp]:
    apps: list[DesktopApp] = []
    for path in _iter_desktop_files():
        parsed = parse_desktop_file(path)
        if parsed is not None:
            apps.append(parsed)
    apps.sort(key=lambda a: a.name.casefold())
    log.debug("Discovered %d desktop applications", len(apps))
    return apps


def _serialise(apps: list[DesktopApp]) -> list[dict]:
    return [
        {
            "desktop_id": a.desktop_id,
            "name": a.name,
            "comment": a.comment,
            "icon": a.icon,
            "exec_line": a.exec_line,
            "categories": a.categories,
            "mime_types": a.mime_types,
            "terminal": a.terminal,
            "path": str(a.path),
            "accepts_files": a.accepts_files,
            "multi_file": a.multi_file,
            "reason": a.reason,
        }
        for a in apps
    ]


def _deserialise(items: list[dict]) -> list[DesktopApp]:
    apps: list[DesktopApp] = []
    for item in items:
        try:
            apps.append(
                DesktopApp(
                    desktop_id=item["desktop_id"],
                    name=item["name"],
                    comment=item.get("comment", ""),
                    icon=item.get("icon", ""),
                    exec_line=item.get("exec_line", ""),
                    categories=item.get("categories", []),
                    mime_types=item.get("mime_types", []),
                    terminal=bool(item.get("terminal")),
                    path=Path(item["path"]),
                    accepts_files=bool(item.get("accepts_files")),
                    multi_file=bool(item.get("multi_file")),
                    reason=item.get("reason", ""),
                )
            )
        except (KeyError, TypeError):
            continue
    return apps


def get_apps(refresh: bool = False) -> list[DesktopApp]:
    if refresh:
        apps = scan()
        cache.put(CACHE_NAME, _serialise(apps))
        return apps
    data = cache.get(CACHE_NAME, CACHE_TTL, lambda: _serialise(scan()))
    return _deserialise(data or [])


def find_by_desktop_id(desktop_id: str) -> DesktopApp | None:
    for app in get_apps():
        if app.desktop_id == desktop_id:
            return app
    # Fall back to a live lookup when the cache is stale.
    for app in get_apps(refresh=True):
        if app.desktop_id == desktop_id:
            return app
    return None


def is_installed(app: DesktopApp) -> bool:
    return app.path.exists()


# --- known transfer applications -------------------------------------------

@dataclass
class KnownTool:
    key: str
    name: str
    icon: str
    binaries: tuple[str, ...]
    desktop_hints: tuple[str, ...]
    category: str


KNOWN_TOOLS: tuple[KnownTool, ...] = (
    KnownTool("localsend", "LocalSend", "localsend", ("localsend_app", "localsend"),
              ("localsend",), "apps"),
    KnownTool("warpinator", "Warpinator", "warpinator", ("warpinator", "warpinator-send"),
              ("warpinator",), "apps"),
    KnownTool("kdeconnect", "KDE Connect", "kdeconnect", ("kdeconnect-cli", "kdeconnect-app"),
              ("kdeconnect",), "apps"),
)


def find_known_tool(key: str) -> KnownTool | None:
    for tool in KNOWN_TOOLS:
        if tool.key == key:
            return tool
    return None


def matching_desktop_app(tool: KnownTool) -> DesktopApp | None:
    """Return the desktop entry belonging to a known transfer tool."""
    return tool_desktop_app(tool)


def tool_available(tool: KnownTool) -> bool:
    for binary in tool.binaries:
        if paths.which(binary):
            return True
    for hint in tool.desktop_hints:
        for app in get_apps():
            if hint in app.desktop_id.lower():
                return True
    return False


def tool_desktop_app(tool: KnownTool) -> DesktopApp | None:
    """Prefer a registered desktop entry so a transfer can be launched sanely."""
    for app in get_apps():
        low = app.desktop_id.lower()
        if any(hint in low for hint in tool.desktop_hints):
            return app
    return None

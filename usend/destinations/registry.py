"""Destination registry: the single source of truth for what exists.

The registry merges three things:

* **Automatic destinations** — applications, storage, Bluetooth, cloud, network.
* **Custom destinations** — what the user added by hand, stored in config.
* **Virtual destinations** — ``usb``, ``bluetooth``, ``more`` which are menu
  constructs rather than targets themselves.

Ordering and membership of Quick Access come from configuration; the registry
never decides for the user.
"""

from __future__ import annotations

from typing import Any, Iterable

from .. import config, log
from . import apps, bluetooth, cloud, custom, network, usb
from .base import (
    CATEGORY_LABELS,
    CATEGORY_ORDER,
    Destination,
    KIND_APP,
    KIND_BLUETOOTH,
    KIND_CLOUD,
    KIND_COMMAND,
    KIND_FOLDER,
    KIND_NETWORK,
    KIND_SCRIPT,
    KIND_USB,
)

log = log.get("registry")

VIRTUAL_USB = config.VIRTUAL_USB
VIRTUAL_BLUETOOTH = config.VIRTUAL_BLUETOOTH
VIRTUAL_MORE = config.VIRTUAL_MORE


def virtual_usb() -> Destination:
    return Destination(
        id=VIRTUAL_USB,
        kind=KIND_USB,
        name="USB",
        category="storage",
        icon="drive-removable-media-symbolic",
        subtitle="Removable and external storage",
        source="virtual",
    )


def virtual_bluetooth() -> Destination:
    return Destination(
        id=VIRTUAL_BLUETOOTH,
        kind=KIND_BLUETOOTH,
        name="Bluetooth",
        category="network",
        icon="bluetooth-active-symbolic",
        subtitle="Send to a paired device",
        source="virtual",
    )


def virtual_more() -> Destination:
    return Destination(
        id=VIRTUAL_MORE,
        kind="more",
        name="More Destinations…",
        category="apps",
        icon="view-app-grid-symbolic",
        subtitle="Browse every destination",
        source="virtual",
    )


VIRTUAL_FACTORIES = {
    VIRTUAL_USB: virtual_usb,
    VIRTUAL_BLUETOOTH: virtual_bluetooth,
    VIRTUAL_MORE: virtual_more,
}


# --- automatic discovery ----------------------------------------------------

def discover_applications(refresh: bool = False) -> list[Destination]:
    out: list[Destination] = []
    for app in apps.get_apps(refresh=refresh):
        if not app.accepts_files:
            continue
        out.append(app.destination())
    return out


def discover_custom(cfg: dict[str, Any]) -> list[Destination]:
    out: list[Destination] = []
    for dest_id, entry in config.library(cfg).items():
        if entry.get("kind") in (KIND_FOLDER, KIND_SCRIPT, KIND_COMMAND, KIND_NETWORK, KIND_APP):
            if entry.get("custom", True):
                out.append(custom.build({**entry, "id": dest_id}))
    return out


def discover_all(
    cfg: dict[str, Any] | None = None,
    *,
    refresh: bool = False,
    include_bluetooth: bool = True,
) -> list[Destination]:
    """Every real (non-virtual) destination currently available."""
    cfg = cfg or config.load()
    found: list[Destination] = []
    found.extend(usb.destinations(refresh=refresh))
    if include_bluetooth:
        state = bluetooth.get_state(refresh=refresh)
        found.extend(bluetooth.destinations(state))
        status = bluetooth.status_destination(state)
        if status is not None:
            found.append(status)
    found.extend(cloud.destinations(refresh=refresh))
    found.extend(network.destinations(refresh=refresh))
    found.extend(discover_custom(cfg))
    found.extend(discover_applications(refresh=refresh))
    return _dedupe(found)


def _dedupe(items: Iterable[Destination]) -> list[Destination]:
    seen: dict[str, Destination] = {}
    for dest in items:
        if dest.id in seen:
            continue
        seen[dest.id] = dest
    return list(seen.values())


def by_id(dest_id: str, cfg: dict[str, Any] | None = None,
          *, refresh: bool = False) -> Destination | None:
    cfg = cfg or config.load()
    if dest_id in VIRTUAL_FACTORIES:
        return VIRTUAL_FACTORIES[dest_id]()
    # Custom destinations are authoritative from config.
    entry = config.library(cfg).get(dest_id)
    if entry and entry.get("kind") != KIND_APP:
        return custom.build({**entry, "id": dest_id})
    for dest in discover_all(cfg, refresh=refresh):
        if dest.id == dest_id:
            return dest
    if entry:
        # A library app entry that discovery did not surface.
        if entry.get("desktop_id"):
            app = apps.find_by_desktop_id(entry["desktop_id"])
            if app is not None:
                built = app.destination()
                built.id = dest_id
                return built
        return custom.build({**entry, "id": dest_id})
    return None


# --- library / quick access -------------------------------------------------

def library_view(cfg: dict[str, Any] | None = None, *, refresh: bool = False) -> list[Destination]:
    """All destinations for the Destination Library, grouped by category order."""
    cfg = cfg or config.load()
    items = discover_all(cfg, refresh=refresh)
    hidden = set(cfg.get("hidden", []))
    items = [d for d in items if d.id not in hidden]
    items.sort(key=lambda d: (
        CATEGORY_ORDER.index(d.category) if d.category in CATEGORY_ORDER else 99,
        d.name.casefold(),
    ))
    return items


def quick_access_view(cfg: dict[str, Any] | None = None, *,
                      refresh: bool = False) -> list[Destination]:
    """Ordered Quick Access entries, with unavailable ones marked."""
    cfg = cfg or config.load()
    hidden = set(cfg.get("hidden", []))
    limit = int(cfg.get("general", {}).get("quick_limit", 0) or 0)
    known = {d.id: d for d in discover_all(cfg, refresh=refresh)}
    result: list[Destination] = []
    for dest_id in cfg.get("quick_access", []):
        if dest_id in hidden:
            continue
        if dest_id in VIRTUAL_FACTORIES:
            result.append(VIRTUAL_FACTORIES[dest_id]())
            continue
        dest = known.get(dest_id)
        if dest is None:
            # Missing but still configured: show it as unavailable rather than
            # silently dropping the user's choice.
            entry = config.library(cfg).get(dest_id)
            if entry:
                dest = custom.build({**entry, "id": dest_id})
            else:
                dest = Destination(
                    id=dest_id,
                    kind=KIND_FOLDER,
                    name=dest_id,
                    available=False,
                    reason="This destination is no longer available.",
                    source="virtual",
                )
        result.append(dest)
        if limit and len(result) >= limit:
            break
    return result


def categories(cfg: dict[str, Any] | None = None, *, refresh: bool = False) -> dict[str, list[Destination]]:
    """Library destinations grouped into the Hub's categories."""
    grouped: dict[str, list[Destination]] = {key: [] for key in CATEGORY_ORDER}
    for dest in library_view(cfg, refresh=refresh):
        grouped.setdefault(dest.category, []).append(dest)
    return grouped


def add_custom(cfg: dict[str, Any], payload: dict[str, Any]) -> str:
    dest_id = payload.get("id") or custom.new_id(payload.get("name", ""), config.library(cfg))
    entry = dict(payload)
    entry["id"] = dest_id
    entry.setdefault("source", "custom")
    entry["custom"] = True
    config.add_to_library(cfg, entry)
    return dest_id

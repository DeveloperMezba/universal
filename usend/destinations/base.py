"""The Destination contract shared by discovery, menu and dispatch."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any

# Destination kinds.  ``kind`` decides how a dispatch is performed.
KIND_APP = "app"
KIND_USB = "usb"
KIND_BLUETOOTH = "bluetooth"
KIND_CLOUD = "cloud"
KIND_NETWORK = "network"
KIND_FOLDER = "folder"
KIND_SCRIPT = "script"
KIND_COMMAND = "command"

STORAGE_KINDS = (KIND_USB, KIND_CLOUD, KIND_NETWORK, KIND_FOLDER)

CATEGORY_ORDER = ("storage", "network", "cloud", "apps")
CATEGORY_LABELS = {
    "storage": "Storage",
    "network": "Network",
    "cloud": "Cloud",
    "apps": "Applications",
}


@dataclass
class Destination:
    """A single selectable transfer target.

    ``id`` is stable across runs and is what configuration refers to.
    ``action_id`` is only meaningful for Nemo menu items.
    """

    id: str
    kind: str
    name: str
    category: str = "apps"
    icon: str = "application-x-executable-symbolic"
    subtitle: str = ""
    available: bool = True
    reason: str = ""
    target: str = ""            # path, URI, MAC, desktop-file id, ...
    payload: dict[str, Any] = field(default_factory=dict)
    source: str = "auto"        # auto | custom | virtual
    removable: bool = False

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Destination":
        known = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})

    @property
    def is_storage(self) -> bool:
        return self.kind in STORAGE_KINDS

    @property
    def display_name(self) -> str:
        return self.name or self.id


@dataclass
class DispatchOutcome:
    """Result of handing files to a destination."""

    ok: bool
    message: str = ""
    detail: str = ""
    handled_by: str = ""       # external application name, when applicable

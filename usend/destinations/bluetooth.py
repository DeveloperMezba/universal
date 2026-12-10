"""Bluetooth awareness and file transfer through BlueZ/OBEX.

State model
-----------
``disabled``  adapter missing or powered off        -> offer Turn On / Settings
``ready``     adapter on, no device connected       -> offer Pair / Settings
``connected`` devices connected                     -> offer each device + Pair

A device is only offered as a transfer target when it advertises the OBEX Object
Push service (UUID ``00001105``).  Being merely *paired* is never enough, which
is the failure mode of naive implementations.

Transfers are delegated to ``blueman-sendto`` (BlueZ's OBEX push client) when
present, otherwise ``bluetooth-sendto``.  Universal Send implements no Bluetooth
stack of its own.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from .. import cache, log, paths, util
from .base import Destination, KIND_BLUETOOTH

log = log.get("bluetooth")

OBEX_OBJECT_PUSH = "00001105-0000-1000-8000-00805f9b34fb"
OBEX_FILE_TRANSFER = "00001106-0000-1000-8000-00805f9b34fb"

BLUEZ = "org.bluez"
ADAPTER_IFACE = "org.bluez.Adapter1"
DEVICE_IFACE = "org.bluez.Device1"

CACHE_NAME = "bluetooth"
CACHE_TTL = 15

STATE_DISABLED = "disabled"
STATE_READY = "ready"
STATE_CONNECTED = "connected"
STATE_UNAVAILABLE = "unavailable"


@dataclass
class BtDevice:
    address: str
    name: str
    connected: bool
    paired: bool
    trusted: bool
    icon: str = "bluetooth"
    uuids: list[str] = field(default_factory=list)

    @property
    def has_opp(self) -> bool:
        return OBEX_OBJECT_PUSH in [u.lower() for u in self.uuids]

    @property
    def has_ftp(self) -> bool:
        return OBEX_FILE_TRANSFER in [u.lower() for u in self.uuids]

    @property
    def can_receive(self) -> bool:
        return self.has_opp or self.has_ftp

    def to_dict(self) -> dict:
        return {
            "address": self.address,
            "name": self.name,
            "connected": self.connected,
            "paired": self.paired,
            "trusted": self.trusted,
            "icon": self.icon,
            "uuids": self.uuids,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "BtDevice":
        return cls(**data)


@dataclass
class BtState:
    state: str
    adapter: str = ""
    adapter_name: str = ""
    devices: list[BtDevice] = field(default_factory=list)
    reason: str = ""

    @property
    def connected_devices(self) -> list[BtDevice]:
        return [d for d in self.devices if d.connected]


def _bus():
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio
    except Exception:
        return None
    try:
        return Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    except Exception:
        return None


def _prop(bus, path: str, iface: str, name: str):
    try:
        from gi.repository import GLib, Gio
    except Exception:
        return None
    try:
        reply = bus.call_sync(
            BLUEZ, path, "org.freedesktop.DBus.Properties", "Get",
            GLib.Variant("(ss)", (iface, name)),
            GLib.VariantType("(v)"), Gio.DBusCallFlags.NONE, 3000, None,
        )
        return reply.unpack()[0]
    except Exception:
        return None


def _managed_objects(bus) -> dict:
    try:
        from gi.repository import GLib, Gio
    except Exception:
        return {}
    try:
        reply = bus.call_sync(
            BLUEZ, "/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects",
            None, GLib.VariantType("(a{oa{sa{sv}}})"),
            Gio.DBusCallFlags.NONE, 4000, None,
        )
        return reply.unpack()[0]
    except Exception:
        log.debug("GetManagedObjects failed", exc_info=True)
        return {}


def _via_bluetoothctl() -> BtState:
    """Fallback when D-Bus is unavailable: parse bluetoothctl output."""
    if not shutil.which("bluetoothctl"):
        return BtState(STATE_UNAVAILABLE, reason="Bluetooth tools are not installed.")
    infos = util.run_ok(["bluetoothctl", "show"], timeout=6) or ""
    powered = "Powered: yes" in infos
    name_line = next((l for l in infos.splitlines() if l.strip().startswith("Alias:")), "")
    adapter_name = name_line.split(":", 1)[1].strip() if name_line else ""
    if not infos.strip():
        return BtState(STATE_UNAVAILABLE, reason="No Bluetooth adapter was found.")
    if not powered:
        return BtState(STATE_DISABLED, adapter_name=adapter_name,
                       reason="Bluetooth is turned off.")

    devices: list[BtDevice] = []
    listing = util.run_ok(["bluetoothctl", "devices", "Paired"], timeout=6) or ""
    for line in listing.splitlines():
        parts = line.split(maxsplit=2)
        if len(parts) < 3 or parts[0] != "Device":
            continue
        address, name = parts[1], parts[2]
        info = util.run_ok(["bluetoothctl", "info", address], timeout=6) or ""
        devices.append(
            BtDevice(
                address=address,
                name=name or address,
                connected="Connected: yes" in info,
                paired="Paired: yes" in info,
                trusted="Trusted: yes" in info,
                uuids=[l.split(":", 1)[1].strip() for l in info.splitlines()
                       if l.strip().startswith("UUID:")],
            )
        )
    state = STATE_CONNECTED if any(d.connected for d in devices) else STATE_READY
    return BtState(state, adapter_name=adapter_name, devices=devices)


def get_state(refresh: bool = False) -> BtState:
    if refresh:
        state = _query_state()
        cache.put(CACHE_NAME, _state_to_dict(state))
        return state
    data = cache.get(CACHE_NAME, CACHE_TTL, lambda: _state_to_dict(_query_state()))
    return _state_from_dict(data or {})


def _state_to_dict(state: BtState) -> dict:
    return {
        "state": state.state,
        "adapter": state.adapter,
        "adapter_name": state.adapter_name,
        "reason": state.reason,
        "devices": [d.to_dict() for d in state.devices],
    }


def _state_from_dict(data: dict) -> BtState:
    if not data:
        return BtState(STATE_UNAVAILABLE)
    return BtState(
        state=data.get("state", STATE_UNAVAILABLE),
        adapter=data.get("adapter", ""),
        adapter_name=data.get("adapter_name", ""),
        reason=data.get("reason", ""),
        devices=[BtDevice.from_dict(d) for d in data.get("devices", [])],
    )


def _query_state() -> BtState:
    bus = _bus()
    if bus is None:
        return _via_bluetoothctl()

    objects = _managed_objects(bus)
    if not objects:
        return _via_bluetoothctl()

    adapters = {p: i for p, i in objects.items() if ADAPTER_IFACE in i}
    if not adapters:
        return BtState(
            STATE_UNAVAILABLE,
            reason="No Bluetooth adapter was detected on this computer.",
        )

    adapter_path, adapter_props = next(iter(adapters.items()))
    adapter_name = adapter_props.get(ADAPTER_IFACE, {}).get("Alias", "") or adapter_props.get(
        ADAPTER_IFACE, {}
    ).get("Name", "")
    powered = bool(adapter_props.get(ADAPTER_IFACE, {}).get("Powered", False))

    if not powered:
        return BtState(
            STATE_DISABLED,
            adapter=adapter_path,
            adapter_name=adapter_name,
            reason="Bluetooth is turned off.",
        )

    devices: list[BtDevice] = []
    for path, ifaces in objects.items():
        props = ifaces.get(DEVICE_IFACE)
        if not props:
            continue
        address = props.get("Address", "")
        if not address:
            continue
        devices.append(
            BtDevice(
                address=address,
                name=props.get("Alias") or props.get("Name") or address,
                connected=bool(props.get("Connected", False)),
                paired=bool(props.get("Paired", False)),
                trusted=bool(props.get("Trusted", False)),
                icon=props.get("Icon") or "bluetooth",
                uuids=list(props.get("UUIDs", []) or []),
            )
        )

    devices.sort(key=lambda d: (not d.connected, not d.paired, d.name.casefold()))
    state = STATE_CONNECTED if any(d.connected for d in devices) else STATE_READY
    return BtState(
        state, adapter=adapter_path, adapter_name=adapter_name, devices=devices
    )


# --- actions -----------------------------------------------------------------

def is_available() -> bool:
    """True when a Bluetooth adapter exists at all."""
    state = get_state()
    return state.state != STATE_UNAVAILABLE


def send_tool() -> list[str] | None:
    """Argv prefix of the available OBEX push client, or None."""
    if shutil.which("blueman-sendto"):
        return ["blueman-sendto"]
    if shutil.which("bluetooth-sendto"):
        return ["bluetooth-sendto"]
    return None


def tool_missing_reason() -> str:
    return (
        "No Bluetooth file-transfer helper was found. Install Blueman "
        "(the blueman package) which provides the OBEX object-push client, "
        "or the gnome-bluetooth-3-common package."
    )


def power_on() -> bool:
    """Ask BlueZ to power the adapter on.  Returns True on success."""
    if shutil.which("bluetoothctl"):
        proc = util.run(["bluetoothctl", "power", "on"], timeout=8)
        if proc.returncode == 0:
            get_state(refresh=True)
            return True
    # Follow up with the desktop settings tool as a fallback.
    return False


def open_settings() -> bool:
    for argv in (
        ["blueman-manager"],
        ["bluetoothctl"],
    ):
        if shutil.which(argv[0]):
            if argv[0] == "bluetoothctl":
                # A bare bluetoothctl in a terminal is not useful; skip it.
                continue
            return util.spawn_detached(argv)
    for desktop in ("blueman-manager.desktop", "gnome-bluetooth-panel.desktop",
                    "cinnamon-settings-bluetooth.desktop"):
        if util.spawn_detached(["gio", "launch", desktop]):
            return True
    return False


def open_pairing() -> bool:
    """Open a pairing UI.  Blueseman handles scan + pair interactively."""
    if shutil.which("blueman-manager"):
        return util.spawn_detached(["blueman-manager"])
    if shutil.which("bluetoothctl"):
        # bluetoothctl has no GUI; use the settings panel instead.
        pass
    for desktop in ("gnome-bluetooth-panel.desktop", "blueman-manager.desktop"):
        if util.spawn_detached(["gio", "launch", desktop]):
            return True
    return open_settings()


def destinations(state: BtState | None = None) -> list[Destination]:
    """Destinations for connected devices plus the state-aware helper entries."""
    state = state or get_state()
    tool = send_tool()
    out: list[Destination] = []

    if state.state == STATE_CONNECTED:
        for device in state.connected_devices:
            usable = device.can_receive and tool is not None
            if device.can_receive and tool is None:
                reason = tool_missing_reason()
            elif not device.can_receive:
                reason = (
                    f"“{device.name}” does not advertise an OBEX file-transfer "
                    "service, so it cannot receive files."
                )
            else:
                reason = ""
            out.append(
                Destination(
                    id=f"bt-{device.address.replace(':', '')}",
                    kind=KIND_BLUETOOTH,
                    name=device.name,
                    category="network",
                    icon="bluetooth-active-symbolic",
                    subtitle="Bluetooth · connected" if usable else util.ellipsize(reason, 70),
                    available=usable,
                    reason=reason,
                    target=device.address,
                    payload={"address": device.address, "uuids": device.uuids},
                )
            )
    return out


def status_destination(state: BtState | None = None) -> Destination | None:
    """A single entry that describes/repairs Bluetooth when no device is usable."""
    state = state or get_state()
    if state.state == STATE_CONNECTED and any(
        d.connected and d.can_receive for d in state.devices
    ):
        return None

    if state.state == STATE_UNAVAILABLE:
        return Destination(
            id="bt-unavailable",
            kind=KIND_BLUETOOTH,
            name="Bluetooth unavailable",
            category="network",
            icon="bluetooth-disabled-symbolic",
            subtitle=util.ellipsize(state.reason or "No adapter found.", 70),
            available=False,
            reason=state.reason or "No Bluetooth adapter was detected.",
            target="settings",
        )
    if state.state == STATE_DISABLED:
        return Destination(
            id="bt-off",
            kind=KIND_BLUETOOTH,
            name="Turn Bluetooth On",
            category="network",
            icon="bluetooth-disabled-symbolic",
            subtitle="Bluetooth is currently off",
            available=True,
            target="power-on",
        )
    device_count = len([d for d in state.devices if d.paired])
    if device_count:
        subtitle = "No device connected · open Bluetooth settings"
    else:
        subtitle = "No paired devices · pair a device first"
    return Destination(
        id="bt-pair",
        kind=KIND_BLUETOOTH,
        name="Pair New Device",
        category="network",
        icon="bluetooth-active-symbolic",
        subtitle=subtitle,
        available=True,
        target="pair",
    )


def fingerprint() -> str:
    state = get_state()
    connected = ",".join(sorted(d.address for d in state.devices if d.connected))
    return f"{state.state}:{len(state.devices)}:{connected}"

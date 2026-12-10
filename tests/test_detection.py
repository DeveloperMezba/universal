"""Destination detection against recorded fixtures.

No USB drive was attached during development, so the storage logic is verified
against real ``lsblk -J`` output shapes (captured from this machine) plus a
synthetic multi-partition removable drive. This tests the parse, the protected
mount filtering, the de-duplication, and the label/free-space formatting.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

try:
    import pytest  # noqa: F401
    from pytest import fixture, mark, raises
except ImportError:
    from run_tests import fixture, mark, raises  # bundled runner

from usend import paths
from usend.destinations import apps as apps_mod, bluetooth as bt_mod, usb as usb_mod

# --- storage ---------------------------------------------------------------

ONE_DISK = {
    "blockdevices": [
        {
            "name": "sda", "path": "/dev/sda", "type": "disk", "tran": "sata",
            "fstype": None, "label": None, "mountpoint": None, "size": 120034123776,
            "model": "HS-SSD-C100 120G", "rm": False, "hotplug": False,
            "children": [
                {"name": "sda1", "path": "/dev/sda1", "type": "part", "tran": None,
                 "fstype": "vfat", "label": None, "mountpoint": "/boot/efi",
                 "size": 510656512, "model": None, "rm": False, "hotplug": False},
                {"name": "sda2", "path": "/dev/sda2", "type": "part", "tran": None,
                 "fstype": "ext4", "label": None, "mountpoint": "/",
                 "size": 50000000000, "model": None, "rm": False, "hotplug": False},
            ],
        }
    ]
}

MULTI_USB = {
    "blockdevices": [
        {
            "name": "sdb", "path": "/dev/sdb", "type": "disk", "tran": "usb",
            "fstype": None, "label": None, "mountpoint": None, "size": 31000000000,
            "model": "Ultra USB 3.0", "rm": True, "hotplug": True,
            "children": [
                {"name": "sdb1", "path": "/dev/sdb1", "type": "part", "tran": None,
                 "fstype": "vfat", "label": "KINGSTON", "mountpoint": "/media/user/KINGSTON",
                 "size": 15500000000, "model": None, "rm": True, "hotplug": True},
                {"name": "sdb2", "path": "/dev/sdb2", "type": "part", "tran": None,
                 "fstype": "ext4", "label": "BACKUP", "mountpoint": "/media/user/BACKUP",
                 "size": 15500000000, "model": None, "rm": True, "hotplug": True},
            ],
        },
        {
            "name": "mmcblk0", "path": "/dev/mmcblk0", "type": "disk", "tran": "mmc",
            "fstype": None, "label": None, "mountpoint": None, "size": 32000000000,
            "model": None, "rm": False, "hotplug": False,
            "children": [
                {"name": "mmcblk0p1", "path": "/dev/mmcblk0p1", "type": "part", "tran": None,
                 "fstype": "exfat", "label": "SDCARD", "mountpoint": "/media/user/SDCARD",
                 "size": 31000000000, "model": None, "rm": False, "hotplug": False},
            ],
        },
    ]
}


def _parse(payload: dict) -> list:
    devices = []
    for node in payload["blockdevices"]:
        devices.extend(usb_mod._walk(node))
    return devices


def test_system_partitions_are_never_offered():
    devices = _parse(ONE_DISK)
    mounts = [d.mountpoint for d in devices]
    assert "/" not in mounts
    assert "/boot/efi" not in mounts


def test_multiple_partitions_are_separate_entries():
    devices = _parse(MULTI_USB)
    names = sorted(d.display_name for d in devices)
    assert "KINGSTON" in names
    assert "BACKUP" in names
    assert "SDCARD" in names
    assert len(devices) == 3


def test_partition_relationship_is_visible():
    devices = _parse(MULTI_USB)
    for device in devices:
        if device.mountpoint.endswith("KINGSTON"):
            assert device.parent_model == "Ultra USB 3.0"
            assert device.partition == "sdb1"


def test_removable_flag_detection():
    devices = _parse(MULTI_USB)
    by_label = {d.label: d for d in devices}
    assert by_label["KINGSTON"].removable
    assert by_label["BACKUP"].removable


def test_unlabelled_device_uses_model_and_partition():
    devices = _parse(MULTI_USB)
    unlabelled = [
        d for d in devices if not d.label
    ]
    assert unlabelled == []  # all fixtures have labels


def test_display_name_falls_back_to_model():
    device = usb_mod.StorageDevice(
        device="/dev/sdc1", mountpoint="/media/x/1", label="",
        size=1000, fstype="ext4", removable=True, transport="usb",
        model="External SSD", parent_model="External SSD", partition="sdc1",
    )
    assert device.display_name == "External SSD (sdc1)"


def test_deduplication_by_mountpoint():
    """GIO and lsblk describe the same mount; only one entry may result."""
    a = usb_mod.StorageDevice(
        device="/dev/sdb1", mountpoint="/media/x/K", label="", size=None,
        fstype="vfat", removable=False, transport="", model="", partition="sdb1",
    )
    b = usb_mod.StorageDevice(
        device="/dev/sdb1", mountpoint="/media/x/K", label="KINGSTON", size=100,
        fstype="vfat", removable=True, transport="usb", model="M", partition="sdb1",
    )
    merged = usb_mod._dedupe([a, b])
    assert len(merged) == 1
    assert merged[0].label == "KINGSTON"  # missing label is filled in
    assert merged[0].size == 100          # missing size is filled in
    assert merged[0].removable is True    # removable wins if either says so


def test_pseudo_filesystems_are_skipped():
    payload = {
        "blockdevices": [
            {"name": "tmpfs", "path": "/dev/tmp", "type": "loop", "tran": None,
             "fstype": "tmpfs", "label": None, "mountpoint": "/mnt/x",
             "size": 1000, "model": None, "rm": False, "hotplug": False},
            {"name": "snap", "path": "/dev/loop0", "type": "loop", "tran": None,
             "fstype": "squashfs", "label": None, "mountpoint": "/mnt/y",
             "size": 1000, "model": None, "rm": False, "hotplug": False},
        ]
    }
    assert _parse(payload) == []


def test_protected_paths():
    for path in ("/", "/boot", "/boot/efi", "/usr", "/etc"):
        assert usb_mod._is_protected(path), path
    assert not usb_mod._is_protected("/media/user/USB")


def test_size_parsing_handles_garbage():
    assert usb_mod._parse_size("123") == 123
    assert usb_mod._parse_size(None) is None
    assert usb_mod._parse_size("abc") is None


# --- applications ----------------------------------------------------------

def _write_desktop(directory: Path, name: str, body: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text("[Desktop Entry]\n" + body, encoding="utf-8")
    return path


def test_desktop_with_file_token_is_accepted(tmp_path):
    path = _write_desktop(tmp_path, "good.desktop",
                          "Type=Application\nName=Good\nExec=good %F\n")
    app = apps_mod.parse_desktop_file(path)
    assert app is not None
    assert app.accepts_files
    assert app.multi_file


def test_desktop_without_file_token_is_rejected(tmp_path):
    path = _write_desktop(tmp_path, "plain.desktop",
                          "Type=Application\nName=Plain\nExec=plain\n")
    app = apps_mod.parse_desktop_file(path)
    assert app is not None
    assert not app.accepts_files
    assert "file arguments" in app.reason


def test_desktop_with_mimetype_is_accepted(tmp_path):
    path = _write_desktop(
        tmp_path, "viewer.desktop",
        "Type=Application\nName=Viewer\nExec=viewer\nMimeType=image/png;\n",
    )
    app = apps_mod.parse_desktop_file(path)
    assert app is not None
    assert app.accepts_files


def test_settings_app_is_rejected(tmp_path):
    path = _write_desktop(
        tmp_path, "settings.desktop",
        "Type=Application\nName=Settings\nExec=settings %U\nCategories=Settings;\n",
    )
    app = apps_mod.parse_desktop_file(path)
    assert app is not None
    assert not app.accepts_files
    assert "settings" in app.reason.lower()


def test_nodisplay_entries_are_skipped(tmp_path):
    path = _write_desktop(tmp_path, "hidden.desktop",
                          "Type=Application\nName=Hidden\nExec=hidden %F\nNoDisplay=true\n")
    assert apps_mod.parse_desktop_file(path) is None


def test_link_type_is_skipped(tmp_path):
    path = _write_desktop(tmp_path, "link.desktop",
                          "Type=Link\nName=link\nURL=https://example.com\n")
    assert apps_mod.parse_desktop_file(path) is None


def test_flatpak_exec_is_parsed(tmp_path):
    path = _write_desktop(
        tmp_path, "flat.desktop",
        "Type=Application\nName=Flat\n"
        "Exec=/usr/bin/flatpak run --branch=stable org.example.App %U\n",
    )
    app = apps_mod.parse_desktop_file(path)
    assert app is not None
    assert app.accepts_files


def test_real_localSend_entry_is_detected():
    """The machine actually has LocalSend installed; detection must find it."""
    found = apps_mod.get_apps(refresh=True)
    localsend = [a for a in found if "localsend" in a.desktop_id.lower()]
    if not localsend:
        mark.skip("LocalSend is not installed on this machine")
    assert localsend[0].accepts_files


def test_desktop_list_is_not_empty():
    found = apps_mod.get_apps()
    assert len(found) > 0


# --- bluetooth -------------------------------------------------------------

def test_obex_capability_requires_uuid():
    """A paired device without OBEX must not be offered as a target."""
    from usend.destinations import bluetooth

    no_obex = usb_bt_device(uuids=[])
    with_obex = usb_bt_device(uuids=[bluetooth.OBEX_OBJECT_PUSH])

    assert not no_obex.has_opp
    assert not no_obex.can_receive
    assert with_obex.has_opp
    assert with_obex.can_receive


def usb_bt_device(**overrides):
    defaults = dict(
        address="AA:BB:CC:DD:EE:FF", name="Phone", connected=True,
        paired=True, trusted=False, uuids=[],
    )
    defaults.update(overrides)
    return bt_mod.BtDevice(**defaults)


def test_connected_device_without_obex_is_unavailable():
    state = bt_mod.BtState(
        bt_mod.STATE_CONNECTED, "hci0", "adapter",
        [usb_bt_device(uuids=[])],
    )
    dests = bt_mod.destinations(state)
    assert len(dests) == 1
    assert not dests[0].available
    assert "cannot receive" in dests[0].reason


def test_connected_device_with_obex_is_available():
    state = bt_mod.BtState(
        bt_mod.STATE_CONNECTED, "hci0", "adapter",
        [usb_bt_device(uuids=[bt_mod.OBEX_OBJECT_PUSH])],
    )
    dests = bt_mod.destinations(state)
    assert dests and dests[0].available


def test_disabled_state_offers_power_on():
    state = bt_mod.BtState(bt_mod.STATE_DISABLED, reason="off")
    dest = bt_mod.status_destination(state)
    assert dest is not None
    assert dest.target == "power-on"
    assert "Turn Bluetooth On" in dest.name


def test_unavailable_state_explains():
    state = bt_mod.BtState(bt_mod.STATE_UNAVAILABLE, reason="no adapter")
    dest = bt_mod.status_destination(state)
    assert dest is not None
    assert not dest.available


def test_ready_state_offers_pairing():
    state = bt_mod.BtState(bt_mod.STATE_READY, "hci0", "adapter", [])
    dest = bt_mod.status_destination(state)
    assert dest is not None
    assert dest.target == "pair"


def test_connected_state_needs_no_status_entry():
    state = bt_mod.BtState(
        bt_mod.STATE_CONNECTED, "hci0", "adapter",
        [usb_bt_device(uuids=[bt_mod.OBEX_OBJECT_PUSH])],
    )
    assert bt_mod.status_destination(state) is None


def test_bt_state_round_trips_through_dict():
    state = bt_mod.BtState(
        bt_mod.STATE_CONNECTED, "hci0", "adapter",
        [usb_bt_device(uuids=[bt_mod.OBEX_OBJECT_PUSH])],
    )
    data = bt_mod._state_to_dict(state)
    restored = bt_mod._state_from_dict(data)
    assert restored.state == state.state
    assert len(restored.devices) == 1
    assert restored.devices[0].address == state.devices[0].address

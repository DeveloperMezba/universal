"""Universal Send: the "Send to" submenu, built live on every right-click."""

import subprocess
import sys
import time

from gi.repository import Gio, GObject, Nemo

ROOT = "@USEND_ROOT@"
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from usend import config, sendto  # noqa: E402

CACHE_SECONDS = 2  # Nemo asks for the menu on every selection change


def find_app(words):
    for app in Gio.AppInfo.get_all():
        app_id = (app.get_id() or "").lower()
        name = (app.get_name() or "").lower()
        if app_id == "universal-send.desktop":
            continue
        if any(w in app_id or w in name for w in words):
            return app
    return None


class UniversalSend(GObject.GObject, Nemo.MenuProvider):
    def __init__(self):
        super().__init__()
        self._cache = (0.0, None)
        self._serial = 0

    def _model(self):
        stamp, model = self._cache
        if model is None or time.monotonic() - stamp > CACHE_SECONDS:
            usb, drives = sendto.storage()
            model = (usb, drives, sendto.bluetooth_model())
            self._cache = (time.monotonic(), model)
        return model

    def _item(self, label, icon="", action=None, arg="", files=(), tip=""):
        self._serial += 1
        item = Nemo.MenuItem(
            name=f"UniversalSend::{self._serial}",
            label=label.replace("_", "__"), tip=tip, icon=icon,
        )
        if action:
            item.connect("activate", self._run, action, arg, list(files))
        else:
            item.set_property("sensitive", False)
        return item

    def _submenu(self, parent, label, icon):
        item = self._item(label, icon)
        item.set_property("sensitive", True)
        parent.append_item(item)
        menu = Nemo.Menu()
        item.set_submenu(menu)
        return menu

    def _run(self, _item, action, arg, files):
        self._cache = (0.0, None)
        subprocess.Popen(
            [sys.executable if sys.executable.endswith("python3") else "/usr/bin/python3",
             f"{ROOT}/bin/usend", "sendto", action, arg, *files],
            start_new_session=True,
        )

    def get_file_items(self, window, files):
        paths = [f.get_location().get_path() for f in files]
        if not paths or not all(paths):
            return []
        usb, drives, bt = self._model()

        top = self._item("Send to", "document-send-symbolic")
        top.set_property("sensitive", True)
        root = Nemo.Menu()
        top.set_submenu(root)

        for title, icon, entries, empty in (
            ("USB", "drive-removable-media-symbolic", usb, "No USB device connected"),
            ("Drives", "drive-harddisk-symbolic", drives, "No other drive found"),
        ):
            menu = self._submenu(root, title, icon)
            for e in entries:
                menu.append_item(self._item(e["label"], icon, e["action"], e["arg"], paths, e["tip"]))
            if not entries:
                menu.append_item(self._item(empty))

        self._bluetooth_menu(self._submenu(root, "Bluetooth", "bluetooth-active-symbolic"), bt, paths)

        for key, label, words in sendto.SHARING_APPS:
            app = find_app(words)
            icon = app.get_icon().to_string() if app and app.get_icon() else ""
            if app:
                root.append_item(self._item(label, icon, "app", f"{key}:{app.get_id()}", paths))
            else:
                root.append_item(self._item(f"{label} (not installed)"))

        # Destinations the user added to Quick Access in Settings.
        cfg = config.load()
        for dest_id in cfg.get("quick_access", []):
            entry = config.library(cfg).get(dest_id)
            if entry and dest_id not in cfg.get("hidden", []):
                root.append_item(self._item(entry.get("name", dest_id), entry.get("icon", ""),
                                            "dest", dest_id, paths))

        self._serial += 1
        hub = Nemo.MenuItem(name=f"UniversalSend::hub{self._serial}", label="All Destinations…",
                            icon="view-app-grid-symbolic")
        hub.connect("activate", lambda *_: subprocess.Popen(
            ["/usr/bin/python3", f"{ROOT}/bin/usend", "hub", *paths], start_new_session=True))
        root.append_item(hub)
        return [top]

    def _bluetooth_menu(self, menu, bt, paths):
        icon = "bluetooth-active-symbolic"
        if bt["state"] == "unavailable":
            menu.append_item(self._item("No Bluetooth adapter"))
            return
        if bt["state"] == "disabled":
            menu.append_item(self._item("Turn Bluetooth On", icon, "power-on"))
            return
        menu.append_item(self._item("Connected" if bt["connected"] else "No device connected"))
        for name, address in bt["connected"]:
            menu.append_item(self._item(name, icon, "bluetooth", address, paths))
        for name in bt["audio_only"]:
            menu.append_item(self._item(f"{name} (cannot receive files)"))
        if bt["paired"]:
            menu.append_item(self._item("Paired"))
            for name, address in bt["paired"]:
                menu.append_item(self._item(name, icon, "bluetooth", address, paths))
        menu.append_item(self._item("Pair New Device…", "list-add-symbolic", "pair"))

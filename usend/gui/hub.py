"""The More Destinations window.

A compact, category-organised discovery surface for the current selection.  It
loads discovery lazily: the window paints immediately with a status line, then
fills in as each category is scanned, so it never feels frozen on slow storage.
"""

from __future__ import annotations

import threading

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402
from gi.repository import Gdk, GLib  # noqa: E402

from .. import config, log, menugen, notify
from ..destinations import registry
from ..destinations.base import CATEGORY_LABELS, CATEGORY_ORDER, Destination
from . import widgets

log = log.get("hub")

CATEGORY_ICONS = {
    "storage": "drive-removable-media-symbolic",
    "network": "network-workgroup-symbolic",
    "cloud": "folder-remote-symbolic",
    "apps": "application-x-executable-symbolic",
}


def _add_extras(grouped: dict) -> None:
    """Unmounted drives, paired Bluetooth devices and "Pair New Device"."""
    from .. import sendto

    def entry(category, name, subtitle, icon, action, arg):
        grouped.setdefault(category, []).append(Destination(
            id=f"x-{action}-{arg}", kind="extra", name=name, category=category,
            subtitle=subtitle, icon=icon, source="sendto",
            payload={"action": action, "arg": arg},
        ))

    usb_items, drives = sendto.storage()
    for item in usb_items + drives:
        if item["action"] == "mount-copy":
            entry("storage", item["label"], item["tip"], "drive-harddisk-symbolic",
                  item["action"], item["arg"])
    bt = sendto.bluetooth_model()
    for name, address in bt["paired"]:
        entry("network", name, "Bluetooth · paired", "bluetooth-active-symbolic", "bluetooth", address)
    if bt["connected"]:
        entry("network", "Pair New Device", "Open Bluetooth pairing", "list-add-symbolic", "pair", "-")


class HubWindow(Gtk.Window):
    def __init__(self, files: list[str]) -> None:
        super().__init__(title="Universal Send")
        self.files = list(files)
        self.cfg = config.load()
        self._search = ""
        self._rows: list[Gtk.Widget] = []
        self._loading = True

        self.set_default_size(460, 580)
        self.set_size_request(380, 360)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_type_hint(Gdk.WindowTypeHint.DIALOG)
        self.get_style_context().add_class("usend-window")
        self.set_icon_name("document-send-symbolic")

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(outer)

        header = widgets.Header("Universal Send", "Choose a destination")
        gear = Gtk.Button()
        gear.set_relief(Gtk.ReliefStyle.NONE)
        gear.get_style_context().add_class("usend-flat")
        gear.add(Gtk.Image.new_from_icon_name("emblem-system-symbolic", Gtk.IconSize.BUTTON))
        gear.set_tooltip_text("Manage destinations")
        gear.connect("clicked", self._open_settings)
        header.pack_end(gear, False, False, 0)
        outer.pack_start(header, False, False, 0)

        outer.pack_start(widgets.SelectionBar(self.files), False, False, 0)

        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text("Search destinations")
        self.search.get_style_context().add_class("usend-search")
        self.search.set_margin_start(14)
        self.search.set_margin_end(14)
        self.search.set_margin_bottom(8)
        self.search.connect("search-changed", self._on_search)
        outer.pack_start(self.search, False, False, 0)

        self.scroll = widgets.ScrollArea()
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.content.set_margin_start(10)
        self.content.set_margin_end(10)
        self.content.set_margin_bottom(10)
        self.scroll.add(self.content)
        outer.pack_start(self.scroll, True, True, 0)

        self.status_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.status_bar.get_style_context().add_class("usend-toolbar")
        self.status_label = widgets.label("Loading destinations…", css="usend-row-sub")
        self.status_bar.pack_start(self.status_label, True, True, 0)

        refresh_button = Gtk.Button()
        refresh_button.set_relief(Gtk.ReliefStyle.NONE)
        refresh_button.get_style_context().add_class("usend-flat")
        refresh_button.add(Gtk.Image.new_from_icon_name("view-refresh-symbolic", Gtk.IconSize.BUTTON))
        refresh_button.set_tooltip_text("Rescan destinations")
        refresh_button.connect("clicked", self._on_refresh)
        self.status_bar.pack_end(refresh_button, False, False, 0)
        outer.pack_start(self.status_bar, False, False, 0)

        self.connect("key-press-event", self._on_key)

        self._show_skeleton()
        GLib.idle_add(self._start_load)

    # --- loading ---------------------------------------------------------

    def _show_skeleton(self) -> None:
        for child in self.content.get_children():
            child.destroy()
        for category in CATEGORY_ORDER:
            self.content.pack_start(widgets.section_label(CATEGORY_LABELS[category]), False, False, 0)
            box = widgets.card()
            placeholder = widgets.label("Scanning…", css="usend-row-sub")
            placeholder.set_margin_start(12)
            placeholder.set_margin_top(8)
            placeholder.set_margin_bottom(8)
            box.pack_start(placeholder, False, False, 0)
            self.content.pack_start(box, False, False, 0)
        self.content.show_all()

    def _start_load(self) -> bool:
        thread = threading.Thread(target=self._load_worker, daemon=True)
        thread.start()
        return False

    def _load_worker(self) -> None:
        try:
            grouped = registry.categories(self.cfg, refresh=True)
            _add_extras(grouped)
        except Exception:
            log.exception("Destination scan failed")
            grouped = {key: [] for key in CATEGORY_ORDER}
        GLib.idle_add(self._render, grouped)

    def _render(self, grouped: dict[str, list[Destination]]) -> bool:
        self._loading = False
        self._grouped = grouped
        self._rebuild()
        total = sum(len(v) for v in grouped.values())
        hidden = len(self.cfg.get("hidden", []))
        text = widgets.plural(total, "destination")
        if hidden:
            text += f" · {hidden} disabled"
        self.status_label.set_text(text)
        return False

    def _rebuild(self) -> None:
        for child in self.content.get_children():
            child.destroy()
        self._rows = []

        query = self._search.casefold().strip()
        grouped = getattr(self, "_grouped", {})
        shown = 0

        for category in CATEGORY_ORDER:
            items = grouped.get(category, [])
            if query:
                items = [
                    d for d in items
                    if query in d.name.casefold() or query in (d.subtitle or "").casefold()
                ]
            if not items:
                continue
            shown += len(items)
            self.content.pack_start(widgets.section_label(CATEGORY_LABELS[category]), False, False, 0)
            box = widgets.card()
            for dest in items:
                row = self._make_row(dest)
                box.pack_start(row, False, False, 0)
                self._rows.append(row)
            self.content.pack_start(box, False, False, 0)

        if shown == 0:
            empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            empty.get_style_context().add_class("usend-empty")
            empty.set_halign(Gtk.Align.CENTER)
            icon = Gtk.Image.new_from_icon_name("system-search-symbolic", Gtk.IconSize.DIALOG)
            empty.pack_start(icon, False, False, 0)
            message = "No destinations match your search." if query else "No destinations were found."
            empty.pack_start(widgets.label(message, css="usend-row-sub", align=Gtk.Align.CENTER), False, False, 0)
            if not query:
                hint = widgets.label(
                    "Connect a device, or add a destination in Settings.",
                    css="usend-row-sub", align=Gtk.Align.CENTER,
                )
                empty.pack_start(hint, False, False, 0)
            self.content.pack_start(empty, False, False, 0)

        self.content.pack_start(self._make_add_row(), False, False, 0)
        self.content.show_all()

    def _make_row(self, dest: Destination) -> Gtk.Widget:
        if dest.available:
            trailing = None
            if dest.id in self.cfg.get("quick_access", []):
                trailing = widgets.pill("Quick", "usend-pill-quick")
            row = widgets.DestinationRow(
                dest, on_activate=self._on_destination, trailing=trailing
            )
            row.set_tooltip_text(dest.subtitle or dest.name)
            return row
        trailing = widgets.pill("Unavailable", "usend-pill-warn")
        row = widgets.DestinationRow(dest, trailing=trailing)
        row.set_tooltip_text(dest.reason or "This destination is unavailable.")
        return row

    def _make_add_row(self) -> Gtk.Widget:
        box = widgets.card()
        button = Gtk.Button()
        button.set_relief(Gtk.ReliefStyle.NONE)
        button.get_style_context().add_class("usend-row")
        inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        inner.pack_start(
            widgets.icon_tile("list-add-symbolic", widgets.ICON_SIZE_ROW), False, False, 0
        )
        inner.pack_start(widgets.label("Add a custom destination", css="usend-row-name"), True, True, 0)
        button.add(inner)
        button.connect("clicked", lambda _b: self._open_settings(None, "custom"))
        box.pack_start(button, False, False, 0)
        return box

    # --- interactions -----------------------------------------------------

    def _on_search(self, entry: Gtk.SearchEntry) -> None:
        self._search = entry.get_text() or ""
        if not self._loading:
            self._rebuild()

    def _on_refresh(self, _button) -> None:
        self.status_label.set_text("Rescanning…")
        self._show_skeleton()
        self._start_load()

    def _on_destination(self, dest: Destination) -> None:
        from .. import dispatch

        self._hide()
        if dest.source == "sendto":
            from .. import sendto

            sendto.run(dest.payload["action"], dest.payload["arg"], self.files)
            Gtk.main_quit()
            return
        outcome = dispatch.dispatch(dest, self.files, self.cfg)
        if not outcome.ok:
            notify.error(f"Could not send to {dest.name}", widgets.friendly_error(outcome.message))
        try:
            menugen.sync(self.cfg, force=False)
        except Exception:
            pass
        Gtk.main_quit()

    def _open_settings(self, _button, section: str = "general") -> None:
        self._hide()
        try:
            from .settings import SettingsWindow

            win = SettingsWindow(section=section)
            win.connect("destroy", lambda *_: None)
            win.show_all()
            win.present()
        except Exception:
            log.exception("Could not open settings")
            notify.error("Settings could not open", "See the log for details.")

    def _hide(self) -> None:
        self.hide()
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)

    def _on_key(self, _widget, event) -> bool:
        if event.keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

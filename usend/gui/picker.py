"""Installed-application picker.

Scans ``.desktop`` entries, shows icon / name / category, supports search, and
explains *why* an application cannot be used as a send target instead of simply
hiding it.  The scan runs on a worker thread so the dialog opens instantly.
"""

from __future__ import annotations

import threading

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402
from gi.repository import GLib  # noqa: E402

from .. import log
from ..destinations import apps as apps_mod
from . import widgets

log = log.get("picker")


def _primary_category(app: apps_mod.DesktopApp) -> str:
    for cat in app.categories:
        if cat in ("FileTransfer", "Network", "Utility", "Graphics", "AudioVideo",
                   "Office", "Development", "Education", "Game"):
            return cat
    return app.categories[0] if app.categories else "Application"


class ApplicationPicker(Gtk.Dialog):
    def __init__(self, parent: Gtk.Window | None = None) -> None:
        super().__init__(title="Add an application", transient_for=parent, modal=True)
        self.set_default_size(520, 560)
        self.get_style_context().add_class("usend-window")
        self.selected: apps_mod.DesktopApp | None = None
        self._apps: list[apps_mod.DesktopApp] = []
        self._rows: list[Gtk.ListBoxRow] = []

        self.add_button("Cancel", Gtk.ResponseType.CANCEL)
        self.add_button("Add Application", Gtk.ResponseType.OK)
        ok_button = self.get_widget_for_response(Gtk.ResponseType.OK)
        if ok_button is not None:
            ok_button.get_style_context().add_class("suggested-action")
            ok_button.set_sensitive(False)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        box.set_border_width(0)
        self.get_content_area().add(box)

        header = widgets.Header("Add an application", "Choose a program that accepts files")
        box.pack_start(header, False, False, 0)

        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text("Search applications")
        self.search.get_style_context().add_class("usend-search")
        self.search.set_margin_start(14)
        self.search.set_margin_end(14)
        self.search.set_margin_bottom(8)
        self.search.connect("search-changed", self._on_search)
        box.pack_start(self.search, False, False, 0)

        self.filter_unsupported = Gtk.CheckButton(label="Show applications that cannot receive files")
        self.filter_unsupported.set_margin_start(14)
        self.filter_unsupported.set_margin_bottom(6)
        self.filter_unsupported.connect("toggled", lambda _b: self._rebuild())
        box.pack_start(self.filter_unsupported, False, False, 0)

        self.scroll = widgets.ScrollArea()
        self.listbox = Gtk.ListBox()
        self.listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.listbox.set_activate_on_single_click(False)
        self.listbox.get_style_context().add_class("usend-card")
        self.listbox.connect("row-selected", self._on_row_selected)
        self.listbox.connect("row-activated", self._on_row_activated)
        self.scroll.add(self.listbox)
        self.scroll.set_margin_start(14)
        self.scroll.set_margin_end(14)
        self.scroll.set_margin_bottom(10)
        box.pack_start(self.scroll, True, True, 0)

        self.status = widgets.label("Scanning installed applications…", css="usend-row-sub")
        self.status.set_margin_start(16)
        self.status.set_margin_bottom(8)
        box.pack_start(self.status, False, False, 0)

        self.show_all()
        threading.Thread(target=self._scan_worker, daemon=True).start()

    def _scan_worker(self) -> None:
        try:
            found = apps_mod.get_apps(refresh=True)
        except Exception:
            log.exception("Application scan failed")
            found = []
        GLib.idle_add(self._populate, found)

    def _populate(self, found: list[apps_mod.DesktopApp]) -> bool:
        self._apps = found
        self._rebuild()
        usable = len([a for a in found if a.accepts_files])
        self.status.set_text(
            f"{widgets.plural(usable, 'application')} can receive files "
            f"out of {len(found)} installed"
        )
        return False

    def _on_search(self, _entry) -> None:
        self._rebuild()

    def _rebuild(self) -> None:
        for row in self.listbox.get_children():
            self.listbox.remove(row)
        self._rows = []

        query = (self.search.get_text() or "").casefold().strip()
        show_unsupported = self.filter_unsupported.get_active()

        for app in self._apps:
            if not app.accepts_files and not show_unsupported:
                continue
            haystack = f"{app.name} {' '.join(app.categories)} {app.desktop_id}".casefold()
            if query and query not in haystack:
                continue
            self.listbox.add(self._make_row(app))

        self.listbox.show_all()
        # Re-select the previous choice if it survived the filter.
        if self.selected is not None:
            for row in self.listbox.get_children():
                if getattr(row, "app", None) is self.selected:
                    self.listbox.select_row(row)
                    break

    def _make_row(self, app: apps_mod.DesktopApp) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        row.app = app
        row.get_style_context().add_class("usend-row")

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        box.set_margin_top(3)
        box.set_margin_bottom(3)
        box.pack_start(widgets.icon_tile(app.icon, widgets.ICON_SIZE_ROW), False, False, 0)

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        text.pack_start(widgets.label(app.name, css="usend-row-name", ellipsize=True), False, False, 0)

        if app.accepts_files:
            detail = _primary_category(app)
            if app.comment:
                detail = f"{detail} · {app.comment}"
            text.pack_start(widgets.label(detail, css="usend-row-sub", ellipsize=True), False, False, 0)
        else:
            text.pack_start(widgets.label(app.reason, css="usend-row-sub", wrap=True), False, False, 0)
        box.pack_start(text, True, True, 0)

        if not app.accepts_files:
            box.pack_end(widgets.pill("Cannot receive files", "usend-pill-warn"), False, False, 0)

        row.add(box)
        return row

    def _on_row_selected(self, _listbox, row) -> None:
        ok_button = self.get_widget_for_response(Gtk.ResponseType.OK)
        if row is None:
            self.selected = None
            if ok_button is not None:
                ok_button.set_sensitive(False)
            return
        app = getattr(row, "app", None)
        self.selected = app if app is not None and app.accepts_files else None
        if ok_button is not None:
            ok_button.set_sensitive(self.selected is not None)
        if app is not None and not app.accepts_files:
            self.status.set_text(app.reason or "This application cannot receive files.")

    def _on_row_activated(self, _listbox, row) -> None:
        app = getattr(row, "app", None)
        if app is not None and app.accepts_files:
            self.selected = app
            self.response(Gtk.ResponseType.OK)

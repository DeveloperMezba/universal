"""Universal Send settings.

Sections mirror the way people think about the feature rather than the code:
General, Quick Access, Library, Applications, Storage, Bluetooth, Network,
Custom destinations, Advanced.  Every change is saved immediately and pushes a
menu regeneration, so the Nemo menu is never stale after leaving this window.
"""

from __future__ import annotations

import threading

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402
from gi.repository import Gdk, GLib  # noqa: E402

from .. import config, log, menugen, notify
from ..destinations import apps as apps_mod, registry
from ..destinations.base import CATEGORY_LABELS, Destination
from . import widgets

log = log.get("settings")

SECTIONS = [
    ("general", "General", "preferences-system-symbolic"),
    ("quick", "Quick Access", "emblem-favorite-symbolic"),
    ("library", "Destination Library", "view-grid-symbolic"),
    ("apps", "Applications", "application-x-executable-symbolic"),
    ("storage", "USB & Storage", "drive-removable-media-symbolic"),
    ("bluetooth", "Bluetooth", "bluetooth-active-symbolic"),
    ("network", "Network & Cloud", "network-workgroup-symbolic"),
    ("custom", "Custom Destinations", "list-add-symbolic"),
    ("advanced", "Advanced", "utilities-system-monitor-symbolic"),
]


class SettingsWindow(Gtk.Window):
    def __init__(self, section: str = "general") -> None:
        super().__init__(title="Universal Send Settings")
        self.cfg = config.load()
        self._section = section if any(s[0] == section for s in SECTIONS) else "general"
        self._nav_buttons: dict[str, Gtk.ToggleButton] = {}
        self._drag_source: Destination | None = None

        self.set_default_size(840, 620)
        self.set_size_request(700, 480)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.get_style_context().add_class("usend-window")
        self.set_icon_name("document-send-symbolic")

        root = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.add(root)

        nav = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        nav.get_style_context().add_class("usend-nav")
        nav.set_size_request(196, -1)

        brand = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=9)
        brand.set_margin_start(6)
        brand.set_margin_top(6)
        brand.set_margin_bottom(12)
        logo = Gtk.Image.new_from_icon_name("document-send-symbolic", Gtk.IconSize.DND)
        brand.pack_start(logo, False, False, 0)
        brand.pack_start(widgets.label("Universal Send", css="usend-row-name"), False, False, 0)
        nav.pack_start(brand, False, False, 0)

        for key, title, icon in SECTIONS:
            button = Gtk.ToggleButton()
            button.set_relief(Gtk.ReliefStyle.NONE)
            button.get_style_context().add_class("usend-nav-row")
            inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=9)
            inner.pack_start(
                Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON), False, False, 0
            )
            inner.pack_start(widgets.label(title), False, False, 0)
            button.add(inner)
            button.connect("toggled", self._on_nav_toggled, key)
            nav.pack_start(button, False, False, 0)
            self._nav_buttons[key] = button

        nav.pack_start(Gtk.Box(), True, False, 0)

        footer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        footer.set_margin_bottom(8)
        footer.set_margin_start(8)
        footer.set_margin_end(8)
        self.build_label = widgets.label("", css="usend-row-sub")
        footer.pack_start(self.build_label, False, False, 0)
        nav.pack_start(footer, False, False, 0)

        root.pack_start(nav, False, False, 0)

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        root.pack_start(right, True, True, 0)

        header_bar = Gtk.HeaderBar()
        header_bar.set_show_close_button(True)
        header_bar.set_title("Universal Send")
        header_bar.set_subtitle("Settings")
        self.set_titlebar(header_bar)

        self.title_holder = Gtk.Box()
        right.pack_start(self.title_holder, False, False, 0)

        self.scroll = widgets.ScrollArea()
        right.pack_start(self.scroll, True, True, 0)

        self.show_all()
        self._select_section(self._section)
        self.connect("destroy", lambda *_: None)

    # --- navigation -------------------------------------------------------

    def _select_section(self, key: str) -> None:
        for name, button in self._nav_buttons.items():
            button.handler_block_by_func(self._on_nav_toggled)
            button.set_active(name == key)
            button.handler_unblock_by_func(self._on_nav_toggled)
        self._section = key
        self._render_section()

    def _on_nav_toggled(self, button: Gtk.ToggleButton, key: str) -> None:
        if not button.get_active():
            return
        self._select_section(key)

    def _render_section(self) -> None:
        child = self.scroll.get_child()
        if child is not None:
            child.destroy()

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.set_margin_start(18)
        content.set_margin_end(18)
        content.set_margin_top(14)
        content.set_margin_bottom(20)
        self.scroll.add(content)

        title, subtitle = {
            "general": ("General", "How Universal Send behaves"),
            "quick": ("Quick Access", "What appears directly in the Nemo menu"),
            "library": ("Destination Library", "Every destination Universal Send knows about"),
            "apps": ("Applications", "Installed programs that can receive files"),
            "storage": ("USB & Storage", "Removable and external storage"),
            "bluetooth": ("Bluetooth", "Adapter and device status"),
            "network": ("Network & Cloud", "Mounted shares and synced folders"),
            "custom": ("Custom Destinations", "Folders, scripts and commands you added"),
            "advanced": ("Advanced", "Diagnostics and maintenance"),
        }[self._section]

        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        head.set_margin_bottom(4)
        head.pack_start(widgets.label(title, css="usend-title"), False, False, 0)
        head.pack_start(widgets.label(subtitle, css="usend-subtitle"), False, False, 0)
        content.pack_start(head, False, False, 0)

        builder = {
            "general": self._build_general,
            "quick": self._build_quick,
            "library": self._build_library,
            "apps": self._build_apps,
            "storage": self._build_storage,
            "bluetooth": self._build_bluetooth,
            "network": self._build_network,
            "custom": self._build_custom,
            "advanced": self._build_advanced,
        }[self._section]
        builder(content)

        self.build_label.set_text(f"Universal Send {__import__('usend').__version__}")
        content.show_all()

    # --- persistence ------------------------------------------------------

    def _save(self, sync_menu: bool = True) -> None:
        try:
            self.cfg = config.save(self.cfg)
        except Exception:
            log.exception("Could not save configuration")
            notify.error("Settings were not saved", "See the log for details.")
            return
        if sync_menu:
            try:
                menugen.sync(self.cfg, force=True)
                menugen.remember_fingerprint(self.cfg)
            except Exception:
                log.exception("Menu sync failed after settings change")

    # --- sections ---------------------------------------------------------

    def _switch_row(self, title: str, subtitle: str, active: bool, on_toggle) -> Gtk.Box:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        row.set_margin_top(4)
        row.set_margin_bottom(4)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        text.pack_start(widgets.label(title, css="usend-row-name"), False, False, 0)
        if subtitle:
            text.pack_start(widgets.label(subtitle, css="usend-row-sub", wrap=True), False, False, 0)
        row.pack_start(text, True, True, 0)
        switch = Gtk.Switch()
        switch.set_active(active)
        switch.set_valign(Gtk.Align.CENTER)
        switch.connect("state-set", lambda _s, state: (on_toggle(state), False)[1])
        row.pack_end(switch, False, False, 0)
        return row

    def _build_general(self, content: Gtk.Box) -> None:
        general = self.cfg.setdefault("general", {})

        card = widgets.card()
        card.set_margin_top(4)
        card.pack_start(self._switch_row(
            "Show desktop notifications",
            "Tell me when a transfer finishes or fails",
            general.get("notify", True),
            lambda state: self._set_general("notify", state),
        ), False, False, 0)
        content.pack_start(card, False, False, 0)

        label = widgets.label("Menu label", css="usend-row-name")
        label.set_margin_top(6)
        entry = Gtk.Entry()
        entry.set_text(general.get("menu_label", "Send to"))
        entry.set_width_chars(24)
        entry.connect("changed", lambda e: self._set_general("menu_label", e.get_text()))
        content.pack_start(label, False, False, 0)
        content.pack_start(entry, False, False, 0)

        content.pack_start(widgets.label("When a file with the same name exists", css="usend-row-name"), False, False, 0)
        combo = Gtk.ComboBoxText()
        for mode, text in (
            ("rename", "Keep both files (rename the new copy)"),
            ("skip", "Skip the file that already exists"),
            ("ask", "Ask me each time"),
        ):
            combo.append(mode, text)
        combo.set_active_id(general.get("conflict", "rename"))
        combo.connect("changed", lambda c: self._set_general("conflict", c.get_active_id()))
        content.pack_start(combo, False, False, 0)

        card2 = widgets.card()
        card2.pack_start(self._switch_row(
            "Show More Destinations in the menu",
            "Opens the destination browser",
            general.get("show_more", True),
            lambda state: self._set_general("show_more", state),
        ), False, False, 0)
        card2.pack_start(Gtk.Separator(), False, False, 0)
        card2.pack_start(self._switch_row(
            "USB as a submenu",
            "Group storage devices under a USB submenu",
            general.get("usb_submenu", True),
            lambda state: self._set_general("usb_submenu", state),
        ), False, False, 0)
        card2.pack_start(Gtk.Separator(), False, False, 0)
        card2.pack_start(self._switch_row(
            "Bluetooth as a submenu",
            "Group Bluetooth devices under a Bluetooth submenu",
            general.get("bluetooth_submenu", True),
            lambda state: self._set_general("bluetooth_submenu", state),
        ), False, False, 0)
        content.pack_start(card2, False, False, 0)

    def _set_general(self, key: str, value) -> None:
        self.cfg.setdefault("general", {})[key] = value
        self._save()

    def _build_quick(self, content: Gtk.Box) -> None:
        content.pack_start(widgets.label(
            "Drag to reorder. Removing an entry from Quick Access keeps it in the library.",
            css="usend-row-sub", wrap=True,
        ), False, False, 0)

        quick = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        quick.get_style_context().add_class("usend-card")
        self._quick_box = quick

        items = registry.quick_access_view(self.cfg, refresh=False)
        hidden = set(self.cfg.get("hidden", []))
        for index, dest in enumerate(items):
            if dest.id in hidden:
                continue
            quick.pack_start(self._make_quick_row(dest, index), False, False, 0)
        if not items:
            empty = widgets.label("Quick Access is empty. Add destinations from the Library.",
                                  css="usend-row-sub")
            empty.set_margin_start(12)
            empty.set_margin_top(10)
            empty.set_margin_bottom(10)
            quick.pack_start(empty, False, False, 0)
        content.pack_start(quick, False, False, 0)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        add = Gtk.Button(label="Add from Library…")
        add.connect("clicked", lambda _b: self._select_section("library"))
        restore = Gtk.Button(label="Restore Defaults")
        restore.connect("clicked", self._restore_quick)
        buttons.pack_start(add, False, False, 0)
        buttons.pack_end(restore, False, False, 0)
        content.pack_start(buttons, False, False, 0)

        limit_label = widgets.label("Maximum entries shown in the menu (0 = show all)",
                                    css="usend-row-name")
        limit_label.set_margin_top(10)
        content.pack_start(limit_label, False, False, 0)
        adjustment = Gtk.Adjustment(
            value=int(self.cfg.get("general", {}).get("quick_limit", 0)),
            lower=0, upper=40, step_increment=1, page_increment=5,
        )
        spin = Gtk.SpinButton(adjustment=adjustment, climb_rate=1, digits=0)
        spin.connect("value-changed", lambda s: self._set_general("quick_limit", int(s.get_value())))
        content.pack_start(spin, False, False, 0)

    def _make_quick_row(self, dest: Destination, index: int) -> Gtk.Widget:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.get_style_context().add_class("usend-row")
        row.set_margin_top(1)
        row.set_margin_bottom(1)

        handle = Gtk.Image.new_from_icon_name("open-menu-symbolic", Gtk.IconSize.BUTTON)
        handle.get_style_context().add_class("usend-handle")
        row.pack_start(handle, False, False, 0)
        row.pack_start(widgets.icon_tile(dest.icon, 22), False, False, 0)

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        text.pack_start(widgets.label(dest.name, css="usend-row-name", ellipsize=True), False, False, 0)
        if dest.subtitle:
            text.pack_start(widgets.label(dest.subtitle, css="usend-row-sub", ellipsize=True), False, False, 0)
        row.pack_start(text, True, True, 0)

        up = Gtk.Button.new_from_icon_name("go-up-symbolic", Gtk.IconSize.BUTTON)
        up.set_relief(Gtk.ReliefStyle.NONE)
        up.get_style_context().add_class("usend-flat")
        up.set_tooltip_text("Move up")
        up.set_sensitive(index > 0)
        up.connect("clicked", lambda _b: self._move_quick(dest.id, -1))
        row.pack_start(up, False, False, 0)

        down = Gtk.Button.new_from_icon_name("go-down-symbolic", Gtk.IconSize.BUTTON)
        down.set_relief(Gtk.ReliefStyle.NONE)
        down.get_style_context().add_class("usend-flat")
        down.set_tooltip_text("Move down")
        down.connect("clicked", lambda _b: self._move_quick(dest.id, 1))
        row.pack_start(down, False, False, 0)

        remove = Gtk.Button.new_from_icon_name("list-remove-symbolic", Gtk.IconSize.BUTTON)
        remove.set_relief(Gtk.ReliefStyle.NONE)
        remove.get_style_context().add_class("usend-flat")
        remove.set_tooltip_text("Remove from Quick Access (keeps it in the library)")
        remove.connect("clicked", lambda _b: self._remove_quick(dest.id))
        row.pack_start(remove, False, False, 0)

        # Drag and drop reordering
        row.drag_source_set(Gdk.ModifierType.BUTTON1_MASK, [], Gdk.DragAction.MOVE)
        row.drag_source_set_target_list([Gtk.TargetEntry.new("usend/quick", Gtk.TargetFlags.SAME_APP, 0)])
        row.connect("drag-data-get", lambda w, ctx, data, info, t, dest=dest: data.set_text(dest.id, -1))
        row.drag_dest_set(Gtk.DestDefaults.ALL, [], Gdk.DragAction.MOVE)
        row.drag_dest_set_target_list([Gtk.TargetEntry.new("usend/quick", Gtk.TargetFlags.SAME_APP, 0)])
        row.connect("drag-data-received", self._on_quick_drop, dest)
        return row

    def _move_quick(self, dest_id: str, delta: int) -> None:
        quick = self.cfg.get("quick_access", [])
        if dest_id not in quick:
            return
        index = quick.index(dest_id)
        new_index = max(0, min(index + delta, len(quick) - 1))
        if new_index == index:
            return
        quick.insert(new_index, quick.pop(index))
        self._save()
        self._render_section()

    def _remove_quick(self, dest_id: str) -> None:
        config.remove_quick(self.cfg, dest_id)
        self._save()
        self._render_section()

    def _on_quick_drop(self, widget, context, x, y, data, info, time, target_dest) -> None:
        source_id = data.get_text()
        if not source_id or source_id == target_dest.id:
            return
        quick = self.cfg.get("quick_access", [])
        if source_id not in quick or target_dest.id not in quick:
            return
        quick.remove(source_id)
        quick.insert(quick.index(target_dest.id), source_id)
        self._save()
        self._render_section()

    def _restore_quick(self, _button) -> None:
        config.restore_default_quick(self.cfg)
        self._save()
        self._render_section()

    def _build_library(self, content: Gtk.Box) -> None:
        search = Gtk.SearchEntry()
        search.set_placeholder_text("Filter destinations")
        search.connect("search-changed", lambda e: self._fill_library(e.get_text()))
        content.pack_start(search, False, False, 0)

        self.library_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        content.pack_start(self.library_box, False, False, 0)
        self._fill_library("")

    def _fill_library(self, query: str) -> None:
        for child in self.library_box.get_children():
            child.destroy()

        query = (query or "").casefold().strip()
        grouped = registry.categories(self.cfg, refresh=False)
        quick = set(self.cfg.get("quick_access", []))
        any_shown = False

        for category in ("storage", "network", "cloud", "apps"):
            items = grouped.get(category, [])
            if query:
                items = [d for d in items
                         if query in d.name.casefold() or query in (d.subtitle or "").casefold()]
            if not items:
                continue
            any_shown = True
            self.library_box.pack_start(
                widgets.section_label(CATEGORY_LABELS.get(category, category)), False, False, 0
            )
            card = widgets.card()
            for dest in items:
                card.pack_start(self._make_library_row(dest, dest.id in quick), False, False, 0)
            self.library_box.pack_start(card, False, False, 0)

        if not any_shown:
            empty = widgets.label("No destinations found for this filter.", css="usend-row-sub")
            empty.set_margin_top(10)
            self.library_box.pack_start(empty, False, False, 0)
        self.library_box.show_all()

    def _make_library_row(self, dest: Destination, in_quick: bool) -> Gtk.Widget:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.get_style_context().add_class("usend-row")
        row.pack_start(widgets.icon_tile(dest.icon, 22), False, False, 0)

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        text.pack_start(widgets.label(dest.name, css="usend-row-name", ellipsize=True), False, False, 0)
        if dest.subtitle:
            text.pack_start(widgets.label(dest.subtitle, css="usend-row-sub", ellipsize=True), False, False, 0)
        row.pack_start(text, True, True, 0)

        if in_quick:
            row.pack_start(widgets.pill("Quick", "usend-pill-quick"), False, False, 0)
            button = Gtk.Button.new_from_icon_name("list-remove-symbolic", Gtk.IconSize.BUTTON)
            button.set_tooltip_text("Remove from Quick Access")
            button.set_relief(Gtk.ReliefStyle.NONE)
            button.get_style_context().add_class("usend-flat")
            button.connect("clicked", lambda _b: self._remove_quick(dest.id))
        else:
            button = Gtk.Button.new_from_icon_name("list-add-symbolic", Gtk.IconSize.BUTTON)
            button.set_tooltip_text("Add to Quick Access")
            button.set_relief(Gtk.ReliefStyle.NONE)
            button.get_style_context().add_class("usend-flat")
            button.connect("clicked", lambda _b: self._add_quick(dest.id))

        if not dest.available:
            button.set_sensitive(False)
        row.pack_start(button, False, False, 0)
        return row

    def _add_quick(self, dest_id: str) -> None:
        config.add_quick(self.cfg, dest_id)
        self._save()
        self._render_section()

    def _build_apps(self, content: Gtk.Box) -> None:
        content.pack_start(widgets.label(
            "Applications are discovered from .desktop entries, including Flatpak and "
            "AppImage registrations. Only programs that accept file arguments are listed.",
            css="usend-row-sub", wrap=True,
        ), False, False, 0)

        self.apps_status = widgets.label("Scanning installed applications…", css="usend-row-sub")
        content.pack_start(self.apps_status, False, False, 0)

        self.apps_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        content.pack_start(self.apps_box, False, False, 0)

        add = Gtk.Button(label="Add from installed applications…")
        add.set_margin_top(8)
        add.connect("clicked", self._pick_application)
        content.pack_start(add, False, False, 0)

        threading.Thread(target=self._load_apps, daemon=True).start()

    def _load_apps(self) -> None:
        try:
            found = apps_mod.get_apps()
        except Exception:
            found = []
        GLib.idle_add(self._show_apps, found)

    def _show_apps(self, found) -> bool:
        for child in self.apps_box.get_children():
            child.destroy()
        usable = [a for a in found if a.accepts_files]
        self.apps_status.set_text(
            f"{widgets.plural(len(usable), 'application')} can receive files"
        )
        quick = set(self.cfg.get("quick_access", []))
        card = widgets.card()
        for app in usable[:80]:
            dest = app.destination()
            card.pack_start(self._make_library_row(dest, dest.id in quick), False, False, 0)
        if not usable:
            card.pack_start(widgets.label("No applications found.", css="usend-row-sub"),
                            False, False, 0)
        self.apps_box.pack_start(card, False, False, 0)
        self.apps_box.show_all()
        return False

    def _pick_application(self, _button) -> None:
        from .picker import ApplicationPicker

        dialog = ApplicationPicker(self)
        try:
            if dialog.run() == Gtk.ResponseType.OK and dialog.selected is not None:
                app = dialog.selected
                payload = {
                    "kind": "app",
                    "id": f"app-{app.desktop_id}",
                    "name": app.name,
                    "desktop_id": app.desktop_id,
                    "desktop_path": str(app.path),
                    "exec": app.exec_line,
                    "icon": app.icon or "application-x-executable-symbolic",
                    "target": app.desktop_id,
                    "source": "custom",
                    "custom": True,
                }
                dest_id = registry.add_custom(self.cfg, payload)
                config.add_quick(self.cfg, dest_id)
                self._save()
                self._render_section()
                notify.success("Application added", f"{app.name} is now in Quick Access.")
        finally:
            dialog.destroy()

    def _build_storage(self, content: Gtk.Box) -> None:
        content.pack_start(widgets.label(
            "Universal Send detects mounted removable storage and external drives "
            "each time the menu is opened. Nothing is scanned in the background.",
            css="usend-row-sub", wrap=True,
        ), False, False, 0)

        self.storage_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        content.pack_start(self.storage_box, False, False, 0)

        refresh = Gtk.Button(label="Refresh devices")
        refresh.connect("clicked", lambda _b: self._load_storage(force=True))
        content.pack_start(refresh, False, False, 0)
        self._load_storage(force=False)

    def _load_storage(self, force: bool) -> None:
        for child in self.storage_box.get_children():
            child.destroy()
        from ..destinations import usb as usb_mod

        devices = usb_mod.get_devices(refresh=force)
        if not devices:
            empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            empty.get_style_context().add_class("usend-card")
            empty.set_margin_top(8)
            msg = widgets.label("No removable or external storage is mounted.", css="usend-row-sub")
            msg.set_margin_start(12)
            msg.set_margin_top(10)
            msg.set_margin_bottom(10)
            empty.pack_start(msg, False, False, 0)
            self.storage_box.pack_start(empty, False, False, 0)
        else:
            card = widgets.card()
            for dest in usb_mod.destinations(refresh=force):
                quick = set(self.cfg.get("quick_access", []))
                card.pack_start(self._make_library_row(dest, dest.id in quick), False, False, 0)
            self.storage_box.pack_start(card, False, False, 0)
        self.storage_box.show_all()

    def _build_bluetooth(self, content: Gtk.Box) -> None:
        from ..destinations import bluetooth as bt

        state = bt.get_state(refresh=True)
        card = widgets.card()
        card.set_margin_top(4)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        row.set_margin_top(8)
        row.set_margin_bottom(8)
        row.set_margin_start(10)
        row.set_margin_end(10)
        row.pack_start(
            widgets.icon_tile(
                "bluetooth-active-symbolic" if state.state != bt.STATE_DISABLED
                else "bluetooth-disabled-symbolic", 22
            ),
            False, False, 0,
        )
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        status_text = {
            bt.STATE_DISABLED: "Bluetooth is turned off",
            bt.STATE_READY: "Bluetooth is on · no device connected",
            bt.STATE_CONNECTED: f"{widgets.plural(len(state.connected_devices), 'device')} connected",
            bt.STATE_UNAVAILABLE: "No Bluetooth adapter found",
        }.get(state.state, state.state)
        text.pack_start(widgets.label(status_text, css="usend-row-name"), False, False, 0)
        if state.adapter_name:
            text.pack_start(widgets.label(state.adapter_name, css="usend-row-sub"), False, False, 0)
        row.pack_start(text, True, True, 0)
        card.pack_start(row, False, False, 0)

        if state.devices:
            card.pack_start(Gtk.Separator(), False, False, 0)
            for device in state.devices:
                if not device.paired and not device.connected:
                    continue
                drow = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                drow.get_style_context().add_class("usend-row")
                drow.pack_start(widgets.icon_tile("bluetooth-active-symbolic", 20), False, False, 0)
                dtext = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
                dtext.pack_start(widgets.label(device.name, css="usend-row-name"), False, False, 0)
                detail = device.address
                detail += " · connected" if device.connected else " · paired"
                if not device.can_receive:
                    detail += " · cannot receive files"
                dtext.pack_start(widgets.label(detail, css="usend-row-sub"), False, False, 0)
                drow.pack_start(dtext, True, True, 0)
                card.pack_start(drow, False, False, 0)

        content.pack_start(card, False, False, 0)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        if state.state == bt.STATE_DISABLED:
            on = Gtk.Button(label="Turn Bluetooth On")
            on.connect("clicked", self._bt_power_on)
            buttons.pack_start(on, False, False, 0)
        if state.state != bt.STATE_UNAVAILABLE:
            pair = Gtk.Button(label="Pair New Device")
            pair.connect("clicked", lambda _b: bt.open_pairing())
            buttons.pack_start(pair, False, False, 0)
        settings_button = Gtk.Button(label="Open Bluetooth Settings")
        settings_button.connect("clicked", lambda _b: bt.open_settings())
        buttons.pack_start(settings_button, False, False, 0)
        content.pack_start(buttons, False, False, 0)

        if bt.send_tool() is None:
            warn = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            warn.get_style_context().add_class("usend-selection")
            warn.set_margin_top(8)
            warn.pack_start(widgets.label("Transfer helper missing", css="usend-row-name"), False, False, 0)
            warn.pack_start(widgets.label(bt.tool_missing_reason(), css="usend-row-sub", wrap=True),
                            False, False, 0)
            content.pack_start(warn, False, False, 0)

    def _bt_power_on(self, _button) -> None:
        from ..destinations import bluetooth as bt

        if bt.power_on():
            notify.success("Bluetooth turned on")
            self._render_section()
        else:
            notify.error("Could not turn Bluetooth on",
                         "Open Bluetooth Settings to enable the adapter.")

    def _build_network(self, content: Gtk.Box) -> None:
        content.pack_start(widgets.label(
            "Network locations are listed from mounts GIO already knows about and "
            "from your Nemo bookmarks. Universal Send never scans your network.",
            css="usend-row-sub", wrap=True,
        ), False, False, 0)

        from ..destinations import cloud, network

        card = widgets.card()
        card.set_margin_top(4)
        count = 0
        for dest in network.destinations() + cloud.destinations():
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.get_style_context().add_class("usend-row")
            row.pack_start(widgets.icon_tile(dest.icon, 22), False, False, 0)
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            text.pack_start(widgets.label(dest.name, css="usend-row-name"), False, False, 0)
            text.pack_start(widgets.label(dest.subtitle, css="usend-row-sub", ellipsize=True),
                            False, False, 0)
            row.pack_start(text, True, True, 0)
            if not dest.available:
                row.pack_start(widgets.pill("Unavailable", "usend-pill-warn"), False, False, 0)
            card.pack_start(row, False, False, 0)
            count += 1

        if count == 0:
            msg = widgets.label("No network or cloud locations were found.", css="usend-row-sub")
            msg.set_margin_start(12)
            msg.set_margin_top(10)
            msg.set_margin_bottom(10)
            card.pack_start(msg, False, False, 0)

        content.pack_start(card, False, False, 0)

        add = Gtk.Button(label="Add a network location…")
        add.set_margin_top(8)
        add.connect("clicked", lambda _b: self._add_network())
        content.pack_start(add, False, False, 0)

    def _add_network(self) -> None:
        from .editor import CustomEditor

        dialog = CustomEditor(self, {"kind": "network"})
        try:
            if dialog.run() == Gtk.ResponseType.OK and dialog.result_payload:
                dest_id = registry.add_custom(self.cfg, dialog.result_payload)
                if dialog.result_payload.get("quick", True):
                    config.add_quick(self.cfg, dest_id)
                self._save()
                self._render_section()
        finally:
            dialog.destroy()

    def _build_custom(self, content: Gtk.Box) -> None:
        content.pack_start(widgets.label(
            "Add anything from automatic detection that is missing: a synced folder, "
            "a script, or a command that takes file paths.",
            css="usend-row-sub", wrap=True,
        ), False, False, 0)

        add = Gtk.Button(label="Add Custom Destination…")
        add.get_style_context().add_class("suggested-action")
        add.connect("clicked", lambda _b: self._create_custom())
        content.pack_start(add, False, False, 0)

        self.custom_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        content.pack_start(self.custom_box, False, False, 0)
        self._fill_custom()

    def _fill_custom(self) -> None:
        for child in self.custom_box.get_children():
            child.destroy()

        library = config.library(self.cfg)
        entries = [(k, v) for k, v in library.items() if v.get("custom")]
        if not entries:
            msg = widgets.label("No custom destinations yet.", css="usend-row-sub")
            msg.set_margin_top(10)
            self.custom_box.pack_start(msg, False, False, 0)
            self.custom_box.show_all()
            return

        quick = set(self.cfg.get("quick_access", []))
        hidden = set(self.cfg.get("hidden", []))
        card = widgets.card()
        for dest_id, entry in entries:
            dest = Destination(
                id=dest_id,
                kind=entry.get("kind", "folder"),
                name=entry.get("name", dest_id),
                icon=entry.get("icon", "folder-symbolic"),
                subtitle=entry.get("path") or entry.get("command") or entry.get("desktop_id", ""),
                available=dest_id not in hidden,
            )
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.get_style_context().add_class("usend-row")
            row.pack_start(widgets.icon_tile(dest.icon, 22), False, False, 0)
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            text.pack_start(widgets.label(dest.name, css="usend-row-name"), False, False, 0)
            text.pack_start(widgets.label(dest.subtitle, css="usend-row-sub", ellipsize=True),
                            False, False, 0)
            row.pack_start(text, True, True, 0)

            if dest_id in hidden:
                row.pack_start(widgets.pill("Disabled", "usend-pill-off"), False, False, 0)
            if dest_id in quick:
                row.pack_start(widgets.pill("Quick", "usend-pill-quick"), False, False, 0)

            edit = Gtk.Button.new_from_icon_name("document-edit-symbolic", Gtk.IconSize.BUTTON)
            edit.set_relief(Gtk.ReliefStyle.NONE)
            edit.get_style_context().add_class("usend-flat")
            edit.set_tooltip_text("Edit")
            edit.connect("clicked", lambda _b, d=dest_id: self._edit_custom(d))
            row.pack_start(edit, False, False, 0)

            toggle = Gtk.Button.new_from_icon_name(
                "media-playback-start-symbolic" if dest_id in hidden else "media-playback-pause-symbolic",
                Gtk.IconSize.BUTTON,
            )
            toggle.set_relief(Gtk.ReliefStyle.NONE)
            toggle.get_style_context().add_class("usend-flat")
            toggle.set_tooltip_text("Enable" if dest_id in hidden else "Disable")
            toggle.connect("clicked", lambda _b, d=dest_id: self._toggle_custom(d))
            row.pack_start(toggle, False, False, 0)

            remove = Gtk.Button.new_from_icon_name("user-trash-symbolic", Gtk.IconSize.BUTTON)
            remove.set_relief(Gtk.ReliefStyle.NONE)
            remove.get_style_context().add_class("usend-flat")
            remove.set_tooltip_text("Remove")
            remove.connect("clicked", lambda _b, d=dest_id: self._remove_custom(d))
            row.pack_start(remove, False, False, 0)

            card.pack_start(row, False, False, 0)
        self.custom_box.pack_start(card, False, False, 0)
        self.custom_box.show_all()

    def _create_custom(self) -> None:
        from .editor import CustomEditor

        dialog = CustomEditor(self)
        try:
            if dialog.run() == Gtk.ResponseType.OK and dialog.result_payload:
                dest_id = registry.add_custom(self.cfg, dialog.result_payload)
                if dialog.result_payload.get("quick", True):
                    config.add_quick(self.cfg, dest_id)
                self._save()
                self._render_section()
                notify.success("Destination added", dialog.result_payload.get("name", ""))
        finally:
            dialog.destroy()

    def _edit_custom(self, dest_id: str) -> None:
        from .editor import CustomEditor

        entry = config.library(self.cfg).get(dest_id)
        if not entry:
            return
        dialog = CustomEditor(self, {**entry, "id": dest_id})
        try:
            if dialog.run() == Gtk.ResponseType.OK and dialog.result_payload:
                payload = dialog.result_payload
                payload["id"] = dest_id
                self.cfg.setdefault("library", {})[dest_id] = payload
                if payload.get("quick"):
                    config.add_quick(self.cfg, dest_id)
                self._save()
                self._render_section()
        finally:
            dialog.destroy()

    def _toggle_custom(self, dest_id: str) -> None:
        hidden = set(self.cfg.get("hidden", []))
        config.set_enabled(self.cfg, dest_id, dest_id in hidden)
        self._save()
        self._render_section()

    def _remove_custom(self, dest_id: str) -> None:
        entry = config.library(self.cfg).get(dest_id, {})
        dialog = Gtk.MessageDialog(
            transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
            text=f"Remove “{entry.get('name', dest_id)}”?",
        )
        dialog.format_secondary_text(
            "This removes the destination from Universal Send only. "
            "The application or folder itself is not touched."
        )
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        remove = dialog.add_button("Remove", Gtk.ResponseType.OK)
        remove.get_style_context().add_class("destructive-action")
        if dialog.run() == Gtk.ResponseType.OK:
            config.remove_from_library(self.cfg, dest_id)
            self._save()
            self._render_section()
        dialog.destroy()

    def _build_advanced(self, content: Gtk.Box) -> None:
        card = widgets.card()
        card.set_margin_top(4)
        row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        row.set_margin_start(12)
        row.set_margin_top(10)
        row.set_margin_bottom(10)
        row.pack_start(widgets.label("Configuration file", css="usend-row-name"), False, False, 0)
        row.pack_start(widgets.label(str(config.paths.config_file()), css="usend-row-sub", wrap=True),
                       False, False, 0)
        card.pack_start(row, False, False, 0)
        card.pack_start(Gtk.Separator(), False, False, 0)
        row2 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        row2.set_margin_start(12)
        row2.set_margin_top(10)
        row2.set_margin_bottom(10)
        row2.pack_start(widgets.label("Log file", css="usend-row-name"), False, False, 0)
        row2.pack_start(widgets.label(str(config.paths.log_file()), css="usend-row-sub", wrap=True),
                        False, False, 0)
        card.pack_start(row2, False, False, 0)
        content.pack_start(card, False, False, 0)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        resync = Gtk.Button(label="Rebuild Nemo menu")
        resync.connect("clicked", self._force_resync)
        buttons.pack_start(resync, False, False, 0)

        reset = Gtk.Button(label="Restore default Quick Access")
        reset.connect("clicked", self._restore_quick)
        buttons.pack_start(reset, False, False, 0)
        content.pack_start(buttons, False, False, 0)

        self.diagnostic = widgets.label("", css="usend-row-sub", wrap=True)
        content.pack_start(self.diagnostic, False, False, 0)

        run = Gtk.Button(label="Run diagnostics")
        run.connect("clicked", self._run_doctor)
        content.pack_start(run, False, False, 0)

        danger = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        danger.set_margin_top(18)
        danger.pack_start(widgets.label("Uninstall", css="usend-row-name"), False, False, 0)
        danger.pack_start(widgets.label(
            "Removes the Nemo menu integration. Your destinations and settings are kept.",
            css="usend-row-sub", wrap=True,
        ), False, False, 0)
        uninstall = Gtk.Button(label="Remove Nemo integration…")
        uninstall.connect("clicked", self._uninstall)
        danger.pack_start(uninstall, False, False, 0)
        content.pack_start(danger, False, False, 0)

    def _force_resync(self, _button) -> None:
        try:
            summary = menugen.sync(self.cfg, force=True)
            menugen.remember_fingerprint(self.cfg)
            notify.success("Menu rebuilt", f"{summary['items']} entries")
        except Exception as exc:
            notify.error("Menu rebuild failed", str(exc))

    def _run_doctor(self, _button) -> None:
        from .doctor import run_checks

        report = run_checks()
        failed = [c for c in report["checks"] if not c["ok"]]
        if not failed:
            self.diagnostic.set_text("All checks passed.")
            return
        lines = [f"{c['name']}: {c['detail']}" for c in failed[:6]]
        self.diagnostic.set_text("\n".join(lines))

    def _uninstall(self, _button) -> None:
        dialog = Gtk.MessageDialog(
            transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE, text="Remove the Nemo integration?",
        )
        dialog.format_secondary_text(
            "The Send to menu disappears from Nemo. Your configuration and custom "
            "destinations stay on disk, so reinstalling restores everything."
        )
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        go = dialog.add_button("Remove", Gtk.ResponseType.OK)
        go.get_style_context().add_class("destructive-action")
        if dialog.run() == Gtk.ResponseType.OK:
            menugen.remove_all()
            notify.success("Nemo integration removed",
                           "Run “usend install” to bring it back.")
            self.close()
        dialog.destroy()

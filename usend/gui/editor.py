"""Add / edit a custom destination.

The editor adapts to the chosen type: only the fields that matter are shown, so
a normal user never has to understand the advanced options.
"""

from __future__ import annotations

import os

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from .. import log
from ..destinations import apps as apps_mod, custom
from ..destinations.base import (
    KIND_APP,
    KIND_COMMAND,
    KIND_FOLDER,
    KIND_NETWORK,
    KIND_SCRIPT,
)
from . import widgets

log = log.get("editor")

TYPE_LABELS = [
    ("Application", KIND_APP),
    ("Folder", KIND_FOLDER),
    ("Network location", KIND_NETWORK),
    ("Script", KIND_SCRIPT),
    ("Custom command", KIND_COMMAND),
]

DEFAULT_ICONS = {
    KIND_APP: "application-x-executable-symbolic",
    KIND_FOLDER: "folder-symbolic",
    KIND_NETWORK: "folder-remote-symbolic",
    KIND_SCRIPT: "utilities-terminal-symbolic",
    KIND_COMMAND: "application-x-executable-symbolic",
}

COMMON_ICONS = [
    "folder-symbolic", "folder-remote-symbolic", "network-server-symbolic",
    "document-send-symbolic", "drive-removable-media-symbolic",
    "application-x-executable-symbolic", "utilities-terminal-symbolic",
    "cloud-upload-symbolic", "package-x-generic-symbolic", "emblem-shared-symbolic",
]


class CustomEditor(Gtk.Dialog):
    def __init__(self, parent: Gtk.Window | None, payload: dict | None = None,
                 files: list[str] | None = None) -> None:
        delivered = list(files or [])
        editing = payload is not None
        super().__init__(
            title="Edit destination" if editing else "Add destination",
            transient_for=parent, modal=True,
        )
        self.set_default_size(500, 600)
        self.get_style_context().add_class("usend-window")
        self.payload = dict(payload or {})
        self.result_payload: dict | None = None
        self._app: apps_mod.DesktopApp | None = None

        self.add_button("Cancel", Gtk.ResponseType.CANCEL)
        self.add_button("Save", Gtk.ResponseType.OK)
        save = self.get_widget_for_response(Gtk.ResponseType.OK)
        if save is not None:
            save.get_style_context().add_class("suggested-action")

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.get_content_area().add(outer)
        outer.pack_start(
            widgets.Header(
                "Edit destination" if editing else "Add a destination",
                "Anything you can send files to",
            ),
            False, False, 0,
        )

        scroll = widgets.ScrollArea()
        form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        form.set_margin_start(16)
        form.set_margin_end(16)
        form.set_margin_bottom(16)
        scroll.add(form)
        outer.pack_start(scroll, True, True, 0)

        # Type selector
        self.type_combo = Gtk.ComboBoxText()
        for label, kind in TYPE_LABELS:
            self.type_combo.append(kind, label)
        current_kind = self.payload.get("kind", KIND_FOLDER)
        self.type_combo.set_active_id(current_kind)
        self.type_combo.connect("changed", lambda _c: self._sync_fields())
        form.pack_start(self._field("Type", self.type_combo), False, False, 0)

        # Name
        self.name_entry = Gtk.Entry()
        self.name_entry.set_text(self.payload.get("name", ""))
        self.name_entry.set_placeholder_text("Shown in the Nemo menu")
        form.pack_start(self._field("Name", self.name_entry), False, False, 0)

        # Application chooser (only for app kind)
        self.app_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.app_label = widgets.label("No application chosen", css="usend-row-sub")
        self.app_button = Gtk.Button(label="Choose…")
        self.app_button.connect("clicked", self._choose_app)
        self.app_box.pack_start(self.app_label, True, True, 0)
        self.app_box.pack_end(self.app_button, False, False, 0)
        self.app_field = self._field("Application", self.app_box)
        form.pack_start(self.app_field, False, False, 0)

        # Folder / network / script path
        self.path_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.path_entry = Gtk.Entry()
        self.path_entry.set_text(
            self.payload.get("path") or self.payload.get("uri") or self.payload.get("target") or ""
        )
        self.path_entry.set_placeholder_text("/path/to/folder")
        self.browse_button = Gtk.Button(label="Browse…")
        self.browse_button.connect("clicked", self._browse)
        self.path_box.pack_start(self.path_entry, True, True, 0)
        self.path_box.pack_end(self.browse_button, False, False, 0)
        self.path_field = self._field("Location", self.path_box)
        form.pack_start(self.path_field, False, False, 0)

        # Command
        self.command_entry = Gtk.Entry()
        self.command_entry.set_text(self.payload.get("command", ""))
        self.command_entry.set_placeholder_text("rsync -a {files} /backup")
        self.command_field = self._field("Command", self.command_entry)
        self.command_hint = widgets.label(
            "Use {files} for every selected path, {file} for the first, "
            "{dir} and {name} for its folder and name. No shell is used.",
            css="usend-row-sub", wrap=True,
        )
        form.pack_start(self.command_field, False, False, 0)
        form.pack_start(self.command_hint, False, False, 0)

        # Icon
        self.icon_button = Gtk.Button()
        self.icon_preview = widgets.icon_image(
            self.payload.get("icon", DEFAULT_ICONS.get(current_kind, "folder-symbolic"))
        )
        icon_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        icon_row.pack_start(self.icon_preview, False, False, 0)
        icon_row.pack_start(widgets.label("Change icon", css="usend-row-sub"), False, False, 0)
        self.icon_button.add(icon_row)
        self.icon_button.set_relief(Gtk.ReliefStyle.NONE)
        self.icon_button.connect("clicked", self._choose_icon)
        self.icon_name = self.payload.get("icon", DEFAULT_ICONS.get(current_kind, "folder-symbolic"))
        form.pack_start(self._field("Icon", self.icon_button), False, False, 0)

        # Add to quick access
        self.quick_check = Gtk.CheckButton(label="Add to Quick Access")
        self.quick_check.set_active(bool(self.payload.get("quick", True)))
        form.pack_start(self.quick_check, False, False, 0)

        # Test
        test_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.test_button = Gtk.Button(label="Test destination")
        self.test_button.connect("clicked", self._test)
        test_row.pack_start(self.test_button, False, False, 0)
        form.pack_start(test_row, False, False, 0)

        self.feedback = widgets.label("", css="usend-row-sub", wrap=True)
        form.pack_start(self.feedback, False, False, 0)

        if editing and self.payload.get("desktop_id"):
            self._app = apps_mod.find_by_desktop_id(self.payload["desktop_id"])

        self.show_all()
        # show_all() re-shows widgets that _sync_fields() hid, so re-apply the
        # type-specific visibility afterwards.
        self._sync_fields()
        self.connect("response", self._on_response)

    # --- helpers ----------------------------------------------------------

    def _field(self, title: str, widget: Gtk.Widget) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.pack_start(widgets.label(title, css="usend-row-name"), False, False, 0)
        box.pack_start(widget, False, False, 0)
        return box

    def _current_kind(self) -> str:
        return self.type_combo.get_active_id() or KIND_FOLDER

    def _sync_fields(self) -> None:
        kind = self._current_kind()
        is_app = kind == KIND_APP
        is_path = kind in (KIND_FOLDER, KIND_SCRIPT)
        is_network = kind == KIND_NETWORK
        is_command = kind == KIND_COMMAND

        self.app_field.set_visible(is_app)
        self.path_field.set_visible(is_path or is_network)
        self.command_field.set_visible(is_command)
        self.command_hint.set_visible(is_command)
        self.browse_button.set_visible(is_path)
        self.browse_button.set_label("Browse…")

        if is_network:
            self.path_entry.set_placeholder_text("smb://server/share")
        elif kind == KIND_SCRIPT:
            self.path_entry.set_placeholder_text("/home/you/bin/send.sh")
        else:
            self.path_entry.set_placeholder_text("/path/to/folder")

        if not self.name_entry.get_text() and self._app is not None:
            self.name_entry.set_text(self._app.name)

        if is_app and self._app is not None:
            self.app_label.set_text(self._app.name)
        elif is_app:
            expected = self.payload.get("desktop_id")
            if expected:
                self.app_label.set_text(expected)
            else:
                self.app_label.set_text("No application chosen")

    def _choose_app(self, _button) -> None:
        from .picker import ApplicationPicker

        dialog = ApplicationPicker(self)
        try:
            response = dialog.run()
            if response == Gtk.ResponseType.OK and dialog.selected is not None:
                self._app = dialog.selected
                self.app_label.set_text(dialog.selected.name)
                if not self.name_entry.get_text():
                    self.name_entry.set_text(dialog.selected.name)
                if dialog.selected.icon:
                    self.icon_name = dialog.selected.icon
                    self.icon_preview.set_from_icon_name(
                        dialog.selected.icon, Gtk.IconSize.DND
                    )
        finally:
            dialog.destroy()

    def _browse(self, _button) -> None:
        kind = self._current_kind()
        if kind == KIND_SCRIPT:
            dialog = Gtk.FileChooserDialog(
                title="Choose a script", transient_for=self, action=Gtk.FileChooserAction.OPEN
            )
            dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Choose", Gtk.ResponseType.OK)
            filter_any = Gtk.FileFilter()
            filter_any.set_name("All files")
            filter_any.add_pattern("*")
            dialog.add_filter(filter_any)
        else:
            dialog = Gtk.FileChooserDialog(
                title="Choose a folder", transient_for=self, action=Gtk.FileChooserAction.SELECT_FOLDER
            )
            dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Choose", Gtk.ResponseType.OK)
        try:
            if dialog.run() == Gtk.ResponseType.OK:
                chosen = dialog.get_filename()
                if chosen:
                    self.path_entry.set_text(chosen)
                    if not self.name_entry.get_text():
                        self.name_entry.set_text(os.path.basename(chosen.rstrip("/")) or chosen)
        finally:
            dialog.destroy()

    def _choose_icon(self, button) -> None:
        popover = Gtk.Popover.new(button)
        grid = Gtk.Grid()
        grid.set_row_spacing(2)
        grid.set_column_spacing(2)
        grid.set_margin_top(8)
        grid.set_margin_bottom(8)
        grid.set_margin_start(8)
        grid.set_margin_end(8)
        for index, name in enumerate(COMMON_ICONS):
            item = Gtk.Button()
            item.set_relief(Gtk.ReliefStyle.NONE)
            item.add(widgets.icon_image(name, 24))
            item.set_tooltip_text(name)

            def pick(_b, icon=name):
                self.icon_name = icon
                self.icon_preview.set_from_icon_name(icon, Gtk.IconSize.DND)
                popover.popdown()

            item.connect("clicked", pick)
            grid.attach(item, index % 5, index // 5, 1, 1)
        popover.add(grid)
        popover.show_all()
        popover.popup()

    def _build_payload(self) -> dict:
        kind = self._current_kind()
        payload = dict(self.payload)
        payload["kind"] = kind
        payload["name"] = self.name_entry.get_text().strip()
        payload["icon"] = self.icon_name or DEFAULT_ICONS.get(kind, "folder-symbolic")

        if kind == KIND_APP:
            app = self._app
            if app is None and payload.get("desktop_id"):
                app = apps_mod.find_by_desktop_id(payload["desktop_id"])
            if app is not None:
                payload["desktop_id"] = app.desktop_id
                payload["desktop_path"] = str(app.path)
                payload["exec"] = app.exec_line
                payload["multi"] = app.multi_file
                payload["target"] = app.desktop_id
                payload["subtitle"] = app.comment or "Application"
            payload.pop("path", None)
            payload.pop("command", None)
        elif kind in (KIND_FOLDER, KIND_SCRIPT):
            payload["path"] = self.path_entry.get_text().strip()
            payload["target"] = payload["path"]
            payload.pop("command", None)
        elif kind == KIND_NETWORK:
            payload["path"] = self.path_entry.get_text().strip()
            payload["uri"] = payload["path"]
            payload["target"] = payload["path"]
            payload.pop("command", None)
        elif kind == KIND_COMMAND:
            payload["command"] = self.command_entry.get_text().strip()
            payload["target"] = payload["command"]
            payload.pop("path", None)

        payload["custom"] = True
        payload["source"] = "custom"
        return payload

    def _test(self, _button) -> None:
        payload = self._build_payload()
        ok, message = custom.test(payload, [])
        self.feedback.set_text(message)
        self.feedback.set_text(message)
        if ok:
            self.feedback.get_style_context().add_class("usend-row-sub")
        else:
            widgets.pill("", "usend-pill-warn")

    def _on_response(self, _dialog, response) -> None:
        if response != Gtk.ResponseType.OK:
            return
        payload = self._build_payload()
        ok, message = custom.validate(payload)
        if not ok:
            self.feedback.set_text("⚠ " + message)
            self.stop_emission_by_name("response")
            return
        payload["quick"] = self.quick_check.get_active()
        self.result_payload = payload

"""Reusable GTK widgets for the Universal Send windows.

Everything is built from plain GTK3 widgets.  No libadwaita, no WebKit: on the
target machine every extra library costs both RAM and start-up time.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Iterable

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gtk  # noqa: E402  (loads GTK3, which pins GDK 3)
from gi.repository import Gdk, GLib, Pango  # noqa: E402

from .. import paths, util  # noqa: E402
from ..util import human_size, plural  # noqa: E402,F401

ICON_SIZE_ROW = 26


def load_css() -> Gtk.CssProvider | None:
    """Attach the stylesheet once.  Failure is non-fatal."""
    css_path = Path(__file__).with_name("style.css")
    if not css_path.exists():
        return None
    provider = Gtk.CssProvider()
    try:
        provider.load_from_path(str(css_path))
        screen = Gdk.Screen.get_default()
        if screen is not None:
            Gtk.StyleContext.add_provider_for_screen(
                screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
    except Exception:
        return None
    return provider


def icon_image(name: str, size: int = ICON_SIZE_ROW) -> Gtk.Image:
    image = Gtk.Image()
    theme = Gtk.IconTheme.get_default()
    if name and theme is not None and theme.has_icon(name):
        image.set_from_icon_name(name, Gtk.IconSize.DND if size >= 24 else Gtk.IconSize.BUTTON)
        image.set_pixel_size(size)
    elif name and Path(name).exists():
        try:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(name, size, size, True)
            image.set_from_pixbuf(pixbuf)
        except Exception:
            image.set_from_icon_name("application-x-executable-symbolic", Gtk.IconSize.DND)
    else:
        image.set_from_icon_name("application-x-executable-symbolic", Gtk.IconSize.DND)
    return image


def icon_tile(name: str, size: int = ICON_SIZE_ROW) -> Gtk.Widget:
    box = Gtk.Box()
    box.get_style_context().add_class("usend-tile")
    box.set_size_request(size + 12, size + 12)
    box.set_halign(Gtk.Align.CENTER)
    box.set_valign(Gtk.Align.CENTER)
    img = icon_image(name, size)
    box.pack_start(img, True, True, 0)
    return box


def label(text: str, *, css: str | None = None, align: Gtk.Align = Gtk.Align.START,
          ellipsize: bool = False, wrap: bool = False) -> Gtk.Label:
    widget = Gtk.Label(label=text)
    widget.set_xalign(0.0 if align == Gtk.Align.START else 0.5)
    widget.set_halign(align)
    if ellipsize:
        widget.set_ellipsize(Pango.EllipsizeMode.END)
        widget.set_max_width_chars(40)
    if wrap:
        widget.set_line_wrap(True)
        widget.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    if css:
        widget.get_style_context().add_class(css)
    return widget


def pill(text: str, css: str = "usend-pill-off") -> Gtk.Label:
    widget = label(text, css="usend-pill")
    widget.get_style_context().add_class(css)
    return widget


def separator() -> Gtk.Widget:
    return Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)


def card(*children: Gtk.Widget, spacing: int = 2) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
    box.get_style_context().add_class("usend-card")
    for child in children:
        box.pack_start(child, False, False, 0)
    return box


def section_label(text: str) -> Gtk.Label:
    return label(text.upper(), css="usend-section-label")


class DestinationRow(Gtk.Button):
    """A single destination, rendered as a compact, hoverable row."""

    def __init__(
        self,
        dest,
        *,
        on_activate: Callable[[object], None] | None = None,
        trailing: Gtk.Widget | None = None,
        draggable: bool = False,
        on_drag_begin: Callable[[Gtk.Widget, Gdk.DragContext], None] | None = None,
        on_drag_data: Callable[[Gtk.Widget, Gdk.DragContext, Gtk.SelectionData, int, int, int], None] | None = None,
    ) -> None:
        super().__init__()
        self.dest = dest
        self.set_relief(Gtk.ReliefStyle.NONE)
        self.get_style_context().add_class("usend-row")
        self.set_can_focus(True)

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        box.set_margin_top(1)
        box.set_margin_bottom(1)

        box.pack_start(icon_tile(dest.icon, ICON_SIZE_ROW), False, False, 0)

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        name = label(dest.display_name, css="usend-row-name", ellipsize=True)
        text.pack_start(name, False, False, 0)
        if dest.subtitle:
            text.pack_start(label(dest.subtitle, css="usend-row-sub", ellipsize=True), False, False, 0)
        box.pack_start(text, True, True, 0)

        if trailing is not None:
            box.pack_end(trailing, False, False, 0)

        if not dest.available:
            self.set_sensitive(False)
            if dest.reason:
                self.set_tooltip_text(dest.reason)

        self.add(box)

        if on_activate is not None:
            self.connect("clicked", lambda _b: on_activate(dest))

        if draggable:
            self.drag_source_set(
                Gdk.ModifierType.BUTTON1_MASK, [], Gdk.DragAction.MOVE
            )
            target = Gtk.TargetEntry.new("usend/row", Gtk.TargetFlags.SAME_APP, 0)
            self.drag_source_set_target_list([target])
            if on_drag_begin is not None:
                self.connect("drag-begin", on_drag_begin)
            if on_drag_data is not None:
                self.connect("drag-data-get", on_drag_data)


class ScrollArea(Gtk.ScrolledWindow):
    def __init__(self, *, hscroll: bool = False) -> None:
        super().__init__()
        self.set_policy(
            Gtk.PolicyType.AUTOMATIC if hscroll else Gtk.PolicyType.NEVER,
            Gtk.PolicyType.AUTOMATIC,
        )
        self.set_overlay_scrolling(True)
        self.get_style_context().add_class("usend-scroll")
        self.set_kinetic_scrolling(False)
        self.set_shadow_type(Gtk.ShadowType.NONE)


class Header(Gtk.Box):
    """Title, subtitle and an optional trailing widget."""

    def __init__(self, title: str, subtitle: str = "", trailing: Gtk.Widget | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.get_style_context().add_class("usend-header")

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        self.title_label = label(title, css="usend-title")
        text.pack_start(self.title_label, False, False, 0)
        self.subtitle_label = label(subtitle, css="usend-subtitle", ellipsize=False)
        if subtitle:
            text.pack_start(self.subtitle_label, False, False, 0)
        self.pack_start(text, True, True, 0)

        if trailing is not None:
            self.pack_end(trailing, False, False, 0)

    def set_subtitle(self, text: str) -> None:
        self.subtitle_label.set_text(text)
        self.subtitle_label.set_visible(bool(text))


class SelectionBar(Gtk.Box):
    """Shows what will be sent, so the user never has to re-select files."""

    def __init__(self, files: Iterable[str]) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.get_style_context().add_class("usend-selection")
        self.set_margin_start(14)
        self.set_margin_end(14)
        self.set_margin_bottom(8)

        file_list = list(files)
        icon = Gtk.Image.new_from_icon_name("document-send-symbolic", Gtk.IconSize.BUTTON)
        icon.get_style_context().add_class("usend-selection-icon")
        self.pack_start(icon, False, False, 0)

        if file_list:
            if len(file_list) == 1:
                name = Path(file_list[0]).name or file_list[0]
                text = f"Send “{util.ellipsize(name, 44)}”"
                tip = file_list[0]
            else:
                text = f"Send {util.plural(len(file_list), 'item')}"
                tip = "\n".join(file_list[:20])
                if len(file_list) > 20:
                    tip += f"\n… and {len(file_list) - 20} more"
            summary = label(text, css="usend-row-name")
        else:
            summary = label("No files selected", css="usend-row-sub")
            tip = "Open the Hub from Nemo to send a selection."

        self.pack_start(summary, True, True, 0)
        self.set_tooltip_text(tip)


def friendly_error(message: str) -> str:
    """Turn technical failures into sentences."""
    text = (message or "").strip()
    low = text.lower()
    if "no such file" in low:
        return "A selected file no longer exists."
    if "permission denied" in low:
        return "Permission denied. Check the file's permissions."
    if "no space left" in low:
        return "There is not enough free space on the destination."
    if "connection" in low or "network" in low or "host" in low:
        return "The network location could not be reached."
    return text or "Something went wrong."


def run_on_idle(func, *args) -> None:
    GLib.idle_add(func, *args)

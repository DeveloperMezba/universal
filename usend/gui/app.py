"""GTK application bootstrap.

Two entry points share one process model: start, show one window, exit when it
closes.  There is deliberately no persistent window and no background loop.
"""

from __future__ import annotations

import os
import signal
import sys

from .. import log, paths

log = log.get("gui")

APP_ID = "org.cinnamon.UniversalSend"


def _prepare_gtk():
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gtk  # noqa: F401  (must load before Gdk)
    from gi.repository import Gdk, GLib

    return Gtk, Gdk, GLib


def _install_theme(Gtk) -> None:
    from . import widgets

    settings = Gtk.Settings.get_default()
    if settings is not None:
        # Prefer the desktop's own dark/light preference rather than forcing one.
        try:
            settings.set_property("gtk-application-prefer-dark-theme", settings.get_property(
                "gtk-application-prefer-dark-theme"
            ))
        except Exception:
            pass
    widgets.load_css()


def _application(name: str):
    Gtk, Gdk, GLib = _prepare_gtk()
    app = Gtk.Application(application_id=APP_ID, flags=0)

    def on_activate(application):
        pass

    app.connect("activate", on_activate)
    return app, Gtk, GLib


def _single_instance(role: str) -> bool:
    """True when we are the first instance for this role."""
    try:
        paths.runtime_dir().mkdir(parents=True, exist_ok=True)
        lock_path = paths.runtime_dir() / f"{role}.lock"
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        import fcntl

        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        # Keep the descriptor open for the lifetime of the process.
        _single_instance.fd = fd  # type: ignore[attr-defined]
        return True
    except OSError:
        return True


def run_hub(files: list[str]) -> int:
    return _run_window("hub", files)


def run_settings(section: str = "general") -> int:
    if not _single_instance("settings"):
        _present_existing()
        return 0
    from .settings import SettingsWindow

    return _run_window("settings", [], section=section, window_factory=SettingsWindow)


def _present_existing() -> None:
    """Ask an existing settings window to come forward (best effort)."""
    try:
        from gi.repository import Gio

        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync(
            "org.cinnamon.UniversalSend", "/org/cinnamon/UniversalSend",
            "org.freedesktop.Application", "Activate",
            None, None, Gio.DBusCallFlags.NONE, 1000, None,
        )
    except Exception:
        pass


def _run_window(role: str, files: list[str], *, section: str = "general",
                window_factory=None) -> int:
    Gtk, Gdk, GLib = _prepare_gtk()

    if not _single_instance(role):
        _present_existing()
        return 0

    _install_theme(Gtk)

    # Ctrl+C in the launching terminal should close the window, not orphan it.
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, Gtk.main_quit)
    try:
        signal.signal(signal.SIGTERM, lambda *_: Gtk.main_quit())
    except ValueError:
        pass

    try:
        if window_factory is not None:
            window = window_factory(section=section) if section else window_factory()
        else:
            from .hub import HubWindow

            window = HubWindow(files)
        window.connect("destroy", Gtk.main_quit)
        window.show_all()
        window.present()
    except Exception:
        log.exception("Could not open the %s window", role)
        from .. import notify

        notify.error("Universal Send could not open", "See the log for details.")
        return 1

    try:
        Gtk.main()
    finally:
        log.info("%s window closed", role)
    return 0

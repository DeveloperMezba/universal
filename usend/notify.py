"""Desktop notifications via libnotify, with a ``notify-send`` fallback.

No notification is ever required for correctness: every failure is also written
to the log.  Notifications are best-effort and never raise.
"""

from __future__ import annotations

import shutil
import subprocess

from . import log, paths, util

log = log.get("notify")

_notify = None
_init_failed = False


def _libnotify():
    global _notify, _init_failed
    if _notify is not None or _init_failed:
        return _notify
    try:
        import gi

        gi.require_version("Notify", "0.7")
        from gi.repository import Notify

        if not Notify.init(paths.APP_NAME):
            _init_failed = True
            return None
        _notify = Notify
        return _notify
    except Exception:
        _init_failed = True
        return None


ICONS = {
    "info": "dialog-information",
    "warning": "dialog-warning",
    "error": "dialog-error",
    "success": "emblem-ok-symbolic",
}


def send(summary: str, body: str = "", *, urgency: str = "normal", icon: str | None = None) -> None:
    """Show a notification.  Silently degrades."""
    summary = (summary or "Universal Send").strip()[:120]
    body = (body or "").strip()
    icon_name = icon or ICONS.get("info", "dialog-information")

    Notify = _libnotify()
    if Notify is not None:
        try:
            n = Notify.Notification.new(summary, body, icon_name)
            if urgency == "critical":
                n.set_urgency(Notify.Urgency.CRITICAL)
            elif urgency == "low":
                n.set_urgency(Notify.Urgency.LOW)
            n.show()
            return
        except Exception:
            log.debug("libnotify failed", exc_info=True)

    if shutil.which("notify-send"):
        argv = ["notify-send", "-a", paths.APP_NAME, "-i", icon_name]
        if urgency in ("low", "critical"):
            argv += ["-u", urgency]
        argv += [summary, body]
        try:
            subprocess.run(argv, timeout=5, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            return
        except (OSError, subprocess.SubprocessError):
            pass

    log.info("NOTIFY %s: %s", summary, body)


def error(summary: str, body: str = "") -> None:
    send(summary, body, urgency="critical", icon="dialog-error")


def warn(summary: str, body: str = "") -> None:
    send(summary, body, urgency="normal", icon="dialog-warning")


def success(summary: str, body: str = "") -> None:
    send(summary, body, urgency="low", icon="emblem-ok-symbolic")


def info(summary: str, body: str = "") -> None:
    send(summary, body, urgency="low")

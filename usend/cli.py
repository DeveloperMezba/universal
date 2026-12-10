"""Command surface used by Nemo actions and by the user in a terminal."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import config, menugen, notify, paths, transfer, util
from .log import get as _get_log

log = _get_log("cli")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="usend",
        description="Universal Send — a send-to menu for Nemo.",
    )
    parser.add_argument("--verbose", action="store_true", help="log to stderr as well")
    sub = parser.add_subparsers(dest="command", required=True)

    p_dispatch = sub.add_parser("dispatch", help="send files to a destination")
    p_dispatch.add_argument("--id", required=True, dest="dest_id")
    p_dispatch.add_argument("--kind", default="")
    p_dispatch.add_argument("files", nargs="*")

    p_sendto = sub.add_parser("sendto", help="actions of the live Nemo menu")
    p_sendto.add_argument("action")
    p_sendto.add_argument("arg")
    p_sendto.add_argument("files", nargs="*")

    p_menu = sub.add_parser("menu", help="menu maintenance")
    menu_sub = p_menu.add_subparsers(dest="menu_command", required=True)
    m_sync = menu_sub.add_parser("sync", help="regenerate Nemo menu files")
    m_sync.add_argument("--force", action="store_true")
    menu_sub.add_parser("check", help="refresh only if the environment changed")
    menu_sub.add_parser("status", help="print the generated menu model")
    menu_sub.add_parser("remove", help="remove generated menu files")

    p_hub = sub.add_parser("hub", help="open the More Destinations window")
    p_hub.add_argument("files", nargs="*")

    p_settings = sub.add_parser("settings", help="open settings")
    p_settings.add_argument("--section", default="general")

    p_bt = sub.add_parser("bluetooth", help="Bluetooth helper actions")
    bt_sub = p_bt.add_subparsers(dest="bt_command", required=True)
    bt_sub.add_parser("power-on")
    bt_sub.add_parser("settings")
    bt_sub.add_parser("pair")
    bt_sub.add_parser("missing-tool")
    bt_sub.add_parser("no-service").add_argument("--name", default="This device")
    p_send = bt_sub.add_parser("send")
    p_send.add_argument("--address", required=True)
    p_send.add_argument("files", nargs="*")

    p_notify = sub.add_parser("notify", help="explain a menu entry")
    p_notify.add_argument("--id", default="")
    p_notify.add_argument("--bluetooth-unavailable", action="store_true")

    p_detect = sub.add_parser("detect", help="print detected destinations as JSON")
    p_detect.add_argument("--refresh", action="store_true")
    p_detect.add_argument("--category", default="")

    p_doctor = sub.add_parser("doctor", help="check the installation")
    p_doctor.add_argument("--json", action="store_true")

    p_reset = sub.add_parser("reset", help="restore default configuration")
    p_reset.add_argument("--yes", action="store_true")

    p_install = sub.add_parser("install", help="install or repair the Nemo integration")
    p_install.add_argument("--prefix", default="")
    p_uninstall = sub.add_parser("uninstall", help="remove the Nemo integration")
    p_uninstall.add_argument("--purge", action="store_true",
                             help="also delete user destinations and settings")
    p_uninstall.add_argument("--yes", action="store_true")

    return parser


# --- commands ---------------------------------------------------------------

def _cmd_dispatch(args) -> int:
    from . import dispatch as dispatch_mod
    from .destinations import registry

    cfg = config.load()
    dest = registry.by_id(args.dest_id, cfg)
    if dest is None:
        notify.error("Destination unavailable",
                     "This destination no longer exists. Open More Destinations to refresh.")
        return 2
    outcome = dispatch_mod.dispatch(dest, args.files, cfg)
    if outcome.ok:
        log.info("Dispatch ok: %s", outcome.message)
        return 0
    notify.error(f"Could not send to {dest.name}", outcome.message)
    log.error("Dispatch failed: %s (%s)", outcome.message, outcome.detail)
    return 1


def _cmd_sendto(args) -> int:
    from . import sendto

    return sendto.run(args.action, args.arg, args.files)


def _cmd_menu(args) -> int:
    cfg = config.load()
    if args.menu_command == "sync":
        summary = menugen.sync(cfg, force=args.force)
        menugen.remember_fingerprint(cfg)
        print(json.dumps(summary))
        return 0
    if args.menu_command == "check":
        changed = menugen.sync_if_needed(cfg)
        print("updated" if changed else "unchanged")
        return 0
    if args.menu_command == "status":
        model = menugen.build_menu(cfg)
        print(json.dumps(menugen._flatten_for_preview(model, model.get("_writes", {})), indent=2))
        return 0
    if args.menu_command == "remove":
        menugen.remove_all()
        print("removed")
        return 0
    return 1


def _cmd_hub(args) -> int:
    from .gui.app import run_hub

    return run_hub(args.files)


def _cmd_settings(args) -> int:
    from .gui.app import run_settings

    return run_settings(args.section)


def _cmd_bluetooth(args) -> int:
    from .destinations import bluetooth as bt

    if args.bt_command == "power-on":
        if bt.power_on():
            notify.success("Bluetooth turned on", "You can now send to a paired device.")
            cfg = config.load()
            menugen.sync(cfg, force=True)
            return 0
        notify.error("Could not turn Bluetooth on",
                     "Open Bluetooth Settings to enable the adapter.")
        bt.open_settings()
        return 1
    if args.bt_command == "settings":
        bt.open_settings()
        return 0
    if args.bt_command == "pair":
        if bt.get_state().state == bt.STATE_DISABLED:
            bt.power_on()
        if bt.open_pairing():
            return 0
        notify.error("Could not open Bluetooth pairing",
                     "Install Blueman for a graphical pairing interface.")
        return 1
    if args.bt_command == "missing-tool":
        notify.warn("Bluetooth transfer helper missing", bt.tool_missing_reason())
        return 0
    if args.bt_command == "no-service":
        notify.warn(
            f"{args.name} cannot receive files",
            "The device does not advertise the OBEX Object Push service. "
            "Pair it again, or use another destination.",
        )
        return 0
    if args.bt_command == "send":
        state = bt.get_state(refresh=True)
        device = next((d for d in state.devices if d.address == args.address), None)
        if device is None:
            notify.error("Bluetooth device unavailable",
                         "The device is no longer connected. Reconnect it and try again.")
            return 1
        from .dispatch import _bluetooth_send

        outcome = _bluetooth_send(args.address, args.files, config.load(), device.name)
        if outcome.ok:
            return 0
        notify.error("Bluetooth transfer failed", outcome.message)
        return 1
    return 1


def _cmd_notify(args) -> int:
    from . import cache
    from .destinations import bluetooth as bt

    if args.bluetooth_unavailable:
        notify.error("Bluetooth is not available",
                     "No Bluetooth adapter was detected on this computer.")
        return 0
    if args.id.startswith("usb"):
        notify.info("No storage devices found",
                    "Connect a USB drive, external disk or SD card and try again.")
        return 0
    notify.info("Nothing to do")
    return 0


def _cmd_detect(args) -> int:
    from .destinations import registry as reg

    cfg = config.load()
    items = reg.discover_all(cfg, refresh=args.refresh)
    if args.category:
        items = [d for d in items if d.category == args.category]
    print(json.dumps([d.to_dict() for d in items], indent=2, ensure_ascii=False))
    return 0


def _cmd_doctor(args) -> int:
    from .gui import doctor

    report = doctor.run_checks()
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0 if report["ok"] else 1
    doctor.print_report(report)
    return 0 if report["ok"] else 1


def _cmd_reset(args) -> int:
    cfg = config.load()
    cfg["quick_access"] = [config.VIRTUAL_USB, config.VIRTUAL_BLUETOOTH, config.VIRTUAL_MORE]
    cfg["general"]["quick_limit"] = 0
    cfg["hidden"] = []
    config.save(cfg)
    menugen.sync(cfg, force=True)
    print("Quick Access restored to defaults.")
    return 0


def _cmd_install(args) -> int:
    from .install import perform_install

    return perform_install(prefix=args.prefix or None)


def _cmd_uninstall(args) -> int:
    from .install import perform_uninstall

    return perform_uninstall(purge=args.purge, assume_yes=args.yes)


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    from .log import setup as _setup_log

    _setup_log(verbose=args.verbose)

    handlers = {
        "dispatch": _cmd_dispatch,
        "sendto": _cmd_sendto,
        "menu": _cmd_menu,
        "hub": _cmd_hub,
        "settings": _cmd_settings,
        "bluetooth": _cmd_bluetooth,
        "notify": _cmd_notify,
        "detect": _cmd_detect,
        "doctor": _cmd_doctor,
        "reset": _cmd_reset,
        "install": _cmd_install,
        "uninstall": _cmd_uninstall,
    }
    handler = handlers.get(args.command)
    if handler is None:
        parser.error(f"unknown command {args.command}")
        return 2
    try:
        return handler(args)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        log.exception("Unhandled error in %s", args.command)
        notify.error("Universal Send error", str(exc)[:200])
        return 1


if __name__ == "__main__":
    sys.exit(main())

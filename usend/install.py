"""Install and uninstall.

Installation is a user-level operation: everything is written under the user's
XDG directories, so no root is required and nothing touches system packages.
A ``--prefix`` option supports a shared/system install when the user does have
root.

What install does:

1. Copies the program tree into ``~/.local/lib/universal-send`` (or the prefix).
2. Creates a launcher in ``~/.local/bin/usend``.
3. Installs icons into the hicolor theme.
4. Installs a desktop entry so the Hub is discoverable in the menu.
5. Generates the default configuration.
6. Generates the Nemo action files and the action tree.

Nothing is added to autostart, and no service is created.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from . import config, log, menugen, paths, util

log = log.get("install")

PACKAGE_FILES = ("usend", "bin", "data", "nemo")
DESKTOP_ENTRY = """[Desktop Entry]
Type=Application
Name=Universal Send
GenericName=Send files
Comment=Send files to devices, folders and applications
Exec={launcher} hub %F
Icon=document-send-symbolic
Terminal=false
Categories=Utility;FileTools;FileTransfer;
Keywords=send;share;transfer;bluetooth;usb;
MimeType=inode/directory;
StartupNotify=true
"""


def _install_root(prefix: Path | None) -> Path:
    if prefix is not None:
        return prefix / "lib" / "universal-send"
    return paths._xdg("XDG_DATA_HOME", paths.home(), ".local/share") / "universal-send"


def _bin_dir(prefix: Path | None) -> Path:
    if prefix is not None:
        return prefix / "bin"
    return paths._xdg("XDG_DATA_HOME", paths.home(), ".local/share").parent / "bin"


def _read_yes(prompt: str) -> bool:
    try:
        answer = input(f"{prompt} [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    return answer in ("y", "yes")


def perform_install(prefix: str | None = None) -> int:
    prefix_path = Path(prefix).expanduser() if prefix else None
    source_root = paths.program_root()
    target_root = _install_root(prefix_path)

    print(f"Installing Universal Send to {target_root}")

    try:
        _copy_tree(source_root, target_root)
    except OSError as exc:
        print(f"error: could not copy program files: {exc}")
        return 1

    launcher = _bin_dir(prefix_path) / "usend"
    try:
        launcher.parent.mkdir(parents=True, exist_ok=True)
        if launcher.exists() or launcher.is_symlink():
            launcher.unlink()
        launcher.symlink_to(target_root / "bin" / "usend")
        os.chmod(target_root / "bin" / "usend", 0o755)
    except OSError as exc:
        print(f"error: could not create launcher: {exc}")
        return 1

    _install_icons(prefix_path)
    _install_desktop_entry(launcher, prefix_path)

    cfg_path = paths.config_file()
    if not cfg_path.exists():
        config.ensure_exists()
        print(f"Created configuration at {cfg_path}")

    if menugen.nemo_python_present():
        _install_extension(target_root)
    else:
        print()
        print("IMPORTANT: for the live Send to menu run:")
        print("  sudo apt install nemo-python xclip")
        print("then run this install command again.")

    # Generate the menu using the installed copy so paths point at the right place.
    try:
        _generate_menu(target_root)
    except Exception as exc:
        print(f"warning: menu generation failed: {exc}")

    print()
    print("Installed.")
    print(f"  Launcher:  {launcher}")
    print(f"  Config:    {paths.config_file()}")
    print(f"  Actions:   {paths.nemo_user_actions_dir()}")
    if str(launcher.parent) not in os.environ.get("PATH", ""):
        print()
        print(f"note: add {launcher.parent} to your PATH to use the “usend” command.")
    print()
    print("Right-click a file in Nemo → Send to. If the entry does not appear,")
    print("run: nemo --quit && nemo &")
    return 0


def _copy_tree(source: Path, target: Path) -> None:
    """Copy the program tree, skipping caches and tests."""
    ignore = shutil.ignore_patterns(
        "__pycache__", "*.pyc", ".git", ".mypy_cache", "*.egg-info",
        "tests", "docs", ".pytest_cache",
    )
    target.mkdir(parents=True, exist_ok=True)
    for name in PACKAGE_FILES:
        src = source / name
        if not src.exists():
            continue
        dest = target / name
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        if src.is_dir():
            shutil.copytree(src, dest, ignore=ignore, symlinks=True)
        else:
            shutil.copy2(src, dest)


def _install_icons(prefix: Path | None) -> None:
    source = paths.bundled_icon_dir()
    if not source.is_dir():
        return
    if prefix is not None:
        base = prefix / "share" / "icons" / "hicolor"
    else:
        base = paths.icon_install_dir()
    for item in source.iterdir():
        if not item.is_file():
            continue
        # Files are named <size>x<size>/<name>.png or flat <name>.svg
        if item.suffix.lower() in (".svg", ".png"):
            size = "scalable" if item.suffix == ".svg" else "48x48"
            target_dir = base / size / "apps"
            target_dir.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(item, target_dir / item.name)
            except OSError:
                pass


def _install_desktop_entry(launcher: Path, prefix: Path | None) -> None:
    if prefix is not None:
        app_dir = prefix / "share" / "applications"
    else:
        app_dir = paths._xdg("XDG_DATA_HOME", paths.home(), ".local/share") / "applications"
    try:
        app_dir.mkdir(parents=True, exist_ok=True)
        util.atomic_write_text(
            app_dir / "universal-send.desktop",
            DESKTOP_ENTRY.format(launcher=launcher),
            mode=0o644,
        )
    except OSError as exc:
        print(f"warning: could not install desktop entry: {exc}")
        return
    if paths.which("update-desktop-database"):
        util.run(["update-desktop-database", str(app_dir)], timeout=10)


def _install_extension(installed_root: Path) -> None:
    template = (installed_root / "nemo" / "usend_extension.py").read_text(encoding="utf-8")
    target = menugen.extension_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    util.atomic_write_text(target, template.replace("@USEND_ROOT@", str(installed_root)), mode=0o644)


def _generate_menu(installed_root: Path) -> None:
    """Run menu generation inside the installed tree."""
    script = installed_root / "bin" / "usend"
    if not script.exists():
        return
    proc = util.run([paths.python_executable(), str(script), "menu", "sync", "--force"], timeout=60)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or "").strip()[:200])


def perform_uninstall(purge: bool = False, assume_yes: bool = False) -> int:
    print("This removes the Universal Send Nemo integration.")
    keep_config = True

    if purge:
        if assume_yes:
            keep_config = False
        elif not _read_yes(
            "Also delete ALL your destinations and settings? This cannot be undone."
        ):
            print("Keeping your configuration.")
        else:
            keep_config = False

    if not assume_yes and not _read_yes("Continue?"):
        print("Cancelled.")
        return 1

    # 1. Menu files first, so Nemo stops offering the menu immediately.
    try:
        menugen.extension_file().unlink(missing_ok=True)
        menugen.remove_all()
        print("Removed Nemo actions and menu tree.")
    except Exception as exc:
        print(f"warning: could not remove menu files: {exc}")

    # 2. Launcher and program files.
    removed_any = False
    for launcher in _candidate_launchers():
        try:
            if launcher.is_symlink() or launcher.exists():
                launcher.unlink()
                print(f"Removed {launcher}")
                removed_any = True
        except OSError:
            pass

    for root in _candidate_roots():
        if root.exists():
            # The program tree itself is never user data; always remove it.
            try:
                shutil.rmtree(root)
                print(f"Removed {root}")
                removed_any = True
            except OSError as exc:
                print(f"warning: could not remove {root}: {exc}")

    # 3. Desktop entry and icons.
    for app_dir in _desktop_dirs():
        entry = app_dir / "universal-send.desktop"
        try:
            if entry.exists():
                entry.unlink()
                print(f"Removed {entry}")
        except OSError:
            pass

    for icon_dir in _icon_paths():
        try:
            if icon_dir.exists():
                shutil.rmtree(icon_dir)
        except OSError:
            pass

    # 4. Configuration.
    if keep_config:
        print()
        print(f"Your destinations and settings were kept in {paths.config_dir()}.")
        print("Remove that folder to erase them completely.")
    else:
        try:
            shutil.rmtree(paths.config_dir(), ignore_errors=True)
            shutil.rmtree(paths.cache_dir(), ignore_errors=True)
            shutil.rmtree(paths.state_dir(), ignore_errors=True)
            print("Removed configuration, cache and logs.")
        except OSError as exc:
            print(f"warning: could not remove all user data: {exc}")

    if not removed_any and keep_config:
        print("Nothing to remove: Universal Send does not appear to be installed.")

    print()
    print("Restart Nemo for the menu to disappear: nemo --quit && nemo &")
    return 0


def _candidate_launchers() -> list[Path]:
    out: list[Path] = []
    local_bin = paths._xdg("XDG_DATA_HOME", paths.home(), ".local/share").parent / "bin"
    out.append(local_bin / "usend")
    out.append(Path("/usr/local/bin/usend"))
    return out


def _candidate_roots() -> list[Path]:
    out: list[Path] = []
    out.append(paths._xdg("XDG_DATA_HOME", paths.home(), ".local/share") / "universal-send")
    out.append(Path("/usr/local/lib/universal-send"))
    return out


def _desktop_dirs() -> list[Path]:
    return [
        paths._xdg("XDG_DATA_HOME", paths.home(), ".local/share") / "applications",
        Path("/usr/local/share/applications"),
    ]


def _icon_paths() -> list[Path]:
    out: list[Path] = []
    base = paths.icon_install_dir()
    for size in ("scalable", "48x48"):
        candidate = base / size / "apps"
        try:
            for item in candidate.glob("usend*"):
                item.unlink()
        except OSError:
            pass
    return out

# Universal Send — Architecture

## Verified environment (reconnaissance)

Measured on the target machine before any code was written:

| Item | Value |
|---|---|
| OS | Debian 13 (trixie) |
| Desktop | Cinnamon, X11, `X-Cinnamon` |
| Nemo | 6.4.5-1 |
| Nemo action dirs | `~/.local/share/nemo/actions`, `/usr/share/nemo/actions` |
| Action tree | `~/.config/nemo/actions-tree.json` (JSON, nested submenus) |
| GTK | 3.24.49 (nemo/Cinnamon native), 4.18 + libadwaita 1.7 also present |
| Python | 3.13.5, PyGObject 3.50 |
| BlueZ | 5.82, `bluetoothctl`, `blueman-sendto`, `bluez-obexd` |
| Notifications | `libnotify` GIR present |
| LocalSend | `/usr/bin/localsend_app` (AppImage-style install in `/opt`) |

### Decisive findings

1. **Nemo 6.4.5 supports nested submenus natively** through
   `~/.config/nemo/actions-tree.json`. The schema is `{"toplevel": [item...]}` where an
   item is `action | submenu | separator`. Submenus take `user-label`, `user-icon`
   and `children`. This is the mechanism used for `Send to →`.

2. **Nemo installs a GFileMonitor on the actions directory and on the config
   directory.** Rewriting the tree JSON or an action file makes Nemo rebuild the
   menu without a restart. This is how settings changes apply live, with no IPC
   and no daemon.

3. **Reusing one action UUID more than once in the layout crashes Nemo**
   (`free(): double free detected in tcache 2`, reproduced). Therefore every menu
   entry that appears more than once — or that needs dynamic content — gets its own
   uniquely named `.nemo_action` file.

4. **`Quote=single` is shell-injection safe.** Nemo expands `%F` through
   `eel_str_replace_substring(path, "'", "'\\''")`, i.e. POSIX single-quote
   escaping. `$()`, backticks and `$VAR` inside a filename stay literal.
   `Quote=double` does *not* escape `$`, so it is rejected.

5. **A Nemo Python extension was rejected.** `nemo-python` is not installed, and
   loading it would put Python + GTK3 permanently inside Nemo's address space,
   violating the zero-idle-RAM requirement. A static tree refreshed on demand
   costs 0 bytes when the user is not interacting.

6. **No USB device was attached during development**, so removable detection is
   written against `lsblk -J` (which reports `rm`/`hotplug`/`tran`) plus GIO
   volume flags. It is exercised by unit tests with recorded `lsblk` fixtures and
   verified against a loopback-mounted image, not against a real flash drive.

## Zero-idle-process design

There is **no daemon, no systemd unit, no autostart entry, no tray icon**.

* `~/.config/nemo/actions-tree.json` and the generated `usend-*.nemo_action`
  files are inert data. Nemo renders them itself.
* A Python process exists only while a command is running: a dispatch, a copy, a
  menu sync, or the GUI. Each exits when its work is done.
* Device/Bluetooth/application discovery runs **only** inside a command that the
  user triggered. Nothing polls.
* The menu sync is skipped when a cheap fingerprint (`lsblk` device signature +
  Bluetooth power/connection state) has not changed.

## Module layout

```
usend/
  paths.py         XDG paths, install detection
  log.py           rotating log in XDG_STATE_HOME
  util.py          subprocess, sizes, atomic writes, path helpers
  cache.py         small JSON cache with TTL (XDG_CACHE_HOME)
  config.py        versioned config, validation, migration, file locking
  notify.py        desktop notifications (GLib, falls back to notify-send)
  transfer.py      filesystem copy engine: free space, conflicts, errors
  menugen.py       generates .nemo_action files + actions-tree.json
  cli.py           command surface (dispatch, menu, hub, settings, ...)
  destinations/
    base.py        Destination model + dispatch contract
    registry.py    library + quick access resolution
    apps.py        .desktop discovery, file-accept validation, launch
    usb.py         removable/fixed storage detection
    bluetooth.py   BlueZ state, OPP capability, sendto integration
    cloud.py       cloud-synced folder detection
    network.py     gvfs/URI network locations
    custom.py      folder/script/command destinations
  gui/
    app.py         Gtk.Application bootstrap
    hub.py         "More Destinations" window (compact)
    settings.py    settings window, sectioned
    picker.py      installed application picker
    editor.py      custom destination editor
    widgets.py     cards, rows, pills
    style.css      Cinnamon-aware theme
```

## Menu generation

`usend menu sync` writes:

* `~/.local/share/nemo/actions/usend-<slug>.nemo_action` — one per entry.
  Every file has a distinct basename, hence a distinct UUID.
* `~/.config/nemo/actions-tree.json`:

```json
{"toplevel": [
  {"uuid": "usend-sendto", "type": "submenu",
   "user-label": "Send to", "user-icon": "document-send-symbolic",
   "children": [
     {"uuid": "usend-app-localsend.nemo_action", "type": "action"},
     {"uuid": "usend-sub-usb", "type": "submenu", "user-label": "USB",
      "user-icon": "drive-removable-media-symbolic", "children": [
        {"uuid": "usend-usb-1a2b3c4d.nemo_action", "type": "action"}
      ]},
     {"uuid": "usend-sep-1", "type": "separator"},
     {"uuid": "usend-more.nemo_action", "type": "action"}
   ]}
]}
```

Facts that constrain the generator:

* `user-label`/`user-icon` are the only way to override a shared action's label,
  and they apply to the action object globally. Since a submenu label is shared
  state, **each entry uses its own action file**, so labels never collide.
* A submenu's uuid has `/` replaced by `::`; our uuids never contain `/`.
* If the JSON fails to parse, Nemo logs a critical and shows actions flat. The
  generator writes atomically so a partial file is never visible, and `doctor`
  detects it.

### Freshness model

The tree is regenerated when:

* the user changes configuration in the GUI (immediate),
* a transfer or dispatch finishes,
* the Hub is opened/refreshed,
* `usend menu sync --force` is called.

`More Destinations…` additionally carries `Conditions=exec <usend menu check>`,
which runs on every context-menu open. `menu check` compares a cheap device
fingerprint and only regenerates when something actually changed. Because GTK
has already built the menu at that instant, a device plugged in while Nemo is
open appears from the next right-click. This is the honest limit of a
zero-daemon design and is documented in the README under Troubleshooting.

Menu items are *hints*; the backend is the authority. Every dispatch re-validates
the destination, so a stale entry produces a clear notification rather than a
failed/silent copy.

## Configuration

`~/.config/universal-send/config.json`, `"version": 1`.

```json
{
  "version": 1,
  "general": {"notify": true, "conflict": "rename", "quick_limit": 0,
              "show_more": true, "menu_label": "Send to"},
  "quick_access": ["usb", "bluetooth", "app-localsend", "more"],
  "library": {"app-localsend": {"id": "...", "kind": "app", ...}},
  "hidden": []
}
```

Rules:

* `quick_access` is an ordered list of library ids plus the virtual ids `usb`,
  `bluetooth`, `more`.
* Removing an id from `quick_access` never deletes it from `library`.
* Unknown keys are preserved (forward compatibility); unknown versions are
  refused rather than guessed.
* Writes are atomic (temp file + `os.replace`) and serialised with `flock`, so a
  GUI save and a menu sync cannot interleave.

## Transfer model

Universal Send dispatches; it does not replace transfer applications.

| Kind | Mechanism |
|---|---|
| app | `gio launch <desktop-file> <paths>` (handles Flatpak/AppImage registration) |
| usb, folder, cloud | filesystem copy, `Gio.File.copy`-equivalent streaming |
| network | `gio mount` if needed, then filesystem copy |
| bluetooth | `blueman-sendto -d <mac> <paths>` (OBEX OPP) |
| script | detached exec of the script with paths as argv |
| command | detached exec of a user argv template, no shell |

Copy safety: never overwrites. Free space is checked with `statvfs` before
starting. Conflicts resolve by rename / skip / ask per config. Permission,
space, disconnect and name-too-long errors map to specific messages.

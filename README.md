# Universal Send

A customizable, right-click "Send to" menu for **Nemo** on Debian 13 / Cinnamon,
bringing LocalSend, Bluetooth, USB drives, Warpinator, KDE Connect, network
shares, cloud-synced folders, installed applications and custom commands into
one place — without a separate file manager and without anything running in
the background.

## Live menu (current design)

```
sudo apt install nemo-python xclip
./bin/usend install
nemo -q
```

With `nemo-python`, the menu is built on every right-click by
`nemo/usend_extension.py`: USB, Drives (including unmounted ones), Bluetooth
(connected, paired, pair new), LocalSend, WhatsApp, Blip and All Destinations.
WhatsApp and Blip receive the files through the clipboard (press Ctrl+V).
The sections below about generated `.nemo_action` files apply only without
`nemo-python`.

## Design principle

> One native Nemo right-click **Send to** menu. Customizable Quick Access for
> everyday transfers. A compact **More Destinations** hub for everything else.
> Full user control over applications and destinations. Zero idle processes.

## Environment

Verified on Debian 13 (trixie) with Cinnamon and Nemo 6.4.5:

| Component | Version |
|---|---|
| Nemo | 6.4.5-1 |
| Desktop | Cinnamon (X11) |
| Python | 3.13.5 + PyGObject |
| GTK | 3.24 (GUI), 4.18 available |
| Bluetooth | BlueZ 5.82, Blueman `blueman-sendto` |
| Notifications | libnotify / `notify-send` |
| LocalSend | `/usr/bin/localsend_app` |

## Quick start

```
cd universal-send
./bin/usend install
```

Then right-click any file or folder in Nemo → **Send to**.

If the entry does not appear immediately:

```
nemo --quit && nemo &
```

To start fresh:

```
./bin/usend menu sync --force
```

## What works out of the box

| Category | Destinations |
|---|---|
| Quick Access (default) | USB (submenu), Bluetooth (submenu), More Destinations… |
| Storage | Mounted USB flash drives, external HDD/SSD, SD cards; free space shown |
| Bluetooth | State-aware: off → turn on; ready → pair/settings; connected → transfer |
| Cloud | Synced folders (Google Drive, OneDrive, Dropbox, Nextcloud, MEGA, …) |
| Network | SMB/SFTP/FTP/NFS shares known to GVFS or Nemo bookmarks |
| Applications | Every installed app that accepts files (APT, Flatpak, AppImage) |
| Custom | Any folder, script, command, application or network location |

Universal Send dispatches to existing applications — LocalSend to LocalSend,
Bluetooth to `blueman-sendto` (OBEX object push), apps via `gio launch` — it
never reimplements a transfer engine.

## Quick Access management

Open **Settings** (from More Destinations → gear icon, or `usend settings`):

- Add a destination (drag between Library and Quick Access, or the + button)
- Remove from Quick Access **without deleting it** from the library
- Reorder by dragging rows or using up/down arrows
- Limit how many entries appear in the menu
- Restore defaults

Changes apply immediately to Nemo — no restart required.

## Hub ("More Destinations")

Opens a compact window (opens with your current selection already carried
over — you never re-select files):

- Storage / Network / Cloud / Applications categories
- Search
- Add Custom Destination
- Test each destination before saving

## Configuration

Stored at `~/.config/universal-send/config.json`, private mode `0600`.
Logs at `~/.local/state/universal-send/usend.log`.

## Resource targets (measured on target hardware)

| Metric | Target | Measured |
|---|---|---|
| Idle processes | 0 | 0 |
| Nemo action overhead | negligible | ~9.5 ms menu hook |
| Hub GUI while open | 20–35 MiB | ~37 MiB peak |
| Resident after close | 0 | 0 |
| Installed footprint | 5–10 MiB | 0.3 MiB source tree |

No daemon, no systemd unit, no autostart entry, no tray icon.

## Uninstall

Removes the Nemo integration while keeping your destinations:

```
./bin/usend uninstall
```

Also erase all user data (settings, library, cache, logs):

```
printf 'y\ny\n' | ./bin/usend uninstall --purge --yes
```

Restart Nemo after uninstalling.

## Commands

```
usend dispatch --id <id> <file>...   send files (used by Nemo actions)
usend menu sync --force              regenerate the Nemo menu
usend menu check                     refresh only when something changed
usend hub <files>                    open More Destinations
usend settings                       open Settings
usend bluetooth pair                 open Bluetooth pairing
usend doctor                         check the installation
usend reset                          restore default Quick Access
usend install | uninstall            install / remove integration
```

## Safety

- Never overwrites silently: conflicts are renamed, skipped or asked about.
- Free space is checked before every copy; the destination is left untouched
  on failure.
- No shell is ever invoked for file paths — `$(...)`, backticks and `$()` in
  filenames stay literal.
- Partial copies are removed on failure.
- Custom commands run directly as argv, never through a shell.

## Testing

Run the bundled suite without installing anything extra:

```
python3 tests/run_tests.py
```

112 tests cover configuration persistence, copy safety, Unicode/hostile
filenames, menu structure (no duplicate uuids — which would crash Nemo),
command-injection safety, end-to-end dispatch, and the zero-idle-process
guarantee.

## License

MIT. See `LICENSE` (to be added when packaging).

# SysDash

GTK4 desktop dashboard for Linux showing:

| Section | Contents | Source |
|---|---|---|
| Date & Time | Live clock, date, time zone | system clock |
| User | Username, full name, UID/GID, home, shell | `/etc/passwd` |
| System Health | CPU %, RAM, swap, disk `/`, CPU temp, load, uptime, battery, overall status | `/proc`, `/sys` |
| Last 60 seconds | Line chart of CPU %, RAM %, CPU temp °C | sampled every 2 s |
| Top Processes | Top 5 by CPU or memory, with **End** button (confirm dialog, own processes only) | `/proc/[pid]/stat` |
| Network | Interface, Wi-Fi name + signal, local IP, live ↓/↑ speed, totals | `/proc/net/*`, NetworkManager (D-Bus) |
| Battery | Charge, status, time left, power draw, **health** (capacity now vs new), charge cycles, model | `/sys/class/power_supply` |
| Drives | Every mounted drive (incl. USB, marked) with usage bar, device, filesystem | `/proc/mounts`, `statvfs` |
| Sound | Output and input (mic) device pickers, volume sliders, mute toggles | PipeWire `wpctl` |
| Configuration | OS, kernel, hostname, CPU, GPU, desktop, display | `/etc/os-release`, `/proc/cpuinfo`, `lspci`, GDK |

Refreshes every 2 s.

**Alerts** (desktop notifications via `notify-send`, while SysDash is running — including in the background): CPU temp > 85 °C, root disk > 90%, battery < 15% while discharging. Each fires once and re-arms after the value recovers (80 °C / 88% / 20%). Thresholds are constants at the top of `sysdash.py`.

Process CPU % is per-core (like `top`): a process using 2 full cores shows 200%. **End** sends SIGTERM (polite close) and re-checks the PID still belongs to the same program before sending. Status turns ⚠️ when CPU/RAM/disk > 90% or CPU temp > 85 °C.

## Background, tray and start at login
- Closing the window keeps SysDash running in the background so alerts keep working (first time, a notification tells you). While hidden it only reads CPU/RAM/disk/temp/battery; process, network, sound and drive scans pause.
- Tray icon (left-click menu: **Show SysDash** / **Quit SysDash**). Uses the StatusNotifierItem D-Bus protocol — on GNOME it needs the *Ubuntu AppIndicators* extension (enabled by default on Ubuntu). No extra Python packages.
- ☰ menu in the title bar: **Keep running when closed** (on by default), **Start at login** (off by default; writes `~/.config/autostart/sysdash.desktop`, launching hidden with `--background`), **Quit** (Ctrl+Q).
- Settings are saved in `~/.config/sysdash/settings.json`.

**Sound note:** the device pickers switch between separate audio devices (USB, Bluetooth, HDMI). A headphone jack on the built-in sound card is usually the *same* device with a different port, which PipeWire switches automatically on plug-in, so it won't appear as its own entry.

## Snap / Ubuntu App Center
Packaging is in `snap/`; see [PUBLISHING.md](PUBLISHING.md) for build, test and store steps.

## Requirements
Python 3, GTK4 + PyGObject (`sudo apt install python3-gi gir1.2-gtk-4.0`), PipeWire (`wpctl`) for sound. No pip packages.

## Run
```bash
./sysdash.py
```

## Add to app menu
```bash
./install.sh     # adds the menu entry + icons (~/.local/share/applications, ~/.local/share/icons)
./uninstall.sh   # removes menu entry, start-at-login entry and icons
```
Icons live in `icons/`: `io.github.mahmudsiddekyswapnil.SysDash.svg` (app/dock/window) and `…-symbolic.svg` (tray, recoloured by the theme). If they aren't installed, SysDash falls back to the theme's system-monitor icon. GNOME may keep showing the old icon in the dock until you log out and back in.
Re-run `install.sh` if you move this folder.

## Version log
| Version | Date | Changes |
|---|---|---|
| 1.0 | 2026-12-21 | Initial: health, configuration, sound controls, date/time, user; menu entry |
| 1.1 | 2026-12-21 | Added top processes (+ End), network card, 60 s charts, desktop alerts; volume slider 0–150% |
| 1.2 | 2026-12-21 | Background mode + tray icon + start at login; output/input device pickers and mic controls; battery health card; all-drives card. **Fix:** 60 s chart never rendered in 1.1 (needed `python3-gi-cairo`, not installed) — now drawn with GTK render nodes, no extra package |
| 1.3 | 2026-12-21 | App icon (pulse line over bar chart) + symbolic tray icon; install/uninstall handle icons |
| 1.4 | 2026-12-21 | Snap packaging (core24 + GNOME extension), AppStream metadata, publishing guide. App ID → `io.github.mahmudsiddekyswapnil.SysDash` (install.sh removes old entries). Wi-Fi via NetworkManager D-Bus and IP via socket (no `nmcli`/`ip`). Snap-aware: host disk/OS, permission hints, GTK notifications in snap |

## License
MIT — see [LICENSE](LICENSE).

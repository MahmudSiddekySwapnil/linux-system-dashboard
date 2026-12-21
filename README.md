# SysDash

GTK4 desktop dashboard for Linux showing:

| Section | Contents | Source |
|---|---|---|
| Date & Time | Live clock, date, time zone | system clock |
| User | Username, full name, UID/GID, home, shell | `/etc/passwd` |
| System Health | CPU %, RAM, swap, disk `/`, CPU temp, load, uptime, battery, overall status | `/proc`, `/sys` |
| Last 60 seconds | Line chart of CPU %, RAM %, CPU temp °C | sampled every 2 s |
| Top Processes | Top 5 by CPU or memory, with **End** button (confirm dialog, own processes only) | `/proc/[pid]/stat` |
| Network | Interface, Wi-Fi name + signal, local IP, live ↓/↑ speed, totals | `/proc/net/*`, `ip`, `nmcli` |
| Sound | Output device, volume slider, mute toggle | PipeWire `wpctl` |
| Configuration | OS, kernel, hostname, CPU, GPU, desktop, display | `/etc/os-release`, `/proc/cpuinfo`, `lspci`, GDK |

Refreshes every 2 s.

**Alerts** (desktop notifications via `notify-send`, only while SysDash is open): CPU temp > 85 °C, root disk > 90%, battery < 15% while discharging. Each fires once and re-arms after the value recovers (80 °C / 88% / 20%). Thresholds are constants at the top of `sysdash.py`.

Process CPU % is per-core (like `top`): a process using 2 full cores shows 200%. **End** sends SIGTERM (polite close) and re-checks the PID still belongs to the same program before sending. Status turns ⚠️ when CPU/RAM/disk > 90% or CPU temp > 85 °C.

## Requirements
Python 3, GTK4 + PyGObject (`sudo apt install python3-gi gir1.2-gtk-4.0`), PipeWire (`wpctl`) for sound. No pip packages.

## Run
```bash
./sysdash.py
```

## Add to app menu
```bash
./install.sh     # adds ~/.local/share/applications/sysdash.desktop
./uninstall.sh   # removes it
```
Re-run `install.sh` if you move this folder.

## Version log
| Version | Date | Changes |
|---|---|---|
| 1.0 | 2026-12-21 | Initial: health, configuration, sound controls, date/time, user; menu entry |
| 1.1 | 2026-12-21 | Added top processes (+ End), network card, 60 s charts, desktop alerts; volume slider 0–150% |

## License
MIT — see [LICENSE](LICENSE).

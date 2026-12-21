#!/usr/bin/env python3
"""SysDash — GTK4 dashboard: system health, configuration, sound, date/time, user."""
import os
import platform
import pwd
import re
import shutil
import signal
import time
from collections import deque
import socket
import subprocess
import sys
from datetime import datetime

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

REFRESH_MS = 2000
SINK = "@DEFAULT_AUDIO_SINK@"
HISTORY = 30                      # samples kept for charts (30 × 2 s = 60 s)
CLK_TCK = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")
# Alert thresholds: (trigger, clear) — clear level avoids repeat notifications
TEMP_ALERT = (85, 80)
DISK_ALERT = (90, 88)
BATT_ALERT = (15, 20)


# ---------- data sources (read straight from /proc, /sys, wpctl) ----------

def read(path, default=""):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return default


def cpu_times():
    parts = read("/proc/stat").splitlines()[0].split()[1:]
    vals = list(map(int, parts))
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    return idle, sum(vals)


def mem_info():
    info = {}
    for line in read("/proc/meminfo").splitlines():
        k, v = line.split(":", 1)
        info[k] = int(v.split()[0]) * 1024
    total = info.get("MemTotal", 0)
    avail = info.get("MemAvailable", 0)
    swap_t = info.get("SwapTotal", 0)
    swap_f = info.get("SwapFree", 0)
    return total, total - avail, swap_t, swap_t - swap_f


def cpu_temp():
    """Prefer the CPU package sensor from hwmon; fall back to thermal zones."""
    best = None
    base = "/sys/class/hwmon"
    if os.path.isdir(base):
        for hw in os.listdir(base):
            name = read(f"{base}/{hw}/name").strip()
            if name in ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz"):
                t = read(f"{base}/{hw}/temp1_input").strip()
                if t.isdigit():
                    val = int(t) / 1000
                    if name != "acpitz":
                        return val
                    best = best or val
    if best is not None:
        return best
    tz = "/sys/class/thermal"
    if os.path.isdir(tz):
        for z in sorted(os.listdir(tz)):
            t = read(f"{tz}/{z}/temp").strip()
            if t.lstrip("-").isdigit() and int(t) > 0:
                return int(t) / 1000
    return None


def battery():
    base = "/sys/class/power_supply"
    if not os.path.isdir(base):
        return None
    for d in os.listdir(base):
        if read(f"{base}/{d}/type").strip() == "Battery":
            cap = read(f"{base}/{d}/capacity").strip()
            status = read(f"{base}/{d}/status").strip()
            if cap:
                return f"{cap}% ({status})"
    return None


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def uptime_str():
    secs = int(float(read("/proc/uptime", "0").split()[0]))
    d, rem = divmod(secs, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    return (f"{d}d " if d else "") + f"{h}h {m}m"


def os_name():
    for line in read("/etc/os-release").splitlines():
        if line.startswith("PRETTY_NAME="):
            return line.split("=", 1)[1].strip('"')
    return platform.system()


def cpu_model():
    for line in read("/proc/cpuinfo").splitlines():
        if line.startswith("model name"):
            return line.split(":", 1)[1].strip()
    return platform.processor() or "Unknown"


def gpu_model():
    if not shutil.which("lspci"):
        return "Unknown"
    try:
        out = subprocess.run(["lspci"], capture_output=True, text=True, timeout=2).stdout
    except (OSError, subprocess.SubprocessError):
        return "Unknown"
    gpus = [l.split(": ", 1)[1] for l in out.splitlines()
            if re.search(r"VGA|3D controller|Display controller", l)]
    return "\n".join(gpus) or "Unknown"


def run(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=2)
        return r.stdout if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def sound_state():
    """Returns (volume 0-150 or None, muted, device description)."""
    if not shutil.which("wpctl"):
        return None, False, "wpctl not found (PipeWire required)"
    out = run(["wpctl", "get-volume", SINK])
    if not out:
        return None, False, "No output device"
    m = re.search(r"Volume:\s*([\d.]+)", out)
    vol = round(float(m.group(1)) * 100) if m else None
    muted = "[MUTED]" in out
    desc = "Unknown device"
    insp = run(["wpctl", "inspect", SINK]) or ""
    m = re.search(r'node\.description\s*=\s*"([^"]+)"', insp)
    if m:
        desc = m.group(1)
    return vol, muted, desc


def user_info():
    uid = os.getuid()
    pw = pwd.getpwuid(uid)
    full = pw.pw_gecos.split(",")[0] or "—"
    return {
        "Username": pw.pw_name,
        "Full name": full,
        "UID / GID": f"{pw.pw_uid} / {pw.pw_gid}",
        "Home": pw.pw_dir,
        "Shell": pw.pw_shell,
    }


def battery_raw():
    """Returns (percent, status) for the first battery, or None."""
    base = "/sys/class/power_supply"
    if not os.path.isdir(base):
        return None
    for d in os.listdir(base):
        if read(f"{base}/{d}/type").strip() == "Battery":
            cap = read(f"{base}/{d}/capacity").strip()
            if cap.isdigit():
                return int(cap), read(f"{base}/{d}/status").strip()
    return None


def process_samples():
    """{pid: (name, cpu_ticks, rss_bytes, uid)} for all readable processes."""
    out = {}
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        st = read(f"/proc/{pid}/stat")
        if not st:
            continue
        try:
            name = st[st.index("(") + 1:st.rindex(")")]
            f = st[st.rindex(")") + 2:].split()
            ticks = int(f[11]) + int(f[12])
            rss = int(f[21]) * PAGE
            uid = os.stat(f"/proc/{pid}").st_uid
        except (ValueError, IndexError, OSError):
            continue
        out[int(pid)] = (name, ticks, rss, uid)
    return out


def default_iface():
    for line in read("/proc/net/route").splitlines()[1:]:
        p = line.split()
        if len(p) > 2 and p[1] == "00000000":
            return p[0]
    return None


def iface_bytes(iface):
    for line in read("/proc/net/dev").splitlines()[2:]:
        name, data = line.split(":", 1)
        if name.strip() == iface:
            v = data.split()
            return int(v[0]), int(v[8])
    return 0, 0


def iface_ip(iface):
    out = run(["ip", "-4", "-o", "addr", "show", "dev", iface]) or ""
    m = re.search(r"inet (\S+)", out)
    return m.group(1).split("/")[0] if m else "—"


def wifi_info():
    """(ssid, signal %) of the active Wi-Fi connection, or None."""
    if not shutil.which("nmcli"):
        return None
    out = run(["nmcli", "-t", "-f", "ACTIVE,SSID,SIGNAL", "dev", "wifi", "list", "--rescan", "no"]) or ""
    for line in out.splitlines():
        # SSID may contain ':' (escaped as '\:'); signal is the last field
        if line.startswith("yes:"):
            rest, _, sig = line[4:].rpartition(":")
            return rest.replace("\\:", ":"), sig
    return None


def notify(title, body, urgency="critical"):
    if shutil.which("notify-send"):
        subprocess.Popen(["notify-send", "-a", "SysDash", "-u", urgency,
                          "-i", "utilities-system-monitor", title, body])


def rate(n):
    return human(n) + "/s"


# ---------- UI ----------

CSS = b"""
.card { background: alpha(currentColor, 0.05); border-radius: 12px; padding: 16px; }
.card-title { font-weight: 700; font-size: 1.1em; margin-bottom: 6px; }
.key { opacity: 0.65; }
.value { font-weight: 600; }
.clock { font-size: 2.6em; font-weight: 800; }
.date { font-size: 1.1em; opacity: 0.8; }
.proc-name { font-weight: 600; }
.legend-cpu { color: #3584e4; } .legend-ram { color: #2ec27e; } .legend-temp { color: #e66100; }
.ok { color: #2ec27e; } .warn { color: #e5a50a; } .crit { color: #e01b24; }
"""


class Card(Gtk.Box):
    def __init__(self, title):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add_css_class("card")
        lbl = Gtk.Label(label=title, xalign=0)
        lbl.add_css_class("card-title")
        self.append(lbl)
        self.grid = Gtk.Grid(column_spacing=16, row_spacing=6)
        self.append(self.grid)
        self.rows = {}

    def set(self, key, value, level=None):
        """Set a row's text; pass level (0-100) to show a level bar under it."""
        if key not in self.rows:
            r = len(self.rows)
            k = Gtk.Label(label=key, xalign=0, yalign=0)
            k.add_css_class("key")
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
            v = Gtk.Label(xalign=0, selectable=True, wrap=True)
            v.add_css_class("value")
            col.append(v)
            bar = None
            if level is not None:
                bar = Gtk.LevelBar(min_value=0, max_value=100)
                bar.add_offset_value("low", 70)
                bar.add_offset_value("high", 90)
                bar.add_offset_value("full", 100)
                col.append(bar)
            self.grid.attach(k, 0, r, 1, 1)
            self.grid.attach(col, 1, r, 1, 1)
            self.rows[key] = (v, bar)
        v, bar = self.rows[key]
        v.set_text(str(value))
        if bar is not None and level is not None:
            bar.set_value(max(0, min(100, level)))


class SysDash(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="SysDash")
        self.set_default_size(900, 640)
        self._prev_cpu = cpu_times()
        self._updating_sound = False
        self._prev_procs = process_samples()
        self._prev_time = time.monotonic()
        self._iface = default_iface()
        self._prev_net = iface_bytes(self._iface) if self._iface else (0, 0)
        self._wifi = None
        self._tick = 0
        self._alerts = set()
        self.hist = {k: deque(maxlen=HISTORY) for k in ("cpu", "ram", "temp")}

        scroller = Gtk.ScrolledWindow()
        self.set_child(scroller)
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,
                           max_children_per_line=2, min_children_per_line=1,
                           column_spacing=12, row_spacing=12, homogeneous=False)
        for m in ("top", "bottom", "start", "end"):
            getattr(flow, f"set_margin_{m}")(16)
        scroller.set_child(flow)

        # Date & time
        self.dt_card = Card("🕒 Date & Time")
        self.clock = Gtk.Label(xalign=0)
        self.clock.add_css_class("clock")
        self.date = Gtk.Label(xalign=0)
        self.date.add_css_class("date")
        self.dt_card.insert_child_after(self.clock, self.dt_card.get_first_child())
        self.dt_card.insert_child_after(self.date, self.clock)

        # User
        self.user_card = Card("👤 User")

        # Health
        self.health = Card("❤️ System Health")

        # Sound
        self.sound = Card("🔊 Sound")
        ctrl = Gtk.Box(spacing=8)
        self.mute_btn = Gtk.ToggleButton()
        self.mute_btn.connect("toggled", self.on_mute)
        self.vol = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 150, 1)
        self.vol.add_mark(100, Gtk.PositionType.BOTTOM, "100%")
        self.vol.set_hexpand(True)
        self.vol.set_draw_value(True)
        self.vol.connect("value-changed", self.on_volume)
        ctrl.append(self.mute_btn)
        ctrl.append(self.vol)
        self.sound.append(ctrl)

        # Charts
        self.chart_card = Card("📈 Last 60 seconds")
        self.chart = Gtk.DrawingArea(content_height=150, hexpand=True)
        self.chart.set_draw_func(self.draw_chart)
        self.chart_card.append(self.chart)
        legend = Gtk.Box(spacing=16)
        for text, cls in (("● CPU %", "legend-cpu"), ("● RAM %", "legend-ram"),
                          ("● Temp °C", "legend-temp")):
            l = Gtk.Label(label=text)
            l.add_css_class(cls)
            legend.append(l)
        self.chart_card.append(legend)

        # Processes
        self.proc_card = Card("🧮 Top Processes")
        head = Gtk.Box(spacing=8)
        head.append(Gtk.Label(label="Sort by", xalign=0))
        self.sort_dd = Gtk.DropDown.new_from_strings(["CPU", "Memory"])
        self.sort_dd.connect("notify::selected", lambda *_: self.refresh_procs())
        head.append(self.sort_dd)
        self.proc_card.append(head)
        self.proc_grid = Gtk.Grid(column_spacing=12, row_spacing=4)
        self.proc_card.append(self.proc_grid)
        for c, t in enumerate(("Name", "PID", "CPU", "RAM", "")):
            h = Gtk.Label(label=t, xalign=0)
            h.add_css_class("key")
            self.proc_grid.attach(h, c, 0, 1, 1)
        self.proc_rows = []
        for r in range(5):
            name = Gtk.Label(xalign=0, hexpand=True, ellipsize=3, max_width_chars=22)
            name.add_css_class("proc-name")
            pid, cpu, mem = (Gtk.Label(xalign=1) for _ in range(3))
            btn = Gtk.Button(label="End")
            btn.add_css_class("destructive-action")
            row = {"name": name, "pid": pid, "cpu": cpu, "mem": mem, "btn": btn, "proc": None}
            btn.connect("clicked", self.on_end_clicked, row)
            for c, w in enumerate((name, pid, cpu, mem, btn)):
                self.proc_grid.attach(w, c, r + 1, 1, 1)
            self.proc_rows.append(row)
        self._proc_snapshot = []

        # Network
        self.net = Card("🌐 Network")

        # Configuration
        self.config = Card("⚙️ Configuration")

        for c in (self.dt_card, self.user_card, self.health, self.chart_card,
                  self.proc_card, self.net, self.sound, self.config):
            c.set_size_request(400, -1)
            flow.append(c)

        self.fill_static()
        self.tick_clock()
        self.refresh()
        GLib.timeout_add(1000, self.tick_clock)
        GLib.timeout_add(REFRESH_MS, self.refresh)

    # static info
    def fill_static(self):
        for k, v in user_info().items():
            self.user_card.set(k, v)
        u = platform.uname()
        self.config.set("OS", os_name())
        self.config.set("Kernel", f"{u.release} ({u.machine})")
        self.config.set("Hostname", socket.gethostname())
        self.config.set("CPU", f"{cpu_model()} — {os.cpu_count()} threads")
        self.config.set("GPU", gpu_model())
        self.config.set("Desktop", f"{os.environ.get('XDG_CURRENT_DESKTOP', '?')} "
                                   f"({os.environ.get('XDG_SESSION_TYPE', '?')})")
        mons = Gdk.Display.get_default().get_monitors()
        screens = []
        for i in range(mons.get_n_items()):
            g = mons.get_item(i).get_geometry()
            hz = mons.get_item(i).get_refresh_rate() / 1000
            screens.append(f"{g.width}×{g.height} @ {hz:.0f} Hz")
        self.config.set("Display", "\n".join(screens) or "Unknown")
        self.config.set("Python / GTK",
                        f"{platform.python_version()} / {Gtk.get_major_version()}."
                        f"{Gtk.get_minor_version()}.{Gtk.get_micro_version()}")

    def tick_clock(self):
        now = datetime.now().astimezone()
        self.clock.set_text(now.strftime("%H:%M:%S"))
        self.date.set_text(now.strftime("%A, %d %B %Y"))
        self.dt_card.set("Time zone", f"{now.tzname()} (UTC{now.strftime('%z')})")
        return True

    def refresh(self):
        # CPU
        idle, total = cpu_times()
        pidle, ptotal = self._prev_cpu
        self._prev_cpu = (idle, total)
        dt = total - ptotal
        cpu = 100 * (1 - (idle - pidle) / dt) if dt else 0
        self.health.set("CPU", f"{cpu:.1f}%", cpu)

        mt, mu, st, su = mem_info()
        mp = 100 * mu / mt if mt else 0
        self.health.set("RAM", f"{human(mu)} / {human(mt)} ({mp:.0f}%)", mp)
        self.health.set("Swap", f"{human(su)} / {human(st)}" if st else "None")

        du = shutil.disk_usage("/")
        dp = 100 * du.used / du.total
        self.health.set("Disk (/)", f"{human(du.used)} / {human(du.total)} ({dp:.0f}%)", dp)

        t = cpu_temp()
        self.health.set("CPU temp", f"{t:.0f} °C" if t is not None else "Not available")
        l1, l5, l15 = os.getloadavg()
        self.health.set("Load avg", f"{l1:.2f}  {l5:.2f}  {l15:.2f}")
        self.health.set("Uptime", uptime_str())
        bat = battery()
        if bat:
            self.health.set("Battery", bat)
        self.health.set("Status", self.status(cpu, mp, dp, t))

        self.hist["cpu"].append(cpu)
        self.hist["ram"].append(mp)
        self.hist["temp"].append(t)
        self.chart.queue_draw()

        now = time.monotonic()
        elapsed = max(now - self._prev_time, 0.1)
        self._prev_time = now
        self.sample_procs(elapsed)
        self.refresh_net(elapsed)
        self.check_alerts(t, dp)
        self.refresh_sound()
        self._tick += 1
        return True

    # ----- processes -----
    def sample_procs(self, elapsed):
        cur = process_samples()
        snap = []
        for pid, (name, ticks, rss, uid) in cur.items():
            prev = self._prev_procs.get(pid)
            d = ticks - prev[1] if prev and prev[0] == name else 0
            snap.append((pid, name, 100 * d / CLK_TCK / elapsed, rss, uid))
        self._prev_procs = cur
        self._proc_snapshot = snap
        self.refresh_procs()

    def refresh_procs(self):
        key = 2 if self.sort_dd.get_selected() == 0 else 3
        top = sorted(self._proc_snapshot, key=lambda p: (p[key], p[3]), reverse=True)[:5]
        me = os.getpid()
        for row, p in zip(self.proc_rows, top + [None] * (5 - len(top))):
            row["proc"] = p
            if p is None:
                for k in ("name", "pid", "cpu", "mem"):
                    row[k].set_text("")
                row["btn"].set_visible(False)
                continue
            pid, name, c, rss, uid = p
            row["name"].set_text(name)
            row["name"].set_tooltip_text(name)
            row["pid"].set_text(str(pid))
            row["cpu"].set_text(f"{c:.1f}%")
            row["mem"].set_text(human(rss))
            row["btn"].set_visible(True)
            own = uid == os.getuid() and pid != me
            row["btn"].set_sensitive(own)
            row["btn"].set_tooltip_text(None if own else
                                        "This is SysDash itself" if pid == me
                                        else "Owned by another user (needs root)")

    def on_end_clicked(self, _btn, row):
        if not row["proc"]:
            return
        pid, name = row["proc"][0], row["proc"][1]   # freeze target at click time
        dlg = Gtk.AlertDialog(message=f"End “{name}”?",
                              detail=f"PID {pid} will be asked to close (SIGTERM). "
                                     "Unsaved work in it may be lost.",
                              buttons=["Cancel", "End process"],
                              cancel_button=0, default_button=0, modal=True)
        dlg.choose(self, None, self.on_end_confirm, (pid, name))

    def on_end_confirm(self, dlg, result, target):
        try:
            if dlg.choose_finish(result) != 1:
                return
        except GLib.Error:
            return
        pid, name = target
        # Guard against PID reuse: only kill if it's still the same program
        st = read(f"/proc/{pid}/stat")
        if not st or st[st.index("(") + 1:st.rindex(")")] != name:
            msg = f"“{name}” (PID {pid}) is no longer running."
        else:
            try:
                os.kill(pid, signal.SIGTERM)
                msg = None
            except ProcessLookupError:
                msg = f"“{name}” already exited."
            except PermissionError:
                msg = f"No permission to end “{name}”."
        if msg:
            Gtk.AlertDialog(message=msg).show(self)

    # ----- network -----
    def refresh_net(self, elapsed):
        iface = default_iface()
        if iface != self._iface:
            self._iface = iface
            self._prev_net = iface_bytes(iface) if iface else (0, 0)
            self._wifi = None
            self._tick = 0
        if not iface:
            self.net.set("Status", "Offline")
            return
        rx, tx = iface_bytes(iface)
        prx, ptx = self._prev_net
        self._prev_net = (rx, tx)
        wireless = os.path.isdir(f"/sys/class/net/{iface}/wireless")
        if wireless and self._tick % 5 == 0:     # nmcli is slower: every 10 s
            self._wifi = wifi_info()
        self.net.set("Status", "Online")
        self.net.set("Interface", f"{iface} ({'Wi-Fi' if wireless else 'Ethernet'})")
        if wireless:
            if self._wifi:
                ssid, sig = self._wifi
                self.net.set("Wi-Fi", ssid)
                self.net.set("Signal", f"{sig}%", int(sig) if sig.isdigit() else 0)
            else:
                self.net.set("Wi-Fi", "—")
        self.net.set("Local IP", iface_ip(iface))
        self.net.set("Download", rate(max(rx - prx, 0) / elapsed))
        self.net.set("Upload", rate(max(tx - ptx, 0) / elapsed))
        self.net.set("Total since boot", f"↓ {human(rx)}   ↑ {human(tx)}")

    # ----- alerts -----
    def check_alerts(self, temp, disk):
        def edge(key, on, off, title, body):
            if on and key not in self._alerts:
                self._alerts.add(key)
                notify(title, body)
            elif off and key in self._alerts:
                self._alerts.discard(key)

        if temp is not None:
            edge("temp", temp > TEMP_ALERT[0], temp < TEMP_ALERT[1],
                 "CPU is hot", f"CPU temperature is {temp:.0f} °C.")
        edge("disk", disk > DISK_ALERT[0], disk < DISK_ALERT[1],
             "Disk almost full", f"Root disk is {disk:.0f}% full.")
        b = battery_raw()
        if b:
            pct, status = b
            low = status == "Discharging" and pct < BATT_ALERT[0]
            edge("batt", low, status != "Discharging" or pct > BATT_ALERT[1],
                 "Battery low", f"Battery at {pct}%. Plug in the charger.")

    # ----- chart -----
    def draw_chart(self, area, cr, w, h):
        fg = area.get_color()
        pad = 4
        cr.set_line_width(1)
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.15)
        for y in (0, 25, 50, 75, 100):
            yy = pad + (h - 2 * pad) * (1 - y / 100)
            cr.move_to(0, yy)
            cr.line_to(w, yy)
        cr.stroke()
        step = w / (HISTORY - 1)
        for key, rgb in (("cpu", (0.21, 0.52, 0.89)), ("ram", (0.18, 0.76, 0.49)),
                         ("temp", (0.90, 0.38, 0.0))):
            pts = list(self.hist[key])
            offset = HISTORY - len(pts)
            cr.set_source_rgb(*rgb)
            cr.set_line_width(2)
            started = False
            for i, v in enumerate(pts):
                if v is None:
                    started = False
                    continue
                x = (offset + i) * step
                y = pad + (h - 2 * pad) * (1 - max(0, min(100, v)) / 100)
                if started:
                    cr.line_to(x, y)
                else:
                    cr.move_to(x, y)
                    started = True
            cr.stroke()

    @staticmethod
    def status(cpu, mem, disk, temp):
        issues = []
        if cpu > 90: issues.append("high CPU")
        if mem > 90: issues.append("low memory")
        if disk > 90: issues.append("disk almost full")
        if temp is not None and temp > 85: issues.append("hot CPU")
        return "✅ Healthy" if not issues else "⚠️ " + ", ".join(issues)

    # sound
    def refresh_sound(self):
        vol, muted, desc = sound_state()
        self._updating_sound = True
        self.sound.set("Output", desc)
        if vol is None:
            self.vol.set_sensitive(False)
            self.mute_btn.set_sensitive(False)
        else:
            self.vol.set_sensitive(True)
            self.mute_btn.set_sensitive(True)
            if not self.vol.has_focus() or abs(self.vol.get_value() - vol) > 1:
                self.vol.set_value(min(vol, 150))
            self.mute_btn.set_active(muted)
        self.mute_btn.set_icon_name("audio-volume-muted-symbolic" if muted
                                    else "audio-volume-high-symbolic")
        self.sound.set("State", "Muted" if muted else
                       (f"{vol}%" if vol is not None else "—"))
        self._updating_sound = False

    def on_volume(self, scale):
        if self._updating_sound:
            return
        run(["wpctl", "set-volume", SINK, f"{scale.get_value() / 100:.2f}"])
        self.sound.set("State", f"{int(scale.get_value())}%")

    def on_mute(self, btn):
        if self._updating_sound:
            return
        run(["wpctl", "set-mute", SINK, "1" if btn.get_active() else "0"])
        self.refresh_sound()


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="com.local.SysDash")

    def do_activate(self):
        prov = Gtk.CssProvider()
        prov.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        win = self.get_active_window() or SysDash(self)
        win.present()


if __name__ == "__main__":
    sys.exit(App().run(sys.argv))

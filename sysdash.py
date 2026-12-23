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

import json

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Graphene, Gsk, Gtk  # noqa: E402

APP_ID = "io.github.mahmudsiddekyswapnil.SysDash"
ICON = APP_ID                             # installed by install.sh / the snap
FALLBACK_ICON = "utilities-system-monitor"
ICONS = {"app": FALLBACK_ICON, "tray": FALLBACK_ICON}   # resolved at startup
ICON_DIR = ""                             # extra icon theme dir (snap), for the tray
SINK = "@DEFAULT_AUDIO_SINK@"
SOURCE = "@DEFAULT_AUDIO_SOURCE@"
SCRIPT = os.path.abspath(__file__)
SNAP = os.environ.get("SNAP")             # set when running as a snap
SNAP_NAME = os.environ.get("SNAP_INSTANCE_NAME", "sysdash")
# In a snap, "/" is the snap's read-only base; the host's root is mounted here
HOSTFS = "/var/lib/snapd/hostfs"
ROOT = HOSTFS if SNAP and os.path.isdir(HOSTFS) else "/"
CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME") or
                          os.path.expanduser("~/.config"), "sysdash")
SETTINGS_FILE = os.path.join(CONFIG_DIR, "settings.json")
# snapd only autostarts $SNAP_USER_DATA/.config/autostart/<name from snapcraft.yaml>
AUTOSTART_FILE = (os.path.join(os.environ["SNAP_USER_DATA"], ".config", "autostart",
                               "sysdash.desktop") if SNAP and "SNAP_USER_DATA" in os.environ
                  else os.path.join(os.environ.get("XDG_CONFIG_HOME") or
                                    os.path.expanduser("~/.config"), "autostart",
                                    "sysdash.desktop"))
HISTORY = 30                      # samples kept for charts (30 × 2 s = 60 s)
CLK_TCK = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")
# Card keys → titles (order = display order); all can be hidden in Preferences
CARDS = {"datetime": "Date & Time", "user": "User", "health": "System Health",
         "chart": "Chart", "cores": "CPU Cores", "processes": "Top Processes",
         "network": "Network", "battery": "Battery", "drives": "Drives",
         "sound": "Sound", "config": "Configuration"}
DEFAULTS = {
    "background": True,
    "refresh_s": 2,
    # Alerts fire once on crossing the limit, then re-arm after recovering
    # by a margin (temp −5 °C, disk −2 %, battery +5 %) to avoid repeats
    "alert_temp_on": True, "alert_temp": 85,
    "alert_disk_on": True, "alert_disk": 90,
    "alert_batt_on": True, "alert_batt": 15,
    **{f"card_{k}": True for k in CARDS},
}


# ---------- data sources (read straight from /proc, /sys, wpctl) ----------

def needs(plug, what="Not available"):
    """Message for a feature blocked by snap confinement (or just unavailable)."""
    return f"Needs permission — run: snap connect {SNAP_NAME}:{plug}" if SNAP else what


def plug_connected(plug):
    """True/False for a snap permission, or None if it can't be determined."""
    try:
        rc = subprocess.run(["snapctl", "is-connected", plug],
                            capture_output=True, timeout=2).returncode
    except (OSError, subprocess.SubprocessError):
        return None
    return {0: True, 1: False}.get(rc)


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


def core_times():
    """[(idle, total)] per CPU core from /proc/stat."""
    out = []
    for line in read("/proc/stat").splitlines():
        if line.startswith("cpu") and line[3:4].isdigit():
            v = list(map(int, line.split()[1:]))
            out.append((v[3] + (v[4] if len(v) > 4 else 0), sum(v)))
    return out


def core_mhz():
    """Current clock of each core in MHz (from /proc/cpuinfo), may be empty."""
    return [float(l.split(":", 1)[1]) for l in read("/proc/cpuinfo").splitlines()
            if l.startswith("cpu MHz")]


WHOLE_DISK = re.compile(r"^(nvme\d+n\d+|sd[a-z]+|vd[a-z]+|xvd[a-z]+|hd[a-z]+|mmcblk\d+)$")


def disk_io():
    """(bytes read, bytes written) summed over whole physical disks."""
    rd = wr = 0
    for line in read("/proc/diskstats").splitlines():
        f = line.split()
        if len(f) > 9 and WHOLE_DISK.match(f[2]):
            rd += int(f[5]) * 512          # sectors are always 512 bytes here
            wr += int(f[9]) * 512
    return rd, wr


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
    paths = ["/etc/os-release"]
    if SNAP:   # /etc/os-release inside a snap can describe the snap's base, not the host
        paths = [f"{HOSTFS}/etc/os-release", f"{HOSTFS}/usr/lib/os-release"] + paths
    for path in paths:
        for line in read(path).splitlines():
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
        return needs("hardware-observe", "Unknown")
    try:
        out = subprocess.run(["lspci"], capture_output=True, text=True, timeout=2).stdout
    except (OSError, subprocess.SubprocessError):
        return "Unknown"
    gpus = [l.split(": ", 1)[1] for l in out.splitlines()
            if re.search(r"VGA|3D controller|Display controller", l)]
    return "\n".join(gpus) or needs("hardware-observe", "Unknown")


def run(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=2)
        return r.stdout if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def sound_state(node=SINK):
    """Returns (volume 0-150 or None, muted, device description) for a wpctl node."""
    if not shutil.which("wpctl"):
        return None, False, "wpctl not found (PipeWire required)"
    out = run(["wpctl", "get-volume", node])
    if not out:
        return None, False, "No output device"
    m = re.search(r"Volume:\s*([\d.]+)", out)
    vol = round(float(m.group(1)) * 100) if m else None
    muted = "[MUTED]" in out
    desc = "Unknown device"
    insp = run(["wpctl", "inspect", node]) or ""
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


def proc_visibility():
    """Total process count; compare with readable ones to detect missing system-observe."""
    total = sum(1 for d in os.listdir("/proc") if d.isdigit())
    return total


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


def iface_ip(_iface=None):
    """Local IPv4 of the default route. UDP connect() sends no packets."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
            sk.connect(("192.0.2.1", 9))      # TEST-NET-1, never routed
            return sk.getsockname()[0]
    except OSError:
        return "—"


def _nm_get(bus, path, iface, prop):
    r = bus.call_sync("org.freedesktop.NetworkManager", path,
                      "org.freedesktop.DBus.Properties", "Get",
                      GLib.Variant("(ss)", (iface, prop)), None,
                      Gio.DBusCallFlags.NONE, 1000, None)
    return r.unpack()[0]


def wifi_signal(iface):
    """Signal % from /proc/net/wireless, or None. Maps -90..-20 dBm to 30..100 %,
    the scale NetworkManager uses, so snap and non-snap show similar numbers."""
    for line in read("/proc/net/wireless").splitlines()[2:]:
        name, _, data = line.partition(":")
        f = data.split()
        if name.strip() == iface and len(f) > 2:
            try:
                dbm = float(f[2])
            except ValueError:
                return None
            return round(120 + max(-90, min(-20, dbm))) if dbm < 0 else None
    return None


def wifi_info(iface):
    """(ssid, signal %) for a Wi-Fi interface via NetworkManager D-Bus.
    signal is a string, or None if unknown.
    Returns None if not connected, or the string "denied" if access is blocked."""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        dev = bus.call_sync("org.freedesktop.NetworkManager",
                            "/org/freedesktop/NetworkManager",
                            "org.freedesktop.NetworkManager", "GetDeviceByIpIface",
                            GLib.Variant("(s)", (iface,)), None,
                            Gio.DBusCallFlags.NONE, 1000, None).unpack()[0]
        if SNAP:
            # network-manager-observe blocks AccessPoint objects but allows the
            # active connection and its saved settings, which hold the SSID
            act = _nm_get(bus, dev, "org.freedesktop.NetworkManager.Device",
                          "ActiveConnection")
            if act == "/":
                return None
            con = _nm_get(bus, act, "org.freedesktop.NetworkManager.Connection.Active",
                          "Connection")
            cfg = bus.call_sync("org.freedesktop.NetworkManager", con,
                                "org.freedesktop.NetworkManager.Settings.Connection",
                                "GetSettings", None, None,
                                Gio.DBusCallFlags.NONE, 1000, None).unpack()[0]
            ssid = bytes(cfg.get("802-11-wireless", {}).get("ssid", []))
            if not ssid:
                return None
            sig = wifi_signal(iface)
            return ssid.decode("utf-8", "replace"), None if sig is None else str(sig)
        ap = _nm_get(bus, dev, "org.freedesktop.NetworkManager.Device.Wireless",
                     "ActiveAccessPoint")
        if ap == "/":
            return None
        ssid = bytes(_nm_get(bus, ap, "org.freedesktop.NetworkManager.AccessPoint", "Ssid"))
        sig = _nm_get(bus, ap, "org.freedesktop.NetworkManager.AccessPoint", "Strength")
        return ssid.decode("utf-8", "replace"), str(sig)
    except GLib.Error as e:
        return "denied" if "AccessDenied" in (e.message or "") else None

def notify(title, body, urgency="critical"):
    app = Gio.Application.get_default()
    if (SNAP or not shutil.which("notify-send")) and app:
        n = Gio.Notification.new(title)
        n.set_body(body)
        n.set_priority(Gio.NotificationPriority.URGENT if urgency == "critical"
                       else Gio.NotificationPriority.NORMAL)
        app.send_notification(None, n)
    elif shutil.which("notify-send"):
        subprocess.Popen(["notify-send", "-a", "SysDash", "-u", urgency,
                          "-i", ICONS["app"], title, body])


def rate(n):
    return human(n) + "/s"


def audio_nodes():
    """Parse `wpctl status` → (sinks, sources), each [(id, name, is_default)]."""
    out = run(["wpctl", "status"]) or ""
    res = {"Sinks": [], "Sources": []}
    in_audio, section = False, None
    for line in out.splitlines():
        if not line.startswith(" "):
            in_audio, section = line.strip() == "Audio", None
            continue
        if not in_audio:
            continue
        t = line.lstrip(" │├└─").rstrip()
        if t.endswith(":"):
            section = t[:-1]
            continue
        if section in res:
            m = re.match(r"(\*)?\s*(\d+)\.\s+(.*?)\s*(\[vol:[^\]]*\])?$", t)
            if m:
                res[section].append((int(m.group(2)), m.group(3), bool(m.group(1))))
    return res["Sinks"], res["Sources"]


def battery_detail():
    """Detailed battery info from sysfs, or None if there is no battery."""
    base = "/sys/class/power_supply"
    if not os.path.isdir(base):
        return None
    bat = next((d for d in sorted(os.listdir(base))
                if read(f"{base}/{d}/type").strip() == "Battery"), None)
    if not bat:
        return None
    p = f"{base}/{bat}"

    def num(f):
        v = read(f"{p}/{f}").strip()
        return int(v) if v.lstrip("-").isdigit() else None

    volt = num("voltage_now")

    def energy(suffix):                      # µWh; derive from µAh × V if needed
        e = num(f"energy_{suffix}")
        if e is None:
            c = num(f"charge_{suffix}")
            if c is not None and volt:
                e = c * volt / 1e6
        return e

    now, full, design = energy("now"), energy("full"), energy("full_design")
    power = num("power_now")
    if power is None:
        cur = num("current_now")
        power = cur * volt / 1e6 if cur is not None and volt else None
    power = abs(power) if power else None
    status = read(f"{p}/status").strip() or "Unknown"
    eta = None
    if power and power > 100_000:            # ignore < 0.1 W (noise)
        if status == "Discharging" and now:
            eta = (now / power, "until empty")
        elif status == "Charging" and now and full:
            eta = (max(full - now, 0) / power, "until full")
    model = " ".join(x for x in (read(f"{p}/manufacturer").strip(),
                                 read(f"{p}/model_name").strip()) if x)
    tech = read(f"{p}/technology").strip()
    return {
        "name": bat, "capacity": num("capacity"), "status": status,
        "now": now, "full": full, "design": design, "power": power, "eta": eta,
        "cycles": num("cycle_count"),
        "model": f"{model} ({tech})" if tech else model,
    }


def drives():
    """Mounted block-device filesystems: [(mount, dev, fstype, used, total, usb)]."""
    seen, out = set(), []
    for line in read("/proc/mounts").splitlines():
        dev, mnt, fs = line.split()[:3]
        if not dev.startswith("/dev/") or dev.startswith("/dev/loop") \
                or fs == "squashfs" or dev in seen:
            continue
        seen.add(dev)
        mnt = mnt.replace("\\040", " ")
        stat_path = mnt
        if SNAP:   # show host paths: /var/lib/snapd/hostfs/x → /x
            if mnt == HOSTFS or mnt.startswith(HOSTFS + "/"):
                mnt = mnt[len(HOSTFS):] or "/"
            elif not mnt.startswith(("/media", "/mnt", "/run/media", "/home")):
                continue   # snap-internal mounts
        try:
            st = os.statvfs(stat_path)
        except OSError:
            continue
        used = (st.f_blocks - st.f_bfree) * st.f_frsize
        avail = st.f_bavail * st.f_frsize
        if used + avail == 0:
            continue
        name = os.path.basename(os.path.realpath(dev))
        usb = "/usb" in os.path.realpath(f"/sys/class/block/{name}")
        out.append((mnt, name, fs, used, used + avail, usb))
    return out


def load_settings():
    try:
        with open(SETTINGS_FILE) as f:
            saved = json.load(f)
    except (OSError, ValueError):
        saved = {}
    if not isinstance(saved, dict):        # valid JSON, but not a settings object
        saved = {}
    return {**DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS}}


def save_settings(settings):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(SETTINGS_FILE, "w") as f:
        json.dump(settings, f, indent=2)


def set_autostart(enabled):
    if enabled:
        os.makedirs(os.path.dirname(AUTOSTART_FILE), exist_ok=True)
        with open(AUTOSTART_FILE, "w") as f:
            f.write("[Desktop Entry]\nType=Application\nName=SysDash\n"
                    + (f"Exec={SNAP_NAME} --background\n" if SNAP else
                       f'Exec=python3 "{SCRIPT}" --background\n') +
                    f"Icon={ICON}\n"
                    "Comment=Start SysDash in the background at login\n"
                    "X-GNOME-Autostart-enabled=true\n")
    elif os.path.exists(AUTOSTART_FILE):
        os.remove(AUTOSTART_FILE)


def hm(hours):
    m = int(hours * 60)
    return f"{m // 60}h {m % 60:02d}m"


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
        self.title_label = Gtk.Label(label=title, xalign=0)
        self.title_label.add_css_class("card-title")
        self.append(self.title_label)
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

    def items(self):
        """[(label, text)] of the card's rows, for the report."""
        return [(k, v.get_text()) for k, (v, _bar) in self.rows.items()]

    def note_text(self):
        return self._note.get_text() if getattr(self, "_note", None) and \
            self._note.get_visible() else ""

    def note(self, text):
        """Show/hide a dim note line at the bottom of the card."""
        if not hasattr(self, "_note"):
            self._note = Gtk.Label(xalign=0, wrap=True, selectable=True)
            self._note.add_css_class("key")
            self.append(self._note)
        self._note.set_text(text or "")
        self._note.set_visible(bool(text))

    def reset(self):
        child = self.grid.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.grid.remove(child)
            child = nxt
        self.rows = {}


TRAY_XML = """<node>
<interface name="org.kde.StatusNotifierItem">
  <property name="Category" type="s" access="read"/>
  <property name="Id" type="s" access="read"/>
  <property name="Title" type="s" access="read"/>
  <property name="Status" type="s" access="read"/>
  <property name="IconName" type="s" access="read"/>
  <property name="IconThemePath" type="s" access="read"/>
  <property name="AttentionIconName" type="s" access="read"/>
  <property name="OverlayIconName" type="s" access="read"/>
  <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
  <property name="ItemIsMenu" type="b" access="read"/>
  <property name="Menu" type="o" access="read"/>
  <method name="Activate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
  <method name="SecondaryActivate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
  <method name="ContextMenu"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
  <method name="Scroll"><arg name="delta" type="i" direction="in"/><arg name="orientation" type="s" direction="in"/></method>
  <signal name="NewIcon"/>
  <signal name="NewStatus"><arg name="status" type="s"/></signal>
</interface>
<interface name="com.canonical.dbusmenu">
  <property name="Version" type="u" access="read"/>
  <property name="Status" type="s" access="read"/>
  <property name="TextDirection" type="s" access="read"/>
  <property name="IconThemePath" type="as" access="read"/>
  <method name="GetLayout">
    <arg type="i" name="parentId" direction="in"/><arg type="i" name="recursionDepth" direction="in"/>
    <arg type="as" name="propertyNames" direction="in"/>
    <arg type="u" name="revision" direction="out"/><arg type="(ia{sv}av)" name="layout" direction="out"/>
  </method>
  <method name="GetGroupProperties">
    <arg type="ai" name="ids" direction="in"/><arg type="as" name="propertyNames" direction="in"/>
    <arg type="a(ia{sv})" name="properties" direction="out"/>
  </method>
  <method name="GetProperty">
    <arg type="i" name="id" direction="in"/><arg type="s" name="name" direction="in"/>
    <arg type="v" name="value" direction="out"/>
  </method>
  <method name="Event">
    <arg type="i" name="id" direction="in"/><arg type="s" name="eventId" direction="in"/>
    <arg type="v" name="data" direction="in"/><arg type="u" name="timestamp" direction="in"/>
  </method>
  <method name="EventGroup">
    <arg type="a(isvu)" name="events" direction="in"/><arg type="ai" name="idErrors" direction="out"/>
  </method>
  <method name="AboutToShow">
    <arg type="i" name="id" direction="in"/><arg type="b" name="needUpdate" direction="out"/>
  </method>
  <method name="AboutToShowGroup">
    <arg type="ai" name="ids" direction="in"/>
    <arg type="ai" name="updatesNeeded" direction="out"/><arg type="ai" name="idErrors" direction="out"/>
  </method>
  <signal name="LayoutUpdated"><arg type="u" name="revision"/><arg type="i" name="parent"/></signal>
  <signal name="ItemsPropertiesUpdated">
    <arg type="a(ia{sv})" name="updatedProps"/><arg type="a(ias)" name="removedProps"/>
  </signal>
</interface>
</node>"""


class Tray:
    """Tray icon via the StatusNotifierItem D-Bus protocol (GNOME needs the
    AppIndicator extension, enabled by default on Ubuntu)."""
    ITEM_PATH, MENU_PATH = "/StatusNotifierItem", "/MenuBar"
    # menu id → (props, action)
    MENU = {1: ({"label": "Show SysDash"}, "show"),
            2: ({"type": "separator"}, None),
            3: ({"label": "Quit SysDash"}, "quit")}

    def __init__(self, app):
        self.app = app
        self.conn = app.get_dbus_connection()
        self.name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        self.registered = False
        node = Gio.DBusNodeInfo.new_for_xml(TRAY_XML)
        self.conn.register_object(self.ITEM_PATH,
                                  node.lookup_interface("org.kde.StatusNotifierItem"),
                                  self._item_call, self._item_prop, None)
        self.conn.register_object(self.MENU_PATH,
                                  node.lookup_interface("com.canonical.dbusmenu"),
                                  self._menu_call, self._menu_prop, None)
        Gio.bus_own_name_on_connection(self.conn, self.name, Gio.BusNameOwnerFlags.NONE,
                                       self._on_name, None)

    def _on_name(self, conn, name):
        Gio.bus_watch_name_on_connection(conn, "org.kde.StatusNotifierWatcher",
                                         Gio.BusNameWatcherFlags.NONE,
                                         self._on_watcher, self._on_watcher_gone)

    def _on_watcher(self, conn, name, owner):
        conn.call("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher",
                  "org.kde.StatusNotifierWatcher", "RegisterStatusNotifierItem",
                  GLib.Variant("(s)", (self.name,)), None, Gio.DBusCallFlags.NONE,
                  -1, None, self._on_registered)

    def _on_registered(self, conn, result):
        try:
            conn.call_finish(result)
            self.registered = True
        except GLib.Error:
            self.registered = False

    def _on_watcher_gone(self, conn, name):
        self.registered = False

    # StatusNotifierItem
    def _item_prop(self, conn, sender, path, iface, prop):
        return {
            "Category": GLib.Variant("s", "ApplicationStatus"),
            "Id": GLib.Variant("s", "sysdash"),
            "Title": GLib.Variant("s", "SysDash"),
            "Status": GLib.Variant("s", "Active"),
            "IconName": GLib.Variant("s", ICONS["tray"]),
            "IconThemePath": GLib.Variant("s", ICON_DIR),
            "AttentionIconName": GLib.Variant("s", ""),
            "OverlayIconName": GLib.Variant("s", ""),
            "ToolTip": GLib.Variant("(sa(iiay)ss)", ("", [], "SysDash", "")),
            "ItemIsMenu": GLib.Variant("b", False),
            "Menu": GLib.Variant("o", self.MENU_PATH),
        }.get(prop)

    def _item_call(self, conn, sender, path, iface, method, params, inv):
        if method in ("Activate", "SecondaryActivate"):
            GLib.idle_add(self.app.toggle_window)
        inv.return_value(None)

    # dbusmenu
    def _menu_prop(self, conn, sender, path, iface, prop):
        return {"Version": GLib.Variant("u", 3), "Status": GLib.Variant("s", "normal"),
                "TextDirection": GLib.Variant("s", "ltr"),
                "IconThemePath": GLib.Variant("as", [])}.get(prop)

    @staticmethod
    def _props(props):
        return {k: GLib.Variant("s", v) for k, v in props.items()}

    def _layout(self, mid):
        if mid == 0:
            kids = [GLib.Variant("(ia{sv}av)", self._layout(i)) for i in self.MENU]
            return (0, {"children-display": GLib.Variant("s", "submenu")}, kids)
        return (mid, self._props(self.MENU.get(mid, ({}, None))[0]), [])

    def _activate(self, mid):
        action = self.MENU.get(mid, ({}, None))[1]
        if action:
            GLib.idle_add(self.app.activate_action, action, None)

    def _menu_call(self, conn, sender, path, iface, method, params, inv):
        a = params.unpack()
        if method == "GetLayout":
            inv.return_value(GLib.Variant("(u(ia{sv}av))", (1, self._layout(a[0]))))
        elif method == "GetGroupProperties":
            ids = a[0] or list(self.MENU)
            inv.return_value(GLib.Variant("(a(ia{sv}))", (
                [(i, self._props(self.MENU[i][0])) for i in ids if i in self.MENU],)))
        elif method == "GetProperty":
            v = self.MENU.get(a[0], ({}, None))[0].get(a[1], "")
            inv.return_value(GLib.Variant("(v)", (GLib.Variant("s", v),)))
        elif method == "Event":
            if a[1] == "clicked":
                self._activate(a[0])
            inv.return_value(None)
        elif method == "EventGroup":
            for mid, ev, _data, _ts in a[0]:
                if ev == "clicked":
                    self._activate(mid)
            inv.return_value(GLib.Variant("(ai)", ([],)))
        elif method == "AboutToShow":
            inv.return_value(GLib.Variant("(b)", (False,)))
        elif method == "AboutToShowGroup":
            inv.return_value(GLib.Variant("(aiai)", ([], [])))
        else:
            inv.return_dbus_error("org.freedesktop.DBus.Error.UnknownMethod", method)


class AudioControl(Gtk.Box):
    """Device picker + mute toggle + volume slider for sinks or sources."""

    def __init__(self, title, node, icons):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.node, self.icons = node, icons
        self.ids, self.names, self._busy = [], [], False
        head = Gtk.Box(spacing=8)
        lbl = Gtk.Label(label=title, xalign=0)
        lbl.add_css_class("key")
        head.append(lbl)
        self.dd = Gtk.DropDown(model=Gtk.StringList(), hexpand=True)
        self.dd.connect("notify::selected", self.on_select)
        head.append(self.dd)
        self.append(head)
        row = Gtk.Box(spacing=8)
        self.mute = Gtk.ToggleButton(tooltip_text="Mute")
        self.mute.connect("toggled", self.on_mute)
        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 150, 1)
        self.scale.add_mark(100, Gtk.PositionType.BOTTOM, "100%")
        self.scale.set_hexpand(True)
        self.scale.set_draw_value(True)
        self.scale.connect("value-changed", self.on_volume)
        row.append(self.mute)
        row.append(self.scale)
        self.append(row)

    def update(self, nodes):
        """nodes: [(id, name, is_default)]. Returns a short state string."""
        self._busy = True
        try:
            ids = [n[0] for n in nodes]
            names = [n[1] for n in nodes]
            if ids != self.ids or names != self.names:
                self.ids, self.names = ids, names
                self.dd.set_model(Gtk.StringList.new(names or ["No device"]))
            default = next((i for i, n in enumerate(nodes) if n[2]), None)
            if default is not None and self.dd.get_selected() != default:
                self.dd.set_selected(default)
            vol, muted, _desc = sound_state(self.node)
            ok = vol is not None
            for w in (self.dd, self.mute, self.scale):
                w.set_sensitive(ok)
            if ok:
                if not self.scale.has_focus() or abs(self.scale.get_value() - vol) > 1:
                    self.scale.set_value(min(vol, 150))
                self.mute.set_active(muted)
            self.mute.set_icon_name(self.icons[1] if muted else self.icons[0])
            return "Muted" if muted else (f"{vol}%" if ok else "No device")
        finally:
            self._busy = False

    def on_select(self, dd, _pspec):
        i = dd.get_selected()
        if self._busy or i >= len(self.ids):
            return
        run(["wpctl", "set-default", str(self.ids[i])])

    def on_volume(self, scale):
        if not self._busy:
            run(["wpctl", "set-volume", self.node, f"{scale.get_value() / 100:.2f}"])

    def on_mute(self, btn):
        if not self._busy:
            run(["wpctl", "set-mute", self.node, "1" if btn.get_active() else "0"])
            self.mute.set_icon_name(self.icons[1] if btn.get_active() else self.icons[0])


class Chart(Gtk.Widget):
    """Line chart drawn with GTK's own render nodes (no pycairo needed)."""
    SERIES = (("cpu", (0.21, 0.52, 0.89)), ("ram", (0.18, 0.76, 0.49)),
              ("temp", (0.90, 0.38, 0.0)))

    def __init__(self, hist):
        super().__init__(hexpand=True)
        self.hist = hist
        self.set_size_request(-1, 150)

    def do_snapshot(self, snap):
        w, h = self.get_width(), self.get_height()
        if w <= 1 or h <= 1:
            return
        pad = 4
        fg = self.get_color()
        grid = Gdk.RGBA()
        grid.red, grid.green, grid.blue, grid.alpha = fg.red, fg.green, fg.blue, 0.15
        ypos = lambda v: pad + (h - 2 * pad) * (1 - max(0, min(100, v)) / 100)
        for y in (0, 25, 50, 75, 100):
            snap.append_color(grid, Graphene.Rect().init(0, ypos(y), w, 1))
        step = w / (HISTORY - 1)
        stroke = Gsk.Stroke.new(2)
        for key, (r, g, b) in self.SERIES:
            pts = list(self.hist[key])
            offset = HISTORY - len(pts)
            pb, started, any_seg = Gsk.PathBuilder.new(), False, False
            for i, v in enumerate(pts):
                if v is None:
                    started = False
                    continue
                x, y = (offset + i) * step, ypos(v)
                if started:
                    pb.line_to(x, y)
                    any_seg = True
                else:
                    pb.move_to(x, y)
                    started = True
            if any_seg:
                c = Gdk.RGBA()
                c.red, c.green, c.blue, c.alpha = r, g, b, 1.0
                snap.append_stroke(pb.to_path(), stroke, c)


class SysDash(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="SysDash")
        self.set_default_size(900, 640)
        self.app = app
        self._prev_cpu = cpu_times()
        self._prev_procs = process_samples()
        self._proc_time = time.monotonic()
        self._iface = default_iface()
        self._prev_net = iface_bytes(self._iface) if self._iface else (0, 0)
        self._net_time = time.monotonic()
        self._drive_keys = None
        self._told_background = False
        self.connect("close-request", self.on_close)

        self._prev_cores = core_times()
        self._prev_io = disk_io()
        self._io_time = time.monotonic()
        self._refresh_id = None

        hb = Gtk.HeaderBar()
        menu = Gio.Menu()
        opts = Gio.Menu()
        opts.append("Export Report…", "win.export")
        opts.append("Preferences", "app.preferences")
        menu.append_section(None, opts)
        q = Gio.Menu()
        q.append("Quit SysDash", "app.quit")
        menu.append_section(None, q)
        hb.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                   tooltip_text="Menu"))
        self.set_titlebar(hb)
        export = Gio.SimpleAction.new("export", None)
        export.connect("activate", lambda *_: self.export_report())
        self.add_action(export)
        self._wifi = None
        self._wifi_time = None                # None = look up on the next refresh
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
        self.spk = AudioControl("Output", SINK, ("audio-volume-high-symbolic",
                                                 "audio-volume-muted-symbolic"))
        self.mic = AudioControl("Input", SOURCE, ("microphone-sensitivity-high-symbolic",
                                                "microphone-disabled-symbolic"))
        self.sound.append(self.spk)
        self.sound.append(Gtk.Separator())
        self.sound.append(self.mic)

        # Battery (only shown if the machine has one)
        self.batt = Card("🔋 Battery") if battery_detail() else None
        if self.batt is None and SNAP:
            self.batt = Card("🔋 Battery")
            self.batt.note("No battery found, or access is blocked. " +
                           needs("hardware-observe"))

        # Drives
        self.drives = Card("💾 Drives")

        # Charts
        self.chart_card = Card("📈 Last 60 seconds")

        # Per-core CPU
        self.cores = Card("🧠 CPU Cores")
        self.chart = Chart(self.hist)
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

        self.card_map = {"datetime": self.dt_card, "user": self.user_card,
                         "health": self.health, "chart": self.chart_card,
                         "cores": self.cores, "processes": self.proc_card,
                         "network": self.net, "battery": self.batt,
                         "drives": self.drives, "sound": self.sound, "config": self.config}
        for c in self.card_map.values():
            if c:
                c.set_size_request(400, -1)
                flow.append(c)

        self.fill_static()
        self.tick_clock()
        self.refresh()
        GLib.timeout_add(1000, self.tick_clock)
        self.apply_settings()
        self.connect("map", lambda *_: self.refresh_display())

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

        du = shutil.disk_usage(ROOT)
        dp = 100 * du.used / du.total
        self.health.set("Disk (/)", f"{human(du.used)} / {human(du.total)} ({dp:.0f}%)", dp)

        t = cpu_temp()
        self.health.set("CPU temp", f"{t:.0f} °C" if t is not None
                        else needs("hardware-observe"))
        l1, l5, l15 = os.getloadavg()
        self.health.set("Load avg", f"{l1:.2f}  {l5:.2f}  {l15:.2f}")
        self.health.set("Uptime", uptime_str())
        bat = battery()
        if bat:
            self.health.set("Battery", bat)
        self.health.set("Status", self.status(cpu, mp, dp, t))
        self.refresh_cores_io()

        self.hist["cpu"].append(cpu)
        self.hist["ram"].append(mp)
        self.hist["temp"].append(t)
        self.chart.queue_draw()

        # While hidden in the background only the cheap readings above run
        # (they feed alerts and the chart); everything below is display-only.
        if self.get_visible():
            self.refresh_display()
        self.check_alerts(t, dp)
        return True

    def refresh_display(self):
        """Readings only needed on screen; also run as soon as the window is shown."""
        self.sample_procs()
        self.refresh_net()
        self.refresh_sound()
        self.refresh_battery()
        self.refresh_drives()

    # ----- settings -----
    def apply_settings(self):
        """(Re)apply refresh rate, chart span and card visibility from settings."""
        st = self.app.settings
        if self._refresh_id:
            GLib.source_remove(self._refresh_id)
        self._refresh_id = GLib.timeout_add(int(st["refresh_s"] * 1000), self.refresh)
        span = HISTORY * st["refresh_s"]
        self.chart_card.title_label.set_text(
            "📈 Last " + (f"{span} seconds" if span < 120 else f"{span / 60:g} minutes"))
        for key, card in self.card_map.items():
            if card and card.get_parent():
                card.get_parent().set_visible(st.get(f"card_{key}", True))

    # ----- per-core CPU and disk I/O -----
    def refresh_cores_io(self):
        cur = core_times()
        mhz = core_mhz()
        if len(cur) != len(self._prev_cores):   # CPU hot-plug: rebuild
            self._prev_cores = cur
            self.cores.reset()
            return
        busiest = (None, -1)
        for i, ((idle, total), (pidle, ptotal)) in enumerate(zip(cur, self._prev_cores)):
            dt = total - ptotal
            pct = 100 * (1 - (idle - pidle) / dt) if dt else 0
            clock = f" · {mhz[i] / 1000:.2f} GHz" if i < len(mhz) else ""
            self.cores.set(f"Core {i}", f"{pct:.0f}%{clock}", pct)
            if pct > busiest[1]:
                busiest = (i, pct)
        self._prev_cores = cur
        if busiest[0] is not None:
            self.cores.set("Busiest", f"Core {busiest[0]} ({busiest[1]:.0f}%)")
        now = time.monotonic()
        rd, wr = disk_io()
        prd, pwr = self._prev_io
        el = max(now - self._io_time, 0.1)
        self._prev_io, self._io_time = (rd, wr), now
        self.health.set("Disk activity", f"Read {rate(max(rd - prd, 0) / el)} · "
                                         f"Write {rate(max(wr - pwr, 0) / el)}")

    # ----- export report -----
    def build_report(self):
        now = datetime.now().astimezone()
        out = [f"# SysDash report — {socket.gethostname()}",
               f"_Generated {now.strftime('%Y-%m-%d %H:%M:%S %Z')} by SysDash._",
               "",
               "> Contains your username, local IP and Wi-Fi name. Review before sharing.",
               ""]
        esc = lambda t: str(t).replace("|", "\\|").replace("\n", "<br>")

        def table(rows):
            if rows:
                out.extend(["| Item | Value |", "|---|---|"])
                out.extend(f"| {esc(k)} | {esc(v)} |" for k, v in rows)
            out.append("")

        for key, card in self.card_map.items():
            if not card:
                continue
            out.append(f"## {card.title_label.get_text()}")
            if key == "chart":
                rows = []
                for name, k, unit in (("CPU", "cpu", "%"), ("RAM", "ram", "%"),
                                      ("CPU temp", "temp", " °C")):
                    vals = [v for v in self.hist[k] if v is not None]
                    if vals:
                        rows.append((name, f"avg {sum(vals) / len(vals):.0f}{unit}, "
                                           f"max {max(vals):.0f}{unit}"))
                table(rows)
                continue
            if key == "processes":
                procs = [r["proc"] for r in self.proc_rows if r["proc"]]
                sort = "CPU" if self.sort_dd.get_selected() == 0 else "memory"
                out.append(f"Top {len(procs)} by {sort}:")
                out.append("")
                out.extend(["| Name | PID | CPU | RAM |", "|---|---|---|---|"])
                out.extend(f"| {esc(n)} | {pid} | {c:.1f}% | {human(rss)} |"
                           for pid, n, c, rss, _uid in procs)
                out.append("")
                continue
            rows = card.items()
            if key == "datetime":
                rows = [("Time", self.clock.get_text()), ("Date", self.date.get_text())] + rows
            if key == "sound":
                for label, ctl in (("Output device", self.spk), ("Input device", self.mic)):
                    i = ctl.dd.get_selected()
                    if i < len(ctl.names):
                        rows.append((label, ctl.names[i]))
            table(rows)
            if card.note_text():
                out.extend([f"_{esc(card.note_text())}_", ""])
        return "\n".join(out)

    def export_report(self):
        dlg = Gtk.FileDialog(title="Export SysDash Report", modal=True,
                             initial_name=datetime.now().strftime("sysdash-report-%Y%m%d-%H%M.md"))
        docs = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOCUMENTS)
        if docs and os.path.isdir(docs):
            dlg.set_initial_folder(Gio.File.new_for_path(docs))
        filt = Gtk.FileFilter(name="Markdown")
        filt.add_pattern("*.md")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(filt)
        dlg.set_filters(filters)
        dlg.save(self, None, self.on_export_chosen)

    def on_export_chosen(self, dlg, result):
        try:
            f = dlg.save_finish(result)
        except GLib.Error:
            return                                  # cancelled
        try:
            f.replace_contents(self.build_report().encode(), None, False,
                               Gio.FileCreateFlags.REPLACE_DESTINATION, None)
            notify("Report saved", f.get_parse_name(), "normal")
        except GLib.Error as e:
            Gtk.AlertDialog(message="Could not save the report", detail=e.message).show(self)

    # ----- window / background -----
    def on_close(self, _win):
        if not self.app.settings.get("background", True):
            return False                      # normal close → app quits
        self.set_visible(False)
        if not self._told_background:
            self._told_background = True
            notify("SysDash is still running",
                   "Alerts stay active. Reopen it from the tray icon or app menu; "
                   "quit from the ☰ menu or tray.", "normal")
        return True

    # ----- battery -----
    def refresh_battery(self):
        if not self.batt:
            return
        b = battery_detail()
        if not b:
            return
        self.batt.note(None)
        cap = b["capacity"]
        self.batt.set("Charge", f"{cap}%" if cap is not None else "—", cap or 0)
        self.batt.set("Status", b["status"])
        eta = b["eta"]
        self.batt.set("Time left", f"{hm(eta[0])} {eta[1]}" if eta else "—")
        self.batt.set("Power draw", f"{b['power'] / 1e6:.1f} W" if b["power"] else "—")
        if b["full"] and b["design"]:
            h = 100 * b["full"] / b["design"]
            verdict = "Good" if h >= 80 else "Worn — shorter runtime than new"
            self.batt.set("Health", f"{h:.0f}% — {verdict}\n"
                                    f"{b['full'] / 1e6:.1f} Wh now vs "
                                    f"{b['design'] / 1e6:.1f} Wh when new", h)
        else:
            self.batt.set("Health", "Not reported")
        self.batt.set("Charge cycles", b["cycles"] if b["cycles"] is not None else "Not reported")
        if b["model"]:
            self.batt.set("Model", b["model"])

    # ----- drives -----
    def refresh_drives(self):
        ds = drives()
        keys = [d[0] for d in ds]
        if keys != self._drive_keys:
            self._drive_keys = keys
            self.drives.reset()
        if not ds:
            self.drives.set("Drives", needs("mount-observe", "None found"))
        for mnt, name, fs, used, total, usb in ds:
            pct = 100 * used / total
            self.drives.set(mnt + ("  (USB)" if usb else ""),
                            f"{human(used)} / {human(total)} ({pct:.0f}%)\n{name} · {fs}", pct)

    # ----- processes -----
    def sample_procs(self):
        total = proc_visibility()
        now = time.monotonic()
        elapsed = max(now - self._proc_time, 0.1)
        self._proc_time = now
        cur = process_samples()
        snap = []
        for pid, (name, ticks, rss, uid) in cur.items():
            prev = self._prev_procs.get(pid)
            d = ticks - prev[1] if prev and prev[0] == name else 0
            snap.append((pid, name, 100 * d / CLK_TCK / elapsed, rss, uid))
        self._prev_procs = cur
        self._proc_snapshot = snap
        limited = SNAP and total and len(cur) < 0.5 * total
        self.proc_card.note(f"Showing {len(cur)} of {total} processes. " +
                            needs("system-observe") if limited else None)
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
                msg = f"No permission to end “{name}”." + (
                    " " + needs("process-control") if SNAP else "")
        if msg:
            Gtk.AlertDialog(message=msg).show(self)

    # ----- network -----
    def refresh_net(self):
        now = time.monotonic()
        elapsed = max(now - self._net_time, 0.1)
        self._net_time = now
        iface = default_iface()
        if iface != self._iface:
            self._iface = iface
            self._prev_net = iface_bytes(iface) if iface else (0, 0)
            self._wifi = None
            self._wifi_time = None
        if not iface:
            self.net.set("Status", "Offline")
            return
        rx, tx = iface_bytes(iface)
        prx, ptx = self._prev_net
        self._prev_net = (rx, tx)
        wireless = os.path.isdir(f"/sys/class/net/{iface}/wireless")
        # Wi-Fi lookup about every 10 s (9.5 allows for timer jitter)
        if wireless and (self._wifi_time is None or now - self._wifi_time >= 9.5):
            self._wifi = wifi_info(iface)
            self._wifi_time = now
        self.net.set("Status", "Online")
        self.net.set("Interface", f"{iface} ({'Wi-Fi' if wireless else 'Ethernet'})")
        if wireless:
            if self._wifi == "denied":
                self.net.set("Wi-Fi", needs("network-manager-observe"))
            elif self._wifi:
                ssid, sig = self._wifi
                self.net.set("Wi-Fi", ssid)
                self.net.set("Signal", f"{sig}%" if sig else "—", int(sig) if sig else 0)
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

        st = self.app.settings
        for key in ("temp", "disk", "batt"):
            if not st[f"alert_{key}_on"]:
                self._alerts.discard(key)          # re-arm when switched back on
        if temp is not None and st["alert_temp_on"]:
            lim = st["alert_temp"]
            edge("temp", temp > lim, temp < lim - 5,
                 "CPU is hot", f"CPU temperature is {temp:.0f} °C.")
        if st["alert_disk_on"]:
            lim = st["alert_disk"]
            edge("disk", disk > lim, disk < lim - 2,
                 "Disk almost full", f"Root disk is {disk:.0f}% full.")
        b = battery_raw()
        if b and st["alert_batt_on"]:
            pct, status = b
            lim = st["alert_batt"]
            low = status == "Discharging" and pct < lim
            edge("batt", low, status != "Discharging" or pct > lim + 5,
                 "Battery low", f"Battery at {pct}%. Plug in the charger.")


    def status(self, cpu, mem, disk, temp):
        st = self.app.settings
        issues = []
        if cpu > 90: issues.append("high CPU")
        if mem > 90: issues.append("low memory")
        if disk > st["alert_disk"]: issues.append("disk almost full")
        if temp is not None and temp > st["alert_temp"]: issues.append("hot CPU")
        return "✅ Healthy" if not issues else "⚠️ " + ", ".join(issues)

    # sound
    def refresh_sound(self):
        sinks, sources = audio_nodes()
        self.sound.set("Speaker", self.spk.update(sinks))
        self.sound.set("Microphone", self.mic.update(sources))
        note = None
        if SNAP and not sinks and not sources:
            # Only blame the permission when it really is disconnected
            note = (needs("pipewire") if plug_connected("pipewire") is False
                    else "Could not read sound devices from PipeWire.")
        self.sound.note(note)

class Preferences:
    """Preferences dialog (libadwaita). Changes apply and save immediately."""

    def __init__(self, app):
        self.app = app
        st = app.settings
        page = Adw.PreferencesPage(title="Preferences", icon_name="preferences-system-symbolic")

        gen = Adw.PreferencesGroup(title="General")
        self.refresh = Adw.ComboRow(title="Refresh every",
                                    subtitle="Charts cover 30 readings",
                                    model=Gtk.StringList.new(["1 second", "2 seconds",
                                                              "5 seconds", "10 seconds"]))
        self.rates = [1, 2, 5, 10]
        self.refresh.set_selected(self.rates.index(st["refresh_s"])
                                  if st["refresh_s"] in self.rates else 1)
        self.refresh.connect("notify::selected", self.on_refresh)
        gen.add(self.refresh)
        gen.add(self.action_switch("Keep running when closed",
                                   "Alerts keep working in the background", "background"))
        gen.add(self.action_switch("Start at login", "Starts hidden, in the tray", "autostart"))
        page.add(gen)

        al = Adw.PreferencesGroup(title="Alerts",
                                  description="Desktop notifications. Each fires once, "
                                              "then again after the value recovers.")
        for key, title, lo, hi, unit, sub in (
                ("temp", "CPU temperature above", 50, 100, "°C", "Re-arms 5 °C lower"),
                ("disk", "Root disk fuller than", 50, 99, "%", "Re-arms 2% lower"),
                ("batt", "Battery below", 5, 50, "%", "While discharging; re-arms 5% higher")):
            row = Adw.SpinRow.new_with_range(lo, hi, 1)
            row.set_title(f"{title} ({unit})")
            row.set_subtitle(sub)
            row.set_value(st[f"alert_{key}"])
            row.connect("notify::value", self.on_value, f"alert_{key}")
            sw = Gtk.Switch(active=st[f"alert_{key}_on"], valign=Gtk.Align.CENTER,
                            tooltip_text="Alert on/off")
            sw.connect("notify::active", self.on_switch, f"alert_{key}_on", row)
            row.add_prefix(sw)
            al.add(row)
        page.add(al)

        cg = Adw.PreferencesGroup(title="Cards", description="Choose what the window shows")
        for key, title in CARDS.items():
            r = Adw.SwitchRow(title=title, active=st.get(f"card_{key}", True),
                              use_markup=False)
            r.connect("notify::active", self.on_card, f"card_{key}")
            cg.add(r)
        page.add(cg)

        reset = Adw.PreferencesGroup()
        btn = Gtk.Button(label="Reset to Defaults", halign=Gtk.Align.CENTER)
        btn.add_css_class("destructive-action")
        btn.connect("clicked", self.on_reset)
        reset.add(btn)
        page.add(reset)

        if hasattr(Adw, "PreferencesDialog"):          # libadwaita ≥ 1.5
            self.dlg = Adw.PreferencesDialog()
            self.dlg.add(page)
        else:
            self.dlg = Adw.PreferencesWindow(modal=True)
            self.dlg.add(page)

    def present(self, parent):
        if isinstance(self.dlg, Adw.PreferencesWindow):
            self.dlg.set_transient_for(parent)
            self.dlg.present()
        else:
            self.dlg.present(parent)

    def action_switch(self, title, subtitle, action_name):
        action = self.app.lookup_action(action_name)
        r = Adw.SwitchRow(title=title, subtitle=subtitle,
                          active=action.get_state().get_boolean())

        def changed(row, _p):
            if row.get_active() != action.get_state().get_boolean():
                action.change_state(GLib.Variant("b", row.get_active()))
                row.set_active(action.get_state().get_boolean())   # reflect failures
        r.connect("notify::active", changed)
        return r

    def save(self):
        save_settings(self.app.settings)
        if self.app.win:
            self.app.win.apply_settings()

    def on_refresh(self, row, _p):
        self.app.settings["refresh_s"] = self.rates[row.get_selected()]
        self.save()

    def on_value(self, row, _p, key):
        self.app.settings[key] = int(row.get_value())
        self.save()

    def on_switch(self, sw, _p, key, row):
        self.app.settings[key] = sw.get_active()
        self.save()

    def on_card(self, row, _p, key):
        self.app.settings[key] = row.get_active()
        self.save()

    def on_reset(self, _btn):
        keep = {"background": self.app.settings["background"]}
        self.app.settings.clear()
        self.app.settings.update({**DEFAULTS, **keep})
        self.save()
        self.dlg.close()
        GLib.idle_add(self.app.activate_action, "preferences", None)   # reopen with defaults


class App(Gtk.Application):
    def __init__(self, start_hidden=False):
        super().__init__(application_id=APP_ID)
        self.start_hidden = start_hidden
        self.settings = load_settings()
        self.win = None
        self.tray = None

    def do_startup(self):
        Gtk.Application.do_startup(self)
        Adw.init()
        prov = Gtk.CssProvider()
        prov.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        # Use the SysDash icon if installed, else the theme's system-monitor icon
        global ICON_DIR
        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        if SNAP and os.path.isdir(os.path.join(SNAP, "usr/share/icons")):
            ICON_DIR = os.path.join(SNAP, "usr/share/icons")   # tray reads it from host
            theme.add_search_path(ICON_DIR)
        if theme.has_icon(ICON):
            ICONS["app"] = ICON
        if theme.has_icon(ICON + "-symbolic"):
            ICONS["tray"] = ICON + "-symbolic"
        Gtk.Window.set_default_icon_name(ICONS["app"])

        def add(name, cb, state=None):
            if state is None:
                a = Gio.SimpleAction.new(name, None)
                a.connect("activate", cb)
            else:
                a = Gio.SimpleAction.new_stateful(name, None, GLib.Variant("b", state))
                a.connect("change-state", cb)
            self.add_action(a)

        add("show", lambda *_: self.show_window())
        add("quit", lambda *_: self.quit())
        add("background", self.on_background, self.settings.get("background", True))
        add("autostart", self.on_autostart, os.path.exists(AUTOSTART_FILE))
        add("preferences", lambda *_: self.show_preferences())
        self.set_accels_for_action("app.quit", ["<Control>q"])
        self.set_accels_for_action("app.preferences", ["<Control>comma"])
        self.set_accels_for_action("win.export", ["<Control>e"])
        try:
            self.tray = Tray(self)
        except Exception as e:                # tray is optional
            print(f"SysDash: tray icon unavailable ({e})", file=sys.stderr)

    def do_activate(self):
        if not self.win:
            self.win = SysDash(self)
        if self.start_hidden:                 # launched at login: stay in background
            self.start_hidden = False
            return
        self.show_window()

    def show_window(self):
        if not self.win:
            self.win = SysDash(self)
        self.win.present()

    def show_preferences(self):
        self.show_window()
        Preferences(self).present(self.win)

    def toggle_window(self):
        if self.win and self.win.get_visible() and self.win.is_active():
            self.win.set_visible(False)
        else:
            self.show_window()

    def on_background(self, action, value):
        action.set_state(value)
        self.settings["background"] = value.get_boolean()
        save_settings(self.settings)

    def on_autostart(self, action, value):
        try:
            set_autostart(value.get_boolean())
            action.set_state(value)
        except OSError as e:
            notify("SysDash", f"Could not change start-at-login: {e}", "normal")


if __name__ == "__main__":
    hidden = "--background" in sys.argv[1:]
    sys.exit(App(start_hidden=hidden).run(sys.argv[:1]))

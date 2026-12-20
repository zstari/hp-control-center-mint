#!/usr/bin/env python3
import glob
import html
import os
import re
import platform
import shlex
import shutil
import subprocess
import sys
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtCore import QLibraryInfo, Qt, QTimer
from PyQt6.QtGui import (
    QAction, QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen
)
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QMainWindow, QMenu, QMessageBox, QProgressBar, QPushButton, QScrollArea, QSlider,
    QStackedWidget, QStyle, QSystemTrayIcon, QTextEdit, QVBoxLayout, QWidget
)

STYLESHEET = """
QMainWindow, QWidget#Central {
    background-color: #1c1c1e;
    color: #f2f2f7;
    font-family: "Inter", "Noto Sans", sans-serif;
    font-size: 13px;
}
QFrame#Sidebar {
    background-color: #242426;
    border-right: 1px solid #323236;
}
QLabel#AppTitle {
    font-size: 15px;
    font-weight: 700;
    color: #ffffff;
    padding: 6px 4px;
}
QLabel#AppSub {
    font-size: 11px;
    color: #8e8e93;
    padding: 0 4px 10px 4px;
}
QPushButton.NavBtn {
    text-align: left;
    padding: 10px 14px;
    border-radius: 8px;
    border: none;
    background-color: transparent;
    color: #d1d1d6;
    font-weight: 500;
}
QPushButton.NavBtn:hover {
    background-color: #2f2f32;
}
QPushButton.NavBtn:checked {
    background-color: #0a84ff;
    color: #ffffff;
    font-weight: 600;
}
QFrame.Card {
    background-color: #262629;
    border: 1px solid #36363a;
    border-radius: 12px;
}
QLabel.CardTitle {
    font-size: 13px;
    font-weight: 700;
    color: #ffffff;
    margin-bottom: 4px;
}
QLabel.Muted {
    color: #98989d;
    font-size: 12px;
}
QPushButton {
    background-color: #343438;
    color: #f2f2f7;
    border: 1px solid #45454a;
    border-radius: 8px;
    padding: 7px 12px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #3f3f44;
}
QPushButton:pressed {
    background-color: #2c2c30;
}
QPushButton:checked {
    background-color: #0a84ff;
    border-color: #0a84ff;
    color: #ffffff;
    font-weight: 600;
}
QPushButton.ToggleBtn:checked {
    background-color: #30d158;
    border-color: #30d158;
    color: #0d1f12;
    font-weight: 700;
}
QPushButton.DangerBtn:checked {
    background-color: #ff453a;
    border-color: #ff453a;
    color: #ffffff;
    font-weight: 700;
}
QComboBox {
    background-color: #343438;
    color: #f2f2f7;
    border: 1px solid #45454a;
    border-radius: 8px;
    padding: 6px 10px;
}
QComboBox::drop-down {
    border: none;
    width: 24px;
}
QComboBox QAbstractItemView {
    background-color: #2c2c2e;
    color: #f2f2f7;
    selection-background-color: #0a84ff;
    border: 1px solid #45454a;
}
QSlider::groove:horizontal {
    height: 6px;
    background: #3a3a3f;
    border-radius: 3px;
}
QSlider::sub-page:horizontal {
    background: #0a84ff;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    background: #ffffff;
    width: 16px;
    height: 16px;
    margin: -5px 0;
    border-radius: 8px;
}
QProgressBar {
    background-color: #343438;
    border: none;
    border-radius: 7px;
    height: 18px;
    text-align: center;
    color: #ffffff;
    font-weight: 700;
    font-size: 11px;
}
QProgressBar::chunk {
    border-radius: 7px;
    background-color: #30d158;
}
QTextEdit {
    background-color: #1c1c1e;
    color: #e5e5ea;
    border: 1px solid #36363a;
    border-radius: 8px;
    padding: 8px;
    font-family: monospace;
    font-size: 12px;
}
"""

APP_NAME = "HP Control Center (Mint)"
DATA_DIR = os.path.expanduser("~/.local/share/hp-control-center-mint")
ALS_SERVICE = "hp-control-mint-als-brightness.service"

# A segédmodulok forrásból és telepített helyről is elérhetők legyenek.
for _module_dir in (os.path.dirname(os.path.abspath(__file__)), DATA_DIR):
    if _module_dir not in sys.path:
        sys.path.insert(0, _module_dir)
from async_tasks_mint import (
    CallableWorker,
    LatestValueDebouncer,
    RefreshGate,
    apply_qt_platform_fallback,
    run_command_sync,
)


def helper_path(filename):
    """Segédmodul keresése: forráskönyvtárban, majd a telepített adatmappában."""
    here = os.path.dirname(os.path.abspath(__file__))
    for cand in (os.path.join(here, filename), os.path.join(DATA_DIR, filename)):
        if os.path.exists(cand):
            return cand
    return os.path.join(DATA_DIR, filename)


def os_pretty_name():
    """Operációs rendszer neve az /etc/os-release alapján."""
    for line in (read_file("/etc/os-release", "") or "").splitlines():
        if line.startswith("PRETTY_NAME="):
            return line.split("=", 1)[1].strip().strip('"')
    return "Linux"


def run_cmd(cmd, timeout=3):
    """Külső parancs futtatása; KIZÁRÓLAG háttérszálból hívható."""
    rc, out, err, _timed_out = run_command_sync(cmd, timeout=timeout)
    return rc, out, err


def read_file(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return default


def find_battery():
    bats = sorted(glob.glob("/sys/class/power_supply/BAT*"))
    return bats[0] if bats else None


_CPU_TEMP_PATH = None
_NVME_TEMP_PATH = None
_BACKLIGHT_PATH = None
_DISK_CACHE = (0.0, "N/A")


def _cached_sysfs_value(path):
    val = read_file(path) if path else None
    return int(val) / 1000.0 if val and val.lstrip("-").isdigit() else None


def get_cpu_temp_val():
    global _CPU_TEMP_PATH
    value = _cached_sysfs_value(_CPU_TEMP_PATH)
    if value is not None:
        return value
    for tz in sorted(glob.glob("/sys/class/thermal/thermal_zone*")):
        if read_file(os.path.join(tz, "type")) == "x86_pkg_temp":
            _CPU_TEMP_PATH = os.path.join(tz, "temp")
            return _cached_sysfs_value(_CPU_TEMP_PATH)
    for hw in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        if read_file(os.path.join(hw, "name")) in ("coretemp", "k10temp", "zenpower"):
            _CPU_TEMP_PATH = os.path.join(hw, "temp1_input")
            return _cached_sysfs_value(_CPU_TEMP_PATH)
    return None


def get_nvme_temp():
    global _NVME_TEMP_PATH
    value = _cached_sysfs_value(_NVME_TEMP_PATH)
    if value is None:
        for hw in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
            if read_file(os.path.join(hw, "name")) == "nvme":
                _NVME_TEMP_PATH = os.path.join(hw, "temp1_input")
                value = _cached_sysfs_value(_NVME_TEMP_PATH)
                break
    return f"{value:.1f} °C" if value is not None else "N/A"


_FAN_PATH = None


def get_fan_rpm():
    """Ventilátor-fordulatszám hwmonból (hp_wmi), ha elérhető."""
    global _FAN_PATH
    value = read_file(_FAN_PATH) if _FAN_PATH else None
    if value is None or not value.lstrip("-").isdigit():
        _FAN_PATH = None
        for hw in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
            if read_file(os.path.join(hw, "name")) in ("hp_wmi", "hp"):
                for fan in sorted(glob.glob(os.path.join(hw, "fan*_input"))):
                    _FAN_PATH = fan
                    value = read_file(fan)
                    break
            if _FAN_PATH:
                break
    if value is not None and value.lstrip("-").isdigit():
        return f"{int(value)} RPM"
    return None


def get_ram_usage():
    mem = {}
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 2:
                    mem[parts[0].rstrip(":")] = int(parts[1])
        total = mem.get("MemTotal", 0) / 1024 / 1024
        avail = mem.get("MemAvailable", 0) / 1024 / 1024
        used = total - avail
        return f"{used:.1f} GB / {total:.1f} GB ({(used / total) * 100:.0f}%)"
    except Exception:
        return "N/A"


def get_disk_usage():
    global _DISK_CACHE
    now = time.monotonic()
    if now - _DISK_CACHE[0] < 30:
        return _DISK_CACHE[1]
    try:
        total, used, free = shutil.disk_usage("/")
        gb = 1024 ** 3
        result = f"{free / gb:.1f} GB szabad / {total / gb:.0f} GB ({(used / total) * 100:.0f}% foglalt)"
    except Exception:
        result = "N/A"
    _DISK_CACHE = (now, result)
    return result


def get_uptime():
    raw = read_file("/proc/uptime")
    if not raw:
        return "N/A"
    try:
        secs = int(float(raw.split()[0]))
    except (ValueError, IndexError):
        return "N/A"
    days, rem = divmod(secs, 86400)
    hours, rem = divmod(rem, 3600)
    mins, _ = divmod(rem, 60)
    return f"{days} nap, {hours} óra, {mins} perc" if days > 0 else f"{hours} óra, {mins} perc"


def get_local_ip():
    rc, out, _ = run_cmd(["hostname", "-I"])
    return out.split()[0] if rc == 0 and out else "Nincs kapcsolat"


def get_wifi_info():
    rc, out, _ = run_cmd(["nmcli", "-t", "-f", "ACTIVE,SSID,SIGNAL", "dev", "wifi", "list", "--rescan", "no"])
    if rc == 0:
        for line in out.splitlines():
            if line.startswith("yes:"):
                # nmcli -t escapes ':' inside SSIDs as '\:'.
                match = re.match(r"yes:(.*):(\d+)$", line)
                if match:
                    ssid = match.group(1).replace("\\:", ":")
                    return f"{ssid or 'Rejtett hálózat'} ({match.group(2)}%)"
    return "Nincs csatlakoztatva"


def get_power_profile():
    rc, out, _ = run_cmd([
        "busctl", "get-property",
        "org.freedesktop.UPower.PowerProfiles",
        "/org/freedesktop/UPower/PowerProfiles",
        "org.freedesktop.UPower.PowerProfiles",
        "ActiveProfile"
    ])
    if rc == 0 and '"' in out:
        return out.split('"')[1]
    return None


def set_power_profile_dbus(profile):
    rc, _, err = run_cmd([
        "busctl", "set-property",
        "org.freedesktop.UPower.PowerProfiles",
        "/org/freedesktop/UPower/PowerProfiles",
        "org.freedesktop.UPower.PowerProfiles",
        "ActiveProfile", "s", profile
    ])
    return rc == 0, err


def _preferred_backlight_path():
    """Natív driver háttérvilágítása az acpi_video eszköz előtt.

    Így az olvasás (sysfs), a csúszka és az ALS automatika ugyanazt
    az eszközt használja akkor is, ha több backlight eszköz van.
    """
    global _BACKLIGHT_PATH
    if _BACKLIGHT_PATH and os.path.isdir(_BACKLIGHT_PATH):
        return _BACKLIGHT_PATH
    paths = sorted(glob.glob("/sys/class/backlight/*"))
    chosen = None
    for prefix in ("intel_backlight", "amdgpu_bl", "nvidia_"):
        for path in paths:
            if os.path.basename(path).startswith(prefix):
                chosen = path
                break
        if chosen:
            break
    if chosen is None:
        for path in paths:
            if not os.path.basename(path).startswith("acpi_video"):
                chosen = path
                break
    if chosen is None and paths:
        chosen = paths[0]
    _BACKLIGHT_PATH = chosen
    return chosen


def get_screen_brightness():
    backlight = _preferred_backlight_path()
    if backlight:
        c = read_file(os.path.join(backlight, "brightness"))
        m = read_file(os.path.join(backlight, "max_brightness"))
        if c and m and c.isdigit() and m.isdigit() and int(m) > 0:
            return int(round((int(c) / int(m)) * 100)), int(m)
    rc, out, _ = run_cmd(["brightnessctl", "-m"])
    if rc == 0 and out:
        # brightnessctl -m: eszköz,osztály,aktuális,százalék%,max
        # Csak a backlight osztályú sor érdekel (a LED-ek nem).
        for line in out.splitlines():
            parts = line.split(",")
            if (
                len(parts) >= 5
                and parts[1] == "backlight"
                and parts[3].rstrip("%").isdigit()
            ):
                return (
                    int(parts[3].rstrip("%")),
                    int(parts[4]) if parts[4].isdigit() else None,
                )
    return None, None


def set_screen_brightness(percent, max_val=None):
    """Háttérszálból hívandó; (rc, hiba) eredménnyel tér vissza."""
    percent = max(0, min(100, int(percent)))
    cmd = ["brightnessctl"]
    backlight = _preferred_backlight_path()
    if backlight:
        cmd += ["-d", os.path.basename(backlight)]
    cmd += ["set", f"{percent}%"]
    rc, out, err = run_cmd(cmd, timeout=5)
    return rc, err or out


def get_kbd_backlight():
    rc1, cur, _ = run_cmd([
        "busctl", "call", "org.freedesktop.UPower",
        "/org/freedesktop/UPower/KbdBacklight",
        "org.freedesktop.UPower.KbdBacklight", "GetBrightness"
    ])
    rc2, mx, _ = run_cmd([
        "busctl", "call", "org.freedesktop.UPower",
        "/org/freedesktop/UPower/KbdBacklight",
        "org.freedesktop.UPower.KbdBacklight", "GetMaxBrightness"
    ])
    if rc1 == 0 and rc2 == 0:
        try:
            return int(cur.split()[-1]), int(mx.split()[-1])
        except Exception:
            pass
    return None, None


def set_kbd_backlight(level):
    """Háttérszálból hívandó."""
    return run_cmd([
        "busctl", "call", "org.freedesktop.UPower",
        "/org/freedesktop/UPower/KbdBacklight",
        "org.freedesktop.UPower.KbdBacklight", "SetBrightness", "i", str(level)
    ])


def get_audio_sinks():
    rc, out, _ = run_cmd(["pactl", "list", "sinks"])
    rc_def, default_sink, _ = run_cmd(["pactl", "get-default-sink"])
    sinks = []
    if rc == 0:
        cur_name = None
        for line in out.splitlines():
            line_s = line.strip()
            if line_s.startswith("Name:"):
                cur_name = line_s.split(":", 1)[1].strip()
            elif line_s.startswith("Description:") and cur_name:
                desc = line_s.split(":", 1)[1].strip()
                sinks.append((cur_name, desc))
                cur_name = None
    return sinks, (default_sink if rc_def == 0 else "")


def _probe_wifi_radio():
    rc, out, _ = run_cmd(["nmcli", "radio", "wifi"], timeout=3)
    return rc == 0 and out.lower() == "enabled"


def _probe_bluetooth():
    rc, out, _ = run_cmd(["bluetoothctl", "show"], timeout=3)
    return rc == 0 and "Powered: yes" in out


def _probe_mic_muted():
    rc, out, _ = run_cmd(
        ["wpctl", "get-volume", "@DEFAULT_AUDIO_SOURCE@"], timeout=3
    )
    return rc == 0 and "MUTED" in out


def _probe_als_active():
    rc, out, _ = run_cmd(
        ["systemctl", "--user", "is-active", ALS_SERVICE], timeout=3
    )
    return rc == 0 and out == "active"


def collect_slow_snapshot():
    """Minden subprocess-alapú állapot egy háttérszálon, párhuzamosan.

    A korábbi kód ezeket 2-6 másodpercenként sorban, a GUI-szálon futtatta:
    egyetlen lassú bluetoothctl/nmcli/pactl/busctl hívás is több másodpercre
    lefagyasztotta az ablakot, több lassú hívás pedig tízmásodperces
    "not responding" állapotot okozott.
    """
    probes = {
        "wifi_on": _probe_wifi_radio,
        "bt_on": _probe_bluetooth,
        "mic_muted": _probe_mic_muted,
        "brightness": get_screen_brightness,
        "als_active": _probe_als_active,
        "kbd": get_kbd_backlight,
        "audio": get_audio_sinks,
        "wifi_info": get_wifi_info,
        "local_ip": get_local_ip,
        "power_profile": get_power_profile,
    }
    result = {}
    pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="hp-probe")
    try:
        futures = {key: pool.submit(func) for key, func in probes.items()}
        for key, future in futures.items():
            try:
                result[key] = future.result(timeout=8)
            except Exception:
                result[key] = None
    finally:
        # wait=False: egy beragadt probe nem tarthatja fogva a
        # frissítési kaput és a kilépést a saját timeoutján túl.
        pool.shutdown(wait=False)
    return result


class MiniGraphWidget(QWidget):
    def __init__(self, title, unit, color_hex, min_y=0.0, max_y=100.0):
        super().__init__()
        self.title = title
        self.unit = unit
        self.color = QColor(color_hex)
        self.min_y = min_y
        self.max_y = max_y
        self.values = deque(maxlen=30)
        self.setMinimumHeight(100)

    def add_value(self, val):
        if val is not None:
            self.values.append(float(val))
            self.update()

    def set_color(self, color_hex):
        self.color = QColor(color_hex)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = self.rect().adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor("#36363a"), 1))
        p.setBrush(QColor("#1f1f22"))
        p.drawRoundedRect(rect, 10, 10)

        p.setPen(QColor("#98989d"))
        p.setFont(QFont("Sans Serif", 9, QFont.Weight.Medium))
        p.drawText(rect.adjusted(10, 6, -10, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, self.title)

        cur_txt = f"{self.values[-1]:.1f} {self.unit}" if self.values else "N/A"
        p.setPen(self.color)
        p.setFont(QFont("Sans Serif", 10, QFont.Weight.Bold))
        p.drawText(rect.adjusted(10, 5, -10, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop, cur_txt)

        if len(self.values) < 2:
            return

        gx, gy = rect.left() + 8, rect.top() + 28
        gw, gh = rect.width() - 16, rect.height() - 36
        if gw <= 0 or gh <= 0:
            return
        lo = min(self.min_y, min(self.values))
        hi = max(self.max_y, max(self.values) * 1.1)
        if hi <= lo:
            hi = lo + 1.0

        pts = []
        step = gw / max(1, (self.values.maxlen - 1))
        start_x = gx + (self.values.maxlen - len(self.values)) * step
        for i, v in enumerate(self.values):
            x = start_x + i * step
            y = gy + gh - ((v - lo) / (hi - lo)) * gh
            pts.append((x, y))

        line_path = QPainterPath()
        line_path.moveTo(pts[0][0], pts[0][1])
        for x, y in pts[1:]:
            line_path.lineTo(x, y)

        fill_path = QPainterPath(line_path)
        fill_path.lineTo(pts[-1][0], gy + gh)
        fill_path.lineTo(pts[0][0], gy + gh)
        fill_path.closeSubpath()

        grad = QLinearGradient(0, gy, 0, gy + gh)
        c1 = QColor(self.color)
        c1.setAlpha(90)
        c2 = QColor(self.color)
        c2.setAlpha(5)
        grad.setColorAt(0.0, c1)
        grad.setColorAt(1.0, c2)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawPath(fill_path)

        p.setPen(QPen(self.color, 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(line_path)


def collect_updates():
    """Frissítés-ellenőrzés háttérszálon; nem módosít semmit."""
    lines = ["=== HP BIOS / FIRMWARE (fwupd) ==="]
    if shutil.which("fwupdmgr"):
        rc, out, err = run_cmd(["fwupdmgr", "get-updates"], timeout=30)
        txt = (out or err).strip()
        if rc == 2 or "No upgrades" in txt or not txt:
            lines.append("Nincs elérhető BIOS/firmware frissítés.")
        else:
            lines.append(txt)
    else:
        lines.append("A fwupdmgr nem található (fwupd csomag).")

    lines.append("\n=== RENDSZERFRISSÍTÉSEK (APT / Linux Mint) ===")
    lines.append(
        "(A helyi csomaglisták alapján; ha régen frissültek, "
        "előbb frissíts a Mint Frissítéskezelőben.)"
    )
    rc, out, err = run_cmd(["apt", "list", "--upgradable"], timeout=60)
    # A csomagsorok "név/suite verzió arch [upgradable from: ...]"
    # alakúak; a lokalizált fejlécsorban nincs "/", így nyelvtől
    # függetlenül kiszűrhető.
    pkgs = [
        line for line in out.splitlines()
        if line.strip() and "/" in line
    ]
    if rc != 0:
        lines.append(f"APT ellenőrzési hiba: {err or out or rc}")
    elif not pkgs:
        lines.append("Nincs frissíthető csomag a helyi listák szerint.")
    else:
        lines.append(f"{len(pkgs)} frissíthető csomag található:")
        lines.extend(pkgs[:25])
        if len(pkgs) > 25:
            lines.append(f"... és még {len(pkgs) - 25} csomag.")

    lines.append("\n=== FLATPAK ALKALMAZÁSOK ===")
    if shutil.which("flatpak"):
        rc, out, err = run_cmd(
            ["flatpak", "remote-ls", "--updates",
             "--columns=application,version"],
            timeout=30,
        )
        fp_lines = [line for line in out.splitlines() if line.strip()]
        if rc != 0:
            lines.append(f"Flatpak ellenőrzési hiba: {err or out or rc}")
        elif not fp_lines:
            lines.append("Minden Flatpak alkalmazás naprakész.")
        else:
            lines.extend(fp_lines)
    else:
        lines.append("A Flatpak nincs telepítve.")
    return "\n".join(lines)


def make_card(title=None):
    card = QFrame()
    card.setProperty("class", "Card")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(16, 13, 16, 13)
    lay.setSpacing(9)
    if title:
        lbl = QLabel(title)
        lbl.setProperty("class", "CardTitle")
        lay.addWidget(lbl)
    return card, lay


from biometrics_mint import BiometricsWidget
try:
    import bios_battery_mint as bios_battery
except ImportError:
    bios_battery = None

class HPControlCenter(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(840, 610)
        self.bat_path = find_battery()
        self.force_quit = False
        self.screen_max_brightness = None
        self.kbd_max = None
        self.tick_count = 0
        self._workers = set()
        self._refresh_gate = RefreshGate()
        self._action_running = False
        self._brightness_debouncer = LatestValueDebouncer(delay=0.25)
        self._brightness_timer = QTimer(self)
        self._brightness_timer.setSingleShot(True)
        self._brightness_timer.timeout.connect(self._apply_pending_brightness)
        self._slow_snapshot = {}
        self._last_cpu_str = "N/A"
        self.biometrics_widget = None
        self._update_check_running = False
        self._current_profile = None
        self._current_kbd_idx = None
        self._bios_current = {}

        icon = QIcon.fromTheme("preferences-system-power")
        if icon.isNull():
            icon = self.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon)
        self.setWindowIcon(icon)

        central = QWidget()
        central.setObjectName("Central")
        root_lay = QHBoxLayout(central)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)
        self.setCentralWidget(central)

        # --- BAL OLDALSÁV ---
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(210)
        side_lay = QVBoxLayout(sidebar)
        side_lay.setContentsMargins(12, 16, 12, 14)
        side_lay.setSpacing(6)

        title = QLabel(APP_NAME)
        title.setObjectName("AppTitle")
        sub = QLabel(read_file("/sys/class/dmi/id/product_name", "HP EliteBook").replace(" Notebook PC", ""))
        sub.setObjectName("AppSub")
        side_lay.addWidget(title)
        side_lay.addWidget(sub)

        self.stack = QStackedWidget()
        self.nav_buttons = []

        self.biometrics_widget = BiometricsWidget()

        def scrollable(widget):
            # Kis ablak / nagy skálázás esetén a tartalom görgethető,
            # nem vágódik le elérhetetlenül.
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QFrame.Shape.NoFrame)
            area.setWidget(widget)
            return area

        pages = [
            ("Áttekintés", "preferences-desktop-display", scrollable(self.build_overview_page())),
            ("Akku és Teljesítmény", "battery", scrollable(self.build_power_page())),
            ("Hardver és Szenzorok", "computer", scrollable(self.build_hardware_page())),
            ("Biometria", "security-high", scrollable(self.biometrics_widget)),
            ("Frissítések", "system-software-update", scrollable(self.build_updates_page())),
        ]
        for idx, (label, icon_name, widget) in enumerate(pages):
            btn = QPushButton(f"  {label}")
            btn.setProperty("class", "NavBtn")
            btn.setCheckable(True)
            ic = QIcon.fromTheme(icon_name)
            if not ic.isNull():
                btn.setIcon(ic)
            btn.clicked.connect(lambda checked=False, i=idx: self.switch_page(i))
            side_lay.addWidget(btn)
            self.nav_buttons.append(btn)
            self.stack.addWidget(widget)

        side_lay.addStretch()
        self.side_status = QLabel("Betöltés...")
        self.side_status.setProperty("class", "Muted")
        side_lay.addWidget(self.side_status)
        self.operation_status = QLabel("")
        self.operation_status.setProperty("class", "Muted")
        self.operation_status.setWordWrap(True)
        side_lay.addWidget(self.operation_status)

        root_lay.addWidget(sidebar)
        root_lay.addWidget(self.stack, 1)

        self.switch_page(0)
        self.init_tray(icon)

        # Aktív ablaknál 2 mp-es sysfs-frissítés; a subprocess-alapú
        # állapotok külön, 10 mp-es, nem átfedő háttérfrissítésben jönnek.
        # Tálcán 15 mp, csak sysfs.
        self.ui_timer = QTimer(self)
        self.ui_timer.timeout.connect(self.on_ui_tick)

        self.tray_timer = QTimer(self)
        self.tray_timer.timeout.connect(self.refresh_tray_only)

    def showEvent(self, event):
        super().showEvent(event)
        self.tray_timer.stop()
        self.refresh_live_data()
        self.refresh_controls_async()
        if not self.ui_timer.isActive():
            self.ui_timer.start(2000)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.ui_timer.stop()
        self._refresh_gate.cancel_pending()
        self.refresh_tray_only()
        if not self.tray_timer.isActive():
            self.tray_timer.start(15000)

    def switch_page(self, idx):
        self.stack.setCurrentIndex(idx)
        for i, b in enumerate(self.nav_buttons):
            b.setChecked(i == idx)
        if self.isVisible():
            self.refresh_live_data()
            if idx in (0, 1, 2):
                self.refresh_controls_async()
            elif idx == 3 and self.biometrics_widget is not None:
                self.biometrics_widget.refresh_external_state()

    # ---------- háttérmunkák / állapot ----------
    def _set_operation_status(self, message, error=False):
        if hasattr(self, "operation_status"):
            self.operation_status.setText(message)
            self.operation_status.setStyleSheet(
                "color: #ff9c9c;" if error else "color: #9fd3a8;"
            )

    def _start_worker(self, func, callback, error_callback=None):
        worker = CallableWorker(func, parent=self)
        self._workers.add(worker)

        def done(result):
            self._workers.discard(worker)
            try:
                callback(result)
            except Exception as exc:
                self._set_operation_status(
                    f"A háttérművelet eredményének feldolgozása sikertelen: {exc}",
                    error=True,
                )

        def failed(message):
            self._workers.discard(worker)
            try:
                if error_callback:
                    error_callback(message)
                else:
                    self._set_operation_status(message, error=True)
            except Exception as exc:
                self._set_operation_status(
                    f"A hiba megjelenítése sikertelen: {exc}", error=True
                )

        def thread_finished():
            if worker in self._workers:
                failed("A háttérművelet váratlanul leállt; próbáld újra.")

        worker.done.connect(done)
        worker.failed.connect(failed)
        worker.finished.connect(thread_finished)
        worker.start()
        return worker

    def _run_action(self, func, busy_message, callback, error_title="Hiba"):
        """Egyetlen felhasználói művelet háttérszálon, busy visszajelzéssel."""
        if self._action_running:
            self._set_operation_status("Egy másik művelet már fut.", error=True)
            return False
        self._action_running = True
        self._set_operation_status(busy_message)

        def done(result):
            self._action_running = False
            try:
                callback(result)
            finally:
                # Fényerő-csúszka legújabb értéke ne vesszen el.
                if self._brightness_debouncer.pending:
                    self._brightness_timer.start(0)

        def failed(message):
            self._action_running = False
            self._set_operation_status(message, error=True)
            QMessageBox.warning(self, error_title, message)
            self.refresh_controls_async()

        self._start_worker(func, done, failed)
        return True

    def _command_action(self, cmd, busy_message, success_message=None,
                        timeout=10, refresh=True):
        def work():
            return run_cmd(cmd, timeout=timeout)

        def done(result):
            rc, out, err = result
            if rc == 0:
                self._set_operation_status(success_message or "Kész")
            else:
                message = err or out or f"A művelet sikertelen (kód: {rc})."
                self._set_operation_status(message, error=True)
                QMessageBox.warning(self, "Hiba", message)
            if refresh:
                self.refresh_controls_async()

        return self._run_action(work, busy_message, done)

    def _spawn_detached(self, cmd, error_message):
        try:
            subprocess.Popen(cmd)
            return True
        except OSError as exc:
            message = f"{error_message}: {exc}"
            self._set_operation_status(message, error=True)
            QMessageBox.warning(self, "Hiba", message)
            return False

    # --- TÁLCAIKON ---
    def init_tray(self, icon):
        self.tray = QSystemTrayIcon(icon, self)
        menu = QMenu()

        act_show = QAction("Megnyitás / Elrejtés", self)
        act_show.triggered.connect(self.toggle_window)
        menu.addAction(act_show)
        menu.addSeparator()

        prof_menu = menu.addMenu("Teljesítményprofil")
        for label, key in [
            ("Energiatakarékos", "power-saver"),
            ("Kiegyensúlyozott", "balanced"),
            ("Teljesítmény", "performance"),
        ]:
            a = QAction(label, self)
            a.triggered.connect(lambda checked=False, k=key: self.set_power_profile(k))
            prof_menu.addAction(a)

        menu.addSeparator()
        act_slp = QAction("Alvás", self)
        act_slp.triggered.connect(lambda: self._spawn_detached(["systemctl", "suspend"], "Az alvás nem indult el"))
        menu.addAction(act_slp)

        act_hib = QAction("Hibernálás", self)
        act_hib.triggered.connect(self.trigger_hibernate)
        menu.addAction(act_hib)

        menu.addSeparator()
        act_quit = QAction("Kilépés", self)
        act_quit.triggered.connect(self.quit_app)
        menu.addAction(act_quit)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda r: self.toggle_window() if r == QSystemTrayIcon.ActivationReason.Trigger else None
        )
        self.tray.show()

    def toggle_window(self):
        if self.isVisible():
            self.hide()
        else:
            self.showNormal()
            self.activateWindow()

    def _busy_for_quit(self):
        return bool(
            self._action_running
            or self._update_check_running
            or (self.biometrics_widget and self.biometrics_widget.is_busy())
            or self._workers
        )

    def closeEvent(self, event):
        if not self.force_quit and self.tray.isVisible():
            self.hide()
            event.ignore()
        elif self._busy_for_quit():
            self._set_operation_status(
                "Művelet fut; kilépés előtt várd meg a befejezését.",
                error=True,
            )
            event.ignore()
        else:
            if self.biometrics_widget:
                self.biometrics_widget.shutdown()
            event.accept()
            if not self.tray.isVisible():
                QTimer.singleShot(0, QApplication.quit)

    def quit_app(self):
        if self._busy_for_quit():
            self.showNormal()
            self.raise_()
            self.activateWindow()
            self._set_operation_status(
                "Művelet fut; kilépés előtt várd meg a befejezését.",
                error=True,
            )
            return
        self.force_quit = True
        self.ui_timer.stop()
        self.tray_timer.stop()
        self._brightness_timer.stop()
        if self.biometrics_widget:
            self.biometrics_widget.shutdown()
        self.tray.hide()
        server = getattr(self, "_local_server", None)
        if server is not None:
            server.close()
            QLocalServer.removeServer(SOCKET_NAME)
        QApplication.quit()

    # --- 1. OLDAL: ÁTTEKINTÉS ---
    def build_overview_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(12)

        graph_card, graph_lay = make_card("Élő teljesítmény és hőmérséklet (utolsó 1 perc)")
        g_row = QHBoxLayout()
        g_row.setSpacing(12)
        self.cpu_graph = MiniGraphWidget("CPU hőmérséklet", "°C", "#30d158", 25.0, 95.0)
        self.pwr_graph = MiniGraphWidget("Fogyasztás", "W", "#0a84ff", 0.0, 35.0)
        g_row.addWidget(self.cpu_graph)
        g_row.addWidget(self.pwr_graph)
        graph_lay.addLayout(g_row)
        lay.addWidget(graph_card)

        tog_card, tog_lay = make_card("Gyors hardverkapcsolók")
        tog_row = QHBoxLayout()
        tog_row.setSpacing(10)

        self.btn_wifi = QPushButton("  Wi-Fi")
        self.btn_wifi.setProperty("class", "ToggleBtn")
        self.btn_wifi.setCheckable(True)
        self.btn_wifi.setIcon(QIcon.fromTheme("network-wireless"))
        self.btn_wifi.clicked.connect(self.toggle_wifi)

        self.btn_bt = QPushButton("  Bluetooth")
        self.btn_bt.setProperty("class", "ToggleBtn")
        self.btn_bt.setCheckable(True)
        self.btn_bt.setIcon(QIcon.fromTheme("preferences-system-bluetooth"))
        self.btn_bt.clicked.connect(self.toggle_bt)

        self.btn_mic = QPushButton("  Mikrofon némítás")
        self.btn_mic.setProperty("class", "DangerBtn")
        self.btn_mic.setCheckable(True)
        self.btn_mic.setIcon(QIcon.fromTheme("audio-input-microphone"))
        self.btn_mic.clicked.connect(self.toggle_mic)

        tog_row.addWidget(self.btn_wifi)
        tog_row.addWidget(self.btn_bt)
        tog_row.addWidget(self.btn_mic)
        tog_lay.addLayout(tog_row)
        lay.addWidget(tog_card)

        disp_card, disp_lay = make_card("Kijelző, automatikus fényerő és billentyűzet")
        br_row = QHBoxLayout()
        self.lbl_bright = QLabel("Fényerő: --%")
        self.lbl_bright.setFixedWidth(105)
        self.sld_bright = QSlider(Qt.Orientation.Horizontal)
        self.sld_bright.setRange(5, 100)
        self.sld_bright.valueChanged.connect(self.on_brightness_changed)
        self.btn_br_auto = QPushButton("Automata")
        self.btn_br_auto.setProperty("class", "ToggleBtn")
        self.btn_br_auto.setCheckable(True)
        self.btn_br_auto.clicked.connect(self.toggle_brightness_auto)
        br_row.addWidget(self.lbl_bright)
        br_row.addWidget(self.btn_br_auto)
        br_row.addWidget(self.sld_bright)
        disp_lay.addLayout(br_row)

        als_note = QLabel(
            "Az automatikus fényerő alapból ki van kapcsolva. A Cinnamon 6.8 "
            "natív automatikus fényerejével ütközhet: egyszerre csak az egyiket "
            "használd. A napfény-kontraszt (ICC) funkció ebben a Mint-változatban "
            "le van tiltva, mert Cinnamon alatt nincs hozzá biztonságos, egységes "
            "felület; a fényerő-automatika ettől függetlenül működik."
        )
        als_note.setProperty("class", "Muted")
        als_note.setWordWrap(True)
        disp_lay.addWidget(als_note)

        kbd_row = QHBoxLayout()
        kbd_lbl = QLabel("Billentyűzet:")
        kbd_lbl.setFixedWidth(125)
        kbd_row.addWidget(kbd_lbl)
        self.kbd_buttons = []
        for idx, text in enumerate(["Ki", "Közepes", "Erős"]):
            b = QPushButton(text)
            b.setCheckable(True)
            b.clicked.connect(lambda checked=False, lvl=idx: self.on_kbd_clicked(lvl))
            kbd_row.addWidget(b)
            self.kbd_buttons.append(b)
        disp_lay.addLayout(kbd_row)
        lay.addWidget(disp_card)

        aud_card, aud_lay = make_card("Hangkimenet gyorsváltó")
        aud_row = QHBoxLayout()
        self.cmb_audio = QComboBox()
        self.cmb_audio.activated.connect(self.on_audio_selected)
        btn_aud_ref = QPushButton("Frissítés")
        btn_aud_ref.setFixedWidth(95)
        btn_aud_ref.clicked.connect(self.refresh_controls_async)
        aud_row.addWidget(self.cmb_audio, 1)
        aud_row.addWidget(btn_aud_ref)
        aud_lay.addLayout(aud_row)
        lay.addWidget(aud_card)

        lay.addStretch()
        return page

    # --- 2. OLDAL: AKKU ÉS TELJESÍTMÉNY ---
    def build_power_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(14)

        bat_card, bat_lay = make_card("Akkumulátor állapota")
        self.bat_bar = QProgressBar()
        self.bat_bar.setRange(0, 100)
        self.bat_bar.setFormat("%p%")
        bat_lay.addWidget(self.bat_bar)

        self.bat_details = QLabel("Betöltés...")
        self.bat_details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bat_lay.addWidget(self.bat_details)

        self.limit_path = (
            os.path.join(self.bat_path, "charge_control_end_threshold")
            if self.bat_path else None
        )
        if bios_battery is not None and bios_battery.available():
            # HP BIOS Battery Health Manager a hp-bioscfg driveren át.
            # Az értékeket a firmware adja (possible_values), nem hardkódoljuk.
            try:
                cur = bios_battery.current_value()
                options = bios_battery.possible_values()
            except OSError:
                cur, options = None, []
            self._bios_current[bios_battery.ATTR_NAME] = cur
            self.bios_bat_label = QLabel(
                f"Töltéskorlát (BIOS): <b>{bios_battery.label_hu(cur) if cur else '?'}</b>"
            )
            bat_lay.addWidget(self.bios_bat_label)
            lim_row = QHBoxLayout()
            self.bios_bat_buttons = {}
            for opt in options:
                b = QPushButton(bios_battery.label_hu(opt))
                b.setCheckable(True)
                b.setChecked(opt == cur)
                b.clicked.connect(lambda checked=False, o=opt: self.set_bios_battery(o))
                lim_row.addWidget(b)
                self.bios_bat_buttons[opt] = b
            bat_lay.addLayout(lim_row)
        elif self.limit_path and os.path.exists(self.limit_path):
            lim_row = QHBoxLayout()
            current_limit = read_file(self.limit_path)
            self.charge_limit_buttons = {}
            for val, text in ((80, "Töltéskorlát: 80% (Kímélő)"),
                              (100, "Töltéskorlát: 100% (Teljes)")):
                btn = QPushButton(text)
                btn.setCheckable(True)
                btn.setChecked(current_limit == str(val))
                btn.clicked.connect(
                    lambda checked=False, v=val: self.set_charge_limit(v)
                )
                lim_row.addWidget(btn)
                self.charge_limit_buttons[val] = btn
            bat_lay.addLayout(lim_row)
        else:
            note = QLabel(
                "Töltéskorlát (80%): A HP firmware BIOS-ból kezeli "
                "(BIOS → Advanced → Power Management → Battery Health Manager). "
                "Ha a hp_bioscfg kernelmodul betöltődik, itt is állítható lesz."
            )
            note.setProperty("class", "Muted")
            note.setWordWrap(True)
            bat_lay.addWidget(note)
        lay.addWidget(bat_card)

        prof_card, prof_lay = make_card("Teljesítmény- és hűtésprofil")
        self.prof_label = QLabel("Aktív profil: ...")
        prof_lay.addWidget(self.prof_label)

        p_row = QHBoxLayout()
        self.prof_buttons = {
            "power-saver": QPushButton("Energiatakarékos"),
            "balanced": QPushButton("Kiegyensúlyozott"),
            "performance": QPushButton("Teljesítmény"),
        }
        for key, btn in self.prof_buttons.items():
            btn.setCheckable(True)
            btn.clicked.connect(lambda checked=False, k=key: self.set_power_profile(k))
            p_row.addWidget(btn)
        prof_lay.addLayout(p_row)
        lay.addWidget(prof_card)

        act_card, act_lay = make_card("Energiagazdálkodás és újraindítás")
        grid = QGridLayout()
        grid.setSpacing(10)

        b_sleep = QPushButton("  Alvás (Készenlét)")
        b_sleep.setIcon(QIcon.fromTheme("system-suspend"))
        b_sleep.clicked.connect(lambda: self._spawn_detached(["systemctl", "suspend"], "Az alvás nem indult el"))

        b_hib = QPushButton("  Hibernálás")
        b_hib.setIcon(QIcon.fromTheme("system-suspend-hibernate"))
        b_hib.clicked.connect(self.trigger_hibernate)

        b_reb = QPushButton("  Újraindítás")
        b_reb.setIcon(QIcon.fromTheme("system-reboot"))
        b_reb.clicked.connect(self.trigger_reboot)

        b_bios = QPushButton("  Újraindítás BIOS-ba")
        b_bios.setIcon(QIcon.fromTheme("configure"))
        b_bios.clicked.connect(self.trigger_bios_reboot)

        grid.addWidget(b_sleep, 0, 0)
        grid.addWidget(b_hib, 0, 1)
        grid.addWidget(b_reb, 1, 0)
        grid.addWidget(b_bios, 1, 1)
        act_lay.addLayout(grid)
        lay.addWidget(act_card)

        lay.addStretch()
        return page

    # --- 3. OLDAL: HARDVER ÉS SZENZOROK ---
    def build_hardware_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(14)

        hw_card, hw_lay = make_card("Eszköz és BIOS adatok")
        product = read_file("/sys/class/dmi/id/product_name", "HP EliteBook")
        bios_ver = read_file("/sys/class/dmi/id/bios_version", "N/A")
        bios_date = read_file("/sys/class/dmi/id/bios_date", "N/A")
        kernel = platform.release()
        os_name = os_pretty_name()

        lbl_static = QLabel(
            f"<b>Eszköz:</b> {html.escape(product)}<br>"
            f"<b>BIOS verzió:</b> {html.escape(bios_ver)} ({html.escape(bios_date)})<br>"
            f"<b>Rendszer:</b> {html.escape(os_name)}<br>"
            f"<b>Kernel:</b> {html.escape(kernel)}"
        )
        lbl_static.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        hw_lay.addWidget(lbl_static)
        lay.addWidget(hw_card)

        if bios_battery is not None:
            bios_card, bios_lay = make_card("BIOS beállítások (billentyűzet és töltés)")
            self.bios_attr_buttons = {}
            option_labels = {
                "enable": "Bekapcsolva",
                "enabled": "Bekapcsolva",
                "disable": "Kikapcsolva",
                "disabled": "Kikapcsolva",
                "never": "Soha",
            }
            for candidates, label in [
                (("Backlit keyboard timeout", "Backlit Keyboard Timeout",
                  "Keyboard Backlight Timeout"),
                 "Billentyűzet-világítás kikapcsolása:"),
                (("Automatic Keyboard Backlit", "Automatic Keyboard Backlight",
                  "Keyboard Backlight"),
                 "Automatikus billentyűzet-világítás:"),
                (("Fast Charge",), "Gyorstöltés (Fast Charge):"),
            ]:
                attr = bios_battery.find_attribute(*candidates)
                if not attr:
                    continue
                try:
                    cur = bios_battery.current_value(attr)
                    options = bios_battery.possible_values(attr)
                except OSError:
                    continue
                self._bios_current[attr] = cur
                row = QHBoxLayout()
                lbl = QLabel(label)
                lbl.setFixedWidth(250)
                row.addWidget(lbl)
                self.bios_attr_buttons[attr] = {}
                for opt in options:
                    text = option_labels.get(
                        opt.rstrip(".").strip().lower(), opt.rstrip(".")
                    )
                    b = QPushButton(text)
                    b.setCheckable(True)
                    b.setChecked(opt == cur)
                    b.clicked.connect(
                        lambda checked=False, a=attr, o=opt: self.set_bios_attr(a, o)
                    )
                    row.addWidget(b)
                    self.bios_attr_buttons[attr][opt] = b
                row.addStretch()
                bios_lay.addLayout(row)
            if self.bios_attr_buttons:
                lay.addWidget(bios_card)

        live_card, live_lay = make_card("Élő szenzorok és hálózat")
        self.live_hw_label = QLabel("Betöltés...")
        self.live_hw_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        live_lay.addWidget(self.live_hw_label)
        lay.addWidget(live_card)

        lay.addStretch()
        return page

    # --- 4. OLDAL: FRISSÍTÉSEK ---
    def build_updates_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(14)

        upd_card, upd_lay = make_card("HP BIOS, Linux Mint (APT) és Flatpak frissítések")
        self.btn_check = QPushButton("  Frissítések keresése (BIOS + Rendszer + Flatpak)")
        self.btn_check.setIcon(QIcon.fromTheme("view-refresh"))
        self.btn_check.clicked.connect(self.check_updates)
        upd_lay.addWidget(self.btn_check)

        self.update_log = QTextEdit()
        self.update_log.setReadOnly(True)
        self.update_log.setPlaceholderText(
            "Kattints a 'Frissítések keresése' gombra a HP BIOS/firmware, "
            "a Mint (APT) csomagok és a Flatpak alkalmazások ellenőrzéséhez. "
            "A keresés nem módosít semmit a rendszeren."
        )
        upd_lay.addWidget(self.update_log, 1)

        grid = QGridLayout()
        grid.setSpacing(10)
        b_fw = QPushButton("HP BIOS / Firmware telepítése (terminál)")
        b_sys = QPushButton("Rendszer frissítése (terminál)")
        b_mint = QPushButton("Mint Frissítéskezelő megnyitása")
        b_clean = QPushButton("Rendszertakarítás (APT + Flatpak, terminál)")

        # Minden rendszerfrissítés csak kifejezett kattintásra, látható
        # terminálban fut, megerősítő kérdésekkel (nincs -y kapcsoló).
        b_fw.clicked.connect(lambda: self.run_in_terminal(
            "sudo fwupdmgr refresh --force && sudo fwupdmgr update"))
        b_sys.clicked.connect(lambda: self.run_in_terminal(
            "sudo apt-get update && sudo apt-get upgrade && "
            "(command -v flatpak >/dev/null && flatpak update || true)"))
        b_mint.clicked.connect(self.open_mint_update_manager)
        b_clean.clicked.connect(lambda: self.run_in_terminal(
            "sudo apt-get autoremove && "
            "(command -v flatpak >/dev/null && flatpak uninstall --unused || true)"))

        grid.addWidget(b_fw, 0, 0)
        grid.addWidget(b_sys, 0, 1)
        grid.addWidget(b_mint, 1, 0)
        grid.addWidget(b_clean, 1, 1)
        upd_lay.addLayout(grid)

        note = QLabel(
            "A terminálos gombok látható ablakban futnak, és minden lépésnél "
            "megkérdeznek, mielőtt módosítanának valamit."
        )
        note.setProperty("class", "Muted")
        note.setWordWrap(True)
        upd_lay.addWidget(note)

        lay.addWidget(upd_card, 1)
        return page

    def open_mint_update_manager(self):
        if shutil.which("mintupdate"):
            self._spawn_detached(
                ["mintupdate"], "A Mint Frissítéskezelő nem indult el"
            )
        else:
            QMessageBox.information(
                self,
                "Frissítéskezelő",
                "A Mint Frissítéskezelő (mintupdate) nem található ezen a rendszeren.",
            )

    # --- ÉLŐ FRISSÍTÉS ---
    def on_ui_tick(self):
        self.tick_count += 1
        # 2 másodpercenként csak olcsó sysfs/proc olvasás a GUI-szálon.
        self.refresh_live_data()
        # A subprocess-alapú állapotok 10 másodpercenként, háttérszálon,
        # nem átfedő módon frissülnek.
        if self.tick_count % 5 == 0:
            self.refresh_controls_async()

    def refresh_tray_only(self):
        cpu_temp = get_cpu_temp_val()
        cpu_plain = f"{cpu_temp:.1f} °C" if cpu_temp is not None else "N/A"
        cap_str = "N/A"
        if self.bat_path:
            cap = read_file(os.path.join(self.bat_path, "capacity"))
            if cap:
                cap_str = f"{cap}%"
        self.tray.setToolTip(f"{APP_NAME}\nAkku: {cap_str}\nCPU: {cpu_plain}")

    def refresh_controls_async(self):
        if not self._refresh_gate.try_start():
            return False

        def _gate_finished():
            if self._refresh_gate.finish():
                if self.isVisible():
                    # A futás közben érkezett kérések egyetlen újabb
                    # frissítéssé olvadtak össze.
                    self.refresh_controls_async()
                else:
                    # finish() függő kérésnél "fut" állapotban hagyja a
                    # kaput az azonnali újraindításhoz; rejtett ablaknál
                    # ez beragadna, ezért itt visszaállítjuk.
                    self._refresh_gate.reset()

        def done(snapshot):
            try:
                self._apply_slow_snapshot(snapshot or {})
            finally:
                _gate_finished()

        def failed(message):
            try:
                self._set_operation_status(
                    f"Állapotfrissítési hiba: {message}", error=True
                )
            finally:
                _gate_finished()

        self._start_worker(collect_slow_snapshot, done, failed)
        return True

    # Régi név kompatibilitásból; már nem blokkol.
    def refresh_controls(self):
        return self.refresh_controls_async()

    def _set_checked_silently(self, button, checked):
        button.blockSignals(True)
        button.setChecked(bool(checked))
        button.blockSignals(False)

    def _apply_slow_snapshot(self, snapshot):
        self._slow_snapshot = snapshot
        # Ismeretlen (None) állapot nem egyenlő a kikapcsolttal: ilyenkor
        # az előző ismert állapot marad, nem mutatunk hamis "ki"-t.
        for button, key in (
            (self.btn_wifi, "wifi_on"),
            (self.btn_bt, "bt_on"),
            (self.btn_mic, "mic_muted"),
            (self.btn_br_auto, "als_active"),
        ):
            if snapshot.get(key) is not None:
                self._set_checked_silently(button, snapshot[key])
        if snapshot.get("als_active") is not None:
            # Automata módban a kézi csúszkát az ALS úgyis felülírná.
            self.sld_bright.setEnabled(not snapshot["als_active"])

        brightness = snapshot.get("brightness") or (None, None)
        pct, mx = brightness
        if pct is not None:
            self.screen_max_brightness = mx
            # Ne írjuk felül a felhasználó éppen húzott csúszkáját.
            if not self.sld_bright.isSliderDown():
                self.lbl_bright.setText(f"Fényerő: {pct}%")
                self.sld_bright.blockSignals(True)
                self.sld_bright.setValue(max(5, min(100, pct)))
                self.sld_bright.blockSignals(False)

        kbd = snapshot.get("kbd") or (None, None)
        cur, kmx = kbd
        if cur is not None and kmx:
            self.kbd_max = kmx
            active_idx = 0 if cur == 0 else (2 if cur >= kmx else 1)
            self._current_kbd_idx = active_idx
            for i, button in enumerate(self.kbd_buttons):
                button.setEnabled(not self._action_running)
                button.setChecked(i == active_idx)
        else:
            for button in self.kbd_buttons:
                button.setEnabled(False)

        audio = snapshot.get("audio") or ([], "")
        self._apply_audio_sinks(audio[0], audio[1])

        prof = snapshot.get("power_profile")
        prof_hu = {
            "power-saver": "Energiatakarékos",
            "balanced": "Kiegyensúlyozott",
            "performance": "Teljesítmény",
        }
        if prof:
            self._current_profile = prof
            self.prof_label.setText(
                f"Aktív profil: <b>{html.escape(prof_hu.get(prof, prof))}</b>"
            )
            for key, button in self.prof_buttons.items():
                button.setChecked(key == prof)
                button.setEnabled(True)
        else:
            self._current_profile = None
            self.prof_label.setText(
                "Aktív profil: nem olvasható "
                "(power-profiles-daemon / tuned-ppd nem érhető el)"
            )
            for button in self.prof_buttons.values():
                button.setChecked(False)
                button.setEnabled(False)

        self._render_hardware_label()

    def _apply_audio_sinks(self, sinks, default_sink):
        sinks = list(sinks or [])
        existing = [
            (self.cmb_audio.itemData(i), self.cmb_audio.itemText(i))
            for i in range(self.cmb_audio.count())
        ]
        if existing == sinks:
            # Változatlan lista: ne zárjuk be a felhasználó lenyíló
            # listáját és ne állítsuk vissza a kijelölését 10 mp-enként.
            for i, (name, _desc) in enumerate(sinks):
                if name == default_sink:
                    self.cmb_audio.blockSignals(True)
                    self.cmb_audio.setCurrentIndex(i)
                    self.cmb_audio.blockSignals(False)
                    break
            return
        self.cmb_audio.blockSignals(True)
        self.cmb_audio.clear()
        sel_idx = 0
        for i, (name, desc) in enumerate(sinks):
            self.cmb_audio.addItem(desc, name)
            if name == default_sink:
                sel_idx = i
        if sinks:
            self.cmb_audio.setCurrentIndex(sel_idx)
        self.cmb_audio.blockSignals(False)

    def _render_hardware_label(self):
        if not hasattr(self, "live_hw_label"):
            return
        fan = get_fan_rpm()
        fan_line = f"<b>Ventilátor:</b> {fan}<br>" if fan else ""
        self.live_hw_label.setText(
            f"<b>CPU hőmérséklet:</b> {self._last_cpu_str}<br>"
            f"{fan_line}"
            f"<b>NVMe SSD hőmérséklet:</b> {get_nvme_temp()}<br>"
            f"<b>Memória:</b> {get_ram_usage()}<br>"
            f"<b>SSD (/):</b> {get_disk_usage()}<br>"
            f"<b>Wi-Fi hálózat:</b> {html.escape(str(self._slow_snapshot.get('wifi_info') or 'Betöltés...'))}<br>"
            f"<b>Helyi IP:</b> {html.escape(str(self._slow_snapshot.get('local_ip') or 'Betöltés...'))}<br>"
            f"<b>Üzemidő:</b> {get_uptime()}"
        )

    def refresh_live_data(self):
        """Csak sysfs/proc; külső parancsot soha nem futtat."""
        cpu_temp = get_cpu_temp_val()
        if cpu_temp is not None:
            t_color = (
                "#30d158" if cpu_temp < 65
                else "#ff9f0a" if cpu_temp < 82
                else "#ff453a"
            )
            self.cpu_graph.set_color(t_color)
            self.cpu_graph.add_value(cpu_temp)
            self._last_cpu_str = (
                f"<span style='color:{t_color}; font-weight:700;'>"
                f"{cpu_temp:.1f} °C</span>"
            )
            cpu_plain = f"{cpu_temp:.1f} °C"
        else:
            self._last_cpu_str = "N/A"
            cpu_plain = "N/A"

        cap_str = "N/A"
        watts_str = "N/A"
        watts_val = None
        if self.bat_path:
            cap_raw = read_file(
                os.path.join(self.bat_path, "capacity"), "0"
            )
            cap = int(cap_raw) if cap_raw and cap_raw.isdigit() else 0
            cap_str = f"{cap}%"
            raw_status = read_file(
                os.path.join(self.bat_path, "status"), "Ismeretlen"
            )
            status = {
                "Discharging": "Merül",
                "Charging": "Töltődik",
                "Full": "Feltöltve",
                "Not charging": "Hálózaton (nem tölt)",
            }.get(raw_status, raw_status)
            cycles = read_file(
                os.path.join(self.bat_path, "cycle_count"), "N/A"
            )
            p_now = read_file(os.path.join(self.bat_path, "power_now"))
            e_now = read_file(os.path.join(self.bat_path, "energy_now"))
            if p_now and p_now.lstrip("-").isdigit():
                watts_val = abs(int(p_now)) / 1_000_000
            else:
                c_now = read_file(
                    os.path.join(self.bat_path, "current_now")
                )
                v_now = read_file(
                    os.path.join(self.bat_path, "voltage_now")
                )
                if (
                    c_now and v_now
                    and c_now.lstrip("-").isdigit()
                    and v_now.lstrip("-").isdigit()
                ):
                    watts_val = abs(int(c_now) * int(v_now)) / 1e12
            if watts_val is not None:
                watts_str = f"{watts_val:.1f} W"
                self.pwr_graph.add_value(watts_val)

            rem_str = ""
            if (
                raw_status == "Discharging"
                and watts_val and watts_val > 0.5
                and e_now and e_now.isdigit()
            ):
                hours = (int(e_now) / 1_000_000) / watts_val
                rem_str = (
                    f"  |  Hátralévő: ~{int(hours)}ó "
                    f"{int((hours - int(hours)) * 60)}p"
                )

            full = read_file(
                os.path.join(self.bat_path, "energy_full")
            ) or read_file(os.path.join(self.bat_path, "charge_full"))
            design = read_file(
                os.path.join(self.bat_path, "energy_full_design")
            ) or read_file(
                os.path.join(self.bat_path, "charge_full_design")
            )
            health = (
                f"{(int(full) / int(design)) * 100:.1f}%"
                if full and design and full.isdigit()
                and design.isdigit() and int(design) > 0
                else "N/A"
            )
            bar_color = (
                "#30d158" if cap >= 50
                else "#ff9f0a" if cap >= 20
                else "#ff453a"
            )
            self.bat_bar.setStyleSheet(
                "QProgressBar::chunk { border-radius: 7px; "
                f"background-color: {bar_color}; }}"
            )
            self.bat_bar.setValue(cap)
            self.bat_details.setText(
                f"Állapot: <b>{status}</b>  |  Fogyasztás: "
                f"<b>{watts_str}</b>{rem_str}<br>"
                f"Akku állapot (Health): <b>{health}</b>  |  "
                f"Töltési ciklusok: <b>{cycles}</b>"
            )

        self._render_hardware_label()
        self.side_status.setText(f"Akku: {cap_str}  •  CPU: {cpu_plain}")
        self.tray.setToolTip(
            f"{APP_NAME}\nAkku: {cap_str} ({watts_str})\nCPU: {cpu_plain}"
        )

    # --- MŰVELETEK (mind háttérszálon) ---
    def _toggle_action(self, button, checked, cmd, busy, success, timeout):
        # Ha a művelet nem indul el (másik fut), a gomb állapota álljon
        # vissza, különben a felület nem a valóságot mutatja.
        if not self._command_action(cmd, busy, success, timeout=timeout):
            self._set_checked_silently(button, not checked)

    def toggle_wifi(self, checked):
        self._toggle_action(
            self.btn_wifi, checked,
            ["nmcli", "radio", "wifi", "on" if checked else "off"],
            "Wi-Fi kapcsolása...",
            "Wi-Fi bekapcsolva" if checked else "Wi-Fi kikapcsolva",
            timeout=10,
        )

    def toggle_bt(self, checked):
        self._toggle_action(
            self.btn_bt, checked,
            ["bluetoothctl", "power", "on" if checked else "off"],
            "Bluetooth kapcsolása...",
            "Bluetooth bekapcsolva" if checked else "Bluetooth kikapcsolva",
            timeout=10,
        )

    def toggle_mic(self, checked):
        self._toggle_action(
            self.btn_mic, checked,
            [
                "wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@",
                "1" if checked else "0",
            ],
            "Mikrofon kapcsolása...",
            "Mikrofon némítva" if checked else "Mikrofon némítása feloldva",
            timeout=5,
        )

    def toggle_brightness_auto(self, checked):
        action = "enable" if checked else "disable"
        self._toggle_action(
            self.btn_br_auto, checked,
            ["systemctl", "--user", action, "--now", ALS_SERVICE],
            "Automatikus fényerő kapcsolása...",
            "Automatikus fényerő bekapcsolva"
            if checked else "Automatikus fényerő kikapcsolva",
            timeout=15,
        )

    def on_brightness_changed(self, val):
        self.lbl_bright.setText(f"Fényerő: {val}%")
        delay = self._brightness_debouncer.submit(val)
        self._brightness_timer.start(int(delay * 1000))

    def _apply_pending_brightness(self):
        val = self._brightness_debouncer.pop_due()
        if val is None:
            # Az időzítő az esedékesség előtt is elsülhet (pl. művelet
            # befejezése indította újra): ilyenkor újraütemezünk, különben
            # a legújabb csúszkaérték csendben elveszne.
            if self._brightness_debouncer.pending:
                self._brightness_timer.start(50)
            return
        if self._action_running:
            # Csak a legújabb érték marad meg; a futó művelet után újra
            # megpróbáljuk, nem torlódnak brightnessctl hívások.
            self._brightness_debouncer.submit(val)
            self._brightness_timer.start(250)
            return

        def work():
            return set_screen_brightness(val, self.screen_max_brightness)

        def done(result):
            rc, err = result
            if rc == 0:
                self._set_operation_status(f"Fényerő: {val}%")
            else:
                message = err or "A fényerő beállítása sikertelen."
                self._set_operation_status(message, error=True)
                self.refresh_controls_async()

        if not self._run_action(work, f"Fényerő állítása: {val}%...", done):
            self._brightness_debouncer.submit(val)
            self._brightness_timer.start(250)

    def on_kbd_clicked(self, idx):
        if not self.kbd_max:
            return
        lvl = (
            0 if idx == 0
            else self.kbd_max if idx == 2
            else max(1, self.kbd_max // 2)
        )

        def work():
            return set_kbd_backlight(lvl)

        def done(result):
            rc, out, err = result
            if rc == 0:
                self._current_kbd_idx = idx
                for i, button in enumerate(self.kbd_buttons):
                    button.setChecked(i == idx)
                self._set_operation_status("Billentyűzet-világítás beállítva")
            else:
                message = err or out or "A billentyűzet-világítás beállítása sikertelen."
                self._set_operation_status(message, error=True)
                QMessageBox.warning(self, "Hiba", message)
            self.refresh_controls_async()

        if not self._run_action(work, "Billentyűzet-világítás állítása...", done):
            for i, button in enumerate(self.kbd_buttons):
                button.setChecked(i == self._current_kbd_idx)

    def on_audio_selected(self, idx):
        sink_name = self.cmb_audio.itemData(idx)
        if not sink_name:
            return

        def work():
            rc, out, err = run_cmd(
                ["pactl", "set-default-sink", sink_name], timeout=5
            )
            if rc != 0:
                return rc, out, err
            # A már szóló folyamok átmozgatása is kell, különben csak
            # az újonnan induló hang szólna az új kimeneten.
            rc_list, inputs, _ = run_cmd(
                ["pactl", "list", "short", "sink-inputs"], timeout=5
            )
            if rc_list == 0:
                for line in inputs.splitlines():
                    parts = line.split()
                    if parts and parts[0].isdigit():
                        run_cmd(
                            ["pactl", "move-sink-input", parts[0], sink_name],
                            timeout=5,
                        )
            return rc, out, err

        def done(result):
            rc, out, err = result
            if rc == 0:
                self._set_operation_status("Hangkimenet beállítva")
            else:
                message = err or out or "A hangkimenet váltása sikertelen."
                self._set_operation_status(message, error=True)
                QMessageBox.warning(self, "Hiba", message)
            self.refresh_controls_async()

        if not self._run_action(work, "Hangkimenet váltása...", done):
            self.refresh_controls_async()

    def set_power_profile(self, profile):
        def work():
            ok, err = set_power_profile_dbus(profile)
            actual = get_power_profile() if ok else None
            return ok, err, actual

        def done(result):
            ok, err, actual = result
            if ok and actual == profile:
                self._set_operation_status(
                    f"Teljesítményprofil beállítva: {profile}"
                )
            elif ok:
                message = (
                    "A profilváltás nem igazolódott vissza "
                    f"(várt: {profile}, aktuális: {actual or 'ismeretlen'})."
                )
                self._set_operation_status(message, error=True)
                QMessageBox.warning(self, "Hiba", message)
            else:
                message = f"Nem sikerült a profilváltás:\n{err}"
                self._set_operation_status(message, error=True)
                QMessageBox.warning(self, "Hiba", message)
            self.refresh_controls_async()

        if not self._run_action(work, "Teljesítményprofil váltása...", done):
            for key, button in self.prof_buttons.items():
                button.setChecked(key == self._current_profile)

    def set_charge_limit(self, val):
        def work():
            rc, out, err = run_cmd(
                ["pkexec", "sh", "-c",
                 f"echo {int(val)} > {shlex.quote(self.limit_path)}"],
                timeout=120,
            )
            actual = read_file(self.limit_path) if rc == 0 else None
            return rc, out, err, actual

        def done(result):
            rc, out, err, actual = result
            for limit_val, btn in getattr(
                self, "charge_limit_buttons", {}
            ).items():
                btn.setChecked(actual == str(limit_val))
            if rc == 0 and actual == str(val):
                message = f"Töltéskorlát beállítva és visszaellenőrizve: {val}%"
                self._set_operation_status(message)
                QMessageBox.information(self, "Kész", message)
            elif rc == 0:
                message = (
                    "A töltéskorlát írása nem igazolódott vissza "
                    f"(várt: {val}%, aktuális: {actual or 'ismeretlen'})."
                )
                self._set_operation_status(message, error=True)
                QMessageBox.warning(self, "Hiba", message)
            else:
                message = f"Nem sikerült beállítani:\n{err or out}"
                self._set_operation_status(message, error=True)
                QMessageBox.warning(self, "Hiba", message)

        if not self._run_action(work, "Töltéskorlát beállítása...", done):
            current_limit = read_file(self.limit_path) if self.limit_path else None
            for limit_val, btn in getattr(
                self, "charge_limit_buttons", {}
            ).items():
                btn.setChecked(current_limit == str(limit_val))

    def _set_bios_value_async(self, attr, value, on_verified):
        script = helper_path("bios_battery_mint.py")

        def work():
            rc, out, err = run_cmd(
                ["pkexec", "python3", script, "--attr", attr, "--set", value],
                timeout=180,
            )
            try:
                current = bios_battery.current_value(attr)
            except Exception:
                current = None
            pending = False
            try:
                pending = bios_battery.pending_reboot()
            except Exception:
                pass
            return rc, out, err, current, pending

        def done(result):
            rc, out, err, current, pending = result
            if current:
                self._bios_current[attr] = current
            on_verified(current)
            if rc == 0 and current == value:
                message = f"Beállítva és visszaellenőrizve: {current}"
                if pending:
                    message += "\nA változás újraindítás után lép életbe."
                self._set_operation_status(message)
                QMessageBox.information(self, "Kész", message)
            elif rc == 0:
                message = (
                    "A BIOS-beállítás írása nem igazolódott vissza "
                    f"(várt: {value}, aktuális: {current or 'ismeretlen'})."
                )
                if pending:
                    message += "\nA változás újraindítás után léphet életbe."
                self._set_operation_status(message, error=True)
                QMessageBox.warning(self, "Hiba", message)
            else:
                message = f"Nem sikerült beállítani:\n{err or out}"
                self._set_operation_status(message, error=True)
                QMessageBox.warning(self, "Hiba", message)

        started = self._run_action(
            work, f"BIOS-beállítás mentése: {attr}...", done
        )
        if not started:
            on_verified(self._bios_current.get(attr))
        return started

    def set_bios_battery(self, value):
        def on_verified(current):
            if current:
                self.bios_bat_label.setText(
                    "Töltéskorlát (BIOS): "
                    f"<b>{bios_battery.label_hu(current)}</b>"
                )
            for opt, button in self.bios_bat_buttons.items():
                button.setChecked(opt == current)

        self._set_bios_value_async(
            bios_battery.ATTR_NAME, value, on_verified
        )

    def set_bios_attr(self, attr, value):
        def on_verified(current):
            for opt, button in self.bios_attr_buttons.get(attr, {}).items():
                button.setChecked(opt == current)

        self._set_bios_value_async(attr, value, on_verified)

    def trigger_hibernate(self):
        reply = QMessageBox.question(
            self, "Hibernálás", "Biztosan hibernálod a gépet most?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._spawn_detached(
                ["systemctl", "hibernate"], "A hibernálás nem indult el"
            )

    def trigger_reboot(self):
        reply = QMessageBox.question(
            self, "Újraindítás", "Biztosan újraindítod a gépet?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._spawn_detached(
                ["systemctl", "reboot"], "Az újraindítás nem indult el"
            )

    def trigger_bios_reboot(self):
        reply = QMessageBox.question(
            self, "BIOS / UEFI",
            "Újraindítod a gépet közvetlenül a HP BIOS menübe?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._spawn_detached(
                ["systemctl", "reboot", "--firmware-setup"],
                "A BIOS-ba indítás nem sikerült",
            )

    def check_updates(self):
        if self._update_check_running:
            return
        self._update_check_running = True
        self.btn_check.setEnabled(False)
        self.update_log.setPlainText(
            "Frissítések keresése folyamatban (BIOS, APT, Flatpak)..."
        )
        self._set_operation_status("Frissítések keresése...")

        def done(text):
            self._update_check_running = False
            self.update_log.setPlainText(text)
            self.btn_check.setEnabled(True)
            self._set_operation_status("Frissítés-ellenőrzés kész")

        def failed(message):
            self._update_check_running = False
            self.update_log.setPlainText(
                f"Frissítés-ellenőrzési hiba:\n{message}"
            )
            self.btn_check.setEnabled(True)
            self._set_operation_status(message, error=True)

        self._start_worker(collect_updates, done, failed)

    def run_in_terminal(self, cmd):
        """Parancs futtatása látható terminálablakban, a végén várakozással."""
        hold = cmd + '; echo; read -r -p "Enter a bezáráshoz..." _'
        for term, args in (
            ("x-terminal-emulator", ["-e", "bash", "-c", hold]),
            ("gnome-terminal", ["--", "bash", "-c", hold]),
            ("xfce4-terminal", ["-e", "bash -c " + shlex.quote(hold)]),
            ("mate-terminal", ["-e", "bash -c " + shlex.quote(hold)]),
        ):
            if shutil.which(term):
                if self._spawn_detached(
                    [term] + args, "A terminál nem indult el"
                ):
                    self._set_operation_status("Terminál megnyitva")
                return
        QMessageBox.warning(
            self, "Terminál",
            "Nem található terminálprogram (x-terminal-emulator / gnome-terminal).\n"
            f"Futtasd kézzel:\n{cmd}")


SOCKET_NAME = f"hp-control-center-mint-singleton-{os.getuid()}"


def _notify_running_instance() -> bool:
    """Ha már fut egy példány, szól neki, hogy hozza elő az ablakot."""
    for _attempt in range(3):
        sock = QLocalSocket()
        sock.connectToServer(SOCKET_NAME)
        if sock.waitForConnected(300):
            sock.write(b"show")
            sock.flush()
            sock.waitForBytesWritten(300)
            sock.disconnectFromServer()
            return True
        sock.abort()
    return False


if __name__ == "__main__":
    # Wayland munkamenetben natív Wayland az alap, ha a qt6-wayland
    # plugin megvan. Ha hiányzik, XWaylandre (xcb) esünk vissza a
    # qt.qpa.plugin figyelmeztetés helyett; X11 alatt nem nyúlunk hozzá.
    try:
        _plugin_dirs = [
            QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath)
        ]
    except Exception:
        _plugin_dirs = []
    apply_qt_platform_fallback(plugin_dirs=_plugin_dirs)
    app = QApplication(sys.argv)
    if _notify_running_instance():
        sys.exit(0)
    app.setStyleSheet(STYLESHEET)
    app.setQuitOnLastWindowClosed(False)
    win = HPControlCenter()

    server = QLocalServer(win)
    if not server.listen(SOCKET_NAME):
        # Versenyhelyzet: közben elindulhatott a másik példány. Előbb újra
        # megpróbáljuk értesíteni; csak ha az sem sikerül, tekintjük a
        # socketet stale-nek és próbálunk még egyszer listenelni.
        if _notify_running_instance():
            sys.exit(0)
        QLocalServer.removeServer(SOCKET_NAME)
        if not server.listen(SOCKET_NAME):
            win._set_operation_status(
                "Az egy-példány védelem nem indult el; a program ettől "
                "még használható.",
                error=True,
            )
    win._local_server = server

    def _on_second_instance():
        while server.hasPendingConnections():
            conn = server.nextPendingConnection()
            if conn is not None:
                conn.close()
        win.showNormal()
        win.raise_()
        win.activateWindow()

    server.newConnection.connect(_on_second_instance)
    win.show()
    sys.exit(app.exec())

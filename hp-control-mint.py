#!/usr/bin/env python3
import glob
import os
import re
import platform
import shutil
import subprocess
import sys
from collections import deque

from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QAction, QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen
)
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QMainWindow, QMenu, QMessageBox, QProgressBar, QPushButton, QSlider,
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
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return res.returncode, res.stdout.strip(), res.stderr.strip()
    except Exception as e:
        return -1, "", str(e)


def read_file(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return default


def find_battery():
    bats = sorted(glob.glob("/sys/class/power_supply/BAT*"))
    return bats[0] if bats else None


def get_cpu_temp_val():
    for tz in glob.glob("/sys/class/thermal/thermal_zone*"):
        if read_file(os.path.join(tz, "type")) == "x86_pkg_temp":
            val = read_file(os.path.join(tz, "temp"))
            if val and val.isdigit():
                return int(val) / 1000.0
    for hw in glob.glob("/sys/class/hwmon/hwmon*"):
        if read_file(os.path.join(hw, "name")) in ("coretemp", "k10temp", "zenpower"):
            val = read_file(os.path.join(hw, "temp1_input"))
            if val and val.isdigit():
                return int(val) / 1000.0
    return None


def get_nvme_temp():
    for hw in glob.glob("/sys/class/hwmon/hwmon*"):
        if read_file(os.path.join(hw, "name")) == "nvme":
            val = read_file(os.path.join(hw, "temp1_input"))
            if val and val.isdigit():
                return f"{int(val) / 1000.0:.1f} °C"
    return "N/A"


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
    try:
        total, used, free = shutil.disk_usage("/")
        gb = 1024 ** 3
        return f"{free / gb:.1f} GB szabad / {total / gb:.0f} GB ({(used / total) * 100:.0f}% foglalt)"
    except Exception:
        return "N/A"


def get_uptime():
    raw = read_file("/proc/uptime")
    if not raw:
        return "N/A"
    secs = int(float(raw.split()[0]))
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
                parts = line.split(":")
                if len(parts) >= 3:
                    return f"{parts[1]} ({parts[2]}%)"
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


def get_screen_brightness():
    bl = sorted(glob.glob("/sys/class/backlight/*"))
    if bl:
        c = read_file(os.path.join(bl[0], "brightness"))
        m = read_file(os.path.join(bl[0], "max_brightness"))
        if c and m and c.isdigit() and m.isdigit() and int(m) > 0:
            return int(round((int(c) / int(m)) * 100)), int(m)
    rc, out, _ = run_cmd(["brightnessctl", "-m"])
    if rc == 0 and out:
        # brightnessctl -m: eszköz,osztály,aktuális,százalék%,max
        parts = out.splitlines()[0].split(",")
        if len(parts) >= 5 and parts[3].rstrip("%").isdigit():
            return int(parts[3].rstrip("%")), int(parts[4]) if parts[4].isdigit() else None
    return None, None


def set_screen_brightness(percent, max_val=None):
    run_cmd(["brightnessctl", "set", f"{percent}%"])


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
    run_cmd([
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


class UpdateCheckThread(QThread):
    result_ready = pyqtSignal(str)

    def run(self):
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
        lines.append("(A helyi csomaglisták alapján; ha régen frissültek, "
                     "előbb frissíts a Mint Frissítéskezelőben.)")
        rc, out, err = run_cmd(["apt", "list", "--upgradable"], timeout=60)
        pkgs = [l for l in out.splitlines()
                if l.strip() and not l.startswith("Listing")]
        if not pkgs:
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
                 "--columns=application,version"], timeout=30)
            fp_lines = [l for l in out.splitlines() if l.strip()]
            if not fp_lines:
                lines.append("Minden Flatpak alkalmazás naprakész.")
            else:
                lines.extend(fp_lines)
        else:
            lines.append("A Flatpak nincs telepítve.")

        self.result_ready.emit("\n".join(lines))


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


import sys as _sys
_sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
_sys.path.insert(0, DATA_DIR)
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

        pages = [
            ("Áttekintés", "preferences-desktop-display", self.build_overview_page()),
            ("Akku és Teljesítmény", "battery", self.build_power_page()),
            ("Hardver és Szenzorok", "computer", self.build_hardware_page()),
            ("Biometria", "security-high", BiometricsWidget()),
            ("Frissítések", "system-software-update", self.build_updates_page()),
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

        root_lay.addWidget(sidebar)
        root_lay.addWidget(self.stack, 1)

        self.switch_page(0)
        self.init_tray(icon)

        # Két időzítő: aktív ablaknál 2 mp, tálcán 15 mp (csak sysfs, 0 alfolyamat!)
        self.ui_timer = QTimer(self)
        self.ui_timer.timeout.connect(self.on_ui_tick)

        self.tray_timer = QTimer(self)
        self.tray_timer.timeout.connect(self.refresh_tray_only)

    def showEvent(self, event):
        super().showEvent(event)
        self.tray_timer.stop()
        self.refresh_controls()
        self.refresh_live_data()
        self.ui_timer.start(2000)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.ui_timer.stop()
        self.refresh_tray_only()
        self.tray_timer.start(15000)

    def switch_page(self, idx):
        self.stack.setCurrentIndex(idx)
        for i, b in enumerate(self.nav_buttons):
            b.setChecked(i == idx)
        if idx == 0 and self.isVisible():
            self.refresh_controls()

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
        act_slp.triggered.connect(lambda: subprocess.Popen(["systemctl", "suspend"]))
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

    def closeEvent(self, event):
        if not self.force_quit and self.tray.isVisible():
            self.hide()
            event.ignore()
        else:
            event.accept()

    def quit_app(self):
        self.force_quit = True
        self.ui_timer.stop()
        self.tray_timer.stop()
        self.tray.hide()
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
        btn_aud_ref.clicked.connect(self.refresh_audio_sinks)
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
            b80 = QPushButton("Töltéskorlát: 80% (Kímélő)")
            b100 = QPushButton("Töltéskorlát: 100% (Teljes)")
            b80.clicked.connect(lambda: self.set_charge_limit(80))
            b100.clicked.connect(lambda: self.set_charge_limit(100))
            lim_row.addWidget(b80)
            lim_row.addWidget(b100)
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
        b_sleep.clicked.connect(lambda: subprocess.Popen(["systemctl", "suspend"]))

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
            f"<b>Eszköz:</b> {product}<br>"
            f"<b>BIOS verzió:</b> {bios_ver} ({bios_date})<br>"
            f"<b>Rendszer:</b> {os_name}<br>"
            f"<b>Kernel:</b> {kernel}"
        )
        lbl_static.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        hw_lay.addWidget(lbl_static)
        lay.addWidget(hw_card)

        if bios_battery is not None:
            bios_card, bios_lay = make_card("BIOS beállítások (billentyűzet és töltés)")
            self.bios_attr_buttons = {}
            for attr, label in [
                ("Backlit keyboard timeout", "Billentyűzet-világítás kikapcsolása:"),
                ("Automatic Keyboard Backlit", "Automatikus billentyűzet-világítás:"),
                ("Fast Charge", "Gyorstöltés (Fast Charge):"),
            ]:
                if not bios_battery.available(attr):
                    continue
                try:
                    cur = bios_battery.current_value(attr)
                    options = bios_battery.possible_values(attr)
                except OSError:
                    continue
                row = QHBoxLayout()
                lbl = QLabel(label)
                lbl.setFixedWidth(250)
                row.addWidget(lbl)
                self.bios_attr_buttons[attr] = {}
                for opt in options:
                    b = QPushButton(opt.rstrip("."))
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
            subprocess.Popen(["mintupdate"])
        else:
            QMessageBox.information(
                self, "Frissítéskezelő",
                "A Mint Frissítéskezelő (mintupdate) nem található ezen a rendszeren.")

    # --- ÉLŐ FRISSÍTÉS (CSAK NYITOTT ABLAKNÁL) ---
    def on_ui_tick(self):
        self.tick_count += 1
        self.refresh_live_data()
        if self.tick_count % 3 == 0:
            self.refresh_controls()

    def refresh_tray_only(self):
        # Energiatakarékos tálca-mód: nulla subprocess, csak sysfs olvasás
        cpu_temp = get_cpu_temp_val()
        cpu_plain = f"{cpu_temp:.1f} °C" if cpu_temp is not None else "N/A"
        cap_str = "N/A"
        if self.bat_path:
            cap = read_file(os.path.join(self.bat_path, "capacity"))
            if cap:
                cap_str = f"{cap}%"
        self.tray.setToolTip(f"{APP_NAME}\nAkku: {cap_str}\nCPU: {cpu_plain}")

    def refresh_controls(self):
        rc, out, _ = run_cmd(["nmcli", "radio", "wifi"])
        self.btn_wifi.blockSignals(True)
        self.btn_wifi.setChecked(rc == 0 and out.lower() == "enabled")
        self.btn_wifi.blockSignals(False)

        rc, out, _ = run_cmd(["bluetoothctl", "show"])
        self.btn_bt.blockSignals(True)
        self.btn_bt.setChecked(rc == 0 and "Powered: yes" in out)
        self.btn_bt.blockSignals(False)

        rc, out, _ = run_cmd(["wpctl", "get-volume", "@DEFAULT_AUDIO_SOURCE@"])
        self.btn_mic.blockSignals(True)
        self.btn_mic.setChecked(rc == 0 and "MUTED" in out)
        self.btn_mic.blockSignals(False)

        pct, mx = get_screen_brightness()
        if pct is not None:
            self.screen_max_brightness = mx
            self.lbl_bright.setText(f"Fényerő: {pct}%")
            self.sld_bright.blockSignals(True)
            self.sld_bright.setValue(pct)
            self.sld_bright.blockSignals(False)

        rc_ba, out_ba, _ = run_cmd(["systemctl", "--user", "is-active", ALS_SERVICE])
        self.btn_br_auto.blockSignals(True)
        self.btn_br_auto.setChecked(rc_ba == 0 and out_ba == "active")
        self.btn_br_auto.blockSignals(False)

        cur, kmx = get_kbd_backlight()
        if cur is not None and kmx:
            self.kbd_max = kmx
            active_idx = 0 if cur == 0 else (2 if cur >= kmx else 1)
            for i, b in enumerate(self.kbd_buttons):
                b.setEnabled(True)
                b.setChecked(i == active_idx)
        else:
            for b in self.kbd_buttons:
                b.setEnabled(False)

        self.refresh_audio_sinks()

    def refresh_audio_sinks(self):
        sinks, default_sink = get_audio_sinks()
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

    def refresh_live_data(self):
        cpu_temp = get_cpu_temp_val()
        if cpu_temp is not None:
            t_color = "#30d158" if cpu_temp < 65 else ("#ff9f0a" if cpu_temp < 82 else "#ff453a")
            self.cpu_graph.set_color(t_color)
            self.cpu_graph.add_value(cpu_temp)
            cpu_str = f"<span style='color:{t_color}; font-weight:700;'>{cpu_temp:.1f} °C</span>"
            cpu_plain = f"{cpu_temp:.1f} °C"
        else:
            cpu_str = "N/A"
            cpu_plain = "N/A"

        cap_str = "N/A"
        watts_str = "N/A"
        watts_val = None

        if self.bat_path:
            cap = int(read_file(os.path.join(self.bat_path, "capacity"), "0"))
            cap_str = f"{cap}%"
            raw_status = read_file(os.path.join(self.bat_path, "status"), "Ismeretlen")
            status_map = {
                "Discharging": "Merül",
                "Charging": "Töltődik",
                "Full": "Feltöltve",
                "Not charging": "Hálózaton (nem tölt)",
            }
            status = status_map.get(raw_status, raw_status)
            cycles = read_file(os.path.join(self.bat_path, "cycle_count"), "N/A")

            p_now = read_file(os.path.join(self.bat_path, "power_now"))
            e_now = read_file(os.path.join(self.bat_path, "energy_now"))
            if p_now and p_now.isdigit():
                watts_val = int(p_now) / 1_000_000
                watts_str = f"{watts_val:.1f} W"
            else:
                c_now = read_file(os.path.join(self.bat_path, "current_now"))
                v_now = read_file(os.path.join(self.bat_path, "voltage_now"))
                if c_now and v_now and c_now.isdigit() and v_now.isdigit():
                    watts_val = (int(c_now) * int(v_now)) / 1e12
                    watts_str = f"{watts_val:.1f} W"

            if watts_val is not None:
                self.pwr_graph.add_value(watts_val)

            rem_str = ""
            if raw_status == "Discharging" and watts_val and watts_val > 0.5 and e_now and e_now.isdigit():
                hours = (int(e_now) / 1_000_000) / watts_val
                h = int(hours)
                m = int((hours - h) * 60)
                rem_str = f"  |  Hátralévő: ~{h}ó {m}p"

            full = read_file(os.path.join(self.bat_path, "energy_full")) or read_file(os.path.join(self.bat_path, "charge_full"))
            design = read_file(os.path.join(self.bat_path, "energy_full_design")) or read_file(os.path.join(self.bat_path, "charge_full_design"))
            health = f"{(int(full) / int(design)) * 100:.1f}%" if (full and design and int(design) > 0) else "N/A"

            bar_color = "#30d158" if cap >= 50 else ("#ff9f0a" if cap >= 20 else "#ff453a")
            self.bat_bar.setStyleSheet(f"QProgressBar::chunk {{ border-radius: 7px; background-color: {bar_color}; }}")
            self.bat_bar.setValue(cap)
            self.bat_details.setText(
                f"Állapot: <b>{status}</b>  |  Fogyasztás: <b>{watts_str}</b>{rem_str}<br>"
                f"Akku állapot (Health): <b>{health}</b>  |  Töltési ciklusok: <b>{cycles}</b>"
            )

        prof = get_power_profile()
        prof_hu = {
            "power-saver": "Energiatakarékos",
            "balanced": "Kiegyensúlyozott",
            "performance": "Teljesítmény",
        }
        if prof:
            self.prof_label.setText(f"Aktív profil: <b>{prof_hu.get(prof, prof)}</b>")
            for k, btn in self.prof_buttons.items():
                btn.setChecked(k == prof)
        else:
            self.prof_label.setText("Aktív profil: nem olvasható")

        self.live_hw_label.setText(
            f"<b>CPU hőmérséklet:</b> {cpu_str}<br>"
            f"<b>NVMe SSD hőmérséklet:</b> {get_nvme_temp()}<br>"
            f"<b>Memória:</b> {get_ram_usage()}<br>"
            f"<b>SSD (/):</b> {get_disk_usage()}<br>"
            f"<b>Wi-Fi hálózat:</b> {get_wifi_info()}<br>"
            f"<b>Helyi IP:</b> {get_local_ip()}<br>"
            f"<b>Üzemidő:</b> {get_uptime()}"
        )

        self.side_status.setText(f"Akku: {cap_str}  •  CPU: {cpu_plain}")
        self.tray.setToolTip(f"{APP_NAME}\nAkku: {cap_str} ({watts_str})\nCPU: {cpu_plain}")

    # --- MŰVELETEK ---
    def toggle_wifi(self, checked):
        run_cmd(["nmcli", "radio", "wifi", "on" if checked else "off"])

    def toggle_bt(self, checked):
        run_cmd(["bluetoothctl", "power", "on" if checked else "off"])

    def toggle_mic(self, checked):
        run_cmd(["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "1" if checked else "0"])

    def toggle_brightness_auto(self, checked):
        if checked:
            run_cmd(["systemctl", "--user", "enable", "--now", ALS_SERVICE])
        else:
            run_cmd(["systemctl", "--user", "disable", "--now", ALS_SERVICE])
        QTimer.singleShot(400, self.refresh_controls)

    def on_brightness_changed(self, val):
        self.lbl_bright.setText(f"Fényerő: {val}%")
        set_screen_brightness(val, self.screen_max_brightness)

    def on_kbd_clicked(self, idx):
        if not self.kbd_max:
            return
        lvl = 0 if idx == 0 else (self.kbd_max if idx == 2 else max(1, self.kbd_max // 2))
        set_kbd_backlight(lvl)
        for i, b in enumerate(self.kbd_buttons):
            b.setChecked(i == idx)

    def on_audio_selected(self, idx):
        sink_name = self.cmb_audio.itemData(idx)
        if sink_name:
            run_cmd(["pactl", "set-default-sink", sink_name])

    def set_power_profile(self, profile):
        ok, err = set_power_profile_dbus(profile)
        if ok:
            self.refresh_live_data()
        else:
            QMessageBox.warning(self, "Hiba", f"Nem sikerült a profilváltás:\n{err}")

    def set_charge_limit(self, val):
        rc, _, err = run_cmd(["pkexec", "sh", "-c", f"echo {val} > {self.limit_path}"], timeout=30)
        if rc == 0:
            QMessageBox.information(self, "Kész", f"Töltéskorlát beállítva: {val}%")
        else:
            QMessageBox.warning(self, "Hiba", f"Nem sikerült beállítani:\n{err}")

    def set_bios_battery(self, value):
        script = helper_path("bios_battery_mint.py")
        rc, out, err = run_cmd(["pkexec", "python3", script, "--set", value], timeout=60)
        if rc == 0:
            cur = bios_battery.current_value()
            self.bios_bat_label.setText(
                f"Töltéskorlát (BIOS): <b>{bios_battery.label_hu(cur)}</b>"
            )
            for opt, b in self.bios_bat_buttons.items():
                b.setChecked(opt == cur)
            msg = f"Beállítva: {bios_battery.label_hu(cur)}"
            if bios_battery.pending_reboot():
                msg += "\nA változás újraindítás után lép életbe."
            QMessageBox.information(self, "Kész", msg)
        else:
            QMessageBox.warning(self, "Hiba", f"Nem sikerült beállítani:\n{err or out}")
            cur = bios_battery.current_value()
            for opt, b in self.bios_bat_buttons.items():
                b.setChecked(opt == cur)

    def set_bios_attr(self, attr, value):
        script = helper_path("bios_battery_mint.py")
        rc, out, err = run_cmd(
            ["pkexec", "python3", script, "--attr", attr, "--set", value], timeout=60
        )
        cur = bios_battery.current_value(attr)
        for opt, b in self.bios_attr_buttons.get(attr, {}).items():
            b.setChecked(opt == cur)
        if rc == 0:
            msg = f"{attr}: {cur}"
            if bios_battery.pending_reboot():
                msg += "\nA változás újraindítás után lép életbe."
            QMessageBox.information(self, "Kész", msg)
        else:
            QMessageBox.warning(self, "Hiba", f"Nem sikerült beállítani:\n{err or out}")

    def trigger_hibernate(self):
        reply = QMessageBox.question(
            self, "Hibernálás", "Biztosan hibernálod a gépet most?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            subprocess.Popen(["systemctl", "hibernate"])

    def trigger_reboot(self):
        reply = QMessageBox.question(
            self, "Újraindítás", "Biztosan újraindítod a gépet?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            subprocess.Popen(["systemctl", "reboot"])

    def trigger_bios_reboot(self):
        reply = QMessageBox.question(
            self, "BIOS / UEFI", "Újraindítod a gépet közvetlenül a HP BIOS menübe?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            subprocess.Popen(["systemctl", "reboot", "--firmware-setup"])

    def check_updates(self):
        self.btn_check.setEnabled(False)
        self.update_log.setPlainText("Frissítések keresése folyamatban (BIOS, APT, Flatpak)...")
        self.worker = UpdateCheckThread()
        self.worker.result_ready.connect(self.on_updates_checked)
        self.worker.start()

    def on_updates_checked(self, text):
        self.update_log.setPlainText(text)
        self.btn_check.setEnabled(True)

    def run_in_terminal(self, cmd):
        """Parancs futtatása látható terminálablakban, a végén várakozással."""
        hold = cmd + '; echo; read -r -p "Enter a bezáráshoz..." _'
        for term, args in (
            ("x-terminal-emulator", ["-e", "bash", "-c", hold]),
            ("gnome-terminal", ["--", "bash", "-c", hold]),
            ("xfce4-terminal", ["-e", "bash -c " + repr(hold)]),
            ("mate-terminal", ["-e", "bash -c " + repr(hold)]),
        ):
            if shutil.which(term):
                subprocess.Popen([term] + args)
                return
        QMessageBox.warning(
            self, "Terminál",
            "Nem található terminálprogram (x-terminal-emulator / gnome-terminal).\n"
            f"Futtasd kézzel:\n{cmd}")


SOCKET_NAME = "hp-control-center-mint-singleton"


def _notify_running_instance() -> bool:
    """Ha már fut egy példány, szól neki, hogy hozza elő az ablakot."""
    sock = QLocalSocket()
    sock.connectToServer(SOCKET_NAME)
    if sock.waitForConnected(300):
        sock.write(b"show")
        sock.flush()
        sock.waitForBytesWritten(300)
        sock.disconnectFromServer()
        return True
    return False


if __name__ == "__main__":
    app = QApplication(sys.argv)
    if _notify_running_instance():
        sys.exit(0)
    app.setStyleSheet(STYLESHEET)
    app.setQuitOnLastWindowClosed(False)
    win = HPControlCenter()

    QLocalServer.removeServer(SOCKET_NAME)
    server = QLocalServer()
    server.listen(SOCKET_NAME)

    def _on_second_instance():
        conn = server.nextPendingConnection()
        if conn is not None:
            conn.close()
        win.show()
        win.raise_()
        win.activateWindow()

    server.newConnection.connect(_on_second_instance)
    win.show()
    sys.exit(app.exec())

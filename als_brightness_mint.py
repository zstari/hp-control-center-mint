#!/usr/bin/env python3
"""Automatikus fényerő ALS (fényérzékelő) alapján, Linux Mint / Cinnamon alá.

A fényerőt a brightnessctl állítja, az érzékelőt az iio-sensor-proxy
monitor-sensor parancsa olvassa. A szolgáltatás alapból nem indul el
telepítéskor: a Cinnamon 6.8 natív automatikus fényerejével ütközhet,
ezért egyszerre csak az egyiket szabad használni.
"""
import glob
import os
import re
import select
import signal
import subprocess
import sys
import time

MIN_INTERVAL = 4.0      # legalább 4 mp teljen el két állítás között
LUX_REL_DEADBAND = 0.30 # legalább 30% fényváltozás kell az újraszámításhoz
LUX_ABS_DEADBAND = 25.0 # vagy minimum 25 lux eltérés

_LUX_RE = re.compile(r"Light changed:\s*([0-9]+(?:[.,][0-9]+)?)")


def parse_lux(line):
    """Lux érték monitor-sensor sorból, vagy None."""
    match = _LUX_RE.search(line or "")
    if not match:
        return None
    return float(match.group(1).replace(",", "."))


def preferred_backlight_device(sysfs_root="/sys/class/backlight"):
    """A brightnessctl-nek átadandó háttérvilágítás-eszköz neve.

    Több eszköz esetén (pl. intel_backlight + acpi_video0) a natív
    driver eszközét részesítjük előnyben az ACPI videóeszközzel
    szemben, különben a GUI csúszkája és az automatika más eszközt
    állíthatna, mint amit a másik olvas.
    """
    names = sorted(
        os.path.basename(path) for path in glob.glob(sysfs_root + "/*")
    )
    if not names:
        return None
    for prefix in ("intel_backlight", "amdgpu_bl", "nvidia_"):
        for name in names:
            if name.startswith(prefix):
                return name
    for name in names:
        if not name.startswith("acpi_video"):
            return name
    return names[0]


def set_brightness_pct(pct, device=None):
    cmd = ["brightnessctl"]
    if device:
        cmd += ["-d", device]
    cmd += ["set", f"{pct}%"]
    try:
        res = subprocess.run(
            cmd,
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return res.returncode == 0


def lux_to_pct(lux):
    if lux <= 15:
        return 35
    if lux <= 60:
        return 50
    if lux <= 180:
        return 65
    if lux <= 400:
        return 75
    if lux <= 750:
        return 90
    return 100


class AlsController:
    """Deadband/ütemezési állapotgép; az idő és az alkalmazás injektálható."""

    def __init__(self, apply_pct, clock=time.monotonic):
        self._apply_pct = apply_pct
        self._clock = clock
        self.last_pct = None
        self.last_lux = None
        self.last_change_time = 0.0
        self.pending_lux = None

    def pending_timeout(self):
        """Másodperc a függő érték esedékességéig, vagy None."""
        if self.pending_lux is None:
            return None
        return max(0.0, MIN_INTERVAL - (self._clock() - self.last_change_time))

    def on_lux(self, lux):
        now = self._clock()
        if self.last_lux is not None:
            if (now - self.last_change_time) < MIN_INTERVAL:
                # Nem dobjuk el: az intervallum végén alkalmazzuk.
                self.pending_lux = lux
                return
            deadband = max(LUX_ABS_DEADBAND, self.last_lux * LUX_REL_DEADBAND)
            if abs(lux - self.last_lux) < deadband:
                # Frissebb mérés érkezett: a régi függő érték elavult,
                # nem szabad később erőltetve alkalmazni.
                self.pending_lux = None
                return
        self._apply(lux, now)

    def apply_pending(self):
        if self.pending_lux is not None:
            lux = self.pending_lux
            self.pending_lux = None
            self._apply(lux, self._clock())

    def _apply(self, lux, now):
        target_pct = lux_to_pct(lux)
        if self.last_pct is None or target_pct != self.last_pct:
            if self._apply_pct(target_pct):
                self.last_pct = target_pct
                self.last_change_time = now
            else:
                # Sikertelen állítás: az intervallum után újrapróbáljuk,
                # ahelyett hogy a hibás állapotot véglegesnek vennénk.
                self.last_change_time = now
                self.pending_lux = lux
                return
        self.last_lux = lux
        self.pending_lux = None


def main():
    device = preferred_backlight_device()
    controller = AlsController(
        lambda pct: set_brightness_pct(pct, device)
    )
    try:
        proc = subprocess.Popen(
            ["monitor-sensor"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        )
    except OSError as exc:
        print(
            f"monitor-sensor nem indítható (iio-sensor-proxy?): {exc}",
            file=sys.stderr,
        )
        return 1

    stopping = False

    def _stop(signum, frame):
        nonlocal stopping
        stopping = True
        try:
            proc.terminate()
        except OSError:
            pass

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    # Nyers, puffer nélküli olvasás: a select() az fd-t figyeli, ezért a
    # Python szövegpufferében ragadt sor nem késhet egy következő sorra.
    buffer = b""
    try:
        while not stopping:
            timeout = controller.pending_timeout()
            ready, _, _ = select.select([proc.stdout], [], [], timeout)
            if not ready:
                controller.apply_pending()
                continue
            chunk = os.read(proc.stdout.fileno(), 4096)
            if not chunk:
                break  # monitor-sensor kilépett
            buffer += chunk
            while b"\n" in buffer:
                raw_line, buffer = buffer.split(b"\n", 1)
                lux = parse_lux(raw_line.decode("utf-8", "replace"))
                if lux is not None:
                    controller.on_lux(lux)
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    if stopping:
        return 0
    # Hibakóddal lépünk ki, hogy a systemd (Restart=on-failure) újraindítson.
    return 1


if __name__ == "__main__":
    sys.exit(main())

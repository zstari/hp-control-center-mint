#!/usr/bin/env python3
"""Automatikus fényerő ALS (fényérzékelő) alapján, Linux Mint / Cinnamon alá.

A fényerőt a brightnessctl állítja, az érzékelőt az iio-sensor-proxy
monitor-sensor parancsa olvassa. A szolgáltatás alapból nem indul el
telepítéskor: a Cinnamon 6.8 natív automatikus fényerejével ütközhet,
ezért egyszerre csak az egyiket szabad használni.
"""
import re, select, subprocess, sys, time

MIN_INTERVAL = 4.0      # legalább 4 mp teljen el két állítás között
LUX_REL_DEADBAND = 0.30 # legalább 30% fényváltozás kell az újraszámításhoz
LUX_ABS_DEADBAND = 25.0 # vagy minimum 25 lux eltérés

def set_brightness_pct(pct):
    res = subprocess.run(["brightnessctl", "set", f"{pct}%"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return res.returncode == 0

def lux_to_pct(lux):
    if lux <= 15: return 35
    if lux <= 60: return 50
    if lux <= 180: return 65
    if lux <= 400: return 75
    if lux <= 750: return 90
    return 100

last_pct = None
last_lux = None
last_change_time = 0.0

try:
    proc = subprocess.Popen(
        ["monitor-sensor"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        bufsize=1
    )
except OSError as exc:
    print(f"monitor-sensor nem indítható (iio-sensor-proxy?): {exc}", file=sys.stderr)
    sys.exit(1)

pending_lux = None

def maybe_apply(lux, force=False):
    global last_pct, last_lux, last_change_time, pending_lux
    now = time.monotonic()
    if last_lux is not None and not force:
        if (now - last_change_time) < MIN_INTERVAL:
            pending_lux = lux  # nem dobjuk el: az intervallum végén alkalmazzuk
            return
        deadband = max(LUX_ABS_DEADBAND, last_lux * LUX_REL_DEADBAND)
        if abs(lux - last_lux) < deadband:
            return
    target_pct = lux_to_pct(lux)
    if last_pct is None or target_pct != last_pct:
        if set_brightness_pct(target_pct):
            last_pct = target_pct
            last_change_time = now
    last_lux = lux
    pending_lux = None

while True:
    # Ha van függőben lévő érték, az intervallum lejártakor felébredünk rá
    timeout = None
    if pending_lux is not None:
        timeout = max(0.0, MIN_INTERVAL - (time.monotonic() - last_change_time))
    ready, _, _ = select.select([proc.stdout], [], [], timeout)
    if not ready:
        if pending_lux is not None:
            maybe_apply(pending_lux, force=True)
        continue
    line = proc.stdout.readline()
    if not line:
        break  # monitor-sensor kilépett
    m = re.search(r"Light changed:\s*([0-9]+(?:[.,][0-9]+)?)", line)
    if m:
        maybe_apply(float(m.group(1).replace(",", ".")))

# Hibakóddal lépünk ki, hogy a systemd (Restart=on-failure) újraindítson
sys.exit(1)

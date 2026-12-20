#!/usr/bin/env bash
# HP Control Center (Mint) telepítő — Linux Mint 27 / Cinnamon alá,
# felhasználói szinten. A Fedora-változattól elkülönített nevekkel és
# útvonalakkal telepít, hogy a két változat ne ütközzön.
# A telepítő nem indít csendes rendszerfrissítést: hiányzó függőséget
# csak kifejezett jóváhagyás után, látható módon telepít.
set -e
cd "$(dirname "$0")"

BIN_DIR="$HOME/.local/bin"
DATA_DIR="$HOME/.local/share/hp-control-center-mint"
UNIT_DIR="$HOME/.config/systemd/user"
APP_DIR="$HOME/.local/share/applications"
ALS_UNIT="hp-control-mint-als-brightness.service"

echo "== Rendszer ellenőrzése =="
if [ -r /etc/os-release ]; then
    # shellcheck disable=SC1091
    . /etc/os-release
    echo "Észlelt rendszer: ${PRETTY_NAME:-ismeretlen}"
    case "${ID:-}" in
        linuxmint|ubuntu) ;;
        *)
            echo "Figyelem: ez a változat Linux Mint 27 / Ubuntu 26.04 alapra készült."
            read -r -p "Folytatod ennek ellenére? [i/N] " ans
            if [[ ! "$ans" =~ ^[iIyY]$ ]]; then
                echo "Telepítés megszakítva."
                exit 1
            fi
            ;;
    esac
fi

echo "== Függőségek ellenőrzése =="
missing=()
python3 -c "import PyQt6" 2>/dev/null || missing+=("python3-pyqt6")
command -v monitor-sensor >/dev/null || missing+=("iio-sensor-proxy")
command -v brightnessctl >/dev/null || missing+=("brightnessctl")
command -v pkexec >/dev/null || missing+=("pkexec")
if [ ${#missing[@]} -gt 0 ]; then
    echo "Hiányzó csomagok: ${missing[*]}"
    echo "A telepítés parancsa (láthatóan, ebben a terminálban fut):"
    echo "  sudo apt-get install -y ${missing[*]}"
    echo "A telepítő nem futtat előtte csendes apt-get update/upgrade parancsot."
    echo "Ha a csomag nem található, előbb frissítsd a csomaglistákat a"
    echo "Mint Frissítéskezelőben, majd futtasd újra a telepítőt."
    read -r -p "Telepítsem most a hiányzó csomagokat? [i/N] " ans
    if [[ "$ans" =~ ^[iIyY]$ ]]; then
        sudo apt-get install -y "${missing[@]}"
    else
        echo "Telepítés megszakítva."
        exit 1
    fi
else
    echo "Minden kötelező függőség megvan."
fi

echo "== Opcionális függőség (biometria / IR kamera-előnézet) =="
if python3 -c "import cv2" 2>/dev/null; then
    echo "OpenCV (python3-opencv) elérhető."
else
    echo "Az OpenCV nincs telepítve. A program nélküle is működik, csak az"
    echo "IR kamera élő előnézete nem lesz elérhető arcrögzítéskor."
    echo "A Howdy telepítése (a programból, közösségi PPA-val) ezt is hozza."
    read -r -p "Telepítsem most a python3-opencv csomagot? [i/N] " ans
    if [[ "$ans" =~ ^[iIyY]$ ]]; then
        sudo apt-get install -y python3-opencv
    else
        echo "Rendben, OpenCV nélkül folytatjuk."
    fi
fi

echo "== Fájlok másolása =="
mkdir -p "$BIN_DIR" "$DATA_DIR" "$UNIT_DIR" "$APP_DIR"
cp hp-control-mint.py "$BIN_DIR/"
cp biometrics_mint.py bios_battery_mint.py als_brightness_mint.py "$DATA_DIR/"
chmod +x "$BIN_DIR/hp-control-mint.py" "$DATA_DIR/als_brightness_mint.py"

echo "== systemd user egység (automatikus fényerő) =="
cp "systemd/$ALS_UNIT" "$UNIT_DIR/"
systemctl --user daemon-reload
# Szándékosan NEM kapcsoljuk be: a Cinnamon 6.8 natív automatikus
# fényerejével ütközhet. A programban, az "Automata" gombbal indítható.
echo "Az automatikus fényerő szolgáltatása nincs bekapcsolva (alapállapot: ki)."
echo "Figyelem: a Cinnamon 6.8 natív automatikus fényerejével ütközhet,"
echo "egyszerre csak az egyiket használd."

echo "== Asztali ikon =="
printf "[Desktop Entry]\nName=HP Control Center (Mint)\nComment=HP EliteBook vezérlőközpont Linux Mint alá\nExec=%s/.local/bin/hp-control-mint.py\nIcon=preferences-system-power\nTerminal=false\nType=Application\nCategories=System;Settings;\n" "$HOME" > "$APP_DIR/hp-control-center-mint.desktop"

echo
echo "Telepítés kész! Indítás: hp-control-mint.py vagy az alkalmazásmenüből"
echo "(HP Control Center (Mint))."
echo "Opcionális: a Howdy arcfelismerés a program Biometria oldaláról"
echo "telepíthető, közösségi PPA-val, kifejezett jóváhagyás után."

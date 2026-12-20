#!/usr/bin/env bash
# HP Control Center (Mint) telepítő — Linux Mint 27 / Cinnamon alá,
# felhasználói szinten. A Fedora-változattól elkülönített nevekkel és
# útvonalakkal telepít, hogy a két változat ne ütközzön.
# A telepítő nem indít csendes rendszerfrissítést: hiányzó függőséget
# csak kifejezett jóváhagyás után, látható módon telepít.
set -euo pipefail
DRY_RUN="${HP_CONTROL_INSTALL_DRY_RUN:-0}"
cd "$(dirname "$0")"

if [ -z "${HOME:-}" ] || [ "$HOME" = "/" ]; then
    echo "Hiba: a HOME környezeti változó nincs beállítva vagy érvénytelen." >&2
    exit 1
fi
for src in hp-control-mint.py biometrics_mint.py bios_battery_mint.py \
           als_brightness_mint.py async_tasks_mint.py pam_biometrics_mint.py \
           "systemd/hp-control-mint-als-brightness.service"; do
    if [ ! -f "$src" ]; then
        echo "Hiba: hiányzó forrásfájl: $src" >&2
        exit 1
    fi
done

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
            if [ "$DRY_RUN" = "1" ]; then
                echo "Dry-run: folytatás jóváhagyás nélkül."
                ans="i"
            else
                read -r -p "Folytatod ennek ellenére? [i/N] " ans
            fi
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
    if [ "$DRY_RUN" = "1" ]; then
        echo "Dry-run: hiányzó csomagok telepítése kihagyva."
    else
        read -r -p "Telepítsem most a hiányzó csomagokat? [i/N] " ans
        if [[ "$ans" =~ ^[iIyY]$ ]]; then
            sudo apt-get install -y "${missing[@]}"
        else
            echo "Telepítés megszakítva."
            exit 1
        fi
    fi
else
    echo "Minden kötelező függőség megvan."
fi

echo "== Opcionális rendszereszközök (csak figyelmeztetés) =="
optional_missing=()
command -v nmcli >/dev/null || optional_missing+=("nmcli (NetworkManager)")
command -v bluetoothctl >/dev/null || optional_missing+=("bluetoothctl (bluez)")
command -v wpctl >/dev/null || optional_missing+=("wpctl (wireplumber)")
command -v pactl >/dev/null || optional_missing+=("pactl (pulseaudio-utils)")
command -v busctl >/dev/null || optional_missing+=("busctl (systemd)")
command -v fwupdmgr >/dev/null || optional_missing+=("fwupdmgr (fwupd)")
command -v flatpak >/dev/null || optional_missing+=("flatpak")
command -v fprintd-list >/dev/null || optional_missing+=("fprintd-list (fprintd)")
if [ ${#optional_missing[@]} -gt 0 ]; then
    echo "Nem található opcionális eszközök: ${optional_missing[*]}"
    echo "A program települ, de az ezekhez tartozó funkciók nem működnek,"
    echo "amíg a csomagjuk nincs telepítve. A telepítő ezeket nem telepíti"
    echo "automatikusan."
else
    echo "Minden opcionális rendszereszköz megvan."
fi

echo "== Qt Wayland plugin (natív Wayland megjelenítés) =="
qt_wayland_plugin=""
for cand in \
    /usr/lib/*/qt6/plugins/platforms/libqwayland*.so \
    /usr/lib/qt6/plugins/platforms/libqwayland*.so \
    /usr/lib64/qt6/plugins/platforms/libqwayland*.so; do
    if [ -e "$cand" ]; then
        qt_wayland_plugin="$cand"
        break
    fi
done
if [ -n "$qt_wayland_plugin" ]; then
    echo "Qt Wayland plugin elérhető: $qt_wayland_plugin"
else
    echo "A Qt 6 Wayland plugin (qt6-wayland csomag) nincs telepítve."
    echo "Nélküle a program Wayland alatt XWaylanden (xcb) fut, ami"
    echo "működik, de nem natív. A telepítés parancsa, láthatóan:"
    echo "  sudo apt-get install -y qt6-wayland"
    echo "A telepítő nem futtat előtte csendes apt-get update/upgrade parancsot."
    if [ "$DRY_RUN" = "1" ]; then
        echo "Dry-run: qt6-wayland telepítése kihagyva."
    else
        read -r -p "Telepítsem most a qt6-wayland csomagot? [i/N] " ans
        if [[ "$ans" =~ ^[iIyY]$ ]]; then
            sudo apt-get install -y qt6-wayland
        else
            echo "Rendben, a program XWayland (xcb) fallbackkal indul."
        fi
    fi
fi

echo "== Opcionális függőség (biometria / IR kamera-előnézet) =="
if python3 -c "import cv2" 2>/dev/null; then
    echo "OpenCV (python3-opencv) elérhető."
else
    echo "Az OpenCV nincs telepítve. A program nélküle is működik, csak az"
    echo "IR kamera élő előnézete nem lesz elérhető arcrögzítéskor."
    echo "A Howdy telepítése (a programból, közösségi PPA-val) ezt is hozza."
    if [ "$DRY_RUN" = "1" ]; then
        echo "Dry-run: OpenCV telepítése kihagyva."
    else
        read -r -p "Telepítsem most a python3-opencv csomagot? [i/N] " ans
        if [[ "$ans" =~ ^[iIyY]$ ]]; then
            sudo apt-get install -y python3-opencv
        else
            echo "Rendben, OpenCV nélkül folytatjuk."
        fi
    fi
fi

echo "== Fájlok másolása =="
mkdir -p "$BIN_DIR" "$DATA_DIR" "$UNIT_DIR" "$APP_DIR"
cp hp-control-mint.py "$BIN_DIR/"
cp biometrics_mint.py bios_battery_mint.py als_brightness_mint.py \
   async_tasks_mint.py pam_biometrics_mint.py "$DATA_DIR/"
chmod +x "$BIN_DIR/hp-control-mint.py" "$DATA_DIR/als_brightness_mint.py"

echo "== systemd user egység (automatikus fényerő) =="
cp "systemd/$ALS_UNIT" "$UNIT_DIR/"
if [ "$DRY_RUN" = "1" ]; then
    echo "Dry-run: systemctl --user daemon-reload kihagyva."
else
    systemctl --user daemon-reload
    # Frissítéskor a már futó automatika az új kódot kapja; ez nem
    # kapcsolja be, ha eddig ki volt kapcsolva.
    if systemctl --user is-active --quiet "$ALS_UNIT"; then
        echo "A futó automatikus fényerő szolgáltatás újraindul az új kóddal."
        systemctl --user restart "$ALS_UNIT"
    fi
fi
# Szándékosan NEM kapcsoljuk be: a Cinnamon 6.8 natív automatikus
# fényerejével ütközhet. A programban, az "Automata" gombbal indítható.
echo "Az automatikus fényerő szolgáltatása nincs bekapcsolva (alapállapot: ki)."
echo "Figyelem: a Cinnamon 6.8 natív automatikus fényerejével ütközhet,"
echo "egyszerre csak az egyiket használd."

echo "== Asztali ikon =="
printf "[Desktop Entry]\nName=HP Control Center (Mint)\nComment=HP EliteBook vezérlőközpont Linux Mint alá\nExec=\"%s/.local/bin/hp-control-mint.py\"\nIcon=preferences-system-power\nTerminal=false\nType=Application\nCategories=System;Settings;\nKeywords=HP;EliteBook;akku;biometria;Howdy;\n" "$HOME" > "$APP_DIR/hp-control-center-mint.desktop"
chmod 644 "$APP_DIR/hp-control-center-mint.desktop"
if [ "$DRY_RUN" != "1" ] && command -v update-desktop-database >/dev/null; then
    update-desktop-database "$APP_DIR" >/dev/null 2>&1 || true
fi

echo
echo "Telepítés kész! Indítás: hp-control-mint.py vagy az alkalmazásmenüből"
echo "(HP Control Center (Mint))."
echo "Opcionális: a Howdy arcfelismerés a program Biometria oldaláról"
echo "telepíthető, közösségi PPA-val, kifejezett jóváhagyás után."

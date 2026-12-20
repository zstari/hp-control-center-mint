#!/usr/bin/env bash
# HP Control Center (Mint) eltávolítása (felhasználói szint).
# Csak a Mint-változat saját fájljait távolítja el; a másik változatot
# és a PAM/Howdy beállításokat nem érinti (lásd a végén a figyelmeztetést).
set -euo pipefail
DRY_RUN="${HP_CONTROL_INSTALL_DRY_RUN:-0}"

if [ -z "${HOME:-}" ] || [ "$HOME" = "/" ]; then
    echo "Hiba: a HOME környezeti változó nincs beállítva vagy érvénytelen." >&2
    exit 1
fi
if [ "$DRY_RUN" != "1" ] && pgrep -f "hp-control-mint.py" >/dev/null 2>&1; then
    echo "Figyelem: a HP Control Center (Mint) jelenleg fut."
    echo "A fájlok eltávolítása után is fut tovább a tálcán, amíg ki nem"
    echo "lépsz belőle; újratelepítéskor a régi példány jöhet elő."
fi

BIN_DIR="$HOME/.local/bin"
DATA_DIR="$HOME/.local/share/hp-control-center-mint"
UNIT_DIR="$HOME/.config/systemd/user"
APP_DIR="$HOME/.local/share/applications"
ALS_UNIT="hp-control-mint-als-brightness.service"

if [ "$DRY_RUN" != "1" ]; then
    systemctl --user stop "$ALS_UNIT" 2>/dev/null || true
    systemctl --user disable "$ALS_UNIT" 2>/dev/null || true
fi
rm -f "$BIN_DIR/hp-control-mint.py" \
      "$UNIT_DIR/$ALS_UNIT" \
      "$APP_DIR/hp-control-center-mint.desktop"
case "$DATA_DIR" in
    "$HOME"/.local/share/hp-control-center-mint) rm -rf "$DATA_DIR" ;;
    *) echo "Hiba: váratlan adatmappa: $DATA_DIR" >&2; exit 1 ;;
esac
if [ "$DRY_RUN" != "1" ]; then
    systemctl --user daemon-reload 2>/dev/null || true
    if command -v update-desktop-database >/dev/null; then
        update-desktop-database "$APP_DIR" >/dev/null 2>&1 || true
    fi
fi

echo "Eltávolítva."
echo
echo "Figyelem: a PAM-beállításokat és a Howdy-t ez a szkript nem módosítja."
echo "Ha a Biometria oldalon bekapcsoltad a biometrikus azonosítást, azt még"
echo "eltávolítás előtt kapcsold ki a programban és mentsd el, különben a"
echo "közös sorok (# HOWDY-GUI-MINT, régebbi # HP-CONTROL-MINT-BIO) bent maradnak."
echo "A biztonsági másolatok (.bak-hp-control-mint) szintén megmaradnak."

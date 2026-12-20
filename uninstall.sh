#!/usr/bin/env bash
# HP Control Center (Mint) eltávolítása (felhasználói szint).
# Csak a Mint-változat saját fájljait távolítja el; a másik változatot
# és a PAM/Howdy beállításokat nem érinti (lásd a végén a figyelmeztetést).
set -e

BIN_DIR="$HOME/.local/bin"
DATA_DIR="$HOME/.local/share/hp-control-center-mint"
UNIT_DIR="$HOME/.config/systemd/user"
APP_DIR="$HOME/.local/share/applications"
ALS_UNIT="hp-control-mint-als-brightness.service"

systemctl --user stop "$ALS_UNIT" 2>/dev/null || true
systemctl --user disable "$ALS_UNIT" 2>/dev/null || true
rm -f "$BIN_DIR/hp-control-mint.py" \
      "$UNIT_DIR/$ALS_UNIT" \
      "$APP_DIR/hp-control-center-mint.desktop"
rm -rf "$DATA_DIR"
systemctl --user daemon-reload 2>/dev/null || true

echo "Eltávolítva."
echo
echo "Figyelem: a PAM-beállításokat és a Howdy-t ez a szkript nem módosítja."
echo "Ha a Biometria oldalon bekapcsoltad a biometrikus azonosítást, azt még"
echo "eltávolítás előtt kapcsold ki a programban és mentsd el, különben a"
echo "saját sorok (# HP-CONTROL-MINT-BIO) bent maradnak a PAM-fájlokban."
echo "A biztonsági másolatok (.bak-hp-control-mint) szintén megmaradnak."

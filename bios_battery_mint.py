#!/usr/bin/env python3
"""HP BIOS Battery Health Manager access via the hp-bioscfg kernel driver.

Drop-in helper for hp-control-center-mint (Linux Mint edition). It does NOT hard-code the enum values:
newer HP BIOS versions renamed the options (e.g. "Maximize Battery Health
Management" / "Minimize Battery Health Management"), so the valid values are
always read from the firmware's own `possible_values` file.

Sysfs layout (kernel >= 6.6, CONFIG_HP_BIOSCFG):
    /sys/class/firmware-attributes/hp-bioscfg/attributes/Battery Health Manager/
        current_value    (read/write, root for write)
        possible_values  (semicolon-separated)
        type             ("enumeration")

CLI:
    ./bios_battery.py            # show current value + options (read-only)
    sudo ./bios_battery.py --set "Maximize my battery health"
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

BASE = Path(os.environ.get(
    "HP_BIOSCFG_BASE", "/sys/class/firmware-attributes/hp-bioscfg"))
ATTR_NAME = "Battery Health Manager"

# Friendly Hungarian labels keyed by a lowercase substring of the firmware
# value, so renamed BIOS options still map sensibly in the UI.
LABELS_HU = [
    ("maximize my battery health", "80% limit (akkukímélő)"),
    ("maximize battery health", "80% limit (akkukímélő)"),
    ("let hp manage", "HP adaptív kezelés"),
    ("maximize my battery duration", "100% (max. üzemidő)"),
    ("minimize battery health", "100% (max. üzemidő)"),
]


def attr_dir(name: str = ATTR_NAME) -> Path:
    return BASE / "attributes" / name


def available(name: str = ATTR_NAME) -> bool:
    return (attr_dir(name) / "current_value").exists()


def list_attributes() -> list[str]:
    """All firmware attribute names the driver exposes."""
    root = BASE / "attributes"
    try:
        return sorted(
            child.name
            for child in root.iterdir()
            if (child / "current_value").exists()
        )
    except OSError:
        return []


def find_attribute(*candidates: str) -> str | None:
    """Resolve a BIOS attribute by exact or normalised-name match.

    HP firmware revisions vary capitalisation/punctuation in attribute
    names (e.g. "Backlit keyboard timeout" vs "Backlit Keyboard
    Timeout"); an exact-name-only lookup would silently hide the
    control.  Candidates are tried in order, first exact, then by
    alphanumeric-normalised equality.
    """
    names = list_attributes()
    for candidate in candidates:
        if candidate in names:
            return candidate
    def norm(text: str) -> str:
        return "".join(ch for ch in text.lower() if ch.isalnum())

    by_norm = {norm(name): name for name in names}
    for candidate in candidates:
        found = by_norm.get(norm(candidate))
        if found:
            return found
    return None


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace").strip()


def possible_values(name: str = ATTR_NAME) -> list[str]:
    raw = _read(attr_dir(name) / "possible_values")
    return [v.strip() for v in raw.split(";") if v.strip()]


def current_value(name: str = ATTR_NAME) -> str:
    return _read(attr_dir(name) / "current_value")


def label_hu(value: str) -> str:
    low = value.lower()
    for needle, label in LABELS_HU:
        if needle in low:
            return label
    return value


def pending_reboot() -> bool:
    p = BASE / "attributes" / "pending_reboot"
    try:
        return p.exists() and _read(p) not in ("", "0")
    except OSError:
        return False


def _auth_password_file() -> Path | None:
    auth = BASE / "authentication"
    if not auth.is_dir():
        return None
    candidates = []
    for child in sorted(auth.iterdir()):
        pw = child / "current_password"
        if pw.exists():
            candidates.append(pw)
    if not candidates:
        return None
    # Prefer the admin/setup password slot over e.g. a user password
    # slot when the firmware exposes several.
    for pw in candidates:
        if "admin" in pw.parent.name.lower() or "setup" in pw.parent.name.lower():
            return pw
    return candidates[0]


def _password_is_set(pw_file: Path) -> bool:
    is_set = pw_file.parent / "is_set"
    try:
        return is_set.exists() and _read(is_set) == "1"
    except OSError:
        return False


def set_value(value: str, name: str = ATTR_NAME) -> None:
    """Write a new Battery Health Manager value. Requires root.

    Raises ValueError for a value the firmware does not offer, and OSError
    if the sysfs write itself fails (e.g. BIOS admin password mismatch).
    """
    options = possible_values(name)
    if value not in options:
        raise ValueError(f"Érvénytelen érték: {value!r}. Lehetséges: {options}")
    if os.geteuid() != 0:
        raise PermissionError("A BIOS-beállítás írásához root jog kell (pkexec/sudo).")

    target = attr_dir(name) / "current_value"
    pw_file = _auth_password_file()
    password_written = False
    try:
        if pw_file is not None and _password_is_set(pw_file):
            try:
                pw = getpass.getpass("BIOS Setup jelszó: ")
            except (EOFError, OSError) as exc:
                # pkexec/GUI launch has no tty to prompt on; fail with a
                # clear message instead of a traceback.
                raise PermissionError(
                    "BIOS Setup jelszó van beállítva, de itt nem kérhető "
                    "be (nincs terminál). Futtasd terminálból: "
                    "sudo python3 bios_battery_mint.py --set <érték>"
                ) from exc
            pw_file.write_text(pw, encoding="utf-8")
            password_written = True
        try:
            target.write_text(value, encoding="utf-8")
        except OSError:
            # Some HP firmware insists on a non-empty current_password even
            # when no Setup password is set; retry once with a placeholder.
            if pw_file is None or password_written:
                raise
            pw_file.write_text("none", encoding="utf-8")
            password_written = True
            target.write_text(value, encoding="utf-8")
    finally:
        if pw_file is not None and password_written:
            try:
                pw_file.write_text("", encoding="utf-8")
            except OSError:
                pass


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--attr", metavar="NAME", default=ATTR_NAME,
                    help="BIOS attribútum neve (alapértelmezett: Battery Health Manager)")
    ap.add_argument("--set", metavar="VALUE",
                    help="új érték (pontosan úgy, ahogy a possible_values mutatja)")
    args = ap.parse_args()

    if not available(args.attr):
        print(f"Nem található: {attr_dir(args.attr)}\n"
              "Ellenőrizd: lsmod | grep hp_bioscfg; "
              "ls /sys/class/firmware-attributes/", file=sys.stderr)
        return 1

    if args.set is not None:
        try:
            set_value(args.set, args.attr)
        except (ValueError, PermissionError, OSError) as exc:
            print(f"Hiba: {exc}", file=sys.stderr)
            return 1
        print(f"Beállítva: {current_value(args.attr)} ({label_hu(current_value(args.attr))})")
        if pending_reboot():
            print("Figyelem: a változás újraindítás után lép életbe.")
        return 0

    cur = current_value(args.attr)
    print(f"Jelenlegi: {cur}  [{label_hu(cur)}]")
    print("Lehetséges értékek:")
    for opt in possible_values(args.attr):
        mark = "*" if opt == cur else " "
        print(f" {mark} {opt}  [{label_hu(opt)}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

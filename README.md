# HP Control Center — Linux Mint edition

A PyQt6 control center for HP EliteBook laptops on **Linux Mint 27 /
Cinnamon** (Ubuntu 26.04 base). Tested on the HP EliteBook 850 G8.
The user interface is in Hungarian.

**[Magyar leírás / Hungarian README](README.hu.md)**

This is a separate edition with its own program name and install paths
(`hp-control-mint.py`, `~/.local/share/hp-control-center-mint`), so it
does not collide with the other edition of the program.

## Features

* **Overview:** System status, CPU and battery data, live performance and
  temperature graph, quick hardware toggles (Wi-Fi, Bluetooth, microphone),
  audio output switcher, screen brightness slider and automatic brightness
  (ALS sensor, via `brightnessctl`).
* **Battery & Performance:** Battery status (charge, health, cycles),
  performance profiles, and **BIOS charge limit** (Battery Health Manager:
  80% battery saver / HP adaptive / 100%) via the `hp_bioscfg` kernel
  driver — no need to reboot into BIOS setup.
* **Hardware & Sensors:** Device and BIOS information (the operating
  system name is read from `/etc/os-release`), live sensors and network
  status, plus BIOS settings: **keyboard backlight timeout**,
  **automatic keyboard backlight** and **Fast Charge**.
* **Biometrics (Howdy IR & fprintd):**
  * Automatic hardware detection (IR camera, fingerprint reader, TPM 2.0).
  * Live mirrored IR camera preview when enrolling a new face profile
    (needs OpenCV, optional).
  * Face profile management and `certainty` threshold adjustment.
  * PAM selector: login (LightDM, `/etc/pam.d/lightdm`), lock screen
    (Cinnamon, `/etc/pam.d/cinnamon-screensaver`) and `sudo`.
    Only this program's own marked lines are added or removed, in
    `sufficient` mode, so password login always remains as a fallback.
    PAM files are backed up before modification
    (`.bak-hp-control-mint` suffix). `/etc/pam.d/login` is never touched.
* **Updates:** Check for HP BIOS/firmware (fwupd), Linux Mint / APT and
  Flatpak updates. Installing anything happens only on an explicit click,
  in a visible terminal window, with confirmation prompts. The Mint
  Update Manager can also be opened from here.
* **Single instance:** Launching it again brings the running window to
  front instead of duplicating.
* **Tray mode:** Closing minimizes to the system tray with low resource
  usage.

### Known limitations of this edition

* **Automatic brightness is off by default.** The installer does not
  enable it, because it can conflict with Cinnamon 6.8's native automatic
  brightness. Use only one of the two; enable this program's version with
  the "Automata" button on the Overview page if you prefer it.
* **Sunlight contrast (ICC profiles) is disabled** in this edition:
  Cinnamon has no safe, uniform interface for it, so instead of a broken
  control the Overview page explains this. Automatic brightness is
  unaffected.

## Installation (Linux Mint 27)

    bash install.sh

The installer checks dependencies (`python3-pyqt6`, `iio-sensor-proxy`,
`brightnessctl`, `pkexec`), asks before installing any that are missing
with APT, and never runs a silent system update. OpenCV
(`python3-opencv`) is optional, for the IR camera preview. It then
installs at user level (no root for the program files):

* program: `~/.local/bin/hp-control-mint.py`
* helper modules: `~/.local/share/hp-control-center-mint/`
  (`biometrics_mint.py`, `bios_battery_mint.py`, `als_brightness_mint.py`)
* systemd user unit: `hp-control-mint-als-brightness.service`
  (copied, **not** enabled)
* desktop entry: `hp-control-center-mint.desktop`

If a package cannot be found, refresh the package lists in the Mint
Update Manager first, then run the installer again.

### Howdy (face recognition) — community PPA warning

Howdy is not in the official Linux Mint 27 / Ubuntu 26.04 repositories.
The Biometrics page can install it from a **community PPA**
(`ppa:ubuntuhandbook1/howdy`) — this is **not an official source**, so
only add it if you trust its maintainer. Installation happens only after
an explicit confirmation, in a visible terminal, and installs:
`howdy python3-numpy python3-opencv python3-dlib libpam-python
dlib-models libinireader0`. Adding the PPA is followed by a visible
`apt-get update`. The PAM settings are not changed by this step; use the
PAM selector afterwards if you want face login.

### PAM safety

Changing PAM (authentication) settings is risky: a mistake can lock you
out of graphical login. This program only adds/removes its own marked
lines (`# HP-CONTROL-MINT-BIO`) in `sufficient` mode, keeps password
fallback, and backs up each changed file with a `.bak-hp-control-mint`
suffix. Keep a second way in (for example a TTY login) until you have
tested that login, lock screen and `sudo` all still work.

## Uninstall

Before uninstalling, if you enabled biometric authentication on the
Biometrics page, switch it off there and save, so the program's PAM lines
are removed. Then:

    bash uninstall.sh

This stops and disables the automatic-brightness user service and
removes the program, helper modules, service unit and desktop entry of
this edition only. It does not remove Howdy, the community PPA, the PAM
backups (`.bak-hp-control-mint`), or any packages.

### BIOS settings from Linux

Charge limit, keyboard backlight timeout, automatic backlight and Fast
Charge are set through the `hp_bioscfg` kernel driver
(`/sys/class/firmware-attributes/hp-bioscfg/`), without entering BIOS
setup. The `bios_battery_mint.py` module is generic:
`python3 bios_battery_mint.py --attr "Fast Charge" --set Disable`
Behaviour changes typically take effect after the next reboot.

## Legal notice

This is an independent community project. It is not affiliated with HP
Inc., is not an HP product, and is neither supported nor endorsed by HP.
"HP" and "EliteBook" are trademarks of HP Inc.; the names are used
solely to indicate compatibility.

The software is provided "as is", without warranty of any kind, under
the terms of the [MIT License](LICENSE). The author is not liable for
any damage, data loss or device malfunction arising from the use of this
software.

This program can modify BIOS settings (e.g. charge limit, Fast Charge,
keyboard backlight) and authentication settings (PAM/Howdy). Use at your
own risk. Incorrect BIOS or PAM changes may prevent the system from
booting or logging in; PAM files are backed up before modification
(`.bak-hp-control-mint` suffix).

## License

MIT License — see the [LICENSE](LICENSE) file.

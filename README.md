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
  audio output switcher (playing streams move too), screen brightness slider and automatic brightness
  (ALS sensor, via `brightnessctl`).
* **Battery & Performance:** Battery status (charge, health, cycles),
  performance profiles, and **BIOS charge limit** (Battery Health Manager:
  80% battery saver / HP adaptive / 100%) via the `hp_bioscfg` kernel
  driver — no need to reboot into BIOS setup.
* **Hardware & Sensors:** Device and BIOS information (the operating
  system name is read from `/etc/os-release`), live sensors (including fan RPM when exposed) and network
  status, plus BIOS settings: **keyboard backlight timeout**,
  **automatic keyboard backlight** and **Fast Charge**.
* **Biometrics (Howdy IR & fprintd):**
  * Automatic hardware detection (IR camera, fingerprint reader, TPM 2.0).
  * Live mirrored IR camera preview when enrolling a new face profile
    (needs OpenCV, optional).
  * Face profile management and `certainty` threshold adjustment.
  * PAM selector: login (LightDM, `/etc/pam.d/lightdm`), lock screen
    (Cinnamon, `/etc/pam.d/cinnamon`; if a `cinnamon-screensaver` file
    also exists it is managed too) and `sudo`.
    It also detects the Howdy package's global `/etc/pam.d/common-auth`
    line, warns that face authentication may work for `sudo` until Save,
    defaults migration to login + lock screen, and migrates the global
    line to scoped targets on save. HP Control Center Mint and Howdy GUI
    Mint share the `# HOWDY-GUI-MINT` marker (legacy
    `# HP-CONTROL-MINT-BIO` lines are recognised too), so they do not
    duplicate each other's settings. Lines use `sufficient` mode and are
    inserted immediately before the `common-auth` include, so earlier
    guard lines (e.g. `pam_nologin`) still run first,
    password fallback and manual lines are preserved, writes are backed
    up (`.bak-hp-control-mint`), atomic, verified and rolled back on
    failure. A missing selected target changes nothing.
    `/etc/pam.d/login` is never touched. A Howdy package update or
    `pam-auth-update` may restore the global line; save again here after
    such an update.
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
with APT, and never runs a silent system update. Optional system tools
(`nmcli`, `bluetoothctl`, `wpctl`, `pactl`, `busctl`, `fwupdmgr`,
`flatpak`, `fprintd-list`) are only warned about, never auto-installed;
the matching feature stays unavailable until its package is present.
Re-running the installer upgrades in place and restarts the automatic
brightness service only if it was already running; it never enables it. It also checks for the
Qt 6 Wayland platform plugin (`qt6-wayland`) and offers to install it
the same way; without it the program still runs on Wayland via XWayland
(`xcb`) instead of printing a `qt.qpa.plugin` warning, and X11 sessions
are unaffected. OpenCV (`python3-opencv`) is optional, for the IR camera
preview (opened explicitly through the V4L2 backend). It then
installs at user level (no root for the program files):

* program: `~/.local/bin/hp-control-mint.py`
* helper modules: `~/.local/share/hp-control-center-mint/`
  (`biometrics_mint.py`, `bios_battery_mint.py`, `als_brightness_mint.py`,
  `async_tasks_mint.py`, `pam_biometrics_mint.py`)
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
`apt-get update`. The IR camera `device_path` is set in
`/etc/howdy/config.ini`; an existing `certainty` value is not overwritten. The Howdy package may add a global PAM line to
`common-auth`; restart this program afterwards and use the PAM selector
to scope face authentication to the targets you want.

### PAM safety

Changing PAM (authentication) settings is risky: a mistake can lock you
out of graphical login. This program manages scoped lines with the
`# HOWDY-GUI-MINT` marker shared with Howdy GUI Mint (legacy
`# HP-CONTROL-MINT-BIO` lines are recognised too), in `sufficient` mode,
preserving password fallback and manual lines. A global `common-auth`
Howdy line is migrated only on explicit save/approval. Each changed file
is backed up with a `.bak-hp-control-mint` suffix without overwriting the
earliest backup; writes are atomic and verified. Keep a second way in
(for example a TTY login) until you have tested that login, lock screen
and `sudo` all still work.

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

## Legal notice and disclaimer

This is an independent, unofficial community project. It is not
affiliated with, sponsored by, supported by or endorsed by HP Inc., the
Linux Mint project, Canonical/Ubuntu, the Howdy project, or any other
hardware, software or trademark owner mentioned in this repository. It
is not an HP product and is not an official Linux Mint or Howdy
component.

"HP", "EliteBook", "Linux Mint", "Cinnamon", "Ubuntu", "Howdy" and any
other product or company names mentioned here are trademarks or
registered trademarks of their respective owners. They are used only to
identify the hardware and software this project is intended to work
with; no ownership or endorsement is claimed or implied.

The software is provided "as is" and "as available", without warranty
of any kind, express or implied, under the terms of the
[MIT License](LICENSE). To the maximum extent permitted by applicable
law, the author and contributors are not liable for any claim, damage,
data loss, device malfunction, loss of access, or other liability
arising from the use of, or inability to use, this software. Support,
maintenance, updates and compatibility with any particular device,
firmware or operating-system version are not guaranteed.

Use this software entirely at your own risk. It can change BIOS and
firmware-related settings (for example charge limit, Fast Charge and
keyboard backlight), performance and power settings, system settings,
and authentication settings (PAM, Howdy and biometric sign-in). Such
changes can affect battery charging and wear, heat, performance,
hardware behaviour, data integrity, boot behaviour and your ability to
sign in. Before making changes, create a current backup and, where
available, a Timeshift snapshot; keep your password and another working
sign-in method available, and test login, lock screen and `sudo`
before relying on biometric authentication. PAM files changed by this
program are backed up first (`.bak-hp-control-mint` suffix), but a
backup is not a substitute for a full system backup or recovery plan.

Third-party software, packages, repositories and PPAs that this program
can invoke or help install (including Howdy and the community PPA named
above) are provided by their respective maintainers under their own
licenses and terms. Review and accept those terms, and assess the
trustworthiness and security of those sources, before installing or
using them.

## License

MIT License — see the [LICENSE](LICENSE) file.

# HP Control Center — Linux Mint változat

PyQt6 vezérlőközpont HP EliteBook laptopokhoz **Linux Mint 27 /
Cinnamon** rendszerre (Ubuntu 26.04 alap). Tesztelve: HP EliteBook 850
G8. A felület magyar nyelvű.

**[English README](README.md)**

Ez külön változat, saját programnévvel és telepítési útvonalakkal
(`hp-control-mint.py`, `~/.local/share/hp-control-center-mint`), így nem
ütközik a program másik változatával.

## Főbb funkciók

* **Áttekintés:** Rendszerállapot, CPU- és akkumulátor-adatok, élő
  teljesítmény- és hőmérsékletgrafikon, gyors hardverkapcsolók (Wi-Fi,
  Bluetooth, mikrofon), hangkimenet-váltó, fényerő-csúszka és
  automatikus fényerő (ALS fényérzékelő, `brightnessctl` úton).
* **Akku és Teljesítmény:** Akkuállapot (töltöttség, egészség,
  ciklusok), teljesítményprofilok, BIOS töltéskorlát (Battery Health
  Manager: 80% kímélő / HP adaptív / 100%) a `hp_bioscfg` driveren át,
  BIOS-ba lépés nélkül.
* **Hardver és Szenzorok:** Eszköz- és BIOS-adatok (az operációs
  rendszer neve az `/etc/os-release` fájlból jön), élő szenzorok és
  hálózat, valamint BIOS-beállítások: billentyűzet-világítás időzítése,
  automatikus billentyűzet-világítás és Fast Charge gyorstöltés.
* **Biometria (Howdy IR & fprintd):**
  * Automatikus hardverdetektálás (IR kamera, ujjlenyomat-olvasó,
    TPM 2.0).
  * Élő, tükrözött IR kamera-előnézet új arcprofil rögzítésekor
    (OpenCV kell hozzá, opcionális).
  * Arcprofilok kezelése és `certainty` küszöb állítása.
  * PAM-választó: bejelentkezés (LightDM, `/etc/pam.d/lightdm`),
    záróképernyő (Cinnamon, `/etc/pam.d/cinnamon-screensaver`) és
    `sudo`. Csak a program saját, jelölt sorai kerülnek be vagy ki,
    `sufficient` módban, így a jelszavas belépés mindig megmarad
    tartaléknak. Módosítás előtt biztonsági másolat készül
    (`.bak-hp-control-mint` kiterjesztéssel). A `/etc/pam.d/login`
    fájlt a program nem érinti.
* **Frissítések:** HP BIOS/firmware (fwupd), Linux Mint / APT és
  Flatpak frissítések ellenőrzése. Telepítés csak kifejezett
  kattintásra történik, látható terminálablakban, megerősítő
  kérdésekkel. Innen a Mint Frissítéskezelő is megnyitható.
* **Egy-példány korlátozás:** második indításkor nem duplikálódik, a
  futó példány ablakát hozza elő.
* **Tálca mód:** bezáráskor a tálcára minimalizálódik, alacsony
  erőforrás-használattal.

### Ennek a változatnak az ismert korlátai

* **Az automatikus fényerő alapból ki van kapcsolva.** A telepítő nem
  kapcsolja be, mert ütközhet a Cinnamon 6.8 natív automatikus
  fényerejével. Egyszerre csak az egyiket használd; ennek a programnak
  a változatát az Áttekintés oldal „Automata" gombjával kapcsolhatod
  be, ha azt szeretnéd használni.
* **A napfény-kontraszt (ICC profilok) ebben a változatban le van
  tiltva:** Cinnamon alatt nincs hozzá biztonságos, egységes felület,
  ezért törött vezérlő helyett az Áttekintés oldal elmagyarázza ezt.
  Az automatikus fényerőt ez nem érinti.

## Telepítés (Linux Mint 27)

    bash install.sh

A telepítő ellenőrzi a függőségeket (`python3-pyqt6`,
`iio-sensor-proxy`, `brightnessctl`, `pkexec`), a hiányzókat csak
rákérdezés után telepíti APT-tal, és nem indít csendes
rendszerfrissítést. Az OpenCV (`python3-opencv`) opcionális, az IR
kamera-előnézethez kell. Ezután felhasználói szinten telepít (a
programfájlokhoz nem kell root):

* program: `~/.local/bin/hp-control-mint.py`
* segédmodulok: `~/.local/share/hp-control-center-mint/`
  (`biometrics_mint.py`, `bios_battery_mint.py`,
  `als_brightness_mint.py`)
* systemd user egység: `hp-control-mint-als-brightness.service`
  (bemásolva, **nincs** bekapcsolva)
* asztali ikon: `hp-control-center-mint.desktop`

Ha egy csomag nem található, előbb frissítsd a csomaglistákat a Mint
Frissítéskezelőben, majd futtasd újra a telepítőt.

### Howdy (arcfelismerés) — közösségi PPA figyelmeztetés

A Howdy nem része a hivatalos Linux Mint 27 / Ubuntu 26.04
tárolóknak. A Biometria oldal egy **közösségi PPA**-ból
(`ppa:ubuntuhandbook1/howdy`) tudja telepíteni — ez **nem hivatalos
forrás**, csak akkor add hozzá, ha megbízol a fenntartójában. A
telepítés csak kifejezett jóváhagyás után, látható terminálban fut, és
ezeket telepíti: `howdy python3-numpy python3-opencv python3-dlib
libpam-python dlib-models libinireader0`. A PPA hozzáadását látható
`apt-get update` követi. Ez a lépés a PAM-beállításokat nem módosítja;
arcbelépéshez utána használd a PAM-választót.

### PAM-biztonság

A PAM (hitelesítési) beállítások módosítása kockázatos: egy hiba
kizárhat a grafikus bejelentkezésből. Ez a program csak a saját,
jelölt sorait (`# HP-CONTROL-MINT-BIO`) adja hozzá vagy veszi ki,
`sufficient` módban, a jelszavas tartalék megőrzésével, és minden
módosított fájlról biztonsági másolatot készít
(`.bak-hp-control-mint` kiterjesztéssel). Tarts meg egy második
belépési utat (például TTY-bejelentkezést), amíg ki nem próbáltad,
hogy a bejelentkezés, a záróképernyő és a `sudo` is működik.

## Eltávolítás

Eltávolítás előtt, ha a Biometria oldalon bekapcsoltad a biometrikus
azonosítást, kapcsold ki ott és mentsd el, hogy a program PAM-sorai
kikerüljenek. Ezután:

    bash uninstall.sh

Ez leállítja és letiltja az automatikus fényerő user szolgáltatását,
és csak ennek a változatnak a programját, segédmoduljait,
szolgáltatását és asztali ikonját távolítja el. A Howdy-t, a közösségi
PPA-t, a PAM biztonsági másolatokat (`.bak-hp-control-mint`) és a
csomagokat nem távolítja el.

### BIOS-beállítások Linuxról

A töltéskorlát, billentyűzet-világítás időzítés, automatikus világítás
és Fast Charge a `hp_bioscfg` kernel driveren át állítható
(`/sys/class/firmware-attributes/hp-bioscfg/`), BIOS-ba lépés nélkül.
A `bios_battery_mint.py` modul általános:
`python3 bios_battery_mint.py --attr "Fast Charge" --set Disable`
A viselkedés változása jellemzően a következő újraindítás után lép
életbe.

## Jogi nyilatkozat

Ez egy független, közösségi projekt. Nem áll kapcsolatban a HP Inc.
vállalattal, nem a HP terméke, és a HP nem támogatja és nem hagyta
jóvá. A „HP" és az „EliteBook" a HP Inc. védjegyei; a nevek
kizárólag a kompatibilitás jelzésére szolgálnak.

A szoftver „ahogy van" („as is") alapon érhető el, mindenféle
kifejezett vagy hallgatólagos garancia nélkül, a [MIT licenc](LICENSE)
feltételei szerint. A szerző nem vállal felelősséget a szoftver
használatából eredő károkért, adatvesztésért vagy a készülék
meghibásodásáért.

A program BIOS-beállításokat (például töltéskorlát, Fast Charge,
billentyűzet-világítás) és hitelesítési beállításokat (PAM/Howdy)
módosíthat. Ezeket mindenki saját felelősségére használja. A BIOS- és
PAM-módosítások helytelen használata a rendszer indulását vagy a
bejelentkezést is akadályozhatja; a program a PAM-fájlokról módosítás
előtt biztonsági másolatot készít (`.bak-hp-control-mint`
kiterjesztéssel).

## Licenc

MIT License — részletek a [LICENSE](LICENSE) fájlban.

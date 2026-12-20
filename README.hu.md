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
  Bluetooth, mikrofon), hangkimenet-váltó (a szóló folyamok is átmozognak), fényerő-csúszka és
  automatikus fényerő (ALS fényérzékelő, `brightnessctl` úton).
* **Akku és Teljesítmény:** Akkuállapot (töltöttség, egészség,
  ciklusok), teljesítményprofilok, BIOS töltéskorlát (Battery Health
  Manager: 80% kímélő / HP adaptív / 100%) a `hp_bioscfg` driveren át,
  BIOS-ba lépés nélkül.
* **Hardver és Szenzorok:** Eszköz- és BIOS-adatok (az operációs
  rendszer neve az `/etc/os-release` fájlból jön), élő szenzorok (ventilátor-fordulatszám is, ha elérhető) és
  hálózat, valamint BIOS-beállítások: billentyűzet-világítás időzítése,
  automatikus billentyűzet-világítás és Fast Charge gyorstöltés.
* **Biometria (Howdy IR & fprintd):**
  * Automatikus hardverdetektálás (IR kamera, ujjlenyomat-olvasó,
    TPM 2.0).
  * Élő, tükrözött IR kamera-előnézet új arcprofil rögzítésekor
    (OpenCV kell hozzá, opcionális).
  * Arcprofilok kezelése és `certainty` küszöb állítása.
  * PAM-választó: bejelentkezés (LightDM, `/etc/pam.d/lightdm`),
    záróképernyő (Cinnamon, `/etc/pam.d/cinnamon`; ha
    `cinnamon-screensaver` fájl is létezik, azt is kezeli) és `sudo`. A program felismeri a Howdy csomag globális
    `/etc/pam.d/common-auth` sorát is: ilyenkor figyelmeztet, hogy
    mentésig az arcfelismerés `sudo`-hoz is működhet, alapból a
    bejelentkezést és záróképernyőt ajánlja, mentéskor pedig a globális
    sort célzott sorokra migrálja. A HP Control Center Mint és a Howdy
    GUI Mint ugyanazt a `# HOWDY-GUI-MINT` jelölést használja (a régebbi
    `# HP-CONTROL-MINT-BIO` sort is felismeri), ezért nem duplikálják
    egymás beállításait. A sorok `sufficient` módban, közvetlenül a
    `common-auth` include elé kerülnek be (így a korábbi őrsorok, pl.
    `pam_nologin`, előbb futnak), a
    jelszavas belépés tartalékként megmarad, módosítás előtt
    `.bak-hp-control-mint` biztonsági mentés készül, az írás atomi,
    visszaellenőrzött és hiba esetén visszaáll. Hiányzó kiválasztott
    célfájl esetén semmi nem módosul. A `/etc/pam.d/login` fájlt a
    program nem érinti. Howdy-csomagfrissítés vagy `pam-auth-update`
    később visszaállíthatja a globális sort; ilyenkor a Biometria
    oldalon újra menteni kell.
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
rendszerfrissítést. Az opcionális rendszereszközökre (`nmcli`,
`bluetoothctl`, `wpctl`, `pactl`, `busctl`, `fwupdmgr`, `flatpak`,
`fprintd-list`) csak figyelmeztet, nem telepíti őket automatikusan; a
hozzájuk tartozó funkció a csomag telepítéséig nem működik. A telepítő
újrafuttatása helyben frissít, és az automatikus fényerő szolgáltatást
csak akkor indítja újra, ha már futott; bekapcsolni sosem kapcsolja be. A Qt 6 Wayland platform plugint (`qt6-wayland`)
is ellenőrzi, és ugyanígy felajánlja a telepítését; nélküle a program
Wayland alatt XWaylanden (`xcb`) fut a `qt.qpa.plugin` figyelmeztetés
helyett, X11 munkamenetben pedig semmi nem változik. Az OpenCV
(`python3-opencv`) opcionális, az IR kamera-előnézethez kell (a kamera
kifejezetten V4L2 backenddel nyílik). Ezután felhasználói szinten
telepít (a
programfájlokhoz nem kell root):

* program: `~/.local/bin/hp-control-mint.py`
* segédmodulok: `~/.local/share/hp-control-center-mint/`
  (`biometrics_mint.py`, `bios_battery_mint.py`,
  `als_brightness_mint.py`, `async_tasks_mint.py`,
  `pam_biometrics_mint.py`)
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
`apt-get update` követi. Az IR kamera `device_path` értéke bekerül az
`/etc/howdy/config.ini` fájlba; a meglévő `certainty` értéket nem írja
felül. A Howdy csomagja globális PAM-sort tehet a
`common-auth` fájlba; telepítés után indítsd újra a programot, és a
PAM-választóval állítsd célzottra az arcfelismerést.

### PAM-biztonság

A PAM (hitelesítési) beállítások módosítása kockázatos: egy hiba
kizárhat a grafikus bejelentkezésből. Ez a program a Howdy GUI Minttel
közös `# HOWDY-GUI-MINT` jelölésű célzott sorokat kezeli (a régebbi
`# HP-CONTROL-MINT-BIO` sorokat is felismeri), `sufficient` módban, a
jelszavas tartalék és a kézi sorok megőrzésével. Globális
`common-auth` Howdy-sort csak kifejezett mentéssel és jóváhagyással
migrál célzott célokra. Minden módosított fájlról biztonsági másolat
készül (`.bak-hp-control-mint` kiterjesztéssel, a legkorábbi mentés
felülírása nélkül), az írás atomi és visszaellenőrzött. Tarts meg egy
második belépési utat (például TTY-bejelentkezést), amíg ki nem
próbáltad, hogy a bejelentkezés, a záróképernyő és a `sudo` is működik.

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

## Jogi nyilatkozat és felelősségkizárás

Ez egy független, nem hivatalos közösségi projekt. Nem áll kapcsolatban
a HP Inc. vállalattal, a Linux Mint projekttel, a Canonical/Ubuntu
projektjével, a Howdy projekttel vagy az ebben a repóban említett bármely
más hardver-, szoftver- vagy védjegytulajdonossal; egyikük sem támogatja
vagy hagyta jóvá. Nem HP-termék, és nem hivatalos Linux Mint- vagy
Howdy-összetevő.

A „HP", „EliteBook", „Linux Mint", „Cinnamon", „Ubuntu", „Howdy" és az
itt említett minden más termék- vagy cégnév a megfelelő tulajdonos
védjegye vagy bejegyzett védjegye. A nevek kizárólag annak jelzésére
szolgálnak, hogy a projekt milyen hardverrel és szoftverrel használható;
ez nem jelent tulajdoni igényt, kapcsolatot vagy jóváhagyást.

A szoftver „ahogy van" („as is") és „ahogy elérhető" („as available")
alapon érhető el, mindenféle kifejezett vagy hallgatólagos garancia
nélkül, a [MIT licenc](LICENSE) feltételei szerint. Az alkalmazandó jog
által megengedett legnagyobb mértékben a szerző és a közreműködők nem
vállalnak felelősséget a szoftver használatából vagy használhatatlanságából
eredő igényekért, károkért, adatvesztésért, készülék-meghibásodásért,
hozzáférés elvesztéséért vagy egyéb felelősségért. A támogatás,
karbantartás, frissítések, valamint az egyes készülékekkel,
firmware-verziókkal és operációsrendszer-verziókkal való kompatibilitás
nem garantált.

A szoftvert mindenki kizárólag saját felelősségére használja. A program
BIOS- és firmware-hez kapcsolódó beállításokat (például töltéskorlátot,
Fast Charge gyorstöltést és billentyűzet-világítást), teljesítmény- és
energiagazdálkodási beállításokat, rendszerbeállításokat, valamint
hitelesítési beállításokat (PAM, Howdy és biometrikus bejelentkezés)
módosíthat. Ezek a változtatások hatással lehetnek az akkumulátor
töltésére és kopására, a hőtermelésre, a teljesítményre, a hardver
működésére, az adatok épségére, a rendszer indulására és a
bejelentkezési lehetőségre. Módosítás előtt készíts naprakész mentést
és, ahol elérhető, Timeshift-pillanatképet; tartsd kéznél a jelszavadat
és egy másik működő bejelentkezési módot, és a biometrikus azonosításra
való támaszkodás előtt próbáld ki a bejelentkezést, a záróképernyőt és
a `sudo` parancsot. A program az általa módosított PAM-fájlokról előbb
biztonsági másolatot készít (`.bak-hp-control-mint` kiterjesztéssel), de
ez nem helyettesíti a teljes rendszermentést és a helyreállítási tervet.

A program által meghívható vagy telepítésre felajánlott harmadik féltől
származó szoftverek, csomagok, tárolók és PPA-k (beleértve a Howdyt és a
fent megnevezett közösségi PPA-t) a saját fenntartóik feltételei és
licencei szerint érhetők el. Telepítés vagy használat előtt olvasd el és
fogadd el ezeket a feltételeket, és mérlegeld az adott források
megbízhatóságát és biztonságát.

## Licenc

MIT License — részletek a [LICENSE](LICENSE) fájlban.

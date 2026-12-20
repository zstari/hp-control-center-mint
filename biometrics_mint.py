#!/usr/bin/env python3
import glob, os, re, shlex, shutil, subprocess
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QCheckBox, QGroupBox, QListWidget, QMessageBox,
    QComboBox, QDoubleSpinBox, QDialog, QLineEdit, QApplication
)
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QImage, QPixmap

try:
    import cv2
except ImportError:
    cv2 = None

# Linux Mint / Cinnamon PAM-célok. A /etc/pam.d/login fájlt szándékosan
# nem érintjük. Csak a saját, jelölt sorainkat kezeljük, "sufficient"
# módban, hogy a jelszavas belépés mindig megmaradjon tartaléknak.
PAM_MARKER = "# HP-CONTROL-MINT-BIO"
PAM_BACKUP_SUFFIX = ".bak-hp-control-mint"
PAM_TARGETS = {
    "login":  ("Bejelentkezés (LightDM)", ["/etc/pam.d/lightdm"]),
    "lock":   ("Záróképernyő feloldása (Cinnamon)", ["/etc/pam.d/cinnamon-screensaver"]),
    "sudo":   ("Terminál rendszergazda (sudo)", ["/etc/pam.d/sudo"]),
}

HOWDY_PPA = "ppa:ubuntuhandbook1/howdy"
HOWDY_PACKAGES = [
    "howdy", "python3-numpy", "python3-opencv", "python3-dlib",
    "libpam-python", "dlib-models", "libinireader0",
]


def run_in_terminal(cmd):
    """Parancs futtatása látható terminálablakban, a végén várakozással."""
    hold = cmd + '; echo; read -r -p "Enter a bezáráshoz..." _'
    for term, args in (
        ("x-terminal-emulator", ["-e", "bash", "-c", hold]),
        ("gnome-terminal", ["--", "bash", "-c", hold]),
        ("xfce4-terminal", ["-e", "bash -c " + repr(hold)]),
        ("mate-terminal", ["-e", "bash -c " + repr(hold)]),
    ):
        if shutil.which(term):
            subprocess.Popen([term] + args)
            return True
    return False

def detect_ir_camera():
    for path in sorted(glob.glob("/sys/class/video4linux/video*/name")):
        try:
            name = open(path, encoding="utf-8", errors="ignore").read().strip()
            if "ir" in name.lower():
                dev = "/dev/" + os.path.basename(os.path.dirname(path))
                return dev, name
        except OSError:
            pass
    return None, None

def detect_fingerprint():
    if not shutil.which("fprintd-list"):
        return False
    r = subprocess.run(["fprintd-list", os.environ.get("USER", "")],
                       capture_output=True, text=True)
    return "No devices available" not in (r.stdout + r.stderr) and r.returncode == 0

def detect_tpm():
    return os.path.exists("/dev/tpmrm0") or os.path.exists("/dev/tpm0")

def pam_has_module(files, module_name):
    for f in files:
        if os.path.exists(f):
            try:
                if module_name in open(f, encoding="utf-8", errors="ignore").read():
                    return True
            except OSError:
                pass
    return False


class FaceEnrollDialog(QDialog):
    def __init__(self, ir_dev, parent=None):
        super().__init__(parent)
        self.ir_dev = ir_dev
        self.cap = None
        self.setWindowTitle("Új arc rögzítése — IR kamera")
        self.setMinimumWidth(420)

        lay = QVBoxLayout(self)
        self.preview = QLabel("Kamera indítása...")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setFixedSize(384, 288)
        self.preview.setStyleSheet("background: #111; color: #aaa; border-radius: 6px;")
        lay.addWidget(self.preview, alignment=Qt.AlignmentFlag.AlignCenter)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Profil neve (pl. Alap, Szemüveg, Sötétben)")
        lay.addWidget(self.name_edit)

        self.status_lbl = QLabel("Helyezkedj középre, majd kattints a Rögzítésre.")
        self.status_lbl.setStyleSheet("color: #aaa; font-size: 11px;")
        lay.addWidget(self.status_lbl)

        btns = QHBoxLayout()
        self.btn_go = QPushButton("Rögzítés indítása")
        self.btn_go.setStyleSheet("font-weight: bold; padding: 6px;")
        self.btn_go.clicked.connect(self._start_enroll)
        btn_cancel = QPushButton("Mégse")
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(self.btn_go)
        btns.addWidget(btn_cancel)
        lay.addLayout(btns)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._next_frame)
        self._open_camera()

    def _open_camera(self):
        if cv2 is None:
            self.preview.setText("Előnézethez szükséges: python3-opencv")
            return
        self.cap = cv2.VideoCapture(self.ir_dev)
        if not self.cap.isOpened():
            self.preview.setText(f"Nem sikerült megnyitni: {self.ir_dev}")
            return
        self.timer.start(40)

    def _release_camera(self):
        self.timer.stop()
        if self.cap is not None:
            self.cap.release()
            self.cap = None

    def _next_frame(self):
        if not self.cap:
            return
        ok, frame = self.cap.read()
        if not ok:
            return
        if len(frame.shape) == 2:
            frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2RGB)
        else:
            frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        frame = cv2.flip(frame, 1)
        h, w, ch = frame.shape
        img = QImage(frame.data, w, h, ch * w, QImage.Format.Format_RGB888)
        pix = QPixmap.fromImage(img).scaled(
            self.preview.size(), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation
        )
        self.preview.setPixmap(pix)

    def _start_enroll(self):
        name = self.name_edit.text().strip() or "Alap"
        # Kamera elengedése, hogy a howdy hozzá tudjon férni
        self._release_camera()
        self.preview.setPixmap(QPixmap())
        self.preview.setText("Rögzítés folyamatban...\nNézz a kamerába!")
        self.btn_go.setEnabled(False)
        self.status_lbl.setText("Jelszó megadása után a Howdy elmenti az arcodat...")
        QApplication.processEvents()

        user = os.environ.get("USER", "")
        cmd = f"howdy -U {shlex.quote(user)} add -y {shlex.quote(name)} && echo ---LIST--- && howdy -U {shlex.quote(user)} list"
        r = subprocess.run(["pkexec", "bash", "-c", cmd],
                           capture_output=True, text=True)
        if r.returncode == 0:
            self.list_output = r.stdout.split("---LIST---")[-1]
            QMessageBox.information(self, "Kész", f"Arcprofil elmentve: {name}")
            self.accept()
        else:
            QMessageBox.warning(self, "Hiba", r.stderr or r.stdout or "Sikertelen rögzítés.")
            self.btn_go.setEnabled(True)
            self._open_camera()

    def closeEvent(self, event):
        self._release_camera()
        super().closeEvent(event)

    def reject(self):
        self._release_camera()
        super().reject()


class BiometricsWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.ir_dev, self.ir_name = detect_ir_camera()
        self.has_fp = detect_fingerprint()
        self.has_tpm = detect_tpm()
        self.pam_checks = {}
        self._build_ui()

    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        tpm_txt = "TPM 2.0: Aktív" if self.has_tpm else "TPM 2.0: Nem észlelhető"
        ir_txt = f"IR kamera: {self.ir_dev}" if self.ir_dev else "IR kamera: Nincs"
        fp_txt = "Ujjlenyomat: Elérhető" if self.has_fp else "Ujjlenyomat: Nincs"
        status = QLabel(f"{ir_txt}  |  {fp_txt}  |  {tpm_txt}")
        status.setStyleSheet("color: #aaa; font-size: 11px;")
        lay.addWidget(status)

        if self.ir_dev:
            gb_face = QGroupBox(f"Arcfelismerés (Howdy — {self.ir_dev})")
            fl = QVBoxLayout(gb_face)
            if not shutil.which("howdy"):
                btn_inst = QPushButton("Arcfelismerés (Howdy) telepítése és beállítása")
                btn_inst.clicked.connect(self._install_howdy)
                fl.addWidget(btn_inst)
            else:
                self.face_list = QListWidget()
                self.face_list.setMaximumHeight(90)
                fl.addWidget(self.face_list)
                self._refresh_faces()

                row = QHBoxLayout()
                btn_add = QPushButton("+ Új arc rögzítése")
                btn_add.clicked.connect(self._add_face)
                btn_del = QPushButton("Törlés")
                btn_del.clicked.connect(self._del_face)
                btn_ref = QPushButton("Frissítés")
                btn_ref.clicked.connect(lambda: self._refresh_faces(use_pkexec=True))
                row.addWidget(btn_add)
                row.addWidget(btn_del)
                row.addWidget(btn_ref)
                fl.addLayout(row)

                crow = QHBoxLayout()
                crow.addWidget(QLabel("Felismerési küszöb (certainty):"))
                self.cert_spin = QDoubleSpinBox()
                self.cert_spin.setRange(2.0, 6.0)
                self.cert_spin.setSingleStep(0.1)
                self.cert_spin.setValue(self._read_certainty())
                crow.addWidget(self.cert_spin)
                crow.addStretch()
                fl.addLayout(crow)
            lay.addWidget(gb_face)

        if self.has_fp:
            gb_fp = QGroupBox("Ujjlenyomat-olvasó (fprintd)")
            fpl = QHBoxLayout(gb_fp)
            self.finger_cb = QComboBox()
            self.finger_cb.addItems([
                "right-index-finger", "left-index-finger",
                "right-thumb", "left-thumb", "right-middle-finger"
            ])
            btn_enr = QPushButton("+ Ujj rögzítése")
            btn_enr.clicked.connect(self._enroll_fp)
            btn_clr = QPushButton("Összes törlése")
            btn_clr.clicked.connect(self._clear_fp)
            fpl.addWidget(self.finger_cb)
            fpl.addWidget(btn_enr)
            fpl.addWidget(btn_clr)
            lay.addWidget(gb_fp)

        if self.ir_dev or self.has_fp:
            gb_pam = QGroupBox("Hol legyen aktív a biometrikus azonosítás?")
            pl = QVBoxLayout(gb_pam)
            for key, (label, files) in PAM_TARGETS.items():
                cb = QCheckBox(label)
                active = (
                    (self.ir_dev and pam_has_module(files, PAM_MARKER)) or
                    (self.has_fp and pam_has_module(files, PAM_MARKER))
                )
                cb.setChecked(bool(active))
                if not any(os.path.exists(f) for f in files):
                    cb.setEnabled(False)
                    cb.setText(f"{label} — nem található: {files[0]}")
                self.pam_checks[key] = cb
                pl.addWidget(cb)

            pam_note = QLabel(
                "Mentés előtt minden módosított PAM-fájlról biztonsági másolat "
                f"készül ({PAM_BACKUP_SUFFIX} kiterjesztéssel). Csak a program "
                "saját sorai változnak, a jelszavas belépés tartalékként megmarad."
            )
            pam_note.setProperty("class", "Muted")
            pam_note.setWordWrap(True)
            pam_note.setStyleSheet("color: #aaa; font-size: 11px;")
            pl.addWidget(pam_note)

            btn_save = QPushButton("Mentés (PAM beállítások alkalmazása)")
            btn_save.setStyleSheet("font-weight: bold; padding: 6px;")
            btn_save.clicked.connect(self._save_pam)
            pl.addWidget(btn_save)
            lay.addWidget(gb_pam)
        else:
            lay.addWidget(QLabel("Nem található támogatott biometrikus eszköz ezen a gépen."))

        lay.addStretch()

    def _read_certainty(self):
        try:
            txt = open("/etc/howdy/config.ini", encoding="utf-8", errors="ignore").read()
            m = re.search(r"^certainty\s*=\s*([0-9.]+)", txt, flags=re.M)
            if m:
                return float(m.group(1))
        except OSError:
            pass
        return 4.2

    def _run_pkexec(self, cmd, ok_msg):
        r = subprocess.run(["pkexec"] + cmd, capture_output=True, text=True)
        if r.returncode == 0:
            QMessageBox.information(self, "Kész", ok_msg)
            return True
        QMessageBox.warning(self, "Hiba", r.stderr or r.stdout or "Sikertelen művelet.")
        return False

    def _install_howdy(self):
        pkgs = " ".join(HOWDY_PACKAGES)
        reply = QMessageBox.warning(
            self, "Howdy telepítése — közösségi PPA",
            "A Howdy Linux Mint 27 / Ubuntu 26.04 alatt nem része a hivatalos "
            "tárolóknak. A telepítés egy KÖZÖSSÉGI (nem hivatalos) PPA-t ad "
            f"hozzá a rendszerhez:\n\n    {HOWDY_PPA}\n\n"
            "Ezután látható terminálablakban lefut az apt-get update, majd "
            f"települnek ezek a csomagok:\n\n    {pkgs}\n\n"
            "Közösségi PPA-t csak akkor adj hozzá, ha megbízol a fenntartójában. "
            "A PAM-beállításokat ez a lépés nem módosítja; azt külön, a lenti "
            "választóval teheted meg.\n\nFolytatod?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        script = (
            "set -e; "
            "if ! command -v add-apt-repository >/dev/null; then "
            "sudo apt-get install -y software-properties-common; fi; "
            f"sudo add-apt-repository -y {HOWDY_PPA}; "
            "sudo apt-get update; "
            f"sudo apt-get install -y {pkgs}; "
            "if [ -f /etc/howdy/config.ini ]; then "
            f"sudo sed -i 's|^device_path =.*|device_path = {self.ir_dev}|' "
            "/etc/howdy/config.ini; "
            "sudo sed -i 's|^certainty =.*|certainty = 4.2|' "
            "/etc/howdy/config.ini; fi; "
            "echo; echo 'Howdy telepítve. Indítsd újra a HP Control Center (Mint) programot.'"
        )
        if not run_in_terminal(script):
            QMessageBox.warning(
                self, "Terminál",
                "Nem található terminálprogram (x-terminal-emulator / "
                "gnome-terminal), a telepítés nem indult el.")

    def _refresh_faces(self, use_pkexec=False):
        self.face_list.clear()
        user = os.environ.get("USER", "")
        cmd = (["pkexec"] if use_pkexec else []) + ["howdy", "-U", user, "list"]
        r = subprocess.run(cmd, capture_output=True, text=True)
        found = False
        for line in r.stdout.splitlines():
            if re.match(r"^\s*\d+\s+", line):
                self.face_list.addItem(line.strip())
                found = True
        if not found:
            if not use_pkexec:
                self.face_list.addItem("Kattints a Frissítés gombra a mentett arcok megtekintéséhez (root szükséges)")
            else:
                self.face_list.addItem("Nincs még rögzített arc.")

    def _add_face(self):
        dlg = FaceEnrollDialog(self.ir_dev, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._populate_faces(getattr(dlg, "list_output", ""))

    def _populate_faces(self, text):
        self.face_list.clear()
        found = False
        for line in text.splitlines():
            if re.match(r"^\s*\d+\s+", line):
                self.face_list.addItem(line.strip())
                found = True
        if not found:
            self.face_list.addItem("Nincs még rögzített arc.")

    def _del_face(self):
        item = self.face_list.currentItem()
        if not item:
            return
        fid = item.text().split()[0]
        if not fid.isdigit():
            return
        user = os.environ.get("USER", "")
        if self._run_pkexec(["howdy", "-U", user, "remove", "-y", fid], "Arc törölve."):
            self._refresh_faces(use_pkexec=True)

    def _enroll_fp(self):
        finger = self.finger_cb.currentText()
        QMessageBox.information(self, "Ujjlenyomat", f"Érintsd meg többször az olvasót ({finger})!")
        r = subprocess.run(["fprintd-enroll", "-f", finger], capture_output=True, text=True)
        QMessageBox.information(self, "Eredmény", r.stdout or r.stderr)

    def _clear_fp(self):
        r = subprocess.run(["fprintd-delete", os.environ.get("USER", "")], capture_output=True, text=True)
        QMessageBox.information(self, "Törölve", r.stdout or r.stderr or "Ujjlenyomatok törölve.")

    def _save_pam(self):
        lines_to_add = []
        if self.ir_dev and shutil.which("howdy"):
            lines_to_add.append(f"auth sufficient pam_howdy.so {PAM_MARKER}")
        if self.has_fp:
            lines_to_add.append(f"auth sufficient pam_fprintd.so {PAM_MARKER}")

        selected = {k: cb.isChecked() for k, cb in self.pam_checks.items()}
        cert = self.cert_spin.value() if hasattr(self, "cert_spin") else 4.2

        # A rootként futó rész csak a saját, jelölt sorainkat adja hozzá /
        # veszi ki, módosítás előtt biztonsági másolatot készít, és a
        # "sufficient" mód miatt a jelszavas tartalék mindig megmarad.
        py_patch = f"""
import os, re, shutil
targets = {repr({k: v[1] for k, v in PAM_TARGETS.items()})}
selected = {repr(selected)}
add_lines = {repr(lines_to_add)}
marker = {repr(PAM_MARKER)}
suffix = {repr(PAM_BACKUP_SUFFIX)}
for k, files in targets.items():
    for path in files:
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8", errors="ignore") as fh:
            original = fh.readlines()
        lines = [l for l in original if marker not in l]
        if selected.get(k) and add_lines:
            idx = next(
                (i for i, l in enumerate(lines)
                 if l.strip().startswith("auth") or l.strip().startswith("@include")),
                len(lines),
            )
            for al in reversed(add_lines):
                lines.insert(idx, al + "\\n")
        if lines != original:
            shutil.copy2(path, path + suffix)
            with open(path, "w", encoding="utf-8") as fh:
                fh.writelines(lines)
cfg = "/etc/howdy/config.ini"
if os.path.exists(cfg):
    txt = open(cfg, encoding="utf-8", errors="ignore").read()
    txt = re.sub(r"^certainty\\s*=.*", "certainty = {cert:.1f}", txt, flags=re.M)
    open(cfg, "w", encoding="utf-8").write(txt)
"""
        self._run_pkexec(["python3", "-c", py_patch], "Biometrikus PAM beállítások elmentve!")

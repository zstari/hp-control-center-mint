"""Biometria oldal HP Control Center Minthez.

Minden lassú művelet (pkexec, Howdy, fprintd, kamera) háttérszálon fut.
A PAM-kezelés interoperábilis a Howdy GUI Minttel: ugyanazt a jelölést
használja a célzott sorokhoz, felismeri a csomag globális common-auth
sorát, és mentéskor biztonságosan célzott beállításra migrálja.
"""

import getpass
import os
import re
import shlex
import shutil
import subprocess

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from async_tasks_mint import CameraWorker, CommandWorker, stop_camera_worker
from pam_biometrics_mint import (
    CERTAINTY_MAX,
    CERTAINTY_MIN,
    PAM_BACKUP_SUFFIX,
    PAM_MARKER,
    PAM_TARGETS,
    build_certainty_patch_script,
    build_pam_patch_script,
    detect_global_howdy_pam,
    detect_ir_camera,
    detect_tpm,
    missing_selected_pam_files,
    pam_has_manual_module,
    pam_has_own_line,
    parse_json_result,
    preferred_howdy_module,
)

HOWDY_PPA = "ppa:ubuntuhandbook1/howdy"
HOWDY_PACKAGES = [
    "howdy",
    "python3-numpy",
    "python3-opencv",
    "python3-dlib",
    "libpam-python",
    "dlib-models",
    "libinireader0",
]
COMMAND_TIMEOUT = 60
PKEXEC_TIMEOUT = 300
FINGERPRINT_ENROLL_TIMEOUT = 180


def run_in_terminal(cmd):
    """Látható terminál indítása blokkolás nélkül; (ok, hiba) eredménnyel."""
    hold = cmd + '; echo; read -r -p "Enter a bezáráshoz..." _'
    for term, args in (
        ("x-terminal-emulator", ["-e", "bash", "-c", hold]),
        ("gnome-terminal", ["--", "bash", "-c", hold]),
        ("xfce4-terminal", ["-e", "bash -c " + shlex.quote(hold)]),
        ("mate-terminal", ["-e", "bash -c " + shlex.quote(hold)]),
    ):
        if shutil.which(term):
            try:
                subprocess.Popen([term] + args)
                return True, ""
            except OSError as exc:
                return False, str(exc)
    return False, "Nem található terminálprogram (x-terminal-emulator / gnome-terminal)."


def current_user():
    """Bejelentkezett felhasználó; az USER környezeti változó hiányozhat."""
    user = os.environ.get("USER", "").strip()
    if user:
        return user
    try:
        return getpass.getuser()
    except Exception:
        return ""


def command_failure_message(rc, stdout, stderr, timed_out):
    """Igazmondó hibaüzenet pkexec/művelet sikertelenségére."""
    if timed_out:
        return (
            "A művelet időtúllépés miatt leállt. Ellenőrizd az állapotot "
            "újraindítás/frissítés után, mielőtt újra próbálkoznál."
        )
    if rc == 126:
        # pkexec: a felhasználó bezárta/megszakította a jelszókérést.
        return "A jelszókérés megszakítva; semmi nem módosult."
    if rc == 127 and not (stderr or stdout):
        return "A jogosultságkérés nem sikerült (pkexec); semmi nem módosult."
    return (stderr or stdout or "Sikertelen művelet.").strip()


def valid_face_name(name):
    """Howdy profilnév ellenőrzése (opció-injekció és vezérlőkarakter ellen)."""
    if not name or len(name) > 64 or name.startswith("-"):
        return False
    return all(ord(ch) >= 32 and ord(ch) != 127 for ch in name)


class FaceEnrollDialog(QDialog):
    def __init__(self, ir_dev, parent=None):
        super().__init__(parent)
        self.ir_dev = ir_dev
        self.camera_worker = None
        self.command_worker = None
        self.list_output = ""
        self._name = "Alap"
        self.setWindowTitle("Új arc rögzítése — IR kamera")
        self.setMinimumWidth(420)

        lay = QVBoxLayout(self)
        self.preview = QLabel("Kamera indítása...")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setFixedSize(384, 288)
        self.preview.setStyleSheet(
            "background: #111; color: #aaa; border-radius: 6px;"
        )
        self.preview.setWordWrap(True)
        lay.addWidget(self.preview, alignment=Qt.AlignmentFlag.AlignCenter)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText(
            "Profil neve (pl. Alap, Szemüveg, Sötétben)"
        )
        lay.addWidget(self.name_edit)

        self.status_lbl = QLabel(
            "Helyezkedj középre, majd kattints a Rögzítésre."
        )
        self.status_lbl.setStyleSheet("color: #aaa; font-size: 11px;")
        self.status_lbl.setWordWrap(True)
        lay.addWidget(self.status_lbl)

        btns = QHBoxLayout()
        self.btn_go = QPushButton("Rögzítés indítása")
        self.btn_go.setStyleSheet("font-weight: bold; padding: 6px;")
        self.btn_go.clicked.connect(self._start_enroll)
        self.btn_cancel = QPushButton("Mégse")
        self.btn_cancel.clicked.connect(self.reject)
        btns.addWidget(self.btn_go)
        btns.addWidget(self.btn_cancel)
        lay.addLayout(btns)
        self._open_camera()

    def _open_camera(self):
        self._stop_camera()
        worker = CameraWorker(self.ir_dev, self)
        self.camera_worker = worker
        worker.frame_ready.connect(
            lambda image, w=worker: self._show_frame(image)
            if self.camera_worker is w
            else None
        )
        worker.failed.connect(
            lambda message, w=worker: self._camera_failed(message)
            if self.camera_worker is w
            else None
        )
        worker.start()

    def _show_frame(self, image):
        pix = QPixmap.fromImage(image).scaled(
            self.preview.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.preview.setPixmap(pix)

    def _camera_failed(self, message):
        self.preview.setPixmap(QPixmap())
        self.preview.setText(message)
        self.status_lbl.setText(message)

    def _stop_camera(self):
        worker = self.camera_worker
        self.camera_worker = None
        return stop_camera_worker(worker)

    def _set_enrolling(self, enrolling):
        self.btn_go.setEnabled(not enrolling)
        self.btn_cancel.setEnabled(not enrolling)
        self.name_edit.setEnabled(not enrolling)

    def _start_enroll(self):
        if self.command_worker is not None and self.command_worker.isRunning():
            return
        name = self.name_edit.text().strip() or "Alap"
        if not valid_face_name(name):
            self.status_lbl.setText(
                "Érvénytelen profilnév: legfeljebb 64 karakter, "
                "nem kezdődhet kötőjellel."
            )
            return
        self._set_enrolling(True)
        self.status_lbl.setText("Kamera elengedése...")
        if not self._stop_camera():
            self._set_enrolling(False)
            self.status_lbl.setText(
                "A kamera nem állt le időben; a rögzítés nem indult el."
            )
            self._open_camera()
            return
        self.preview.setPixmap(QPixmap())
        self.preview.setText("Rögzítés folyamatban...\nNézz a kamerába!")
        self.status_lbl.setText("Várakozás a jelszóra és a Howdyra...")
        user = current_user()
        script = (
            f"howdy -U {shlex.quote(user)} add -y {shlex.quote(name)} "
            f"&& echo ---LIST--- && howdy -U {shlex.quote(user)} list"
        )
        self._name = name
        self.command_worker = CommandWorker(
            ["pkexec", "bash", "-c", script],
            timeout=PKEXEC_TIMEOUT,
            parent=self,
        )
        self.command_worker.done.connect(self._enroll_done)
        self.command_worker.start()

    def _enroll_done(self, rc, stdout, stderr, timed_out):
        self.command_worker = None
        self._set_enrolling(False)
        if rc == 0:
            self.list_output = stdout.split("---LIST---")[-1]
            QMessageBox.information(
                self, "Kész", f"Arcprofil elmentve: {self._name}"
            )
            self.accept()
        else:
            message = command_failure_message(rc, stdout, stderr, timed_out)
            self.status_lbl.setText(message)
            QMessageBox.warning(self, "Hiba", message)
            self._open_camera()

    def closeEvent(self, event):
        if self.command_worker is not None and self.command_worker.isRunning():
            self.status_lbl.setText("A rögzítés még fut; várj egy kicsit.")
            event.ignore()
            return
        self._stop_camera()
        super().closeEvent(event)

    def reject(self):
        if self.command_worker is not None and self.command_worker.isRunning():
            self.status_lbl.setText("A rögzítés még fut; várj egy kicsit.")
            return
        self._stop_camera()
        super().reject()


class BiometricsWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        # Csak olcsó sysfs/fájl-olvasások induláskor. Az fprintd ellenőrzése
        # háttérszálon történik, hogy ne blokkolja az ablak megnyitását.
        self.ir_dev, self.ir_name = detect_ir_camera()
        self.has_fp = False
        self.fingerprint_probe_done = False
        self.has_tpm = detect_tpm()
        self.global_howdy = detect_global_howdy_pam()
        self.pam_checks = {}
        self._controls = []
        self._command_worker = None
        self._probe_worker = None
        self._auto_refresh_worker = None
        self._command_generation = 0
        # Opcionális widgetek; _build_ui minden újraépítéskor nullázza,
        # hogy törölt widgetre ne maradjon élő hivatkozás.
        self.face_list = None
        self.cert_spin = None
        self.certainty_status = None
        self.btn_save_certainty = None
        self.btn_save_pam = None
        self._pending_fingerprint_rebuild = False
        self._saved_certainty = self._read_certainty()
        self._root_layout = QVBoxLayout(self)
        self._build_ui()
        self._probe_fingerprint_async()

    # ---------- UI ----------
    def _register_control(self, widget):
        self._controls.append(widget)
        return widget

    def _clear_layout(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            child_layout = item.layout()
            if widget is not None:
                widget.deleteLater()
            elif child_layout is not None:
                self._clear_layout(child_layout)

    def _build_ui(self, preserve=None):
        preserve = preserve or {}
        self._clear_layout(self._root_layout)
        self._controls = []
        self.pam_checks = {}
        self.face_list = None
        self.cert_spin = None
        self.certainty_status = None
        self.btn_save_certainty = None
        self.btn_save_pam = None
        lay = self._root_layout
        lay.setSpacing(10)

        # Node presence only proves detection, not an active/owned TPM.
        tpm_txt = "TPM 2.0: Észlelve" if self.has_tpm else "TPM 2.0: Nem észlelhető"
        ir_txt = f"IR kamera: {self.ir_dev}" if self.ir_dev else "IR kamera: Nincs"
        if not self.fingerprint_probe_done:
            fp_txt = "Ujjlenyomat: Ellenőrzés..."
        elif self.has_fp:
            fp_txt = "Ujjlenyomat: Elérhető"
        else:
            fp_txt = "Ujjlenyomat: Nincs"
        self.hardware_status = QLabel(f"{ir_txt}  |  {fp_txt}  |  {tpm_txt}")
        self.hardware_status.setStyleSheet("color: #aaa; font-size: 11px;")
        self.hardware_status.setWordWrap(True)
        lay.addWidget(self.hardware_status)

        self.operation_status = QLabel("Kész")
        self.operation_status.setStyleSheet("color: #9fd3a8; font-size: 12px;")
        self.operation_status.setWordWrap(True)
        lay.addWidget(self.operation_status)

        if self.ir_dev:
            gb_face = QGroupBox(f"Arcfelismerés (Howdy — {self.ir_dev})")
            fl = QVBoxLayout(gb_face)
            if not shutil.which("howdy"):
                btn_inst = self._register_control(
                    QPushButton(
                        "Arcfelismerés (Howdy) telepítése és beállítása"
                    )
                )
                btn_inst.clicked.connect(self._install_howdy)
                fl.addWidget(btn_inst)
                note = QLabel(
                    "A Howdy csomagja globális PAM-sort tehet a "
                    "common-auth fájlba. Telepítés után indítsd újra ezt a "
                    "programot, és a lenti PAM-választóval állítsd be, hol "
                    "legyen aktív az arcfelismerés."
                )
                note.setWordWrap(True)
                note.setStyleSheet("color: #aaa; font-size: 11px;")
                fl.addWidget(note)
            else:
                self.face_list = QListWidget()
                self.face_list.setMaximumHeight(90)
                self.face_list.addItem("Mentett arcok betöltése...")
                fl.addWidget(self.face_list)

                row = QHBoxLayout()
                self.btn_add_face = self._register_control(
                    QPushButton("+ Új arc rögzítése")
                )
                self.btn_add_face.clicked.connect(self._add_face)
                self.btn_del_face = self._register_control(
                    QPushButton("Törlés")
                )
                self.btn_del_face.clicked.connect(self._del_face)
                self.btn_refresh_faces = self._register_control(
                    QPushButton("Frissítés")
                )
                self.btn_refresh_faces.clicked.connect(
                    lambda: self._refresh_faces(use_pkexec=True)
                )
                row.addWidget(self.btn_add_face)
                row.addWidget(self.btn_del_face)
                row.addWidget(self.btn_refresh_faces)
                fl.addLayout(row)

                crow = QHBoxLayout()
                crow.addWidget(QLabel("Felismerési küszöb (certainty):"))
                self.cert_spin = self._register_control(QDoubleSpinBox())
                # A kézzel beállított, tartományon kívüli mentett érték
                # se vágódjon le csendben "módosult" állapotra.
                self.cert_spin.setRange(
                    min(CERTAINTY_MIN, self._saved_certainty),
                    max(CERTAINTY_MAX, self._saved_certainty),
                )
                self.cert_spin.setSingleStep(0.1)
                self.cert_spin.setDecimals(1)
                self.cert_spin.setValue(
                    preserve.get("certainty", self._saved_certainty)
                )
                self.cert_spin.valueChanged.connect(self._certainty_changed)
                crow.addWidget(self.cert_spin)
                self.btn_save_certainty = self._register_control(
                    QPushButton("Küszöb mentése")
                )
                self.btn_save_certainty.clicked.connect(self._save_certainty)
                crow.addWidget(self.btn_save_certainty)
                crow.addStretch()
                fl.addLayout(crow)

                self.certainty_status = QLabel("")
                self.certainty_status.setStyleSheet(
                    "color: #aaa; font-size: 11px;"
                )
                self.certainty_status.setWordWrap(True)
                fl.addWidget(self.certainty_status)
                self._certainty_changed(self.cert_spin.value())
            lay.addWidget(gb_face)

        if self.has_fp:
            gb_fp = QGroupBox("Ujjlenyomat-olvasó (fprintd)")
            fpl = QHBoxLayout(gb_fp)
            self.finger_cb = self._register_control(QComboBox())
            self.finger_cb.addItems(
                [
                    "right-index-finger",
                    "left-index-finger",
                    "right-thumb",
                    "left-thumb",
                    "right-middle-finger",
                ]
            )
            btn_enr = self._register_control(
                QPushButton("+ Ujj rögzítése")
            )
            btn_enr.clicked.connect(self._enroll_fp)
            btn_clr = self._register_control(
                QPushButton("Összes törlése")
            )
            btn_clr.clicked.connect(self._clear_fp)
            fpl.addWidget(self.finger_cb)
            fpl.addWidget(btn_enr)
            fpl.addWidget(btn_clr)
            lay.addWidget(gb_fp)

        if self.ir_dev or self.has_fp or not self.fingerprint_probe_done:
            gb_pam = QGroupBox("Hol legyen aktív a biometrikus azonosítás?")
            pl = QVBoxLayout(gb_pam)
            if self.global_howdy:
                global_paths = ", ".join(sorted(self.global_howdy))
                warning = QLabel(
                    "⚠ A Howdy csomag globális sora jelenleg aktív itt: "
                    f"{global_paths}. Amíg nem nyomsz Mentést és nem hagyod "
                    "jóvá a jelszókérést, az arcfelismerés sudohoz és más, "
                    "common-authot használó szolgáltatáshoz is működhet. "
                    "Az alábbi jelölőnégyzetek a migrálás utáni célzott "
                    "állapotot mutatják, nem a jelenlegit. Mentéskor a "
                    "globális sor kikerül, és csak a kiválasztott célokban "
                    "marad arcfelismerés. Howdy-csomagfrissítés vagy "
                    "pam-auth-update később visszaállíthatja a globális "
                    "sort; ilyen frissítés után ellenőrizd újra itt."
                )
                warning.setWordWrap(True)
                warning.setStyleSheet(
                    "color: #ffd479; border: 1px solid #8a6d2f; "
                    "border-radius: 6px; padding: 8px;"
                )
                pl.addWidget(warning)

            preserved_checks = preserve.get("pam_checks", {})
            for key, (label, files) in PAM_TARGETS.items():
                existing = [path for path in files if os.path.isfile(path)]
                missing = [] if existing else list(files)
                suffix = " — célfájl hiányzik" if missing else ""
                if self.global_howdy and key == "sudo":
                    suffix += " — mentésig globálisan aktív"
                cb = self._register_control(QCheckBox(label + suffix))
                if key in preserved_checks:
                    checked = preserved_checks[key]
                elif self.global_howdy:
                    checked = key in ("login", "lock")
                else:
                    checked = (
                        pam_has_own_line(files)
                        or pam_has_manual_module(files, "pam_howdy.so")
                        or pam_has_manual_module(files, "pam_fprintd.so")
                    )
                cb.setChecked(bool(checked and not missing))
                cb.setEnabled(not missing)
                if missing:
                    cb.setToolTip("Hiányzik: " + ", ".join(missing))
                elif len(files) > 1:
                    cb.setToolTip(
                        "Aktív PAM-fájl: " + ", ".join(existing)
                    )
                self.pam_checks[key] = cb
                pl.addWidget(cb)

            pam_note = QLabel(
                "Mentés előtt minden módosított PAM-fájlról biztonsági "
                f"mentés készül ({PAM_BACKUP_SUFFIX} kiterjesztéssel; a "
                "legkorábbi mentés nem íródik felül). A HP Control Center "
                "Mint és a Howdy GUI Mint ugyanazt a "
                f"{PAM_MARKER} jelölést használja, ezért nem duplikálják "
                "egymás sorait. A jelszavas belépés tartalékként megmarad, "
                "a /etc/pam.d/login fájlt a program nem érinti."
            )
            pam_note.setWordWrap(True)
            pam_note.setStyleSheet("color: #aaa; font-size: 11px;")
            pl.addWidget(pam_note)

            self.btn_save_pam = self._register_control(
                QPushButton("Mentés (PAM beállítások alkalmazása)")
            )
            self.btn_save_pam.setStyleSheet(
                "font-weight: bold; padding: 6px;"
            )
            self.btn_save_pam.clicked.connect(self._save_pam)
            if not self.fingerprint_probe_done:
                self.btn_save_pam.setEnabled(False)
                self.btn_save_pam.setToolTip(
                    "Várj az ujjlenyomat-ellenőrzés befejezésére."
                )
            pl.addWidget(self.btn_save_pam)
            lay.addWidget(gb_pam)
        else:
            lay.addWidget(
                QLabel(
                    "Nem található támogatott biometrikus eszköz ezen a gépen."
                )
            )

        lay.addStretch()
        if self.ir_dev and shutil.which("howdy"):
            self._refresh_faces(use_pkexec=False, auto=True)

    def _probe_fingerprint_async(self):
        if not shutil.which("fprintd-list"):
            self.fingerprint_probe_done = True
            self._rebuild_preserving_state()
            return
        self._probe_worker = CommandWorker(
            ["fprintd-list", current_user()],
            timeout=10,
            parent=self,
        )
        probe_worker = self._probe_worker
        probe_worker.done.connect(self._fingerprint_probe_done)
        probe_worker.finished.connect(
            lambda w=probe_worker: self._fingerprint_probe_done(
                1, "", "Az ujjlenyomat-ellenőrzés váratlanul leállt.", False
            )
            if self._probe_worker is w
            else None
        )
        probe_worker.start()

    def _fingerprint_probe_done(self, rc, stdout, stderr, timed_out):
        self._probe_worker = None
        self.fingerprint_probe_done = True
        self.has_fp = rc == 0 and "No devices available" not in (
            stdout + stderr
        )
        if not self.has_fp:
            if hasattr(self, "hardware_status"):
                self.hardware_status.setText(
                    self.hardware_status.text().replace(
                        "Ellenőrzés...", "Nincs"
                    )
                )
            # Ha nincs IR sem, az üres PAM-dobozt is el kell tüntetni.
            if not self.ir_dev:
                if (
                    self._command_worker is None
                    or not self._command_worker.isRunning()
                ):
                    self._rebuild_preserving_state()
                else:
                    self._pending_fingerprint_rebuild = True
            return
        if self._command_worker is None or not self._command_worker.isRunning():
            self._rebuild_preserving_state()
        else:
            self._pending_fingerprint_rebuild = True

    def _rebuild_preserving_state(self):
        preserve = {
            "pam_checks": {
                key: cb.isChecked() for key, cb in self.pam_checks.items()
            }
        }
        if self.cert_spin is not None:
            preserve["certainty"] = self.cert_spin.value()
        self._build_ui(preserve=preserve)

    def refresh_external_state(self):
        """Külső PAM/certainty változás felvétele oldalra lépéskor.

        Ha a Howdy GUI Mint vagy csomagfrissítés módosította a globális
        sort, miközben ez a program futott, a figyelmeztetés és a
        jelölőnégyzetek ne mutassanak elavult állapotot.
        """
        if self.is_busy():
            return
        global_now = detect_global_howdy_pam()
        certainty_now = self._read_certainty()
        certainty_unchanged = (
            self.cert_spin is None
            or abs(self.cert_spin.value() - self._saved_certainty) <= 0.0001
        )
        if global_now != self.global_howdy:
            self.global_howdy = global_now
            if certainty_unchanged:
                self._saved_certainty = certainty_now
            # Friss alapállapot, nem a régi jelölések megőrzése.
            self._build_ui()
        elif certainty_unchanged and certainty_now != self._saved_certainty:
            self._saved_certainty = certainty_now
            if self.cert_spin is not None:
                self.cert_spin.setValue(certainty_now)
                self._certainty_changed(certainty_now)

    # ---------- async plumbing ----------
    def _set_status(self, message, error=False):
        if hasattr(self, "operation_status"):
            self.operation_status.setText(message)
            self.operation_status.setStyleSheet(
                "color: #ff9c9c; font-size: 12px;"
                if error
                else "color: #9fd3a8; font-size: 12px;"
            )

    def _set_busy(self, busy):
        for control in self._controls:
            pam_key = next(
                (key for key, cb in self.pam_checks.items() if cb is control),
                None,
            )
            if pam_key is not None:
                files = PAM_TARGETS[pam_key][1]
                control.setEnabled(
                    not busy
                    and any(os.path.isfile(path) for path in files)
                )
            elif control is self.btn_save_pam:
                control.setEnabled(
                    not busy and self.fingerprint_probe_done
                )
            else:
                control.setEnabled(not busy)
        if not busy and self.cert_spin is not None:
            self._certainty_changed(self.cert_spin.value())

    def _run_async(self, cmd, busy_message, callback, timeout=COMMAND_TIMEOUT):
        if self._command_worker is not None and self._command_worker.isRunning():
            self._set_status("Egy másik művelet már fut.", error=True)
            return False
        self._set_busy(True)
        self._set_status(busy_message)
        self._command_generation += 1
        worker = CommandWorker(cmd, timeout=timeout, parent=self)
        self._command_worker = worker

        def finished(rc, stdout, stderr, timed_out):
            if self._command_worker is not worker:
                return
            self._command_worker = None
            self._set_busy(False)
            try:
                callback(rc, stdout, stderr, timed_out)
            except Exception as exc:
                self._show_command_error(
                    "", f"A művelet eredményének feldolgozása sikertelen: {exc}"
                )
            finally:
                # A callback indíthatott új műveletet (pl. PAM-mentés
                # utáni arclista-frissítés): annak busy állapotát nem
                # szabad itt felülírni.
                if (
                    self._command_worker is None
                    or not self._command_worker.isRunning()
                ):
                    self._set_busy(False)
                if self._pending_fingerprint_rebuild:
                    self._pending_fingerprint_rebuild = False
                    self._rebuild_preserving_state()

        def thread_finished():
            # Safety net: even if the worker dies without emitting done,
            # controls must not stay disabled forever.
            if self._command_worker is worker:
                finished(
                    1,
                    "",
                    "A háttérművelet váratlanul leállt; próbáld újra.",
                    False,
                )

        worker.done.connect(finished)
        worker.finished.connect(thread_finished)
        worker.start()
        return True

    def _show_command_error(self, stdout, stderr, rc=None, timed_out=False):
        if rc is None:
            message = (stderr or stdout or "Sikertelen művelet.").strip()
        else:
            message = command_failure_message(rc, stdout, stderr, timed_out)
        self._set_status(message, error=True)
        QMessageBox.warning(self, "Hiba", message)
        return message

    def is_busy(self):
        return bool(
            (self._command_worker and self._command_worker.isRunning())
            or (self._probe_worker and self._probe_worker.isRunning())
        )

    def shutdown(self):
        """Kilépés előtt csak a rövid probe-ot várjuk meg; műveletet nem ölünk."""
        for worker in (self._probe_worker, self._auto_refresh_worker):
            if worker is not None and worker.isRunning():
                worker.wait(1000)

    # ---------- Howdy telepítés / arcok ----------
    def _install_howdy(self):
        pkgs = " ".join(HOWDY_PACKAGES)
        reply = QMessageBox.warning(
            self,
            "Howdy telepítése — közösségi PPA",
            "A Howdy Linux Mint 27 / Ubuntu 26.04 alatt nem része a "
            "hivatalos tárolóknak. A telepítés egy KÖZÖSSÉGI (nem "
            f"hivatalos) PPA-t ad hozzá:\n\n    {HOWDY_PPA}\n\n"
            "Látható terminálban lefut az apt-get update, majd települnek:\n\n"
            f"    {pkgs}\n\n"
            "A Howdy csomagja globális PAM-sort tehet a common-auth "
            "fájlba, amitől az arcfelismerés sudohoz is működhet. "
            "Telepítés után indítsd újra a programot, és a PAM-választóval "
            "állítsd célzottra (alapból bejelentkezés + záróképernyő).\n\n"
            "Folytatod?",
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
            "test -x \"$(command -v howdy)\"; "
            "test -f /etc/howdy/config.ini; "
            # device_path beállítása akkor is, ha a sor hiányzik vagy
            # ki van kommentelve; a meglévő certainty értéket nem
            # írjuk felül csendben újratelepítéskor.
            f"if grep -q '^device_path =' /etc/howdy/config.ini; then "
            f"sudo sed -i 's|^device_path =.*|device_path = {self.ir_dev}|' "
            "/etc/howdy/config.ini; "
            "elif grep -q '^\\[video\\]' /etc/howdy/config.ini; then "
            f"sudo sed -i '/^\\[video\\]/a device_path = {self.ir_dev}' "
            "/etc/howdy/config.ini; else "
            f"printf '\\n[video]\\ndevice_path = {self.ir_dev}\\n' | "
            "sudo tee -a /etc/howdy/config.ini >/dev/null; fi; "
            f"grep -q '^device_path = {self.ir_dev}$' /etc/howdy/config.ini; "
            "echo; echo 'Howdy telepítve. Indítsd újra a HP Control Center "
            "(Mint) programot, és állítsd be a PAM-célokat.'"
        )
        ok, error = run_in_terminal(script)
        if ok:
            self._set_status("A telepítő terminál megnyílt.")
        else:
            self._show_command_error("", error)

    def _populate_faces(self, text, empty_message=None):
        if self.face_list is None:
            return
        self.face_list.clear()
        found = False
        for line in text.splitlines():
            if re.match(r"^\s*\d+\s+", line):
                self.face_list.addItem(line.strip())
                found = True
        if not found:
            self.face_list.addItem(
                empty_message or "Nincs még rögzített arc."
            )

    def _refresh_faces(self, use_pkexec=False, auto=False):
        if self.face_list is None:
            return
        if auto and (
            (self._auto_refresh_worker is not None
             and self._auto_refresh_worker.isRunning())
            or (self._command_worker is not None
                and self._command_worker.isRunning())
        ):
            # Az automatikus indulási frissítés nem blokkolja a
            # vezérlőket, és nem fut párhuzamosan felhasználói művelettel.
            return
        self.face_list.clear()
        self.face_list.addItem(
            "Arclista frissítése folyamatban..."
            + (" Jelszókérésre várhat." if use_pkexec else "")
        )
        user = current_user()
        cmd = (["pkexec"] if use_pkexec else []) + [
            "howdy",
            "-U",
            user,
            "list",
        ]

        def done(rc, stdout, stderr, timed_out):
            if rc == 0:
                self._populate_faces(stdout)
                self._set_status("Az arclista frissült.")
            elif not use_pkexec:
                self._populate_faces(
                    "",
                    "Kattints a Frissítés gombra a mentett arcokhoz "
                    "(jelszó szükséges).",
                )
                self._set_status(
                    "Az arclistához Frissítés és jelszó szükséges."
                )
            else:
                self._populate_faces("")
                self._show_command_error(
                    stdout, stderr, rc=rc, timed_out=timed_out
                )

        if auto:
            generation = self._command_generation
            worker = CommandWorker(cmd, timeout=30, parent=self)
            self._auto_refresh_worker = worker

            def auto_done(rc, stdout, stderr, timed_out):
                if self._auto_refresh_worker is worker:
                    self._auto_refresh_worker = None
                # Közben indított felhasználói művelet eredményét az
                # elavult automatikus lista nem írhatja felül.
                if generation == self._command_generation:
                    done(rc, stdout, stderr, timed_out)

            worker.done.connect(auto_done)
            worker.finished.connect(
                lambda w=worker: setattr(self, "_auto_refresh_worker", None)
                if self._auto_refresh_worker is w
                else None
            )
            worker.start()
            return
        if not self._run_async(
            cmd,
            "Arclista frissítése...",
            done,
            timeout=120 if use_pkexec else 30,
        ):
            self._populate_faces(
                "",
                "A frissítés nem indult el, mert másik művelet fut.",
            )

    def _add_face(self):
        if self._command_worker is not None and self._command_worker.isRunning():
            self._set_status("Egy másik művelet már fut.", error=True)
            return
        dlg = FaceEnrollDialog(self.ir_dev, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._populate_faces(getattr(dlg, "list_output", ""))
            self._set_status("Arcprofil elmentve.")

    def _del_face(self):
        item = (
            self.face_list.currentItem()
            if self.face_list is not None
            else None
        )
        parts = item.text().split() if item else []
        if not parts or not parts[0].isdigit():
            self._set_status(
                "Előbb jelölj ki egy mentett arcprofilt.", error=True
            )
            return
        fid = item.text().split()[0]
        user = current_user()
        script = (
            f"howdy -U {shlex.quote(user)} remove -y {shlex.quote(fid)} "
            f"&& echo ---LIST--- && howdy -U {shlex.quote(user)} list"
        )

        def done(rc, stdout, stderr, timed_out):
            if rc == 0:
                self._populate_faces(stdout.split("---LIST---")[-1])
                self._set_status("Arc törölve.")
                QMessageBox.information(self, "Kész", "Arc törölve.")
            else:
                self._show_command_error(
                    stdout, stderr, rc=rc, timed_out=timed_out
                )

        self._run_async(
            ["pkexec", "bash", "-c", script],
            "Arc törlése...",
            done,
            timeout=PKEXEC_TIMEOUT,
        )

    # ---------- certainty ----------
    def _read_certainty(self):
        # Section-aware: only [core] certainty is Howdy's threshold; a
        # same-named key in another section must not be shown as saved.
        try:
            with open(
                "/etc/howdy/config.ini", encoding="utf-8", errors="ignore"
            ) as fh:
                section = None
                for raw_line in fh:
                    line = raw_line.strip()
                    if not line or line.startswith(("#", ";")):
                        continue
                    header = re.match(r"\[\s*([^\]]+?)\s*\]", line)
                    if header:
                        section = header.group(1).strip().lower()
                        continue
                    if section == "core":
                        match = re.match(
                            r"certainty\s*=\s*([0-9]+(?:\.[0-9]+)?)", line
                        )
                        if match:
                            return float(match.group(1))
        except OSError:
            pass
        return 4.2

    def _certainty_changed(self, value):
        if self.certainty_status is None:
            return
        changed = abs(float(value) - self._saved_certainty) > 0.0001
        self.certainty_status.setText(
            "A küszöb módosult, de még nincs elmentve."
            if changed
            else f"Mentett küszöb: {self._saved_certainty:.1f}"
        )
        if self.btn_save_certainty is not None:
            busy = (
                self._command_worker is not None
                and self._command_worker.isRunning()
            )
            self.btn_save_certainty.setEnabled(changed and not busy)

    def _save_certainty(self):
        value = round(float(self.cert_spin.value()), 1)
        try:
            script = build_certainty_patch_script(value)
        except ValueError as exc:
            # A manually configured out-of-range saved value is shown
            # as-is; saving it back must fail honestly, not crash.
            self._set_status(str(exc), error=True)
            QMessageBox.warning(self, "Hiba", str(exc))
            return

        def done(rc, stdout, stderr, timed_out):
            result = parse_json_result(stdout)
            if (
                rc == 0
                and result
                and abs(float(result.get("certainty", -1)) - value) < 0.0001
            ):
                self._saved_certainty = value
                self._certainty_changed(value)
                message = (
                    f"A certainty mentve és visszaellenőrizve: {value:.1f}"
                )
                self._set_status(message)
                QMessageBox.information(self, "Kész", message)
            else:
                detail = str(result.get("error")) if result else ""
                self._show_command_error(
                    stdout, detail or stderr, rc=rc, timed_out=timed_out
                )

        self._run_async(
            ["pkexec", "python3", "-c", script],
            "Certainty mentése...",
            done,
            timeout=PKEXEC_TIMEOUT,
        )

    # ---------- ujjlenyomat ----------
    def _enroll_fp(self):
        finger = self.finger_cb.currentText()
        QMessageBox.information(
            self,
            "Ujjlenyomat",
            f"Érintsd meg többször az olvasót ({finger})!",
        )

        def done(rc, stdout, stderr, timed_out):
            if rc == 0:
                self._set_status("Ujjlenyomat rögzítve.")
                QMessageBox.information(
                    self, "Kész", stdout or "Ujjlenyomat rögzítve."
                )
            else:
                self._show_command_error(
                    stdout, stderr, rc=rc, timed_out=timed_out
                )

        self._run_async(
            ["fprintd-enroll", "-f", finger],
            "Ujjlenyomat rögzítése...",
            done,
            timeout=FINGERPRINT_ENROLL_TIMEOUT,
        )

    def _clear_fp(self):
        answer = QMessageBox.question(
            self,
            "Ujjlenyomatok törlése",
            "Biztosan törlöd az összes rögzített ujjlenyomatot?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        def done(rc, stdout, stderr, timed_out):
            if rc == 0:
                self._set_status("Ujjlenyomatok törölve.")
                QMessageBox.information(
                    self, "Kész", stdout or "Ujjlenyomatok törölve."
                )
            else:
                self._show_command_error(
                    stdout, stderr, rc=rc, timed_out=timed_out
                )

        self._run_async(
            ["fprintd-delete", current_user()],
            "Ujjlenyomatok törlése...",
            done,
            timeout=60,
        )

    # ---------- PAM ----------
    def _save_pam(self):
        if not self.fingerprint_probe_done:
            # Az ujjlenyomat-ellenőrzés végéig nem tudjuk, kell-e
            # pam_fprintd sor; mentés ilyenkor csendben törölhetné.
            self._set_status(
                "Várj az ujjlenyomat-ellenőrzés befejezésére.",
                error=True,
            )
            return
        self.global_howdy = detect_global_howdy_pam()
        lines_to_add = []
        if self.ir_dev and shutil.which("howdy"):
            module = preferred_howdy_module(self.global_howdy)
            lines_to_add.append(
                f"auth sufficient {module} {PAM_MARKER}"
            )
        if self.has_fp:
            lines_to_add.append(
                f"auth sufficient pam_fprintd.so {PAM_MARKER}"
            )

        selected = {
            key: cb.isChecked() for key, cb in self.pam_checks.items()
        }
        # PAM_TARGETS values are (label, [paths]) tuples; the helper
        # unpacks them.  Iterating the tuple as the file list here used
        # to pass the inner list to os.path.isfile() and crash on Save.
        missing_selected = missing_selected_pam_files(selected)
        if missing_selected:
            message = (
                "A kiválasztott PAM-fájl nem létezik; semmi nem "
                "módosult: " + ", ".join(missing_selected)
            )
            self._set_status(message, error=True)
            QMessageBox.warning(self, "Hiba", message)
            return
        if any(selected.values()) and not lines_to_add:
            message = (
                "Nincs elérhető biometrikus PAM-modul; semmi nem módosult."
            )
            self._set_status(message, error=True)
            QMessageBox.warning(self, "Hiba", message)
            return

        if self.global_howdy:
            active = [
                PAM_TARGETS[key][0]
                for key in PAM_TARGETS
                if selected.get(key)
            ]
            inactive = [
                PAM_TARGETS[key][0]
                for key in PAM_TARGETS
                if not selected.get(key)
            ]
            question = (
                "Átállítod a globális Howdyt célzott célokra?\n"
                "Globális sor törlése innen: "
                + ", ".join(sorted(self.global_howdy))
                + "\nCsak itt lesz aktív: "
                + (", ".join(active) or "sehol")
                + "\nJelszó marad: "
                + (", ".join(inactive) or "nincs")
                + " (kézi PAM-sor kivételével)"
                + "\nMentés + visszaellenőrzés; hiba esetén visszaállítás. "
                "Csomagfrissítés visszaállíthatja a globális sort."
            )
            answer = QMessageBox.question(
                self, "Globális Howdy átállítása", question
            )
            if answer != QMessageBox.StandardButton.Yes:
                self._set_status(
                    "Az átállítás megszakítva; a globális Howdy továbbra "
                    "is aktív."
                )
                return

        script = build_pam_patch_script(selected, lines_to_add)

        def done(rc, stdout, stderr, timed_out):
            result = parse_json_result(stdout)
            if rc == 0 and result is not None:
                lines = []
                if result.get("global_removed"):
                    lines.append(
                        "A globális common-auth Howdy-sor eltávolítva és "
                        "visszaellenőrizve: "
                        + ", ".join(result.get("global_changed") or [])
                    )
                else:
                    lines.append(
                        "Nincs globális common-auth Howdy-sor."
                    )
                scoped_active = result.get("scoped_active") or []
                scoped_inactive = result.get("scoped_inactive") or []
                lines.append(
                    "Célzott biometrikus feloldás aktív: "
                    + (
                        ", ".join(
                            f"{PAM_TARGETS[key][0]} "
                            f"({', '.join(f for f in PAM_TARGETS[key][1] if os.path.isfile(f))})"
                            for key in scoped_active
                            if key in PAM_TARGETS
                        )
                        or "sehol"
                    )
                )
                lines.append(
                    "Célzott biometrikus feloldás inaktív: "
                    + (
                        ", ".join(
                            f"{PAM_TARGETS[key][0]} "
                            f"({', '.join(f for f in PAM_TARGETS[key][1] if os.path.isfile(f))})"
                            for key in scoped_inactive
                            if key in PAM_TARGETS
                        )
                        or "nincs"
                    )
                )
                if result.get("changed"):
                    lines.append(
                        "Módosítva: " + ", ".join(result["changed"])
                    )
                if result.get("unchanged"):
                    lines.append(
                        "Már rendben volt: "
                        + ", ".join(result["unchanged"])
                    )
                if result.get("manual_active"):
                    lines.append(
                        "Már aktív kézi PAM-sorral: "
                        + ", ".join(result["manual_active"])
                    )
                if result.get("manual_remaining"):
                    lines.append(
                        "Kézi PAM-sor érintetlenül maradt: "
                        + ", ".join(result["manual_remaining"])
                    )
                message = "\n".join(lines)
                self.global_howdy = detect_global_howdy_pam()
                QMessageBox.information(self, "Kész", message)
                self._rebuild_preserving_state()
                self._set_status(message)
            else:
                detail = ""
                if result:
                    detail = str(result.get("error") or "")
                    missing = result.get("missing_selected") or []
                    if missing:
                        detail += "\nHiányzik: " + ", ".join(missing)
                self._show_command_error(
                    stdout, detail or stderr, rc=rc, timed_out=timed_out
                )

        self._run_async(
            ["pkexec", "python3", "-c", script],
            "PAM-beállítások mentése...",
            done,
            timeout=PKEXEC_TIMEOUT,
        )

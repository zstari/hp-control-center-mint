"""Headless GUI flow tests (offscreen Qt, mocked workers/commands).

Skipped automatically when PyQt6 is unavailable.  On the target Mint
machine:  QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:
    from PyQt6.QtCore import QObject, QTimer, pyqtSignal
    from PyQt6.QtWidgets import QApplication, QMessageBox, QScrollArea

    HAVE_QT = True
except ImportError:
    HAVE_QT = False


def _load_main_module():
    spec = importlib.util.spec_from_file_location(
        "hp_control_mint_gui", ROOT / "hp-control-mint.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(HAVE_QT, "PyQt6 not available")
class GuiBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)
        cls.messages = []
        cls._orig_boxes = {}
        for name in ("information", "warning", "question"):
            cls._orig_boxes[name] = getattr(QMessageBox, name)
            setattr(
                QMessageBox,
                name,
                staticmethod(
                    lambda *a, _n=name, **k: (
                        cls.messages.append((_n, a[1:])),
                        QMessageBox.StandardButton.Yes,
                    )[1]
                ),
            )
        cls.H = _load_main_module()
        import biometrics_mint as BIO

        cls.BIO = BIO

    @classmethod
    def tearDownClass(cls):
        for name, func in cls._orig_boxes.items():
            setattr(QMessageBox, name, func)

    def pump(self, seconds=0.4):
        end = time.time() + seconds
        while time.time() < end:
            self.app.processEvents()
            time.sleep(0.01)

    def make_window(self):
        H = self.H
        H.collect_slow_snapshot = lambda: {
            "wifi_on": True,
            "bt_on": False,
            "mic_muted": False,
            "brightness": (55, 100),
            "als_active": False,
            "kbd": (1, 2),
            "audio": ([("sink1", "Speakers"), ("sink2", "HDMI")], "sink2"),
            "wifi_info": "Home<Net> (80%)",
            "local_ip": "192.168.1.5",
            "power_profile": "balanced",
        }
        win = H.HPControlCenter()
        win.show()
        self.pump(0.6)
        self.addCleanup(win.close)
        return win

class GuiFlowTests(GuiBase):
    def test_startup_pages_and_scroll_areas(self):
        win = self.make_window()
        self.assertEqual(win.stack.count(), 5)
        for i in range(5):
            self.assertIsInstance(win.stack.widget(i), QScrollArea)
            win.switch_page(i)
            self.pump(0.2)
            self.assertEqual(
                [b.isChecked() for b in win.nav_buttons],
                [j == i for j in range(5)],
            )
        win.switch_page(0)
        self.pump(0.3)
        self.assertTrue(win.btn_wifi.isChecked())
        self.assertEqual(win.cmb_audio.currentIndex(), 1)
        # SSID HTML is escaped in the hardware label.
        self.assertIn("Home&lt;Net&gt;", win.live_hw_label.text())

    def test_refresh_gate_recovers_after_hidden_completion(self):
        win = self.make_window()
        release = threading.Event()
        calls = []

        def slow_snapshot():
            calls.append(1)
            release.wait(5)
            return {}

        self.H.collect_slow_snapshot = slow_snapshot
        win.refresh_controls_async()
        self.pump(0.1)
        self.assertTrue(win._refresh_gate.running)
        win.refresh_controls_async()  # coalesced pending
        win.hide()
        self.pump(0.1)
        win.refresh_controls_async()  # request while hidden
        release.set()
        self.pump(0.6)
        self.assertFalse(
            win._refresh_gate.running,
            "refresh gate stuck after hidden completion",
        )
        win.show()
        self.pump(0.5)
        self.assertGreaterEqual(len(calls), 2)
        release.set()
        self.pump(0.4)

    def test_rejected_toggle_reverts_button(self):
        win = self.make_window()
        win._action_running = True
        win.btn_wifi.setChecked(True)
        # Simulate the click flipping the button off, action rejected.
        win.btn_wifi.setChecked(False)
        win.toggle_wifi(False)
        self.assertTrue(win.btn_wifi.isChecked())
        win._action_running = False

    def test_unknown_snapshot_keeps_previous_toggle_state(self):
        win = self.make_window()
        self.assertTrue(win.btn_wifi.isChecked())
        win._apply_slow_snapshot({"wifi_on": None})
        self.assertTrue(win.btn_wifi.isChecked())


    def test_every_control_action_mocked(self):
        win = self.make_window()
        H = self.H
        commands = []

        def fake_run_cmd(cmd, timeout=3):
            commands.append(list(cmd))
            if cmd[:2] == ["busctl", "get-property"]:
                return 0, 's "performance"', ""
            if cmd[:3] == ["pactl", "list", "short"]:
                return 0, "42\t55\tprotocol\n", ""
            return 0, "", ""

        orig_run_cmd = H.run_cmd
        orig_collect = H.collect_updates
        H.run_cmd = fake_run_cmd
        H.collect_updates = lambda: "updates-ok"
        spawned = []
        win._spawn_detached = lambda cmd, msg: spawned.append(list(cmd)) or True
        terminal = []
        win.run_in_terminal = lambda cmd: terminal.append(cmd)
        try:
            win.btn_wifi.click(); self.pump(0.3)
            win.btn_bt.click(); self.pump(0.3)
            win.btn_mic.click(); self.pump(0.3)
            win.btn_br_auto.click(); self.pump(0.3)
            win.kbd_buttons[2].click(); self.pump(0.3)
            win.prof_buttons["performance"].click(); self.pump(0.3)
            win.cmb_audio.activated.emit(0); self.pump(0.3)
            win.sld_bright.setValue(70); self.pump(0.8)
            win.switch_page(4)
            win.btn_check.click(); self.pump(0.5)
            self.assertEqual(win.update_log.toPlainText(), "updates-ok")
            # Terminal buttons + power buttons by label.
            from PyQt6.QtWidgets import QPushButton

            for btn in win.findChildren(QPushButton):
                text = btn.text()
                if "terminál" in text or "Frissítéskezelő" in text:
                    btn.click()
                elif "Újraindítás" in text or "Hibernálás" in text or "Alvás" in text:
                    btn.click()
            self.pump(0.3)
        finally:
            H.run_cmd = orig_run_cmd
            H.collect_updates = orig_collect
        flat = [" ".join(c) for c in commands]
        self.assertTrue(any("nmcli radio wifi off" in c for c in flat), flat)
        self.assertTrue(any("bluetoothctl power on" in c for c in flat), flat)
        self.assertTrue(any("wpctl set-mute" in c for c in flat), flat)
        self.assertTrue(any("systemctl --user enable --now" in c for c in flat), flat)
        self.assertTrue(any("SetBrightness" in c for c in flat), flat)
        self.assertTrue(any("set-default-sink sink1" in c for c in flat), flat)
        self.assertTrue(any("move-sink-input 42 sink1" in c for c in flat), flat)
        self.assertTrue(any("brightnessctl" in c and "70%" in c for c in flat), flat)
        self.assertGreaterEqual(len(terminal), 3)
        for cmd in terminal:
            check = subprocess.run(
                ["bash", "-n"], input=cmd, capture_output=True, text=True
            )
            self.assertEqual(check.returncode, 0, cmd)
        self.assertTrue(spawned)

    def test_brightness_value_not_lost_when_timer_fires_early(self):
        win = self.make_window()
        commands = []
        orig = self.H.run_cmd
        self.H.run_cmd = lambda cmd, timeout=3: (
            commands.append(list(cmd)), (0, "", "")
        )[1]
        try:
            win._brightness_debouncer.submit(70)
            win._apply_pending_brightness()  # not due yet
            self.assertTrue(win._brightness_timer.isActive())
            self.pump(0.8)
        finally:
            self.H.run_cmd = orig
        self.assertTrue(
            any("brightnessctl" in c and "70%" in c for c in commands),
            commands,
        )


class FakeWorker(QObject if HAVE_QT else object):
    if HAVE_QT:
        done = pyqtSignal(int, str, str, bool)
        finished = pyqtSignal()
    results = []
    delay_ms = 10

    def __init__(self, cmd, timeout=30, parent=None):
        super().__init__(parent)
        self.cmd = cmd
        self._running = False

    def isRunning(self):
        return self._running

    def start(self):
        self._running = True
        result = (
            FakeWorker.results.pop(0)
            if FakeWorker.results
            else (0, "", "", False)
        )

        def emit():
            self.done.emit(*result)
            self._running = False
            self.finished.emit()

        QTimer.singleShot(FakeWorker.delay_ms, emit)

    def wait(self, _ms=0):
        return True


@unittest.skipUnless(HAVE_QT, "PyQt6 not available")
class BiometricsGuiTests(GuiBase):
    def make_biometrics(self):
        BIO = self.BIO
        import pam_biometrics_mint as PAM

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        for name in ("lightdm", "cinnamon", "sudo", "common-auth"):
            (d / name).write_text("@include common-auth\n")
        self.pam_dir = d
        self._saved = {
            key: getattr(BIO, key)
            for key in (
                "PAM_TARGETS",
                "detect_ir_camera",
                "detect_tpm",
                "detect_global_howdy_pam",
                "missing_selected_pam_files",
                "build_pam_patch_script",
                "CommandWorker",
            )
        }
        self._saved_which = BIO.shutil.which
        BIO.PAM_TARGETS = {
            "login": ("Login", [str(d / "lightdm")]),
            "lock": ("Lock", [str(d / "cinnamon"), str(d / "cinnamon-screensaver")]),
            "sudo": ("Sudo", [str(d / "sudo")]),
        }
        BIO.detect_ir_camera = lambda: ("/dev/video2", "HP IR Camera")
        BIO.detect_tpm = lambda: True
        BIO.detect_global_howdy_pam = lambda paths=None: {}
        BIO.missing_selected_pam_files = (
            lambda sel: PAM.missing_selected_pam_files(sel, BIO.PAM_TARGETS)
        )
        BIO.build_pam_patch_script = lambda sel, lines: PAM.build_pam_patch_script(
            sel, lines, BIO.PAM_TARGETS, global_files=[str(d / "common-auth")]
        )
        BIO.shutil.which = (
            lambda x: "/usr/bin/howdy" if x == "howdy" else None
        )
        BIO.CommandWorker = FakeWorker
        self.addCleanup(self._restore_biometrics)
        FakeWorker.results = [(1, "", "no perm", False)]
        FakeWorker.delay_ms = 10
        widget = BIO.BiometricsWidget()
        self.pump(0.4)
        return widget

    def _restore_biometrics(self):
        BIO = self.BIO
        for key, value in self._saved.items():
            setattr(BIO, key, value)
        BIO.shutil.which = self._saved_which

    def test_auto_refresh_does_not_disable_controls(self):
        widget = self.make_biometrics()
        # After the initial auto refresh, controls are usable and the
        # placeholder explains the pkexec refresh.
        self.assertTrue(widget.btn_save_pam.isEnabled())
        self.assertIn("Frissítés", widget.face_list.item(0).text())

    def test_pam_save_success_and_cancel_message(self):
        widget = self.make_biometrics()
        pam_result = {
            "changed": [str(self.pam_dir / "lightdm")],
            "unchanged": [],
            "global_removed": False,
            "global_changed": [],
            "scoped_active": ["login", "lock"],
            "scoped_inactive": ["sudo"],
            "manual_active": [],
            "manual_remaining": [],
        }
        FakeWorker.results = [
            (0, json.dumps(pam_result), "", False),
            (1, "", "no perm", False),  # auto refresh after rebuild
        ]
        widget.pam_checks["login"].setChecked(True)
        widget.pam_checks["lock"].setChecked(True)
        widget._save_pam()
        self.pump(0.6)
        info = [m for m in self.messages if m[0] == "information"]
        self.assertTrue(info)
        text = str(info[-1])
        # Missing cinnamon-screensaver must not be listed as active file.
        self.assertNotIn("cinnamon-screensaver", text)

        FakeWorker.results = [(126, "", "", False)]
        widget._save_pam()
        self.pump(0.4)
        self.assertIn("megszakítva", widget.operation_status.text())

    def test_pam_save_blocked_until_fingerprint_probe_done(self):
        widget = self.make_biometrics()
        widget.fingerprint_probe_done = False
        FakeWorker.results = [(0, "{}", "", False)]
        widget._save_pam()
        self.pump(0.2)
        self.assertIn("ujjlenyomat", widget.operation_status.text())
        self.assertEqual(len(FakeWorker.results), 1)  # nothing ran

    def test_face_name_validation(self):
        BIO = self.BIO
        self.assertTrue(BIO.valid_face_name("Alap"))
        self.assertFalse(BIO.valid_face_name("-y"))
        self.assertFalse(BIO.valid_face_name("x" * 65))
        self.assertFalse(BIO.valid_face_name("a\nb"))


    def test_certainty_save_and_delete_face(self):
        widget = self.make_biometrics()
        FakeWorker.results = [
            (0, json.dumps({"certainty": 3.7, "changed": True}), "", False)
        ]
        widget.cert_spin.setValue(3.7)
        widget._save_certainty()
        self.pump(0.4)
        self.assertEqual(widget._saved_certainty, 3.7)
        self.assertIn("3.7", widget.operation_status.text())

        widget._populate_faces("1 Alap\n2 Szemüveg\n")
        widget.face_list.setCurrentRow(0)
        FakeWorker.results = [
            (0, "---LIST---\n2 Szemüveg\n", "", False)
        ]
        widget._del_face()
        self.pump(0.4)
        self.assertEqual(widget.face_list.count(), 1)
        self.assertIn("Szemüveg", widget.face_list.item(0).text())

    def test_howdy_install_script_is_valid_bash_and_keeps_certainty(self):
        widget = self.make_biometrics()
        captured = {}
        orig = self.BIO.run_in_terminal
        self.BIO.run_in_terminal = lambda cmd: (captured.update(cmd=cmd), (True, ""))[1]
        try:
            widget._install_howdy()
        finally:
            self.BIO.run_in_terminal = orig
        script = captured["cmd"]
        self.assertNotIn("certainty = 4.2", script)
        self.assertIn("device_path = /dev/video2", script)
        check = subprocess.run(
            ["bash", "-n"], input=script, capture_output=True, text=True
        )
        self.assertEqual(check.returncode, 0, check.stderr)

    def test_enroll_dialog_success_and_invalid_name(self):
        BIO = self.BIO
        self.make_biometrics()  # installs fakes incl. CommandWorker

        class FakeCameraWorker(QObject):
            frame_ready = pyqtSignal(object)
            failed = pyqtSignal(str)

            def __init__(self, device, parent=None):
                super().__init__(parent)
                self.device = device

            def start(self):
                pass

            def stop(self):
                pass

            def wait(self, _ms=0):
                return True

            def isRunning(self):
                return False

        orig_camera = BIO.CameraWorker
        BIO.CameraWorker = FakeCameraWorker
        try:
            dlg = BIO.FaceEnrollDialog("/dev/video2")
            dlg.name_edit.setText("-bad")
            dlg._start_enroll()
            self.assertIn("Érvénytelen", dlg.status_lbl.text())
            dlg.name_edit.setText("Alap")
            FakeWorker.results = [
                (0, "added\n---LIST---\n1 Alap\n", "", False)
            ]
            dlg._start_enroll()
            self.pump(0.5)
            self.assertEqual(dlg.result(), dlg.DialogCode.Accepted)
            self.assertIn("1 Alap", dlg.list_output)
        finally:
            BIO.CameraWorker = orig_camera

    def test_camera_worker_frames_and_release(self):
        import async_tasks_mint as ASYNC

        class FakeFrame:
            shape = (2, 2, 3)
            data = bytes([10, 20, 30] * 4)

        class FakeCapture:
            def __init__(self):
                self.released = False

            def isOpened(self):
                return True

            def set(self, *_a):
                return True

            def read(self):
                return True, FakeFrame()

            def release(self):
                self.released = True

        capture = FakeCapture()

        class FakeCv2:
            CAP_V4L2 = 200
            CAP_PROP_BUFFERSIZE = 38
            COLOR_GRAY2RGB = 1
            COLOR_BGR2RGB = 2
            COLOR_BGRA2RGB = 3

            @staticmethod
            def VideoCapture(device, backend=None):
                return capture

            @staticmethod
            def cvtColor(frame, _code):
                return frame

            @staticmethod
            def flip(frame, _code):
                return frame

        orig_cv2 = ASYNC.cv2
        ASYNC.cv2 = FakeCv2
        try:
            worker = ASYNC.CameraWorker("/dev/video2")
            frames = []
            worker.frame_ready.connect(frames.append)
            worker.start()
            self.pump(0.4)
            self.assertTrue(frames)
            self.assertTrue(ASYNC.stop_camera_worker(worker, timeout_ms=3000))
            self.assertTrue(capture.released)
        finally:
            ASYNC.cv2 = orig_cv2


if __name__ == "__main__":
    unittest.main()

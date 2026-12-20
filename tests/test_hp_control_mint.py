import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import async_tasks_mint as ASYNC
import pam_biometrics_mint as PAM

HOWDY_LINE = (
    "auth sufficient /usr/lib/security/howdy/pam_howdy.so # HOWDY-GUI-MINT"
)
GLOBAL_HOWDY_LINE = (
    "auth\t[success=2 default=ignore]\t"
    "/usr/lib/security/howdy/pam_howdy.so"
)
LEGACY_LINE = "auth sufficient pam_howdy.so # HP-CONTROL-MINT-BIO"


def run_script(script):
    return subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=10,
    )


class AsyncHelperTests(unittest.TestCase):
    def test_command_success_and_failure(self):
        rc, stdout, stderr, timed_out = ASYNC.run_command_sync(
            [sys.executable, "-c", "print('ok')"], timeout=5
        )
        self.assertEqual((rc, stdout, timed_out), (0, "ok", False))
        rc, stdout, stderr, timed_out = ASYNC.run_command_sync(
            [sys.executable, "-c", "raise SystemExit(7)"], timeout=5
        )
        self.assertEqual(rc, 7)
        self.assertFalse(timed_out)

    def test_timeout_kills_process_group_promptly(self):
        started = time.monotonic()
        rc, stdout, stderr, timed_out = ASYNC.run_command_sync(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            timeout=0.2,
        )
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(rc, 124)
        self.assertTrue(timed_out)
        self.assertIn("időtúllépés", stderr)

    def test_refresh_gate_coalesces_without_overlap(self):
        gate = ASYNC.RefreshGate()
        self.assertTrue(gate.try_start())
        self.assertFalse(gate.try_start())
        self.assertFalse(gate.try_start())
        self.assertTrue(gate.pending)
        # One coalesced rerun is due; gate stays running for it.
        self.assertTrue(gate.finish())
        self.assertTrue(gate.running)
        self.assertFalse(gate.pending)
        self.assertFalse(gate.finish())
        self.assertFalse(gate.running)
        self.assertTrue(gate.try_start())

    def test_brightness_debouncer_keeps_only_latest(self):
        debouncer = ASYNC.LatestValueDebouncer(delay=0.25)
        debouncer.submit(30, now=100.0)
        debouncer.submit(55, now=100.1)
        debouncer.submit(80, now=100.2)
        self.assertIsNone(debouncer.pop_due(now=100.4))
        self.assertEqual(debouncer.pop_due(now=100.45), 80)
        self.assertFalse(debouncer.pending)


class PamPatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.lightdm = self.dir / "lightdm"
        # Real Mint 27: cinnamon exists, cinnamon-screensaver does not.
        self.lock = self.dir / "cinnamon"
        self.lock_fallback = self.dir / "cinnamon-screensaver"
        self.sudo = self.dir / "sudo"
        self.login = self.dir / "login"
        self.common_auth = self.dir / "common-auth"
        for path in (self.lightdm, self.lock, self.sudo, self.login):
            path.write_text(
                "# comment\n@include common-auth\n"
                "account required pam_unix.so\n"
            )
        self.common_auth.write_text(
            "# pam-auth-update generated\n"
            "auth [success=1 default=ignore] pam_unix.so nullok try_first_pass\n"
            "auth requisite pam_deny.so\n"
            "auth required pam_permit.so\n"
        )
        self.targets = {
            "login": [str(self.lightdm)],
            "lock": [str(self.lock), str(self.lock_fallback)],
            "sudo": [str(self.sudo)],
        }

    def tearDown(self):
        self.tmp.cleanup()

    def patch(self, selected, lines=None):
        script = PAM.build_pam_patch_script(
            selected,
            [HOWDY_LINE] if lines is None else lines,
            self.targets,
            global_files=[str(self.common_auth)],
        )
        result = run_script(script)
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        return result, payload

    def test_real_mint_lock_target_is_cinnamon(self):
        self.assertEqual(
            PAM.PAM_TARGETS["lock"][1][0], "/etc/pam.d/cinnamon"
        )
        self.assertEqual(
            PAM.PAM_TARGETS["lock"][1][1],
            "/etc/pam.d/cinnamon-screensaver",
        )

    def test_lock_uses_cinnamon_when_screensaver_missing(self):
        login_before = self.login.read_text()
        result, payload = self.patch(
            {"login": False, "lock": True, "sudo": False}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(payload["changed"], [str(self.lock)])
        self.assertEqual(payload["scoped_active"], ["lock"])
        text = self.lock.read_text()
        self.assertEqual(text.count(HOWDY_LINE), 1)
        self.assertLess(text.index(HOWDY_LINE), text.index("@include"))
        self.assertFalse(self.lock_fallback.exists())
        backup = Path(str(self.lock) + PAM.PAM_BACKUP_SUFFIX)
        self.assertTrue(backup.exists())
        self.assertNotIn(HOWDY_LINE, backup.read_text())
        self.assertEqual(self.login.read_text(), login_before)

        backup_before = backup.read_text()
        result, payload = self.patch(
            {"login": False, "lock": True, "sudo": False}
        )
        self.assertEqual(result.returncode, 0)
        self.assertIn(str(self.lock), payload["unchanged"])
        self.assertEqual(backup.read_text(), backup_before)

    def test_global_migrates_to_login_and_cinnamon_lock_only(self):
        self.common_auth.write_text(
            "# pam-auth-update generated\n"
            + GLOBAL_HOWDY_LINE
            + "\nauth [success=1 default=ignore] pam_unix.so nullok try_first_pass\n"
            "auth requisite pam_deny.so\n"
            "auth required pam_permit.so\n"
            "# manual note mentioning pam_howdy.so must stay\n"
        )
        found = PAM.detect_global_howdy_pam([str(self.common_auth)])
        self.assertEqual(list(found), [str(self.common_auth)])
        self.assertEqual(
            PAM.preferred_howdy_module(found),
            "/usr/lib/security/howdy/pam_howdy.so",
        )

        result, payload = self.patch(
            {"login": True, "lock": True, "sudo": False}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(payload["global_removed"])
        self.assertEqual(payload["scoped_active"], ["login", "lock"])
        self.assertEqual(payload["scoped_inactive"], ["sudo"])
        common = self.common_auth.read_text()
        self.assertNotIn("/usr/lib/security/howdy/pam_howdy.so", common)
        self.assertIn("pam_unix.so", common)
        self.assertIn("# manual note mentioning pam_howdy.so must stay", common)
        self.assertEqual(self.lightdm.read_text().count(HOWDY_LINE), 1)
        self.assertEqual(self.lock.read_text().count(HOWDY_LINE), 1)
        self.assertNotIn("pam_howdy.so", self.sudo.read_text())

    def test_backup_common_auth_is_not_global_howdy(self):
        # Live regression (shared with Howdy GUI Mint): a clean
        # common-auth plus common-auth.bak-howdy-gui-mint containing the
        # removed global line is NOT active global Howdy.  No warning /
        # migration state, and the root patcher must not touch backups.
        backup = self.dir / "common-auth.bak-howdy-gui-mint"
        backup.write_text(GLOBAL_HOWDY_LINE + "\n")
        variants = [
            self.dir / "common-auth.bak-hp-control-mint",
            self.dir / "common-auth.dpkg-old",
            self.dir / "common-auth.tmp",
            self.dir / "common-session.bak-howdy-gui-mint",
        ]
        for path in variants:
            path.write_text(GLOBAL_HOWDY_LINE + "\n")
        supplied = [str(self.common_auth), str(backup)] + [
            str(path) for path in variants
        ]
        self.assertEqual(PAM.detect_global_howdy_pam(supplied), {})
        self.assertEqual(
            PAM.canonical_global_pam_files(str(self.dir)),
            [
                str(self.dir / name)
                for name in (
                    "common-auth",
                    "common-account",
                    "common-password",
                    "common-session",
                    "common-session-noninteractive",
                )
            ],
        )

        backup_before = backup.read_text()
        script = PAM.build_pam_patch_script(
            {"login": True, "lock": True, "sudo": False},
            [HOWDY_LINE],
            self.targets,
            global_files=supplied,
        )
        self.assertNotIn("glob.", script)
        self.assertNotIn("common-*", script)
        result = run_script(script)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(payload["global_checked"], [str(self.common_auth)])
        self.assertFalse(payload["global_removed"])
        self.assertEqual(payload["global_changed"], [])
        self.assertEqual(payload["scoped_active"], ["login", "lock"])
        self.assertEqual(payload["scoped_inactive"], ["sudo"])
        self.assertEqual(backup.read_text(), backup_before)
        self.assertFalse(
            Path(str(backup) + PAM.PAM_BACKUP_SUFFIX).exists()
        )
        for path in variants:
            self.assertEqual(path.read_text(), GLOBAL_HOWDY_LINE + "\n")

    def test_missing_all_lock_candidates_changes_nothing(self):
        self.common_auth.write_text(
            GLOBAL_HOWDY_LINE + "\nauth required pam_permit.so\n"
        )
        common_before = self.common_auth.read_text()
        lightdm_before = self.lightdm.read_text()
        self.lock.unlink()
        result, payload = self.patch(
            {"login": True, "lock": True, "sudo": False}
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(
            set(payload["missing_selected"]),
            {str(self.lock), str(self.lock_fallback)},
        )
        self.assertEqual(self.common_auth.read_text(), common_before)
        self.assertEqual(self.lightdm.read_text(), lightdm_before)
        self.assertFalse(
            Path(str(self.common_auth) + PAM.PAM_BACKUP_SUFFIX).exists()
        )

    def test_legacy_hp_marker_is_migrated_to_shared_marker(self):
        self.lock.write_text(LEGACY_LINE + "\n@include common-auth\n")
        result, payload = self.patch(
            {"login": False, "lock": True, "sudo": False}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = self.lock.read_text()
        self.assertNotIn("# HP-CONTROL-MINT-BIO", text)
        self.assertEqual(text.count(HOWDY_LINE), 1)

    def test_unselect_removes_shared_and_legacy_preserves_manual(self):
        manual = "auth sufficient pam_howdy.so\n"
        self.lock.write_text(
            manual + HOWDY_LINE + "\n" + LEGACY_LINE + "\n@include common-auth\n"
        )
        result, payload = self.patch(
            {"login": False, "lock": False, "sudo": False}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = self.lock.read_text()
        self.assertIn(manual, text)
        self.assertNotIn(PAM.PAM_MARKER, text)
        self.assertNotIn("# HP-CONTROL-MINT-BIO", text)
        self.assertTrue(payload["manual_remaining"])

    def test_manual_module_not_duplicated(self):
        self.lock.write_text(
            "auth sufficient pam_howdy.so\n@include common-auth\n"
        )
        result, payload = self.patch(
            {"login": False, "lock": True, "sudo": False}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.lock.read_text().count("pam_howdy.so"), 1)
        self.assertTrue(payload["manual_active"])


class PamTargetStructureTests(unittest.TestCase):
    """Regression: PAM_TARGETS values are (label, [paths]) tuples.

    Iterating a value as if it were the file list passes the inner list
    to os.path.isfile() and crashes Save with TypeError (the Howdy GUI
    Mint bug).  These tests use the exact tuple structure everywhere.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.lightdm = self.dir / "lightdm"
        self.lock = self.dir / "cinnamon"
        self.lock_fallback = self.dir / "cinnamon-screensaver"
        self.sudo = self.dir / "sudo"
        self.common_auth = self.dir / "common-auth"
        for path in (self.lightdm, self.lock, self.sudo, self.common_auth):
            path.write_text("@include common-auth\n")
        # Exact PAM_TARGETS shape: {key: (label, [path, ...])}.
        self.targets = {
            "login": ("Bejelentkezés (LightDM)", [str(self.lightdm)]),
            "lock": (
                "Záróképernyő feloldása (Cinnamon)",
                [str(self.lock), str(self.lock_fallback)],
            ),
            "sudo": ("Terminál rendszergazda (sudo)", [str(self.sudo)]),
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_selected_with_exact_tuple_structure(self):
        # cinnamon exists, cinnamon-screensaver does not: satisfiable.
        self.assertEqual(
            PAM.missing_selected_pam_files(
                {"login": True, "lock": True, "sudo": False},
                self.targets,
            ),
            [],
        )
        # Default targets argument is the real PAM_TARGETS tuple mapping;
        # nothing selected must not touch the filesystem or crash.
        self.assertEqual(
            PAM.missing_selected_pam_files(
                {"login": False, "lock": False, "sudo": False}
            ),
            [],
        )
        self.lock.unlink()
        self.assertEqual(
            PAM.missing_selected_pam_files(
                {"login": True, "lock": True, "sudo": False},
                self.targets,
            ),
            [str(self.lock), str(self.lock_fallback)],
        )
        # Unselected missing targets are not reported.
        self.assertEqual(
            PAM.missing_selected_pam_files(
                {"login": True, "lock": False, "sudo": False},
                self.targets,
            ),
            [],
        )

    def test_helpers_accept_exact_tuple_structure(self):
        self.lock.write_text(HOWDY_LINE + "\n@include common-auth\n")
        self.assertTrue(PAM.pam_has_own_line(self.targets["lock"]))
        self.assertFalse(PAM.pam_has_own_line(self.targets["login"]))
        self.sudo.write_text("auth sufficient pam_fprintd.so\n")
        self.assertTrue(
            PAM.pam_has_manual_module(self.targets["sudo"], "pam_fprintd.so")
        )
        self.assertEqual(
            PAM.normalize_pam_targets(self.targets),
            {
                "login": [str(self.lightdm)],
                "lock": [str(self.lock), str(self.lock_fallback)],
                "sudo": [str(self.sudo)],
            },
        )
        with self.assertRaises(TypeError):
            PAM.pam_target_files(("label", [123]))
        with self.assertRaises(TypeError):
            PAM.pam_target_files("/etc/pam.d/sudo")

    def test_root_payload_from_exact_tuple_structure(self):
        script = PAM.build_pam_patch_script(
            {"login": True, "lock": True, "sudo": False},
            [HOWDY_LINE],
            self.targets,
            global_files=[str(self.common_auth)],
        )
        # Labels must not leak into the root payload as pseudo-paths.
        self.assertNotIn("Bejelentkezés", script)
        result = run_script(script)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(payload["scoped_active"], ["login", "lock"])
        self.assertEqual(payload["scoped_inactive"], ["sudo"])
        self.assertNotIn("pam_howdy.so", self.sudo.read_text())

    def test_biometrics_save_does_not_iterate_tuple_as_files(self):
        source = (ROOT / "biometrics_mint.py").read_text(encoding="utf-8")
        self.assertNotIn("for key, files in PAM_TARGETS", source)
        self.assertIn("missing_selected_pam_files(selected)", source)
        # Checkbox construction unpacks (label, files); busy-state and
        # result labels index [1]/[0] explicitly.
        self.assertIn("for key, (label, files) in PAM_TARGETS.items()", source)
        self.assertIn("PAM_TARGETS[pam_key][1]", source)


class QtPlatformFallbackTests(unittest.TestCase):
    def test_wayland_without_plugin_falls_back_to_xcb(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"WAYLAND_DISPLAY": "wayland-1", "DISPLAY": ":0"}
            chosen = ASYNC.apply_qt_platform_fallback(
                env=env, plugin_dirs=[tmp], search_defaults=False
            )
            self.assertEqual(chosen, "xcb")
            self.assertEqual(env["QT_QPA_PLATFORM"], "xcb")

    def test_native_wayland_kept_when_plugin_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            platforms = Path(tmp) / "platforms"
            platforms.mkdir()
            (platforms / "libqwayland.so").write_bytes(b"")
            env = {"WAYLAND_DISPLAY": "wayland-1", "DISPLAY": ":0"}
            chosen = ASYNC.apply_qt_platform_fallback(
                env=env, plugin_dirs=[tmp], search_defaults=False
            )
            self.assertIsNone(chosen)
            self.assertNotIn("QT_QPA_PLATFORM", env)

    def test_x11_and_explicit_choice_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"DISPLAY": ":0"}
            self.assertIsNone(
                ASYNC.apply_qt_platform_fallback(
                    env=env, plugin_dirs=[tmp], search_defaults=False
                )
            )
            self.assertNotIn("QT_QPA_PLATFORM", env)
            env = {
                "WAYLAND_DISPLAY": "wayland-1",
                "DISPLAY": ":0",
                "QT_QPA_PLATFORM": "wayland",
            }
            self.assertIsNone(
                ASYNC.apply_qt_platform_fallback(
                    env=env, plugin_dirs=[tmp], search_defaults=False
                )
            )
            self.assertEqual(env["QT_QPA_PLATFORM"], "wayland")
            # No XWayland DISPLAY: nothing safe to fall back to.
            env = {"WAYLAND_DISPLAY": "wayland-1"}
            self.assertIsNone(
                ASYNC.apply_qt_platform_fallback(
                    env=env, plugin_dirs=[tmp], search_defaults=False
                )
            )


class _FakeCapture:
    def __init__(self, opened):
        self._opened = opened
        self.released = False
        self.settings = []

    def isOpened(self):
        return self._opened

    def set(self, prop, value):
        self.settings.append((prop, value))
        return True

    def release(self):
        self.released = True


class _FakeCv2:
    CAP_V4L2 = 200
    CAP_PROP_BUFFERSIZE = 38

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []
        self.captures = []

    def VideoCapture(self, device, backend=None):
        self.calls.append((device, backend))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        cap = _FakeCapture(outcome)
        self.captures.append(cap)
        return cap


class CameraOpenTests(unittest.TestCase):
    def test_v4l2_preferred_for_video_device(self):
        fake = _FakeCv2([True])
        cap = ASYNC.open_camera_capture(
            "/dev/video2", cv2_module=fake, sleep=lambda _s: None
        )
        self.assertIsNotNone(cap)
        self.assertEqual(fake.calls, [("/dev/video2", _FakeCv2.CAP_V4L2)])
        self.assertEqual(
            cap.settings, [(_FakeCv2.CAP_PROP_BUFFERSIZE, 1)]
        )
        self.assertFalse(cap.released)

    def test_bounded_v4l2_retries_then_one_default_fallback(self):
        fake = _FakeCv2([False, False, RuntimeError("busy"), True])
        sleeps = []
        cap = ASYNC.open_camera_capture(
            "/dev/video2", cv2_module=fake, sleep=sleeps.append
        )
        self.assertIsNotNone(cap)
        self.assertEqual(
            fake.calls,
            [
                ("/dev/video2", _FakeCv2.CAP_V4L2),
                ("/dev/video2", _FakeCv2.CAP_V4L2),
                ("/dev/video2", _FakeCv2.CAP_V4L2),
                ("/dev/video2", None),
            ],
        )
        # Backoff between attempts, failed captures released at once.
        self.assertEqual(sleeps, [0.15, 0.3, 0.6])
        self.assertTrue(all(c.released for c in fake.captures[:-1]))
        self.assertFalse(fake.captures[-1].released)

    def test_all_attempts_fail_releases_everything(self):
        fake = _FakeCv2([False, False, False, False])
        cap = ASYNC.open_camera_capture(
            "/dev/video2", cv2_module=fake, sleep=lambda _s: None
        )
        self.assertIsNone(cap)
        self.assertEqual(len(fake.calls), 4)
        self.assertTrue(all(c.released for c in fake.captures))

    def test_stop_aborts_before_opening(self):
        fake = _FakeCv2([True])
        cap = ASYNC.open_camera_capture(
            "/dev/video2",
            cv2_module=fake,
            should_stop=lambda: True,
            sleep=lambda _s: None,
        )
        self.assertIsNone(cap)
        self.assertEqual(fake.calls, [])


class CertaintyPatchTests(unittest.TestCase):
    def test_replace_insert_and_missing_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.ini"
            cfg.write_text("[core]\ncertainty = 4.2\n")
            result = run_script(PAM.build_certainty_patch_script(3.7, str(cfg)))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("certainty = 3.7", cfg.read_text())

            cfg.write_text("[core]\ndevice_path = /dev/video2\n")
            result = run_script(PAM.build_certainty_patch_script(4.5, str(cfg)))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("[core]\ncertainty = 4.5", cfg.read_text())

            result = run_script(
                PAM.build_certainty_patch_script(4.5, str(Path(tmp) / "no.ini"))
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn("error", json.loads(result.stdout.strip()))


    def test_section_aware_certainty_patch(self):
        # Cross-audit regression: same-named key in another section must
        # stay untouched, "[core] # comment" must not duplicate the
        # section, duplicate [core] keys collapse (configparser-safe).
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.ini"
            cfg.write_text(
                "[video]\ncertainty = 9.9\n"
                "[core] # main\ncertainty = 4.2\ncertainty = 4.3\n"
            )
            result = run_script(PAM.build_certainty_patch_script(3.7, str(cfg)))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            text = cfg.read_text()
            self.assertIn("[video]\ncertainty = 9.9", text)
            self.assertEqual(text.count("[core]"), 1)
            self.assertEqual(text.count("certainty = 3.7"), 1)
            self.assertNotIn("certainty = 4.2", text)
            self.assertNotIn("certainty = 4.3", text)


class InstallerDryRunTests(unittest.TestCase):
    def test_install_and_uninstall_in_temp_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ)
            env["HOME"] = tmp
            env["HP_CONTROL_INSTALL_DRY_RUN"] = "1"
            install = subprocess.run(
                ["bash", "install.sh"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(
                install.returncode, 0, install.stdout + install.stderr
            )
            home = Path(tmp)
            self.assertTrue(
                (home / ".local/bin/hp-control-mint.py").is_file()
            )
            data = home / ".local/share/hp-control-center-mint"
            for name in (
                "biometrics_mint.py",
                "bios_battery_mint.py",
                "als_brightness_mint.py",
                "async_tasks_mint.py",
                "pam_biometrics_mint.py",
            ):
                self.assertTrue((data / name).is_file(), name)
            unit = (
                home
                / ".config/systemd/user/hp-control-mint-als-brightness.service"
            )
            self.assertTrue(unit.is_file())
            # Qt Wayland plugin is checked/offered, never silently
            # installed; the desktop entry launches the program directly
            # (platform fallback is decided in the launcher, not pinned
            # to xcb in Exec, so native Wayland and X11 both work).
            self.assertIn("Qt Wayland plugin", install.stdout)
            desktop = (
                home
                / ".local/share/applications/hp-control-center-mint.desktop"
            ).read_text()
            self.assertIn(
                f'Exec="{tmp}/.local/bin/hp-control-mint.py"', desktop
            )
            self.assertIn("Opcionális rendszereszközök", install.stdout)
            self.assertNotIn("QT_QPA_PLATFORM", desktop)
            # Dry-run must not enable the ALS service.
            self.assertFalse(
                (
                    home
                    / ".config/systemd/user/graphical-session.target.wants"
                    / "hp-control-mint-als-brightness.service"
                ).exists()
            )

            uninstall = subprocess.run(
                ["bash", "uninstall.sh"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(
                uninstall.returncode,
                0,
                uninstall.stdout + uninstall.stderr,
            )
            self.assertFalse(
                (home / ".local/bin/hp-control-mint.py").exists()
            )
            self.assertFalse(data.exists())
            self.assertFalse(unit.exists())


class PamAuditRegressionTests(unittest.TestCase):
    """Bugs found in the full audit, each with a regression test."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.lightdm = self.dir / "lightdm"
        self.lock = self.dir / "cinnamon"
        self.sudo = self.dir / "sudo"
        self.common_auth = self.dir / "common-auth"
        self.targets = {
            "login": [str(self.lightdm)],
            "lock": [str(self.lock)],
            "sudo": [str(self.sudo)],
        }

    def tearDown(self):
        self.tmp.cleanup()

    def patch(self, selected, lines=None):
        script = PAM.build_pam_patch_script(
            selected,
            [HOWDY_LINE] if lines is None else lines,
            self.targets,
            global_files=[str(self.common_auth)],
        )
        result = run_script(script)
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        return result, payload

    def test_insert_after_requisite_guards_before_common_auth(self):
        # Face success (sufficient) must not skip pam_nologin / root
        # guard lines that precede @include common-auth in lightdm.
        self.lightdm.write_text(
            "auth requisite pam_nologin.so\n"
            "auth required pam_succeed_if.so user != root quiet_success\n"
            "@include common-auth\n"
            "account required pam_unix.so\n"
        )
        self.lock.write_text("@include common-auth\n")
        self.sudo.write_text("@include common-auth\n")
        self.common_auth.write_text("auth required pam_unix.so\n")
        result, payload = self.patch(
            {"login": True, "lock": False, "sudo": False}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = self.lightdm.read_text()
        self.assertLess(text.index("pam_nologin"), text.index(HOWDY_LINE))
        self.assertLess(text.index("pam_succeed_if"), text.index(HOWDY_LINE))
        self.assertLess(text.index(HOWDY_LINE), text.index("@include"))

    def test_commented_managed_line_is_not_active_and_comment_kept(self):
        self.lock.write_text(
            "# " + HOWDY_LINE + "\n"
            "# HOWDY-GUI-MINT was here (unrelated note)\n"
            "@include common-auth\n"
        )
        self.assertFalse(PAM.pam_has_own_line([str(self.lock)]))
        self.lightdm.write_text("@include common-auth\n")
        self.sudo.write_text("@include common-auth\n")
        self.common_auth.write_text("auth required pam_unix.so\n")
        result, payload = self.patch(
            {"login": False, "lock": True, "sudo": False}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = self.lock.read_text()
        self.assertEqual(text.count(HOWDY_LINE), 1)
        self.assertIn("# HOWDY-GUI-MINT was here (unrelated note)", text)

    def test_backup_path_directory_aborts_without_changes(self):
        self.lock.write_text("@include common-auth\n")
        self.lightdm.write_text("@include common-auth\n")
        self.sudo.write_text("@include common-auth\n")
        self.common_auth.write_text(
            GLOBAL_HOWDY_LINE + "\nauth required pam_unix.so\n"
        )
        # A directory where the lock backup would go: no file may change,
        # including the global common-auth migration.
        Path(str(self.lock) + PAM.PAM_BACKUP_SUFFIX).mkdir()
        before = {
            path: path.read_text()
            for path in (self.lock, self.lightdm, self.sudo, self.common_auth)
        }
        result, payload = self.patch(
            {"login": True, "lock": True, "sudo": False}
        )
        self.assertEqual(result.returncode, 1)
        self.assertFalse(payload["global_removed"])
        for path, text in before.items():
            self.assertEqual(path.read_text(), text, str(path))

    def test_ir_camera_name_matching(self):
        self.assertTrue(PAM.is_ir_camera_name("HP IR Camera"))
        self.assertTrue(PAM.is_ir_camera_name("Integrated Infrared Camera"))
        self.assertTrue(PAM.is_ir_camera_name("IR-Camera"))
        self.assertFalse(PAM.is_ir_camera_name("Mirror Camera"))
        self.assertFalse(PAM.is_ir_camera_name("Integrated Camera"))
        self.assertFalse(PAM.is_ir_camera_name("HP HD Camera"))

    def test_certainty_validation(self):
        for bad in (float("nan"), float("inf"), -1, 0, 1.9, 6.1, 10.5, "abc"):
            with self.assertRaises((ValueError, TypeError)):
                PAM.build_certainty_patch_script(bad, "/tmp/x.ini")
        self.assertEqual(PAM.validate_certainty(4.2), 4.2)


class AlsControllerTests(unittest.TestCase):
    def setUp(self):
        import als_brightness_mint as ALS

        self.ALS = ALS
        self.now = [0.0]
        self.applied = []
        self.fail = [False]

        def apply_pct(pct):
            if self.fail[0]:
                return False
            self.applied.append(pct)
            return True

        self.ctl = ALS.AlsController(apply_pct, clock=lambda: self.now[0])

    def test_parse_lux(self):
        self.assertEqual(
            self.ALS.parse_lux("Light changed: 123.4 (lux)"), 123.4
        )
        self.assertEqual(self.ALS.parse_lux("Light changed: 12,5"), 12.5)
        self.assertIsNone(self.ALS.parse_lux("Has ambient light"))

    def test_stale_pending_not_applied_after_fresh_deadband_reading(self):
        self.ctl.on_lux(100)          # applies 65%
        self.now[0] = 1.0
        self.ctl.on_lux(800)          # pending (inside interval)
        self.now[0] = 5.0
        self.ctl.on_lux(110)          # fresh, inside deadband
        self.assertIsNone(self.ctl.pending_lux)
        self.ctl.apply_pending()
        self.assertEqual(self.applied, [65])

    def test_pending_applied_after_interval(self):
        self.ctl.on_lux(100)
        self.now[0] = 1.0
        self.ctl.on_lux(800)
        self.now[0] = 4.5
        self.ctl.apply_pending()
        self.assertEqual(self.applied, [65, 100])

    def test_failed_apply_retries_instead_of_sticking(self):
        self.fail[0] = True
        self.ctl.on_lux(800)
        self.assertEqual(self.applied, [])
        self.assertIsNotNone(self.ctl.pending_lux)
        self.fail[0] = False
        self.now[0] = 5.0
        self.ctl.apply_pending()
        self.assertEqual(self.applied, [100])

    def test_preferred_backlight_device(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "acpi_video0").mkdir()
            (root / "intel_backlight").mkdir()
            self.assertEqual(
                self.ALS.preferred_backlight_device(tmp), "intel_backlight"
            )


class BiosHelperTests(unittest.TestCase):
    def test_find_attribute_and_auth_preference(self):
        import bios_battery_mint as BIOS

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("Battery Health Manager", "Backlit Keyboard Timeout"):
                attr = root / "attributes" / name
                attr.mkdir(parents=True)
                (attr / "current_value").write_text("x")
            for auth_name in ("User", "Admin"):
                auth = root / "authentication" / auth_name
                auth.mkdir(parents=True)
                (auth / "current_password").write_text("")
            old_base = BIOS.BASE
            BIOS.BASE = root
            try:
                self.assertEqual(
                    BIOS.find_attribute("Backlit keyboard timeout"),
                    "Backlit Keyboard Timeout",
                )
                self.assertIsNone(BIOS.find_attribute("Nonexistent"))
                self.assertEqual(
                    BIOS._auth_password_file().parent.name, "Admin"
                )
            finally:
                BIOS.BASE = old_base


class InstallerAuditTests(unittest.TestCase):
    def test_install_home_with_space_and_reinstall(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home with space"
            home.mkdir()
            env = dict(os.environ)
            env["HOME"] = str(home)
            env["HP_CONTROL_INSTALL_DRY_RUN"] = "1"
            for _ in range(2):  # fresh + reinstall/upgrade
                result = subprocess.run(
                    ["bash", "install.sh"], cwd=ROOT, env=env,
                    capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(
                    result.returncode, 0, result.stdout + result.stderr
                )
            desktop = (
                home
                / ".local/share/applications/hp-control-center-mint.desktop"
            ).read_text()
            self.assertIn(
                f'Exec="{home}/.local/bin/hp-control-mint.py"', desktop
            )
            # ALS unit copied but never enabled by the installer.
            self.assertFalse(
                list(
                    (home / ".config/systemd/user").glob("*.wants/*")
                )
            )

    def test_uninstall_refuses_invalid_home(self):
        env = dict(os.environ)
        env["HOME"] = "/"
        result = subprocess.run(
            ["bash", "uninstall.sh"], cwd=ROOT, env=env,
            capture_output=True, text=True, timeout=30,
        )
        self.assertNotEqual(result.returncode, 0)


class AsyncAuditTests(unittest.TestCase):
    def test_command_stdin_closed_and_bad_utf8_replaced(self):
        rc, stdout, stderr, timed_out = ASYNC.run_command_sync(
            [
                sys.executable, "-c",
                "import sys; data = sys.stdin.read(); "
                "sys.stdout.buffer.write(b'\\xff' + str(len(data)).encode())",
            ],
            timeout=5,
        )
        self.assertEqual(rc, 0)
        self.assertTrue(stdout.endswith("0"), stdout)
        self.assertFalse(timed_out)



class PamRollbackTests(unittest.TestCase):
    def test_write_failure_rolls_back_earlier_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lightdm = root / "lightdm"
            sudo = root / "sudo"
            common = root / "common-auth"
            locked_dir = root / "locked"
            locked_dir.mkdir()
            lock = locked_dir / "cinnamon"
            for path in (lightdm, sudo, lock):
                path.write_text("@include common-auth\n")
            common.write_text(
                GLOBAL_HOWDY_LINE + "\nauth required pam_unix.so\n"
            )
            before = {p: p.read_text() for p in (lightdm, lock, common)}
            targets = {
                "login": [str(lightdm)],
                "lock": [str(lock)],
                "sudo": [str(sudo)],
            }
            script = PAM.build_pam_patch_script(
                {"login": True, "lock": True, "sudo": False},
                [HOWDY_LINE],
                targets,
                global_files=[str(common)],
            )
            locked_dir.chmod(0o555)
            try:
                result = run_script(script)
            finally:
                locked_dir.chmod(0o755)
            if os.geteuid() == 0:
                self.skipTest("root ignores directory permissions")
            self.assertEqual(result.returncode, 1, result.stdout)
            payload = json.loads(result.stdout.strip().splitlines()[-1])
            self.assertFalse(payload["global_removed"])
            for path, text in before.items():
                self.assertEqual(path.read_text(), text, str(path))

    def test_all_unselected_removes_global_and_scoped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = {}
            for name in ("lightdm", "cinnamon", "sudo"):
                files[name] = root / name
                files[name].write_text(HOWDY_LINE + "\n@include common-auth\n")
            common = root / "common-auth"
            common.write_text(GLOBAL_HOWDY_LINE + "\nauth required pam_unix.so\n")
            targets = {
                "login": [str(files["lightdm"])],
                "lock": [str(files["cinnamon"])],
                "sudo": [str(files["sudo"])],
            }
            script = PAM.build_pam_patch_script(
                {"login": False, "lock": False, "sudo": False},
                [],
                targets,
                global_files=[str(common)],
            )
            result = run_script(script)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            payload = json.loads(result.stdout.strip().splitlines()[-1])
            self.assertTrue(payload["global_removed"])
            self.assertEqual(payload["scoped_active"], [])
            for path in files.values():
                self.assertNotIn("pam_howdy", path.read_text())
            self.assertNotIn("pam_howdy", common.read_text())
            self.assertIn("pam_unix", common.read_text())

    def test_sudo_selected_gets_scoped_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sudo = root / "sudo"
            sudo.write_text("@include common-auth\n")
            common = root / "common-auth"
            common.write_text("auth required pam_unix.so\n")
            script = PAM.build_pam_patch_script(
                {"login": False, "lock": False, "sudo": True},
                [HOWDY_LINE],
                {"sudo": [str(sudo)]},
                global_files=[str(common)],
            )
            result = run_script(script)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(sudo.read_text().count(HOWDY_LINE), 1)


class InstallerRefusalTests(unittest.TestCase):
    def test_missing_dependency_refusal_installs_nothing(self):
        if importlib.util.find_spec("PyQt6") is not None:
            self.skipTest("PyQt6 present; missing-dep prompt not reached")
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ)
            env["HOME"] = tmp
            env.pop("HP_CONTROL_INSTALL_DRY_RUN", None)
            result = subprocess.run(
                ["bash", "install.sh"], cwd=ROOT, env=env,
                input="n\n", capture_output=True, text=True, timeout=30,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(
                (Path(tmp) / ".local/bin/hp-control-mint.py").exists()
            )


if __name__ == "__main__":
    unittest.main()

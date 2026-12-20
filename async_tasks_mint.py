"""Asynchronous command/camera helpers for HP Control Center Mint.

The pure helpers in this module are importable without PyQt6 so the unit
tests can exercise timeout and refresh-coalescing behaviour anywhere.  In
the real application, every potentially slow external command and every
camera read runs in a QThread; the GUI thread only receives results.
"""

from __future__ import annotations

import glob
import os
import signal
import subprocess
import threading
import time

try:
    from PyQt6.QtCore import QThread, pyqtSignal
    from PyQt6.QtGui import QImage

    HAVE_QT = True
except ImportError:  # pragma: no cover - exercised only without PyQt6
    HAVE_QT = False

    class QThread:  # type: ignore[no-redef]
        def __init__(self, *args, **kwargs):
            pass

    def pyqtSignal(*args, **kwargs):  # type: ignore[no-redef]
        return object()

    QImage = object  # type: ignore[assignment]

try:
    import cv2
except ImportError:
    cv2 = None


def run_command_sync(cmd, timeout=10):
    """Run *cmd* with a hard timeout; call only from a worker thread.

    Returns ``(returncode, stdout, stderr, timed_out)``.  The child gets
    its own session so a timeout terminates the whole process group rather
    than leaving pkexec/howdy/apt children behind.
    """
    try:
        proc = subprocess.Popen(
            [str(part) for part in cmd],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            start_new_session=True,
        )
    except OSError as exc:
        return 127, "", str(exc), False

    try:
        stdout, stderr = proc.communicate(timeout=timeout)
        return proc.returncode, stdout.strip(), stderr.strip(), False
    except subprocess.TimeoutExpired:
        def _signal_group(sig):
            try:
                os.killpg(proc.pid, sig)
            except (ProcessLookupError, PermissionError):
                try:
                    proc.send_signal(sig)
                except (ProcessLookupError, PermissionError):
                    pass

        _signal_group(signal.SIGTERM)
        try:
            stdout, stderr = proc.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            _signal_group(signal.SIGKILL)
            try:
                stdout, stderr = proc.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                # Unkillable (e.g. D-state) child: never hang the worker
                # thread forever waiting for it.
                stdout, stderr = "", ""
        message = f"A művelet {timeout} másodperc után időtúllépés miatt leállt."
        return 124, stdout.strip(), (stderr.strip() + "\n" + message).strip(), True


QT_WAYLAND_PLUGIN_DIRS = (
    "/usr/lib/x86_64-linux-gnu/qt6/plugins",
    "/usr/lib/qt6/plugins",
    "/usr/lib64/qt6/plugins",
)


def qt_wayland_plugin_available(plugin_dirs=None, env=None,
                                  search_defaults=True):
    """True if a Qt 6 Wayland platform plugin (libqwayland*.so) exists."""
    env = os.environ if env is None else env
    dirs = list(plugin_dirs or [])
    dirs.extend(
        part for part in env.get("QT_PLUGIN_PATH", "").split(":") if part
    )
    if search_defaults:
        dirs.extend(QT_WAYLAND_PLUGIN_DIRS)
    for directory in dirs:
        for pattern in (
            os.path.join(directory, "platforms", "libqwayland*.so"),
            os.path.join(directory, "libqwayland*.so"),
        ):
            if glob.glob(pattern):
                return True
    return False


def apply_qt_platform_fallback(env=None, plugin_dirs=None,
                               search_defaults=True):
    """Avoid the qt.qpa.plugin "wayland" warning when qt6-wayland is absent.

    Native Wayland stays the default whenever its plugin is installed.
    Only in a Wayland session with no plugin, no explicit
    QT_QPA_PLATFORM, and an XWayland DISPLAY to fall back to do we pin
    xcb before QApplication is created.  X11 sessions and explicit user
    choices are never touched.  Returns the platform pinned, or None.
    """
    env = os.environ if env is None else env
    if env.get("QT_QPA_PLATFORM"):
        return None
    if not env.get("WAYLAND_DISPLAY"):
        return None
    if qt_wayland_plugin_available(
        plugin_dirs=plugin_dirs, env=env, search_defaults=search_defaults
    ):
        return None
    if not env.get("DISPLAY"):
        return None
    env["QT_QPA_PLATFORM"] = "xcb"
    return "xcb"


class RefreshGate:
    """Non-overlapping refresh gate with one coalesced pending request.

    ``try_start`` returns True for the first caller.  Calls made while work
    is running do not pile up: they only remember that one more refresh is
    wanted.  ``finish`` returns True when that coalesced refresh should run.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._running = False
        self._pending = False

    @property
    def running(self):
        with self._lock:
            return self._running

    @property
    def pending(self):
        with self._lock:
            return self._pending

    def try_start(self):
        with self._lock:
            if self._running:
                self._pending = True
                return False
            self._running = True
            self._pending = False
            return True

    def finish(self):
        """Mark work finished; return True if one pending run is due."""
        with self._lock:
            if self._pending:
                self._pending = False
                # Stay in running state: caller immediately starts the
                # coalesced refresh, so no second worker can slip in.
                return True
            self._running = False
            return False

    def cancel_pending(self):
        with self._lock:
            self._pending = False

    def reset(self):
        with self._lock:
            self._running = False
            self._pending = False


class LatestValueDebouncer:
    """Pure debounce state: only the newest value is ever applied."""

    def __init__(self, delay=0.25):
        self.delay = float(delay)
        self._value = None
        self._due_at = None

    def submit(self, value, now=None):
        self._value = value
        self._due_at = (time.monotonic() if now is None else now) + self.delay
        return self.delay

    @property
    def pending(self):
        return self._due_at is not None

    def pop_due(self, now=None):
        if self._due_at is None:
            return None
        current = time.monotonic() if now is None else now
        if current < self._due_at:
            return None
        value = self._value
        self._value = None
        self._due_at = None
        return value

    def clear(self):
        self._value = None
        self._due_at = None


class CallableWorker(QThread):
    """Run a Python callable in a thread and emit its result/error."""

    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, func, parent=None):
        super().__init__(parent)
        self._func = func

    def run(self):
        try:
            self.done.emit(self._func())
        except Exception as exc:  # GUI must survive probe failures.
            self.failed.emit(str(exc))


class CommandWorker(QThread):
    done = pyqtSignal(int, str, str, bool)

    def __init__(self, cmd, timeout=30, parent=None):
        super().__init__(parent)
        self.cmd = cmd
        self.timeout = timeout

    def run(self):
        try:
            rc, stdout, stderr, timed_out = run_command_sync(
                self.cmd, self.timeout
            )
        except Exception as exc:
            rc, stdout, stderr, timed_out = 1, "", str(exc), False
        self.done.emit(rc, stdout, stderr, timed_out)


def _release_capture(cap):
    if cap is not None:
        try:
            cap.release()
        except Exception:
            pass


def open_camera_capture(
    device,
    cv2_module=None,
    should_stop=None,
    sleep=time.sleep,
    v4l2_attempts=3,
):
    """Open *device* preferring the V4L2 backend; return capture or None.

    A bare ``cv2.VideoCapture("/dev/video2")`` lets OpenCV probe every
    backend (GStreamer first on Mint builds), which spams warnings and
    can be slow.  For a /dev/videoN node (or a numeric index) we ask for
    CAP_V4L2 explicitly, retry a bounded number of times with backoff
    (the device may still be releasing after authentication/enrolment),
    and only then fall back to OpenCV's default backend exactly once.
    Failed captures are released immediately so the device is never held
    by a half-open handle.
    """
    module = cv2 if cv2_module is None else cv2_module
    if module is None:
        return None
    is_v4l2_device = isinstance(device, int) or (
        isinstance(device, str) and device.startswith("/dev/video")
    )
    backends = []
    if is_v4l2_device and hasattr(module, "CAP_V4L2"):
        backends.extend([module.CAP_V4L2] * max(1, int(v4l2_attempts)))
    backends.append(None)  # one default-backend fallback attempt

    for attempt, backend in enumerate(backends):
        if should_stop is not None and should_stop():
            return None
        if attempt:
            sleep(min(0.15 * (2 ** (attempt - 1)), 0.6))
            if should_stop is not None and should_stop():
                return None
        cap = None
        try:
            if backend is None:
                cap = module.VideoCapture(device)
            else:
                cap = module.VideoCapture(device, backend)
            if cap is not None and cap.isOpened():
                try:
                    cap.set(module.CAP_PROP_BUFFERSIZE, 1)
                except Exception:
                    pass
                return cap
        except Exception:
            pass
        _release_capture(cap)
    return None


class CameraWorker(QThread):
    """Read/convert IR frames away from the GUI thread."""

    frame_ready = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, device, parent=None):
        super().__init__(parent)
        self.device = device
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        if cv2 is None:
            self.failed.emit("Az előnézethez python3-opencv szükséges.")
            return
        cap = None
        try:
            # Bounded reopen attempts if the stream dies mid-preview;
            # the old capture is always released before reopening, and
            # on exit, so Howdy authentication/enrolment can take the
            # device as soon as stop_camera_worker() returns True.
            for reopen in range(3):
                if self._stop.is_set():
                    return
                if reopen:
                    time.sleep(0.3 * reopen)
                cap = open_camera_capture(
                    self.device, should_stop=self._stop.is_set
                )
                if cap is None:
                    if not self._stop.is_set():
                        self.failed.emit(
                            f"Nem sikerült megnyitni: {self.device}"
                        )
                    return
                failures = 0
                while not self._stop.is_set():
                    ok, frame = cap.read()
                    if self._stop.is_set():
                        break
                    if not ok or frame is None:
                        failures += 1
                        if failures >= 30:
                            break
                        time.sleep(0.05)
                        continue
                    if len(frame.shape) == 2 or frame.shape[2] == 1:
                        frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2RGB)
                    elif frame.shape[2] == 4:
                        frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2RGB)
                    elif frame.shape[2] == 3:
                        frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    else:
                        failures += 1
                        if failures >= 30:
                            break
                        time.sleep(0.05)
                        continue
                    failures = 0
                    frame = cv2.flip(frame, 1)
                    height, width, channels = frame.shape
                    image = QImage(
                        frame.data,
                        width,
                        height,
                        channels * width,
                        QImage.Format.Format_RGB888,
                    ).copy()
                    self.frame_ready.emit(image)
                    time.sleep(0.04)
                _release_capture(cap)
                cap = None
                if self._stop.is_set():
                    return
            if not self._stop.is_set():
                self.failed.emit("Az IR kamera nem ad képet.")
        except Exception as exc:
            if not self._stop.is_set():
                self.failed.emit(str(exc))
        finally:
            _release_capture(cap)


def stop_camera_worker(worker, timeout_ms=2000):
    if worker is None:
        return True
    worker.stop()
    return worker.wait(timeout_ms)

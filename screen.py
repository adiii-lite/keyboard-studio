#!/usr/bin/env python3
"""Screen capture for screen-sync and media-sync effects: a continuous low-res,
blurred mirror of a monitor, delivered as small RGB grids sized to the keyboard.

On Windows, uses mss (fast Desktop/GDI capture) + Pillow downscale/blur with
Win32 foreground-window monitor tracking (zero external binaries required).
On Linux, uses grim (wlroots Wayland) or ffmpeg x11grab (X11).
"""
import json
import os
import shutil
import subprocess
import sys
import threading
import time

from errors import SetupError

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    MONITOR_DEFAULTTONEAREST = 2

    class _RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    class _MONITORINFOEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", _RECT),
            ("rcWork", _RECT),
            ("dwFlags", wintypes.DWORD),
            ("szDevice", ctypes.c_wchar * 32),
        ]

    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    _user32.MonitorFromWindow.restype = wintypes.HMONITOR
    _user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFOEXW)]
    _user32.GetMonitorInfoW.restype = wintypes.BOOL


def hypr_monitors():
    """[(name, focused)] from hyprctl, or [] if Hyprland/hyprctl isn't there."""
    if IS_WINDOWS:
        return []
    try:
        out = subprocess.check_output(
            ["hyprctl", "monitors", "-j"], text=True, stderr=subprocess.DEVNULL
        )
        return [(m["name"], bool(m.get("focused"))) for m in json.loads(out)]
    except (OSError, ValueError, KeyError):
        return []


def wlr_outputs():
    """Output names from wlr-randr (generic wlroots), or [] if unavailable."""
    if IS_WINDOWS:
        return []
    try:
        out = subprocess.check_output(
            ["wlr-randr"], text=True, stderr=subprocess.DEVNULL
        )
    except OSError:
        return []
    return [ln.split()[0] for ln in out.splitlines() if ln and not ln[0].isspace()]


def _win_monitors():
    """Return [(name, mss_index, rect_dict), ...] for all Windows displays."""
    try:
        import mss
    except ImportError:
        return []
    out = []
    with mss.MSS() as sct:
        for i, m in enumerate(sct.monitors[1:], start=1):
            label = f"Display {i} ({m['width']}x{m['height']})"
            out.append((label, i, dict(m)))
    return out


def list_outputs():
    """Every connected output name."""
    if IS_WINDOWS:
        return [name for name, _idx, _m in _win_monitors()]
    return [n for n, _ in hypr_monitors()] or wlr_outputs()


def _win_focused_rect():
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return None
    hmon = _user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    if not hmon:
        return None
    mi = _MONITORINFOEXW()
    mi.cbSize = ctypes.sizeof(_MONITORINFOEXW)
    if not _user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        return None
    r = mi.rcMonitor
    return (r.left, r.top, r.right - r.left, r.bottom - r.top)


def focused_output():
    """Name of the focused monitor, or None if not discoverable."""
    if IS_WINDOWS:
        rect = _win_focused_rect()
        if rect is None:
            return None
        for name, _idx, m in _win_monitors():
            if (m["left"], m["top"], m["width"], m["height"]) == rect:
                return name
        return None
    for name, foc in hypr_monitors():
        if foc:
            return name
    return None


def default_output():
    """A sensible monitor to capture: the focused one, else the first listed."""
    return focused_output() or (list_outputs() or [None])[0]


class _WindowsScreenTap:
    """Fast Windows monitor capture using mss + Pillow."""

    def __init__(self, output, follow, cols, rows, res=144, blur=2.0, fps=24.0):
        try:
            import mss
            from PIL import Image, ImageFilter
        except ImportError as e:
            raise SetupError("deps", f"Windows screen sync requires mss and Pillow: {e}")
        self._mss = mss
        self._Image = Image
        self._ImageFilter = ImageFilter
        self.cols, self.rows = cols, rows
        self.res = max(16, int(res))
        self.blur = float(blur)
        self.fps = float(fps)
        self.follow = follow
        self.backend = "mss"
        self.eof = False
        self.output = output or default_output() or "Display 1"
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._latest = None
        self._error = None
        self._last_focus_check = 0.0
        self._thread = threading.Thread(target=self._pump, daemon=True)
        self._thread.start()

    def _pick_monitor(self, sct):
        mons = sct.monitors[1:]
        if not mons:
            return sct.monitors[0]
        if self.follow:
            now = time.monotonic()
            if now - self._last_focus_check >= 0.3:
                self._last_focus_check = now
                rect = _win_focused_rect()
                if rect is not None:
                    for i, m in enumerate(mons, start=1):
                        if (m["left"], m["top"], m["width"], m["height"]) == rect:
                            self.output = f"Display {i} ({m['width']}x{m['height']})"
                            return m
        # Match requested output name ("Display 1 (...)", "1", etc.)
        if self.output:
            if self.output.startswith("Display "):
                try:
                    idx = int(self.output.split()[1]) - 1
                    if 0 <= idx < len(mons):
                        return mons[idx]
                except (ValueError, IndexError):
                    pass
            for i, m in enumerate(mons, start=1):
                if f"Display {i}" in self.output:
                    return m
        return mons[0]

    def _pump(self):
        period = 1.0 / self.fps if self.fps > 0 else 0.0
        Image = self._Image
        ImageFilter = self._ImageFilter
        res = self.res
        rad = int(round(self.blur))
        cols, rows = self.cols, self.rows
        try:
            with self._mss.MSS() as sct:
                while not self._stop.is_set():
                    t = time.monotonic()
                    mon = self._pick_monitor(sct)
                    shot = sct.grab(mon)
                    img = Image.frombytes("RGB", (shot.width, shot.height), shot.bgra, "raw", "BGRX")
                    aspect = shot.width / max(1, shot.height)
                    w_res = max(cols, int(round(res * aspect)))
                    small = img.resize((w_res, res), Image.Resampling.BILINEAR)
                    if rad >= 1:
                        small = small.filter(ImageFilter.BoxBlur(rad))
                    grid_img = small.resize((cols, rows), Image.Resampling.BOX)
                    raw = grid_img.tobytes()
                    frame = [(raw[i], raw[i + 1], raw[i + 2]) for i in range(0, len(raw), 3)]
                    with self._lock:
                        self._latest = frame
                    dt = time.monotonic() - t
                    if period > dt:
                        self._stop.wait(period - dt)
        except Exception as e:
            with self._lock:
                self._error = str(e)
            self.eof = True

    def read(self):
        with self._lock:
            if self._error:
                raise SetupError("screen", f"screen capture failed: {self._error}")
            frame = self._latest
            self._latest = None
            return frame

    def close(self):
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=1.0)


class ScreenTap:
    """Continuous blurred low-res screen mirror as keyboard-sized RGB grids.

    output/follow: a fixed output name, or follow=True to track the focused
    monitor. read() returns the newest cols*rows grid of (r,g,b), or None.
    """

    def __init__(self, output, follow, cols, rows, res=144, blur=2.0, fps=24.0):
        if IS_WINDOWS:
            self._impl = _WindowsScreenTap(output, follow, cols, rows, res=res, blur=blur, fps=fps)
            self.backend = self._impl.backend
            self.output = self._impl.output
            self.eof = False
            return

        self._impl = None
        if shutil.which("ffmpeg") is None:
            raise SetupError("deps", "screen sync needs ffmpeg (not found on PATH)")
        self.cols, self.rows = cols, rows
        self.frame_bytes = cols * rows * 3
        self.follow = follow
        self.fps = fps
        self._stop = threading.Event()
        self.buf = bytearray()
        self.eof = False
        self._pump = None
        self._last_focus_check = 0.0

        parts = [f"scale=-2:{int(res)}:flags=fast_bilinear"]
        rad = int(round(blur))
        if rad >= 1:
            parts.append(f"avgblur={rad}")
        parts.append(f"scale={cols}:{rows}:flags=area")
        vf = ",".join(parts)

        if os.environ.get("WAYLAND_DISPLAY"):
            if shutil.which("grim") is None:
                raise SetupError("deps", "screen sync on Wayland needs grim (not on PATH)")
            self.backend = "grim"
            self.output = output or default_output()
            if self.output is None:
                raise SetupError(
                    "screen",
                    "could not determine a monitor to capture; pass --output "
                    "(see: hyprctl monitors / wlr-randr)"
                )
            self.ff = subprocess.Popen(
                ["ffmpeg", "-hide_banner", "-loglevel", "error",
                 "-f", "image2pipe", "-c:v", "ppm", "-i", "-",
                 "-vf", vf, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self._pump = threading.Thread(target=self._pump_grim, daemon=True)
            self._pump.start()
        elif os.environ.get("DISPLAY"):
            self.backend = "x11"
            self.output = output or os.environ["DISPLAY"]
            self.ff = subprocess.Popen(
                ["ffmpeg", "-hide_banner", "-loglevel", "error",
                 "-f", "x11grab", "-framerate", f"{fps:g}", "-i", self.output,
                 "-vf", vf, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
        else:
            raise SetupError(
                "screen",
                "no WAYLAND_DISPLAY or DISPLAY set; cannot find a screen to capture"
            )

        self.fd = self.ff.stdout.fileno()
        os.set_blocking(self.fd, False)

    def _maybe_update_focus(self, now, interval=0.3):
        if self.follow and now - self._last_focus_check >= interval:
            self._last_focus_check = now
            f = focused_output()
            if f:
                self.output = f

    def _pump_grim(self):
        period = 1.0 / self.fps if self.fps > 0 else 0.0
        try:
            while not self._stop.is_set():
                t = time.monotonic()
                self._maybe_update_focus(t)
                try:
                    g = subprocess.run(
                        ["grim", "-o", self.output, "-t", "ppm", "-"],
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    )
                except OSError:
                    break
                if g.returncode == 0 and g.stdout:
                    try:
                        self.ff.stdin.write(g.stdout)
                        self.ff.stdin.flush()
                    except (BrokenPipeError, ValueError, OSError):
                        break
                dt = time.monotonic() - t
                if period > dt:
                    self._stop.wait(period - dt)
        finally:
            try:
                self.ff.stdin.close()
            except OSError:
                pass

    def read(self):
        if self._impl is not None:
            self.output = self._impl.output
            res = self._impl.read()
            self.eof = self._impl.eof
            return res

        while True:
            try:
                chunk = os.read(self.fd, 1 << 16)
            except BlockingIOError:
                break
            if not chunk:
                self.eof = True
                if self.ff.poll() is not None:
                    err = (self.ff.stderr.read() or b"").decode(errors="replace")
                    raise SetupError(
                        "screen",
                        f"ffmpeg exited ({self.ff.returncode}): {err.strip()}"
                    )
                break
            self.buf += chunk
        fb = self.frame_bytes
        if len(self.buf) < fb:
            return None
        drop = (len(self.buf) // fb - 1) * fb
        if drop:
            del self.buf[:drop]
        frame = self.buf[:fb]
        del self.buf[:fb]
        return [(frame[i], frame[i + 1], frame[i + 2]) for i in range(0, fb, 3)]

    def close(self):
        if self._impl is not None:
            self._impl.close()
            return
        self._stop.set()
        if self._pump:
            self._pump.join(timeout=1.0)
        if self.ff:
            self.ff.terminate()
            try:
                self.ff.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                self.ff.kill()
                self.ff.wait()
            for pipe in (self.ff.stdout, self.ff.stderr, self.ff.stdin):
                if pipe is not None:
                    try:
                        pipe.close()
                    except OSError:
                        pass

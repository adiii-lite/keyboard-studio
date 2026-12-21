#!/usr/bin/env python3
"""Device ownership: at most one process streams to the keyboard at a time.

Whoever holds an exclusive lock on <runtime>/device.lock owns the board. The OS
drops the lock when the holder exits (even on SIGKILL / TerminateProcess), so
there are no stale pid files to clean up. The holder writes an owner record
{pid, kind, mode, argv, started} into the lock file so others can see who has
the board and ask it to let go: a CLI or background-runner holder gets a graceful
stop signal (SIGTERM on Linux; a Win32 stop event on Windows falling back to
TerminateProcess); the GUI gets a {"cmd": "release"} line on its control
socket / named pipe and stops sending.

The newest writer wins: starting a CLI effect while another one runs replaces
it instead of the two fighting over the board.
"""
import hashlib
import json
import os
import signal
import socket
import sys
import tempfile
import threading
import time

IS_WINDOWS = sys.platform == "win32"

if not IS_WINDOWS:
    import fcntl
else:
    import ctypes
    from ctypes import wintypes
    import msvcrt

    _LOCK_OFFSET = 0x10000  # lock byte outside the JSON payload (Windows locks are mandatory)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.CreateEventW.restype = wintypes.HANDLE
    _kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.OpenEventW.restype = wintypes.HANDLE
    _kernel32.SetEvent.argtypes = [wintypes.HANDLE]
    _kernel32.SetEvent.restype = wintypes.BOOL
    _kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _kernel32.WaitForSingleObject.restype = wintypes.DWORD
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOLEAN
    _kernel32.WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    _kernel32.WaitNamedPipeW.restype = wintypes.BOOL


def runtime_dir():
    """Per-user runtime directory for the lock and the GUI socket.
    KEYBOARDRGB_RUNTIME_DIR overrides it (tests use a throwaway one)."""
    d = os.environ.get("KEYBOARDRGB_RUNTIME_DIR")
    if not d:
        if IS_WINDOWS:
            base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
        else:
            base = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/keyboardrgb-{os.getuid()}"
        d = os.path.join(base, "keyboardrgb")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def lock_path():
    return os.path.join(runtime_dir(), "device.lock")


def gui_socket_path():
    if IS_WINDOWS:
        tag = hashlib.sha1(os.path.abspath(runtime_dir()).encode("utf-8")).hexdigest()[:12]
        return f"keyboardrgb-gui-{tag}"
    return os.path.join(runtime_dir(), "gui.sock")


def _win_stop_event_name(pid):
    return f"Local\\keyboardrgb-stop-{pid}"


def _try_lock_fd(fd):
    if not IS_WINDOWS:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    else:
        os.lseek(fd, _LOCK_OFFSET, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError as e:
            raise BlockingIOError from e


def _unlock_fd(fd):
    if not IS_WINDOWS:
        fcntl.flock(fd, fcntl.LOCK_UN)
    else:
        os.lseek(fd, _LOCK_OFFSET, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass


def _read_fd(fd):
    if not IS_WINDOWS:
        return os.pread(fd, 65536, 0)
    os.lseek(fd, 0, os.SEEK_SET)
    data = os.read(fd, 65536)
    return data.split(b"\x00", 1)[0]


def _write_fd(fd, payload):
    if not IS_WINDOWS:
        os.ftruncate(fd, 0)
        os.pwrite(fd, payload, 0)
    else:
        os.lseek(fd, 0, os.SEEK_SET)
        # Keep the locked byte at _LOCK_OFFSET intact while clearing stale tail bytes
        padded = payload + b"\x00" * max(16, 4096 - len(payload))
        os.write(fd, padded[:_LOCK_OFFSET])


class DeviceLock:
    """The board-ownership lock for this process. kind: cli | runner | gui."""

    def __init__(self, kind, mode=None, argv=None):
        self.kind = kind
        self.mode = mode
        self.argv = argv
        self.fd = None
        self._stop_handle = None
        self._stop_thread = None
        self.stop_event = threading.Event()

    @property
    def held(self):
        return self.fd is not None

    def try_acquire(self):
        if self.fd is not None:
            return True
        fd = os.open(lock_path(), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            _try_lock_fd(fd)
        except BlockingIOError:
            os.close(fd)
            return False
        self.fd = fd
        self._write()
        return True

    def acquire(self, takeover=True, timeout=4.0):
        """Take the board, asking the current holder to stop if `takeover`."""
        if self.try_acquire():
            return True
        if not takeover:
            return False
        request_release(timeout=timeout)
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            if self.try_acquire():
                return True
            time.sleep(0.05)
        return False

    def watch_stop(self, on_stop):
        """On Windows, listen for the named stop event so request_release() can
        ask this process to exit cleanly instead of hard-killing it."""
        if not IS_WINDOWS or self._stop_handle is not None:
            return
        h = _kernel32.CreateEventW(None, True, False, _win_stop_event_name(os.getpid()))
        if not h:
            return
        self._stop_handle = h

        def _wait():
            res = _kernel32.WaitForSingleObject(h, 0xFFFFFFFF)
            if res == 0 and not self.stop_event.is_set() and self.fd is not None:
                self.stop_event.set()
                on_stop()

        self._stop_thread = threading.Thread(target=_wait, daemon=True)
        self._stop_thread.start()

    def update(self, mode=None, argv=None):
        self.mode, self.argv = mode, argv
        if self.fd is not None:
            self._write()

    def _write(self):
        rec = {"pid": os.getpid(), "kind": self.kind, "mode": self.mode,
               "argv": self.argv, "started": time.time()}
        _write_fd(self.fd, json.dumps(rec).encode())

    def release(self):
        fd, self.fd = self.fd, None
        self.stop_event.set()
        if IS_WINDOWS and self._stop_handle is not None:
            h, self._stop_handle = self._stop_handle, None
            _kernel32.SetEvent(h)
            _kernel32.CloseHandle(h)
        if fd is None:
            return
        try:
            _unlock_fd(fd)
            try:
                os.ftruncate(fd, 0)
            except OSError:
                pass
        finally:
            os.close(fd)


def owner():
    """The current holder's record, or None when nobody holds the board."""
    try:
        fd = os.open(lock_path(), os.O_RDWR)
    except FileNotFoundError:
        return None
    try:
        try:
            _try_lock_fd(fd)
        except BlockingIOError:
            data = _read_fd(fd)
            try:
                rec = json.loads(data)
            except ValueError:  # holder is mid-write
                rec = {}
            return rec if isinstance(rec, dict) else {}
        _unlock_fd(fd)
        return None
    finally:
        os.close(fd)


def send_gui(msg, timeout=1.0):
    """Send one JSON command to a running GUI; returns its reply dict or None."""
    if IS_WINDOWS:
        pipe = "\\\\.\\pipe\\" + gui_socket_path()
        try:
            try:
                f = open(pipe, "r+b", buffering=0)
            except OSError:
                if not _kernel32.WaitNamedPipeW(pipe, int(timeout * 1000)):
                    return None
                f = open(pipe, "r+b", buffering=0)
            with f:
                f.write(json.dumps(msg).encode() + b"\n")
                f.flush()
                line = f.readline()
            return json.loads(line) if line.strip() else {}
        except (OSError, ValueError):
            return None

    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(gui_socket_path())
        s.sendall(json.dumps(msg).encode() + b"\n")
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(4096)
            if not chunk:
                break
            buf += chunk
        return json.loads(buf) if buf.strip() else {}
    except (OSError, ValueError):
        return None
    finally:
        s.close()


def _wait_free(timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if owner() is None:
            return True
        time.sleep(0.05)
    return owner() is None


def request_release(rec=None, timeout=3.0):
    """Ask the current holder to let go of the board. Returns True once free."""
    rec = rec if rec is not None else owner()
    if rec is None:
        return True
    pid = rec.get("pid")
    if rec.get("kind") == "gui":
        send_gui({"cmd": "release"})
        return _wait_free(timeout)
    if not pid or pid == os.getpid():
        return _wait_free(timeout)
    if IS_WINDOWS:
        h = _kernel32.OpenEventW(0x0002, False, _win_stop_event_name(pid))
        if h:
            try:
                _kernel32.SetEvent(h)
            finally:
                _kernel32.CloseHandle(h)
            if _wait_free(min(timeout, 1.5)):
                return True
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        return _wait_free(timeout)

    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return _wait_free(timeout)
    if _wait_free(timeout):
        return True
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    return _wait_free(1.0)


def describe(rec):
    """One-line human description of an owner record."""
    if rec is None:
        return "idle (nothing is driving the keyboard)"
    who = {"gui": "the app", "runner": "background runner", "cli": "command line"}
    since = rec.get("started")
    age = f", for {int(time.time() - since)}s" if since else ""
    mode = rec.get("mode") or "?"
    return f"running {mode} ({who.get(rec.get('kind'), rec.get('kind'))}, pid {rec.get('pid')}{age})"

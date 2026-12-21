#!/usr/bin/env python3
"""Device-ownership lock: contention, takeover by stop signal/SIGTERM, release
after a killed holder, and the GUI release message. No hardware required."""
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import devlock

HOLDER = r"""
import _thread, os, signal, sys, time
sys.path.insert(0, %r)
import devlock
signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
lock = devlock.DeviceLock(sys.argv[1], mode="test")
assert lock.acquire(takeover=False)
lock.watch_stop(_thread.interrupt_main)
print("held", flush=True)
try:
    while not lock.stop_event.is_set():
        lock.stop_event.wait(0.1)
except KeyboardInterrupt:
    pass
finally:
    lock.release()
sys.exit(0)
""" % ROOT


class TestDevLock(unittest.TestCase):
    def setUp(self):
        self._prev_rt = os.environ.get("KEYBOARDRGB_RUNTIME_DIR")
        self.dir = tempfile.mkdtemp(prefix="kbdrgb-lock-")
        os.environ["KEYBOARDRGB_RUNTIME_DIR"] = self.dir
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            p.wait()
            p.stdout.close()
        if self._prev_rt is None:
            os.environ.pop("KEYBOARDRGB_RUNTIME_DIR", None)
        else:
            os.environ["KEYBOARDRGB_RUNTIME_DIR"] = self._prev_rt

    def _holder(self, kind="runner"):
        p = subprocess.Popen([sys.executable, "-c", HOLDER, kind],
                             stdout=subprocess.PIPE, text=True, env=os.environ.copy())
        self.procs.append(p)
        self.assertEqual(p.stdout.readline().strip(), "held")
        return p

    def test_free_by_default(self):
        self.assertIsNone(devlock.owner())
        lock = devlock.DeviceLock("cli", mode="color")
        self.assertTrue(lock.try_acquire())
        rec = devlock.owner()
        self.assertEqual((rec["pid"], rec["kind"], rec["mode"]), (os.getpid(), "cli", "color"))
        lock.release()
        self.assertIsNone(devlock.owner())

    def test_contention_and_takeover(self):
        p = self._holder()
        rec = devlock.owner()
        self.assertIsNotNone(rec)
        self.assertEqual(rec["kind"], "runner")
        lock = devlock.DeviceLock("cli")
        self.assertFalse(lock.try_acquire())
        self.assertTrue(lock.acquire(takeover=True, timeout=3.0))
        self.assertEqual(p.wait(timeout=3), 0)
        lock.release()

    def test_killed_holder_releases(self):
        p = self._holder()
        p.kill()
        p.wait()
        self.assertIsNone(devlock.owner())

    def test_gui_release_message(self):
        gui_lock = devlock.DeviceLock("gui", mode="preview")
        self.assertTrue(gui_lock.try_acquire())
        got = []

        if sys.platform == "win32":
            gui_srv = r"""
import json, os, sys, time
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, %r)
from PySide6.QtCore import QCoreApplication
from gui.single_instance import SingleInstance
app = QCoreApplication([])
single = SingleInstance()
got = []
def handle(msg):
    got.append(msg)
    app.quit()
    return {"ok": True}
single.handler = handle
assert single.listen()
print("ready", flush=True)
app.exec()
single.close()
print(json.dumps(got), flush=True)
""" % ROOT
            p = subprocess.Popen([sys.executable, "-c", gui_srv],
                                 stdout=subprocess.PIPE, text=True, env=os.environ.copy())
            self.procs.append(p)
            self.assertEqual(p.stdout.readline().strip(), "ready")
            reply = devlock.send_gui({"cmd": "release"}, timeout=2.0)
            self.assertEqual(reply, {"ok": True})
            gui_lock.release()
            out_line = p.stdout.readline().strip()
            self.assertEqual(p.wait(timeout=3), 0)
            self.assertEqual(json.loads(out_line), [{"cmd": "release"}])
            self.assertIsNone(devlock.owner())
            return

        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(devlock.gui_socket_path())
        srv.listen(1)

        def serve():
            conn, _ = srv.accept()
            line = conn.makefile().readline()
            got.append(json.loads(line))
            gui_lock.release()
            conn.sendall(b'{"ok": true}\n')
            conn.close()

        t = threading.Thread(target=serve, daemon=True)
        t.start()
        self.assertTrue(devlock.request_release(timeout=2.0))
        t.join(2)
        srv.close()
        self.assertEqual(got, [{"cmd": "release"}])
        self.assertIsNone(devlock.owner())


if __name__ == "__main__":
    unittest.main()

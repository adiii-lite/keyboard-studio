#!/usr/bin/env python3
"""HID device layer: discover a known keyboard by USB id, open its HID node,
and stream RGB frames via SET_FEATURE (report 6 only). Also frame-holding
helpers that ride out the firmware's occasional reset/re-enumerate.

Supports Windows (native Win32 SetupAPI + hid.dll via win_hid) and Linux
(hidraw + ioctl). The profile registry is loaded once at import; `Kbd()` with
no arguments picks the default board, and `find_device()` scans for any known
profile."""
import glob
import os
import sys
import time

if sys.platform != "win32":
    import fcntl
else:
    fcntl = None

import kbd_profiles
import win_hid
from errors import SetupError


def _IOC(dirn, typ, nr, size):
    return (dirn << 30) | (size << 16) | (ord(typ) << 8) | nr


def HIDIOCSFEATURE(length):
    return _IOC(3, "H", 0x06, length)


# Adding a board is a new profiles/<id>.json file — no code changes here.
PROFILES = kbd_profiles.load_all()
DEFAULT = PROFILES[kbd_profiles.DEFAULT_ID]


def _match_node(sysfs_path, profiles):
    """Return the profile that owns this hidraw node (USB id matches and the
    profile's report id is present on this interface), or None."""
    try:
        with open(sysfs_path + "/device/uevent") as f:
            uevent = f.read().upper()
        with open(sysfs_path + "/device/report_descriptor", "rb") as f:
            desc = f.read()
    except OSError:
        # node is mid-teardown during a firmware reset; skip it
        return None
    for prof in profiles:
        if prof.matches_uevent(uevent) and prof.desc_marker() in desc:
            return prof
    return None


def _match_win_path(dev_path, profiles):
    """Match a specific Windows HID interface path against profiles."""
    for info in win_hid.enumerate_devices():
        if info["path"].lower() == dev_path.lower():
            for prof in profiles:
                if win_hid.matches_profile(info, prof):
                    return prof
    return None


def find_device(profiles=None, sysfs_root=None):
    """Scan HID devices for a known keyboard. Returns (devnode, Profile).

    `profiles` restricts the search (e.g. to a --profile choice); default is all
    loaded profiles. On multiple matches with no restriction, the first is used
    and the alternatives are reported so the user can disambiguate."""
    if profiles is None:
        profiles = list(PROFILES.values())
    matches = []
    if sys.platform == "win32" and sysfs_root is None:
        for info in win_hid.enumerate_devices():
            for prof in profiles:
                if win_hid.matches_profile(info, prof):
                    matches.append((info["path"], prof))
                    break
    else:
        root = sysfs_root or "/sys/class/hidraw"
        for path in sorted(glob.glob(root + "/hidraw*")):
            prof = _match_node(path, profiles)
            if prof is not None:
                matches.append(("/dev/" + os.path.basename(path), prof))
    if not matches:
        known = ", ".join(sorted({u for p in profiles for u in p.usb_ids}))
        raise SetupError(
            "device",
            "keyboard vendor interface not found (is it plugged in, wired mode?). "
            f"known ids: {known} — see --list-profiles"
        )
    if len(matches) > 1:
        alts = ", ".join(f"{d} ({p.id})" for d, p in matches)
        print(f"multiple keyboards matched: {alts}; using {matches[0][0]} "
              "(pick one with --device/--profile)", file=sys.stderr)
    return matches[0]


def _is_gone_error(exc):
    if getattr(exc, "errno", None) in Kbd.GONE_ERRNOS:
        return True
    if sys.platform == "win32" and getattr(exc, "winerror", None) in win_hid.GONE_WIN_ERRORS:
        return True
    return False


class Kbd:
    # errnos seen when the board's firmware resets and it re-enumerates
    GONE_ERRNOS = (5, 19, 32, 71)  # EIO, ENODEV, EPIPE, EPROTO

    def __init__(self, profile=None, dev=None):
        if profile is None or dev is None:
            found_dev, found_prof = find_device(
                [profile] if profile is not None else None
            )
            profile = profile or found_prof
            dev = dev or found_dev
        self.p = profile
        self.dev = dev
        self.fd = None
        self.handle = None
        self._open_device()
        self.rgb = bytearray(profile.num_slots * 3)

    def _open_device(self):
        if sys.platform == "win32":
            h, err = win_hid.open_handle(self.dev, write=True)
            if h is None:
                # Fallback: HidD_SetFeature works on query-only handles for some HID drivers
                h, err2 = win_hid.open_handle(self.dev, write=False)
                if h is None:
                    if err == 5:
                        raise PermissionError(
                            f"{self.dev}: access denied (close vendor RGB software or run as Administrator)"
                        )
                    raise OSError(err, f"cannot open HID device {self.dev}")
            self.handle = h
        else:
            self.fd = os.open(self.dev, os.O_RDWR)

    def reopen(self, timeout=10.0):
        """Reattach after a USB drop; the device node may have moved. Re-locks
        onto the same profile so a firmware reset can't switch boards."""
        self.close()
        deadline = time.monotonic() + timeout
        denied = False
        while time.monotonic() < deadline:
            try:
                self.dev = find_device([self.p])[0]
                self._open_device()
                return True
            except PermissionError:
                denied = True
            except (SystemExit, OSError):
                pass
            time.sleep(0.5)
        if denied:
            hint = (
                "close vendor RGB software or run as Administrator"
                if sys.platform == "win32"
                else "the fresh node is root-owned; install 60-keyboardrgb.rules or re-grant access"
            )
            print(f"{self.dev}: permission denied after reconnect — {hint}")
        return False

    def close(self):
        if self.handle is not None:
            win_hid.close_handle(self.handle)
            self.handle = None
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None

    def set_slot(self, slot, r, g, b):
        # store in the board's wire byte order (e.g. GRB) so the buffer can be
        # streamed as-is; 'rgb' boards are unaffected
        self.rgb[slot * 3 : slot * 3 + 3] = bytes(
            kbd_profiles.reorder(self.p.color_order, r, g, b)
        )

    def set_key(self, name, r, g, b):
        self.set_slot(self.p.slot[name], r, g, b)

    def fill(self, r, g, b):
        for s in range(self.p.num_slots):
            self.set_slot(s, r, g, b)

    def clear(self):
        self.rgb = bytearray(self.p.num_slots * 3)

    def build_packet(self):
        """The exact bytes flush() would SET_FEATURE — the testable seam."""
        return self.p.encode(self.rgb)

    def flush(self):
        pkt = bytearray(self.build_packet())
        if sys.platform == "win32" and self.handle is not None:
            win_hid.set_feature(self.handle, pkt)
        else:
            fcntl.ioctl(self.fd, HIDIOCSFEATURE(len(pkt)), pkt, True)

    def send_raw(self, data):
        """Send arbitrary feature-report bytes verbatim (the `raw` command)."""
        buf = bytearray(data)
        if sys.platform == "win32" and self.handle is not None:
            win_hid.set_feature(self.handle, buf)
        else:
            fcntl.ioctl(self.fd, HIDIOCSFEATURE(len(buf)), buf, True)
        return len(buf)


def _flush(k):
    """Flush the current frame, transparently recovering from a firmware reset."""
    try:
        k.flush()
    except OSError as e:
        if not _is_gone_error(e):
            raise
        print("keyboard dropped off the bus (firmware reset), reconnecting...")
        if not k.reopen():
            raise SetupError("device", "reconnect failed")
        print(f"reconnected: {k.dev}")
        try:
            k.flush()
        except OSError:
            pass


def hold(k, label, interval=None):
    """Keep the current frame on the board until Ctrl-C. These keyboards revert
    to their onboard firmware lighting once host traffic stops, so we re-send
    the frame on an interval to hold it (and ride out the board's resets)."""
    if interval is None:
        hz = k.p.keepalive_hz
        interval = 1.0 / hz if hz > 0 else 1.0
    print(f"holding {label}; press Ctrl-C to stop")
    try:
        while True:
            time.sleep(interval)
            _flush(k)
    except KeyboardInterrupt:
        pass

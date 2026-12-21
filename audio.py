#!/usr/bin/env python3
"""System-audio capture (Windows WASAPI loopback via PyAudioWPatch, Linux parec
monitor, or stdin) and a pure-Python radix-2 FFT into log-spaced frequency bands
— the front end for the audio-reactive and media-sync effects."""
import array
import cmath
import collections
import math
import os
import struct
import subprocess
import sys
import threading
import time

from errors import SetupError

IS_WINDOWS = sys.platform == "win32"
_PA_LOCK = threading.RLock()
_PA_INSTANCE = None


def _get_pa():
    """Shared PyAudio instance protected by _PA_LOCK (PortAudio is not safe to
    initialize/terminate concurrently across threads)."""
    global _PA_INSTANCE
    import atexit
    import pyaudiowpatch as pyaudio

    with _PA_LOCK:
        if _PA_INSTANCE is None:
            _PA_INSTANCE = pyaudio.PyAudio()
            atexit.register(_terminate_pa)
        return _PA_INSTANCE


def _terminate_pa():
    global _PA_INSTANCE
    with _PA_LOCK:
        if _PA_INSTANCE is not None:
            try:
                _PA_INSTANCE.terminate()
            except Exception:
                pass
            _PA_INSTANCE = None


def default_monitor():
    if IS_WINDOWS:
        return None
    try:
        sink = subprocess.check_output(
            ["pactl", "get-default-sink"], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        raise SetupError(
            "audio",
            "could not query default sink (is pactl/PipeWire running?); "
            "pass --source explicitly (pactl list short sources)"
        )
    return sink + ".monitor"


def list_sources():
    """Return [(id_string, display_label), ...] for available audio sources."""
    if not IS_WINDOWS:
        return []
    try:
        import pyaudiowpatch as pyaudio
    except ImportError:
        return []
    with _PA_LOCK:
        p = _get_pa()
        items = []
        seen = set()
        try:
            for dev in p.get_loopback_device_info_generator():
                name = dev.get("name", "")
                if name and name not in seen:
                    seen.add(name)
                    clean = name.replace(" [Loopback]", "")
                    items.append((name, f"Speaker loopback: {clean}"))
        except Exception:
            pass
        for i in range(p.get_device_count()):
            dev = p.get_device_info_by_index(i)
            if dev.get("maxInputChannels", 0) > 0 and not dev.get("isLoopbackDevice", False):
                name = dev.get("name", "")
                if name and name not in seen:
                    seen.add(name)
                    items.append((name, f"Microphone: {name}"))
    return items


class _StdinTap:
    """Thread-backed stdin s16le mono reader (cross-platform)."""

    def __init__(self, nsamples):
        self.nsamples = nsamples
        self.nbytes = nsamples * 2
        self.source = "<stdin>"
        self.drained = 0
        self.eof = False
        self._buf = bytearray()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._reader, daemon=True)
        self._thread.start()

    def _reader(self):
        stream = sys.stdin.buffer
        while not self._stop.is_set():
            try:
                chunk = stream.read(4096)
            except OSError:
                break
            if not chunk:
                with self._lock:
                    self.eof = True
                break
            with self._lock:
                self._buf += chunk
                self.drained += len(chunk)
                if len(self._buf) > self.nbytes * 4:
                    del self._buf[: len(self._buf) - self.nbytes]

    def read(self):
        with self._lock:
            if len(self._buf) > self.nbytes:
                del self._buf[: len(self._buf) - self.nbytes]
            if len(self._buf) < self.nbytes:
                return None
            return struct.unpack(f"<{self.nsamples}h", bytes(self._buf))

    def close(self):
        self._stop.set()


class _WindowsAudioTap:
    """WASAPI loopback / microphone capture on Windows using PyAudioWPatch."""

    def __init__(self, source, rate, nsamples):
        try:
            import pyaudiowpatch as pyaudio
        except ImportError:
            raise SetupError(
                "audio",
                "Windows audio capture requires PyAudioWPatch: pip install PyAudioWPatch"
            )
        self._pyaudio = pyaudio
        self.nsamples = nsamples
        self.target_rate = rate
        self.drained = 0
        self.eof = False
        self._lock = threading.Lock()
        self._ring = collections.deque(maxlen=nsamples)
        self._start_t = time.monotonic()
        self._last_cb = 0.0
        with _PA_LOCK:
            self._pa = _get_pa()
            self._stream = None

            try:
                dev = self._pick_device(source)
                self.source = dev["name"]
                self._dev_rate = int(dev["defaultSampleRate"]) or rate
                self._dev_ch = max(1, int(dev["maxInputChannels"]))
                self._stream = self._pa.open(
                    format=pyaudio.paInt16,
                    channels=self._dev_ch,
                    rate=self._dev_rate,
                    input=True,
                    input_device_index=dev["index"],
                    frames_per_buffer=512,
                    stream_callback=self._callback,
                )
                self._stream.start_stream()
            except SetupError:
                raise
            except Exception as e:
                raise SetupError("audio", f"could not open Windows audio device: {e}")

    def _pick_device(self, source):
        pa = self._pyaudio
        if source is None:
            try:
                wasapi = self._pa.get_host_api_info_by_type(pa.paWASAPI)
                default_out = self._pa.get_device_info_by_index(wasapi["defaultOutputDevice"])
                if not default_out.get("isLoopbackDevice", False):
                    for lb in self._pa.get_loopback_device_info_generator():
                        if default_out["name"] in lb["name"]:
                            return lb
                return default_out
            except Exception:
                for lb in self._pa.get_loopback_device_info_generator():
                    return lb
                raise SetupError("audio", "no WASAPI loopback audio device found")

        # explicit source: index, exact name, or substring match
        if str(source).isdigit():
            return self._pa.get_device_info_by_index(int(source))
        low = str(source).lower()
        for lb in self._pa.get_loopback_device_info_generator():
            if lb["name"].lower() == low or low in lb["name"].lower():
                return lb
        for i in range(self._pa.get_device_count()):
            dev = self._pa.get_device_info_by_index(i)
            if dev.get("maxInputChannels", 0) > 0:
                if dev["name"].lower() == low or low in dev["name"].lower():
                    return dev
        raise SetupError("audio", f"audio device not found: {source}")

    def _callback(self, in_data, frame_count, _time_info, _status):
        ch = self._dev_ch
        arr = array.array("h")
        arr.frombytes(in_data)
        if ch == 1:
            mono = arr
        elif ch == 2:
            mono = [(arr[i] + arr[i + 1]) >> 1 for i in range(0, len(arr) - 1, 2)]
        else:
            mono = [
                sum(arr[i : i + ch]) // ch
                for i in range(0, len(arr) - ch + 1, ch)
            ]
        # Resample linearly if device native rate differs from target FFT rate
        if self._dev_rate != self.target_rate and len(mono) > 1:
            ratio = self._dev_rate / self.target_rate
            out_n = max(1, int(len(mono) / ratio))
            resampled = []
            last_idx = len(mono) - 1
            for j in range(out_n):
                pos = j * ratio
                lo = int(pos)
                frac = pos - lo
                hi = min(last_idx, lo + 1)
                resampled.append(int(mono[lo] + (mono[hi] - mono[lo]) * frac))
            mono = resampled

        with self._lock:
            self._ring.extend(mono)
            self.drained += len(in_data)
            self._last_cb = time.monotonic()
        return (None, self._pyaudio.paContinue)

    def read(self):
        now = time.monotonic()
        with self._lock:
            # WASAPI loopback suspends callbacks when no app is producing sound
            if self._last_cb == 0.0:
                if now - self._start_t > 0.12:
                    return (0,) * self.nsamples
                return None
            if now - self._last_cb > 0.12:
                self._ring.clear()
                return (0,) * self.nsamples
            if len(self._ring) < self.nsamples:
                return None
            return tuple(self._ring)

    def close(self):
        with _PA_LOCK:
            if self._stream is not None:
                try:
                    self._stream.stop_stream()
                    self._stream.close()
                except Exception:
                    pass
                self._stream = None
            self._pa = None


class AudioTap:
    """Non-blocking system-audio capture: WASAPI loopback on Windows, parec on
    Linux, or stdin."""

    def __init__(self, source, rate, nsamples):
        self.nsamples = nsamples
        self.nbytes = nsamples * 2  # s16le mono
        self.buf = bytearray()
        self.drained = 0  # bytes since last check (debug aid)
        self.eof = False
        self._impl = None
        self.proc = None

        if source == "-":
            self._impl = _StdinTap(nsamples)
            self.source = "<stdin>"
            return
        if IS_WINDOWS:
            self._impl = _WindowsAudioTap(source, rate, nsamples)
            self.source = self._impl.source
            return

        self.source = source or default_monitor()
        try:
            self.proc = subprocess.Popen(
                [
                    "parec",
                    "--raw",
                    "--format=s16le",
                    f"--rate={rate}",
                    "--channels=1",
                    f"--device={self.source}",
                    "--latency-msec=20",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except FileNotFoundError:
            raise SetupError(
                "audio", "audio capture needs parec (pipewire-pulse or pulseaudio-utils)"
            )
        self.fd = self.proc.stdout.fileno()
        os.set_blocking(self.fd, False)

    def read(self):
        """Drain the stream; return the latest window as int16 tuple, or None."""
        if self._impl is not None:
            res = self._impl.read()
            self.drained = self._impl.drained
            self._impl.drained = 0
            self.eof = self._impl.eof
            return res

        while True:
            try:
                chunk = os.read(self.fd, 65536)
            except BlockingIOError:
                break
            if not chunk:
                self.eof = True
                if self.proc and self.proc.poll() is not None:
                    err = self.proc.stderr.read() or b""
                    raise SetupError(
                        "audio",
                        f"parec exited ({self.proc.returncode}): "
                        f"{err.decode(errors='replace').strip()}\n"
                        "pick a source: pactl list short sources"
                    )
                break
            self.buf += chunk
            self.drained += len(chunk)
        if len(self.buf) > self.nbytes:
            del self.buf[: len(self.buf) - self.nbytes]
        if len(self.buf) < self.nbytes:
            return None
        return struct.unpack(f"<{self.nsamples}h", bytes(self.buf))

    def close(self):
        if self._impl is not None:
            self._impl.close()
            return
        if self.proc:
            self.proc.terminate()
            self.proc.wait()
            self.proc.stdout.close()
            self.proc.stderr.close()


class Spectrum:
    """Pure-python radix-2 FFT into log-spaced frequency bands"""

    def __init__(self, n, rate, nbands, fmin=50.0, fmax=16000.0):
        self.n = n
        bits = n.bit_length() - 1
        self.rev = [int(f"{i:0{bits}b}"[::-1], 2) for i in range(n)]
        self.win = [0.5 - 0.5 * math.cos(2 * math.pi * i / (n - 1)) for i in range(n)]
        self.tw = {}
        m = 2
        while m <= n:
            self.tw[m] = [cmath.exp(-2j * math.pi * k / m) for k in range(m // 2)]
            m *= 2
        edges = [fmin * (fmax / fmin) ** (i / nbands) for i in range(nbands + 1)]
        self.bins = []
        for b in range(nbands):
            lo = max(1, round(edges[b] * n / rate))
            hi = min(max(lo + 1, round(edges[b + 1] * n / rate)), n // 2)
            self.bins.append((lo, hi))
        # gentle treble tilt so highs register against bass-heavy spectra
        self.tilt = [1.0 + 0.05 * b for b in range(nbands)]

    def bands(self, samples):
        """samples: int16 sequence of length n -> list of band magnitudes."""
        n, rev, win = self.n, self.rev, self.win
        x = [complex(samples[rev[i]] * win[rev[i]]) for i in range(n)]
        m = 2
        while m <= n:
            tw = self.tw[m]
            half = m // 2
            for start in range(0, n, m):
                for k in range(half):
                    a = x[start + k]
                    b = x[start + k + half] * tw[k]
                    x[start + k] = a + b
                    x[start + k + half] = a - b
            m *= 2
        out = []
        for (lo, hi), t in zip(self.bins, self.tilt):
            acc = 0.0
            for i in range(lo, hi):
                c = x[i]
                acc += c.real * c.real + c.imag * c.imag
            # band energy (sum, not mean): a pure tone reads the same in any
            # band, and wide treble bands offset music's natural 1/f falloff
            out.append(t * math.sqrt(acc) / (n * 32768.0))
        return out

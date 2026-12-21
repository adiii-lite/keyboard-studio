<<<<<<< HEAD
# Kreo Hive 65 — RGB Control & Keyboard Studio for Windows

Control your **Kreo Hive 65** (and **Aula F75**, USB `258a:010c`) RGB lighting natively on **Windows**, with live on-screen preview, system-wide audio & video reactive effects, global typing effects, and zero vendor bloatware.

## Quick Start (Windows)

1. Plug in your keyboard via USB cable in **wired mode** (close any official Kreo/Aula software if it is open so it doesn't hold exclusive HID access).
2. Double-click `launch_studio.bat` (or run from PowerShell):

```powershell
.venv\Scripts\python.exe keyboardrgb_gui.py
```

Or install dependencies into your own Python 3.10+ environment:

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements-gui.txt
.venv\Scripts\python.exe keyboardrgb_gui.py
```

## Effect Categories

All effects are organized under clean headings in the left sidebar:

- **Static:** Solid Color, Gradient, Rainbow
- **Animated:** Rainbow Wave, Color Flux, Breathing, Aurora Borealis, Ember Fire, Starlight Twinkle, Cyber Rain, Interference Plasma
- **Video & Audio:**
  - **Video & Audio Sync (`media`)** — Syncs simultaneously with video and audio playing on your PC, with selectable styles including **Wave** (default), **Equalizer Bars**, **Beat Pulse**, and **Ripple**
  - **Screen Sync (`screen`)** — Mirrors your active monitor onto the keys (follows focus across monitors)
- **Music Visualizer:** Spectrum Wave, Equalizer Bars, Black Hole, Bass Ripple, Bass & Treble, Bass Waterfall, VU Peak Meter
- **Typing Effects:** Splash, Ripple, Typing Trail, Heatmap, Raindrops, Sonar, Matrix Rain, Crosshair, Sparkle, Meteor, Erase

## CLI Usage

```powershell
.venv\Scripts\python.exe keyboardrgb.py color ff4242
.venv\Scripts\python.exe keyboardrgb.py aurora
.venv\Scripts\python.exe keyboardrgb.py fire --theme plasma
.venv\Scripts\python.exe keyboardrgb.py media --style wave
.venv\Scripts\python.exe keyboardrgb.py audio --effect vu
.venv\Scripts\python.exe keyboardrgb.py reactive --effect meteor
.venv\Scripts\python.exe keyboardrgb.py status
.venv\Scripts\python.exe keyboardrgb.py stop
```

## Windows Features

- **Native HID streaming (`win_hid.py`):** Zero external drivers needed — uses Windows SetupAPI + `hid.dll` (`HidD_SetFeature`).
- **WASAPI Loopback Audio (`audio.py`):** Captures whatever audio your PC is playing via `PyAudioWPatch`.
- **Fast Screen & Video Capture (`screen.py`):** Captures displays with `mss` + Pillow and tracks your focused monitor automatically.
- **Global Typing Effects (`reactive.py`):** Uses a native Win32 `WH_KEYBOARD_LL` keyboard hook so typing effects work in every application.
- **Tray, Autostart & Start Menu:** Supports Launch on login (Registry Run key), Close to tray, Background runner, and Start Menu shortcut creation in Settings.
- **Building a standalone Windows `.exe`:**

```powershell
.venv\Scripts\python.exe -m PyInstaller --noconfirm packaging\keyboard-studio-win.spec
```
=======
# keyboard-studio
Keyboard Studio is a Windows application for managing and customizing supported mechanical keyboards. It brings multiple keyboard models into one unified interface, including Cosmic Byte Artemis (Experimental), Kreo Hive 65, and Aula F75, with more devices planned for future support.
>>>>>>> 08d498f391bcf226d497283b68a43c97ac33fd5e

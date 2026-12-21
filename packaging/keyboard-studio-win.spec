# PyInstaller single-file spec for Keyboard Studio on Windows:
#   .venv\Scripts\python.exe -m PyInstaller --noconfirm packaging\keyboard-studio-win.spec
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
ICON_PATH = os.path.join(ROOT, "packaging", "keyboard-studio.ico")

UNUSED_QT = [
    "PySide6." + m for m in (
        "QtQml", "QtQuick", "QtQuickWidgets", "QtQuickControls2", "QtPdf", "QtPdfWidgets",
        "QtMultimedia", "QtMultimediaWidgets", "QtWebEngineCore", "QtWebEngineWidgets",
        "QtWebChannel", "QtWebSockets", "QtSql", "QtTest", "QtXml", "QtPrintSupport",
        "QtOpenGLWidgets", "QtConcurrent", "QtHelp", "QtDesigner", "QtUiTools",
        "Qt3DCore", "QtCharts", "QtDataVisualization", "QtBluetooth", "QtPositioning",
        "QtSerialPort", "QtSensors", "QtTextToSpeech", "QtSpatialAudio",
    )
]

a = Analysis(
    [os.path.join(ROOT, "keyboardrgb_gui.py")],
    pathex=[ROOT],
    datas=[
        (os.path.join(ROOT, "profiles"), "profiles"),
        (os.path.join(ROOT, "manual.md"), "."),
        (os.path.join(ROOT, "packaging", "keyboard-studio.png"), "packaging"),
    ],
    hiddenimports=[
        "keyboardrgb", "effects", "reactive", "screen", "audio", "engine",
        "params", "devlock", "errors", "kbd_profiles", "device", "color", "win_hid",
        "gui", "gui.app", "gui.autostart", "gui.background", "gui.catalog",
        "gui.controller", "gui.hardware", "gui.icons", "gui.legends",
        "gui.main_window", "gui.permissions", "gui.runtime", "gui.settings",
        "gui.single_instance", "gui.sources", "gui.theme", "gui.tray",
        "gui.widgets", "gui.widgets.color_picker", "gui.widgets.controls",
        "gui.widgets.dialogs", "gui.widgets.keyboard_view", "gui.widgets.palette",
        "gui.widgets.param_panel", "gui.widgets.sidebar", "gui.widgets.stage",
        "gui.widgets.tooltip",
        "pyaudiowpatch", "mss", "PIL", "PIL.Image", "PIL.ImageFilter",
    ],
    excludes=["tkinter", "unittest", "pydoc", *UNUSED_QT],
    noarchive=False,
)

# Trim unused Qt translations & heavy unused plugins (keep svg/ico imageformats + windows platform)
DROP_PREFIXES = (
    "PySide6/Qt6/translations/",
    "PySide6/Qt/translations/",
    "PySide6/Qt6/plugins/sqldrivers/",
    "PySide6/Qt6/plugins/tls/",
    "PySide6/Qt6/plugins/networkinformation/",
    "PySide6/Qt6/plugins/generic/",
)
a.binaries = [b for b in a.binaries if not b[0].replace("\\", "/").startswith(DROP_PREFIXES)]
a.datas = [d for d in a.datas if not d[0].replace("\\", "/").startswith(DROP_PREFIXES)]

pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="KeyboardStudio",
    icon=ICON_PATH if os.path.exists(ICON_PATH) else None,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
)

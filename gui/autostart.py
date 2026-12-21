"""Launch on login and app-launcher shortcuts (Windows Registry/Start Menu + Linux XDG)."""
import os
import shlex
import shutil
import subprocess
import sys

from gui import runtime

IS_WINDOWS = sys.platform == "win32"
NAME = "keyboardrgb-studio.desktop"
ICON = "keyboard-studio"
WIN_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
WIN_APP_NAME = "Keyboard Studio"


def _config_home():
    return os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")


def autostart_path():
    return os.path.join(_config_home(), "autostart", NAME)


def launcher_path():
    if IS_WINDOWS:
        appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs",
                            f"{WIN_APP_NAME}.lnk")
    data = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(data, "applications", NAME)


def exec_line(tray=False):
    args = runtime.app_command() + (["--tray"] if tray else [])
    if IS_WINDOWS:
        return subprocess.list2cmdline(args)
    return shlex.join(args)


def _win_app_cmd(tray=False):
    cmd = list(runtime.app_command())
    if cmd and os.path.basename(cmd[0]).lower() == "python.exe":
        pw = os.path.join(os.path.dirname(cmd[0]), "pythonw.exe")
        if os.path.exists(pw):
            cmd[0] = pw
    if tray:
        cmd.append("--tray")
    return cmd


def _desktop(tray):
    return "\n".join([
        "[Desktop Entry]",
        "Type=Application",
        "Name=Keyboard Studio",
        "Comment=Preview and run RGB keyboard lighting effects",
        f"Exec={exec_line(tray)}",
        f"Icon={ICON if _install_icon() else 'input-keyboard'}",
        "Terminal=false",
        "Categories=Utility;Settings;HardwareSettings;",
        "StartupNotify=false",
        "X-GNOME-Autostart-enabled=true" if tray else "",
        "",
    ])


def _install_icon():
    src = runtime.data_path("packaging/keyboard-studio.png")
    if not os.path.exists(src):
        return False
    data = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    dest = os.path.join(data, "icons", "hicolor", "256x256", "apps", ICON + ".png")
    try:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copyfile(src, dest)
    except OSError:
        return False
    return True


def is_enabled():
    if IS_WINDOWS:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY, 0, winreg.KEY_READ) as k:
                winreg.QueryValueEx(k, WIN_APP_NAME)
            return True
        except OSError:
            return False
    return os.path.exists(autostart_path())


def set_enabled(on):
    if IS_WINDOWS:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY) as k:
            if on:
                cmd = subprocess.list2cmdline(_win_app_cmd(tray=True))
                winreg.SetValueEx(k, WIN_APP_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(k, WIN_APP_NAME)
                except FileNotFoundError:
                    pass
        return
    path = autostart_path()
    if on:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(_desktop(tray=True))
    elif os.path.exists(path):
        os.remove(path)


def install_launcher():
    path = launcher_path()
    if IS_WINDOWS:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        cmd = _win_app_cmd(tray=False)
        target = cmd[0].replace("'", "''")
        args = subprocess.list2cmdline(cmd[1:]).replace("'", "''") if len(cmd) > 1 else ""
        workdir = runtime.ROOT.replace("'", "''")
        lnk = path.replace("'", "''")
        ps = (
            f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
            f"$s.TargetPath='{target}';$s.Arguments='{args}';"
            f"$s.WorkingDirectory='{workdir}';$s.Save()"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       check=False, creationflags=subprocess.CREATE_NO_WINDOW)
        return path
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(_desktop(tray=False))
    return path


def launcher_installed():
    return os.path.exists(launcher_path())


def hyprland():
    if IS_WINDOWS:
        return False
    return "hyprland" in os.environ.get("XDG_CURRENT_DESKTOP", "").lower()


def hyprland_line():
    return f"exec-once = {exec_line(tray=True)}"


def needs_hypr_hint():
    if IS_WINDOWS:
        return False
    return hyprland() and not (shutil.which("uwsm") or shutil.which("dex"))

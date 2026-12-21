@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" "keyboardrgb_gui.py" %*
) else if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" "keyboardrgb_gui.py" %*
) else (
    python "keyboardrgb_gui.py" %*
)

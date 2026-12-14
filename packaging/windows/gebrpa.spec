# Сборка для Windows без установки Python: папка GebRPA с тремя программами.
#   pip install pyinstaller -r requirements-desktop.txt && pyinstaller packaging/windows/gebrpa.spec
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parents[1]
ICON = str(Path(SPECPATH) / "gebrpa.ico")
hidden = collect_submodules("rpa_engine") + collect_submodules("rpa_robot") + collect_submodules("gebrpa_taskmining") + collect_submodules("gebrpa_desktop") + [
    "pywinauto", "keyring.backends.Windows", "pystray._win32", "pyautogui", "pyperclip", "pytesseract", "cv2", "PIL.ImageGrab", "PIL.ImageTk"]

DATA = collect_data_files("tzdata") + [(str(ROOT / "gebrpa_desktop" / f), "gebrpa_desktop") for f in ("ui.html", "icon.png")]


def program(script, name, console):
    a = Analysis([str(Path(SPECPATH) / script)], pathex=[str(ROOT)], hiddenimports=hidden, datas=DATA,
                 excludes=["pytest", "orchestrator", "fastapi", "sqlalchemy"])
    exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name=name, console=console, icon=ICON, upx=False)
    return exe, a


picker, a1 = program("picker_main.py", "GebRPA Picker", False)
robot, a2 = program("robot_main.py", "gebrpa-robot", True)
desktop, a3 = program("desktop_main.py", "GebRPA Desktop", False)
COLLECT(picker, a1.binaries, a1.datas, robot, a2.binaries, a2.datas, desktop, a3.binaries, a3.datas, name="GebRPA", upx=False)

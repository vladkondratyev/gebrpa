# Сборка для Windows без установки Python: папка GebRPA с двумя программами.
#   pip install pyinstaller && pyinstaller packaging/windows/gebrpa.spec
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parents[1]
ICON = str(Path(SPECPATH) / "gebrpa.ico")
hidden = collect_submodules("rpa_engine") + collect_submodules("rpa_robot") + collect_submodules("gebrpa_taskmining") + [
    "pywinauto", "pyautogui", "pyperclip", "pytesseract", "cv2", "PIL.ImageGrab", "PIL.ImageTk"]


def program(script, name, console):
    a = Analysis([str(Path(SPECPATH) / script)], pathex=[str(ROOT)], hiddenimports=hidden, datas=collect_data_files("tzdata"),
                 excludes=["pytest", "orchestrator", "fastapi", "sqlalchemy"])
    exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name=name, console=console, icon=ICON, upx=False)
    return exe, a


picker, a1 = program("picker_main.py", "GebRPA Picker", False)
robot, a2 = program("robot_main.py", "gebrpa-robot", True)
COLLECT(picker, a1.binaries, a1.datas, robot, a2.binaries, a2.datas, name="GebRPA", upx=False)

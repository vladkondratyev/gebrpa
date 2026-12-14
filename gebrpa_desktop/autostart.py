"""Запуск GebRPA Desktop при входе в систему — только для текущего пользователя, без прав администратора."""
from __future__ import annotations

import os
import plistlib
import shlex
import subprocess
import sys
from pathlib import Path
from typing import List

NAME, LABEL = "GebRPA Desktop", "ru.gebrpa.desktop"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
ROOT = str(Path(__file__).resolve().parent.parent)


def command() -> List[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--hidden"]
    exe = Path(sys.executable)
    if sys.platform.startswith("win") and exe.with_name("pythonw.exe").exists():
        exe = exe.with_name("pythonw.exe")  # без чёрного окна
    return [str(exe), str(Path(ROOT) / "gebrpa_desktop" / "__main__.py"), "--hidden"]


def _file(home: Path) -> Path:
    if sys.platform == "darwin":
        return home / "Library/LaunchAgents" / f"{LABEL}.plist"
    return Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "autostart" / "gebrpa-desktop.desktop"


def enabled(home: Path = Path.home()) -> bool:
    if sys.platform.startswith("win"):
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                winreg.QueryValueEx(key, NAME)
            return True
        except OSError:
            return False
    return _file(home).exists()


def set_enabled(on: bool, home: Path = Path.home()) -> None:
    if sys.platform.startswith("win"):
        import winreg

        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if on:
                winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, subprocess.list2cmdline(command()))
            else:
                try:
                    winreg.DeleteValue(key, NAME)
                except FileNotFoundError:
                    pass
        return
    path = _file(home)
    if not on:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":
        path.write_bytes(plistlib.dumps({"Label": LABEL, "ProgramArguments": command(), "RunAtLoad": True}))
    else:
        line = " ".join(shlex.quote(a) for a in command())
        path.write_text(f"[Desktop Entry]\nType=Application\nName={NAME}\nExec={line}\n", encoding="utf-8")

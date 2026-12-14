"""Что приложение хранит на компьютере: состояние, разрешения, история запусков и пароли.

Токен устройства и пароли роботов лежат в хранилище системы (диспетчер учётных данных Windows, Связка ключей macOS,
Secret Service в Linux), остальное — в папке пользователя. Пароли на сервер не отправляются.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

SERVICE = "GebRPA Desktop"
KEEP_RUNS = 200      # записей в истории
KEEP_FOLDERS = 30    # папок с журналом и снимками


def default_dir() -> Path:
    if os.environ.get("GEBRPA_DESKTOP_DIR"):
        return Path(os.environ["GEBRPA_DESKTOP_DIR"])
    if sys.platform.startswith("win"):
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "GebRPA" / "Desktop"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/GebRPA Desktop"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "gebrpa-desktop"


class VaultError(RuntimeError):
    pass


class Vault:
    """Пароли в хранилище системы. Если его нет, пароль не сохраняется вовсе: открытым текстом на диск не пишем."""

    def __init__(self, scope: str) -> None:
        self.scope = scope  # папка данных: две установки не мешают друг другу

    def _ring(self) -> Any:
        try:
            import keyring
            from keyring.backends import fail

            if isinstance(keyring.get_keyring(), fail.Keyring):
                raise VaultError("В системе нет хранилища паролей (Linux: установите gnome-keyring или KWallet)")
            return keyring
        except ImportError:
            raise VaultError("Не установлен пакет keyring: pip install -r requirements-desktop.txt") from None

    def get(self, name: str) -> Optional[str]:
        try:
            return self._ring().get_password(SERVICE, f"{self.scope}:{name}")
        except VaultError:
            raise
        except Exception as exc:
            raise VaultError(f"Хранилище паролей недоступно: {exc}") from None

    def set(self, name: str, value: str) -> None:
        try:
            self._ring().set_password(SERVICE, f"{self.scope}:{name}", value)
        except VaultError:
            raise
        except Exception as exc:
            raise VaultError(f"Не удалось сохранить пароль: {exc}") from None

    def delete(self, name: str) -> None:
        try:
            self._ring().delete_password(SERVICE, f"{self.scope}:{name}")
        except Exception:
            pass  # нечего удалять


class Store:
    def __init__(self, folder: Optional[Path] = None, vault: Any = None) -> None:
        self.dir = Path(folder or default_dir())
        self.dir.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            os.chmod(self.dir, 0o700)
        self.vault = vault if vault is not None else Vault(str(self.dir))

    def load(self, name: str, default: Any) -> Any:
        try:
            return json.loads((self.dir / f"{name}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default

    def save(self, name: str, data: Any) -> None:
        """Через временный файл: выключение компьютера посреди записи не испортит данные."""
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=f".{name}-")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, self.dir / f"{name}.json")

    # ---------------------------------------------------------------- история
    def run_dir(self, uid: str) -> Path:
        path = self.dir / "runs" / uid
        path.mkdir(parents=True, exist_ok=True)
        return path

    def history(self) -> List[Dict[str, Any]]:
        return self.load("history", [])

    def add_run(self, run: Dict[str, Any]) -> None:
        self.save("history", ([run] + self.history())[:KEEP_RUNS])
        folders = sorted((self.dir / "runs").glob("*"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in folders[KEEP_FOLDERS:]:
            shutil.rmtree(old, ignore_errors=True)

    def run_log(self, uid: str) -> str:
        if not all(c in "0123456789abcdef-" for c in uid):
            return ""
        try:
            return (self.dir / "runs" / uid / "log.txt").read_text(encoding="utf-8")[-200_000:]
        except OSError:
            return ""

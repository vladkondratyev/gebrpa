"""Окно GebRPA Desktop: pywebview показывает «Мои роботы», значок в трее держит приложение рядом (Windows, Linux).

Окно со списком роботов — локальная страница ui.html; только она видит методы Bridge. Дизайнер открывается отдельным
окном с сервера компании, обычным входом сотрудника, и к этим методам доступа не имеет.
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from . import VERSION, autostart
from .station import Station, StationError
from .store import VaultError

log = logging.getLogger("gebrpa.desktop")
HERE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "gebrpa_desktop"


class Bridge:
    """Методы, которые вызывает ui.html. Поля с «_» pywebview наружу не отдаёт."""

    def __init__(self, station: Station, open_designer: Callable[[str, str], None]) -> None:
        self._station, self._open = station, open_designer

    def _do(self, fn: Callable[[], Any]) -> Dict[str, Any]:
        try:
            return {"ok": True, "result": fn()}
        except (StationError, VaultError) as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:
            log.exception("Ошибка интерфейса")
            return {"ok": False, "error": f"Неожиданная ошибка: {exc}"}

    def state(self) -> Dict[str, Any]:
        return self._do(lambda: {**self._station.state(), "autostart": autostart.enabled()})

    def connect(self, server: str, code: str) -> Dict[str, Any]:
        return self._do(lambda: self._station.connect(server, code))

    def disconnect(self) -> Dict[str, Any]:
        return self._do(self._station.disconnect)

    def sync(self) -> Dict[str, Any]:
        return self._do(self._station.sync)

    def run(self, process_id: int, inputs: Dict[str, Any]) -> Dict[str, Any]:
        return self._do(lambda: self._station.start(int(process_id), dict(inputs or {})))

    def stop(self) -> Dict[str, Any]:
        return self._do(self._station.stop_run)

    def schedule(self, process_id: int, cron: str) -> Dict[str, Any]:
        return self._do(lambda: self._station.set_schedule(int(process_id), str(cron)))

    def secret(self, name: str, value: str) -> Dict[str, Any]:
        return self._do(lambda: self._station.set_secret(str(name), str(value)))

    def log(self, uid: str) -> Dict[str, Any]:
        return self._do(lambda: self._station.store.run_log(str(uid)))

    def autostart(self, on: bool) -> Dict[str, Any]:
        return self._do(lambda: autostart.set_enabled(bool(on)))

    def designer(self, process_id: int = 0) -> Dict[str, Any]:
        server = self._station.link.get("server")
        path = f"/#/designer/{int(process_id)}" if process_id else "/#/my"
        return self._do(lambda: self._open(f"{server}{path}", "GebRPA — дизайнер")) if server else {"ok": False, "error": "Нет подключения"}


def _lock_file(station: Station) -> Optional[Any]:
    """Вторая копия приложения запускала бы расписания повторно. None — уже запущено."""
    f = open(station.store.dir / "app.lock", "a+")
    try:
        if os.name == "nt":
            import msvcrt

            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None


def _tray(window: Any, quit_: Callable[[], None]) -> Optional[Any]:
    """Значок в трее. На macOS его нет: значку и окну нужен один и тот же главный поток, приложение живёт в Dock."""
    if sys.platform == "darwin":
        return None
    try:
        import pystray
        from PIL import Image

        icon = pystray.Icon("gebrpa", Image.open(HERE / "icon.png"), "GebRPA — мои роботы", pystray.Menu(
            pystray.MenuItem("Мои роботы", lambda: (window.show(), window.restore()), default=True),
            pystray.MenuItem("Выйти", quit_)))
        threading.Thread(target=icon.run, daemon=True, name="gebrpa-tray").start()
        return icon
    except Exception as exc:  # нет трея (некоторые окружения Linux) — работаем без него
        log.warning("Значок в трее недоступен: %s", exc)
        return None


_quitting = threading.Event()


def close_all(*_: Any) -> None:
    import webview

    _quitting.set()
    for w in list(webview.windows):
        w.destroy()


def main(station: Station, hidden: bool = False) -> int:
    try:
        import webview
    except ImportError:
        print("Нет окна приложения: pip install -r requirements-desktop.txt. "
              "Без окна: python -m gebrpa_desktop connect | list | run | serve", file=sys.stderr)
        return 2
    lock = _lock_file(station)
    if lock is None:
        print("GebRPA Desktop уже запущен", file=sys.stderr)
        return 3

    def open_designer(url: str, title: str) -> None:
        webview.create_window(title, url, width=1440, height=900)

    # текстом, а не адресом: иначе окно после обновления приложения показывало бы страницу из своего кэша
    page = (HERE / "ui.html").read_text(encoding="utf-8")
    window = webview.create_window("GebRPA — мои роботы", html=page, js_api=Bridge(station, open_designer),
                                   width=920, height=720, min_size=(640, 480), hidden=hidden and sys.platform != "darwin")
    _quitting.clear()
    icon = _tray(window, close_all)

    def closing() -> bool:
        if icon is None or _quitting.is_set():
            return True
        window.hide()  # крестик прячет окно, расписания продолжают работать
        return False

    window.events.closing += closing
    threading.Thread(target=station.loop, daemon=True, name="gebrpa-station").start()
    try:
        webview.start(private_mode=False, storage_path=str(station.store.dir / "browser"))
    except Exception as exc:
        log.exception("Окно не открылось")
        if sys.platform.startswith("win"):
            import ctypes

            text = ("Не удалось открыть окно. Скорее всего, в системе нет Microsoft Edge WebView2 Runtime.\n"
                    f"Установить его?\n\n{exc}")
            if ctypes.windll.user32.MessageBoxW(0, text, f"GebRPA Desktop {VERSION}", 0x24) == 6:
                webbrowser.open("https://developer.microsoft.com/microsoft-edge/webview2/")
        return 1
    finally:
        station.stop_event.set()
        station.stop_run()
        if icon is not None:
            icon.stop()
        lock.close()
    return 0

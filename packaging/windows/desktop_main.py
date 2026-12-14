"""GebRPA Desktop.exe — личные роботы сотрудника. Произвольные файлы процессов эта программа не запускает."""
import sys


def selftest() -> int:
    """Проверка сборки в CI: окно WebView2 открывается, мост отвечает, хранилище паролей и автозапуск работают."""
    import tempfile
    import threading
    from pathlib import Path

    import pystray  # noqa: F401
    import webview

    from gebrpa_desktop import app, autostart
    from gebrpa_desktop.station import Station
    from gebrpa_desktop.store import Store

    station = Station(Store(Path(tempfile.mkdtemp())))
    station.store.vault.set("проверка", "тайна")
    if station.store.vault.get("проверка") != "тайна":
        return 4
    station.store.vault.delete("проверка")
    before = autostart.enabled()
    autostart.set_enabled(True)
    if not autostart.enabled():
        return 5
    autostart.set_enabled(before)
    result = {"code": 6}

    def probe() -> None:
        import time

        try:
            while not webview.windows:
                time.sleep(0.2)
            window = webview.windows[0]
            window.events.loaded.wait(60)
            for _ in range(60):  # форма подключения рисуется после ответа моста
                if window.evaluate_js("!!document.getElementById('server')"):
                    result["code"] = 0
                    break
                time.sleep(0.5)
        finally:
            app.close_all()

    threading.Thread(target=probe, daemon=True).start()
    return app.main(station) or result["code"]


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    from gebrpa_desktop.__main__ import main

    sys.exit(main())

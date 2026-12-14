"""GebRPA Desktop.

  python -m gebrpa_desktop                                   # окно «Мои роботы»
  python -m gebrpa_desktop connect https://rpa.company.ru ABCD-2345
  python -m gebrpa_desktop list
  python -m gebrpa_desktop run 12 --var folder=C:/in         # номер робота — из list
  python -m gebrpa_desktop serve                             # без окна: связь с сервером и расписания
  python -m gebrpa_desktop disconnect
"""
from __future__ import annotations

import argparse
import json
import logging
import sys

if not __package__:  # запущен файлом (автозапуск), а не через python -m
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gebrpa_desktop import VERSION  # noqa: E402
from gebrpa_desktop.station import Station, StationError  # noqa: E402
from gebrpa_desktop.store import VaultError  # noqa: E402


def _var(raw: str) -> tuple:
    name, _, value = raw.partition("=")
    try:
        return name, json.loads(value)
    except ValueError:
        return name, value


def _run(st: Station, process_id: int, variables: list) -> int:
    uid = st.start(process_id, dict(_var(v) for v in variables) if variables else None)
    try:
        st.wait()
    except KeyboardInterrupt:
        st.stop_run()
        st.wait(30)
    run = next(h for h in st.store.history() if h["uid"] == uid)
    print(st.store.run_log(uid), end="")
    print({"success": "Готово", "failed": f"Ошибка: {run['error']}", "cancelled": "Остановлен"}[run["status"]])
    return 0 if run["status"] == "success" else 1


def main() -> int:
    ap = argparse.ArgumentParser(prog="gebrpa_desktop", description="Личные роботы GebRPA на этом компьютере")
    ap.add_argument("--version", action="version", version=VERSION)
    ap.add_argument("--hidden", action="store_true", help="запустить свёрнутым в трей (для автозапуска)")
    sub = ap.add_subparsers(dest="cmd")
    c = sub.add_parser("connect", help="подключить компьютер кодом из раздела «Мои роботы»")
    c.add_argument("server")
    c.add_argument("code")
    sub.add_parser("list", help="роботы, разрешённые на этом компьютере")
    r = sub.add_parser("run", help="запустить робота")
    r.add_argument("id", type=int)
    r.add_argument("--var", action="append", default=[], help="имя=значение")
    sub.add_parser("serve", help="работать без окна")
    sub.add_parser("disconnect", help="отключить компьютер от сервера")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    st = Station()
    if args.cmd is None:
        from gebrpa_desktop.app import main as window

        return window(st, args.hidden)
    try:
        if args.cmd == "connect":
            st.connect(args.server, args.code)
            print(f"Подключено: {st.link['user']} @ {st.link['server']}")
        elif args.cmd == "disconnect":
            st.disconnect()
            print("Отключено")
        elif args.cmd == "serve":
            try:
                st.loop()
            except KeyboardInterrupt:
                st.stop_run()
                st.wait(30)
        elif args.cmd == "run":
            return _run(st, args.id, args.var)
        else:
            if st.connected:
                try:
                    st.sync()
                except StationError as exc:
                    print(f"({exc})", file=sys.stderr)
            for robot in st.state()["robots"]:
                print(f"{robot['id']:>5}  {'готов ' if robot['ready'] else '—     '} {robot['name']}"
                      + (f"  ({robot['problem']})" if robot["problem"] else ""))
    except (StationError, VaultError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

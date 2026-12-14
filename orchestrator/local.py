"""Запуск «всё на одном компьютере»: сервер с интерфейсом и робот — одной командой.

  python -m orchestrator start

Подходит, чтобы попробовать GebRPA или автоматизировать свою работу. Для компании сервер ставят отдельно,
а роботов подключают с рабочих мест: python -m rpa_robot agent --server … (раздел «Роботы»).
"""
from __future__ import annotations

import os
import platform
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from typing import Dict, Optional

from sqlalchemy import select


def _port_busy(host: str, port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1" if host in ("0.0.0.0", "::") else host, port)) == 0


class RobotProcess(threading.Thread):
    """Держит робота запущенным: если он завершился с ошибкой, поднимает снова."""

    def __init__(self, server: str, name: str, tags: str, env: Dict[str, str]) -> None:
        super().__init__(daemon=True, name="local-robot")
        # токен — через окружение: аргументы команд видны другим пользователям компьютера
        self.cmd = [sys.executable, "-m", "rpa_robot", "agent", "--server", server, "--name", name, "--tags", tags]
        self.env, self.stopping = env, threading.Event()
        self.proc: Optional[subprocess.Popen] = None

    def run(self) -> None:
        while not self.stopping.is_set():
            self.proc = subprocess.Popen(self.cmd, env=self.env)
            if self.stopping.is_set():  # остановили, пока процесс создавался
                self.proc.terminate()
            code = self.proc.wait()
            if not self.stopping.is_set():
                print(f"Робот остановился (код {code}), запускаю снова через 5 секунд", file=sys.stderr)
                self.stopping.wait(5)

    def stop(self) -> None:
        self.stopping.set()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def _open_when_ready(url: str, host: str, port: int) -> None:
    for _ in range(60):
        if _port_busy(host, port):
            webbrowser.open(url)
            return
        time.sleep(0.5)


def start(host: str, port: int, name: str, tags: str, robot: bool = True, browser: bool = True) -> int:
    if _port_busy(host, port):
        print(f"Порт {port} уже занят: возможно, GebRPA уже запущена — откройте http://localhost:{port}. "
              f"Другой порт: --port {port + 1}", file=sys.stderr)
        return 1
    from .models import SessionLocal, User, init_db

    init_db()
    with SessionLocal() as db:
        has_users = db.execute(select(User.id).limit(1)).first() is not None
    if not os.environ.get("RPA_TOKEN"):
        if has_users:  # люди входят по паролю, а роботу нужен ключ — он живёт до остановки
            os.environ["RPA_TOKEN"] = secrets.token_urlsafe(32)
        elif host not in ("127.0.0.1", "localhost", "::1"):
            print("Без пользователей и RPA_TOKEN открывать сервер в сеть нельзя: любой сможет управлять роботом.\n"
                  "Сначала: python -m orchestrator create-user admin --role admin", file=sys.stderr)
            return 2
    import uvicorn

    from .main import app  # после RPA_TOKEN: сервер читает его при загрузке

    url = f"http://localhost:{port}"
    print(f"\nGebRPA: {url}\nРобот: {'на этом компьютере' if robot else 'не запускается (--no-robot)'}. "
          "Остановить — Ctrl+C.\n", flush=True)
    agent = None
    if robot:
        agent = RobotProcess(f"http://127.0.0.1:{port}", name or platform.node() or "robot-local", tags, dict(os.environ))
        agent.start()
    if browser:
        threading.Thread(target=_open_when_ready, args=(url, host, port), daemon=True).start()
    # uvicorn после остановки повторяет полученный сигнал; без обработчика процесс умер бы, оставив робота работать
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        uvicorn.run(app, host=host, port=port, log_level="warning")
    except KeyboardInterrupt:
        pass
    finally:
        if agent:
            agent.stop()
    return 0

#!/bin/sh
# GebRPA на этом компьютере: первый запуск ставит всё нужное, следующие — сразу открывают интерфейс.
set -e
cd "$(dirname "$0")"
PY=${PYTHON:-python3}
command -v "$PY" >/dev/null || { echo "Нужен Python 3.9 или новее: https://www.python.org/downloads/"; exit 1; }
[ -x .venv/bin/python ] || "$PY" -m venv .venv
if ! cmp -s requirements.txt .venv/gebrpa-requirements.txt; then
  echo "Устанавливаю зависимости — это нужно один раз, займёт несколько минут…"
  .venv/bin/python -m pip install -q --upgrade pip || true  # старый pip не находит готовые пакеты и пытается собирать их сам
  .venv/bin/python -m pip install -q -r requirements.txt
  .venv/bin/python -m pip install -q pyautogui pyperclip ||
    echo "Мышь и клавиатура для блоков Desktop и Vision не установились; сайты, Excel, почта и остальное работают."
  .venv/bin/python -m playwright install chromium
  cp requirements.txt .venv/gebrpa-requirements.txt
fi
exec .venv/bin/python -m orchestrator start "$@"

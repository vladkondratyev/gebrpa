@echo off
rem GebRPA on this computer: first run installs everything, later runs just open the interface.
chcp 65001 >nul
setlocal
set PYTHONUTF8=1
cd /d "%~dp0"
if exist .venv\Scripts\python.exe goto deps
where py >nul 2>nul && (py -3 -m venv .venv) || (python -m venv .venv)
if not exist .venv\Scripts\python.exe (
  echo Python 3.9+ is required / Нужен Python 3.9 или новее: https://www.python.org/downloads/
  if not defined CI pause
  exit /b 1
)
:deps
fc /b requirements.txt .venv\gebrpa-requirements.txt >nul 2>nul && goto run
echo Installing, first run only / Устанавливаю зависимости, это нужно один раз...
.venv\Scripts\python.exe -m pip install -q --upgrade pip
.venv\Scripts\python.exe -m pip install -q -r requirements.txt || goto failed
.venv\Scripts\python.exe -m pip install -q pywinauto pyautogui pyperclip || echo Desktop and Vision blocks are unavailable: pywinauto or pyautogui not installed
.venv\Scripts\python.exe -m playwright install chromium || echo Chromium not installed, Microsoft Edge will be used
copy /y requirements.txt .venv\gebrpa-requirements.txt >nul
:run
.venv\Scripts\python.exe -m orchestrator start %*
if errorlevel 1 if not defined CI pause
exit /b %errorlevel%
:failed
echo Installation failed / Установка не удалась
if not defined CI pause
exit /b 1

@echo off
rem Organ: one command, no questions (Windows). Double-click it, or run:
rem   start.cmd          try it on the demo graph (never reads your browser history)
rem   start.cmd --mine   use your own Chrome / Brave / Edge history (stays on this computer)
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" goto installed
echo ^> Installing Organ into .venv (first run only, ~30 s)...
py -3 -m venv .venv 2>nul || python -m venv .venv
if not exist ".venv\Scripts\python.exe" (
  echo Organ needs Python 3.10 or newer: https://www.python.org/downloads/
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install -q --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -q -r requirements.txt || (pause & exit /b 1)
:installed
set "VPY=%~dp0.venv\Scripts\python.exe"

if /i "%~1"=="--mine" goto mine
echo ^> Building the demo graph...
"%VPY%" cli.py demo --no-open >nul
start "" "%~dp0demo\index.html"
echo.
echo   Organ is running on the demo graph. Leave this window open.
echo   Extension, once: chrome://extensions - Developer mode - Load unpacked - %~dp0extension
echo.
"%VPY%" cli.py --db "%~dp0demo\demo.rl" serve
goto end

:mine
echo ^> Reading your browser history (local copy, nothing is uploaded)...
"%VPY%" cli.py sync
echo.
echo   Organ is running on your history. Leave this window open.
echo   Extension, once: chrome://extensions - Developer mode - Load unpacked - %~dp0extension
echo.
"%VPY%" cli.py serve --sync-every 15m

:end
pause

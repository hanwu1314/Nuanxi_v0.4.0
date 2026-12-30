@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONFAULTHANDLER=1
if not exist ".venv\Scripts\python.exe" (
  where py >nul 2>nul
  if errorlevel 1 (
    python -m venv .venv
  ) else (
    py -3 -m venv .venv
  )
  if errorlevel 1 goto :python_error
)
if not exist ".venv\whalebuddy-deps-v3" (
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
  if errorlevel 1 goto :failed
  echo installed>".venv\whalebuddy-deps-v3"
)
".venv\Scripts\python.exe" verify_install.py
if errorlevel 1 goto :failed
".venv\Scripts\python.exe" -c "import tkinter, PIL, sounddevice, websocket, brotli" >nul 2>nul
if errorlevel 1 (
  echo Some dependencies are missing. Rechecking requirements...
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
  if errorlevel 1 goto :failed
)
".venv\Scripts\python.exe" app.py %*
if errorlevel 1 goto :failed
exit /b 0
:python_error
echo Please install Python 3.11 or 3.12 from https://www.python.org/downloads/windows/ first.
echo Make sure Python launcher or Add Python to PATH is enabled.
pause
exit /b 1
:failed
echo WhaleBuddy could not start. Please copy the error above for troubleshooting.
pause
exit /b 1

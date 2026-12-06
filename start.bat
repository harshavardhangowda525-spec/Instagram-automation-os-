@echo off
REM Infinity Content OS - one-command start on Windows. Double-click or run: start.bat
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo Python 3.10 or newer is required. Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  pause & exit /b 1
)
where ffmpeg >nul 2>nul
if errorlevel 1 (
  echo FFmpeg is required. Install it with:  winget install Gyan.FFmpeg
  echo Then close this window, open a new one and run start.bat again.
  pause & exit /b 1
)

if not exist .venv (
  echo Creating a virtual environment...
  python -m venv .venv || (pause & exit /b 1)
)
call .venv\Scripts\activate.bat
echo Installing dependencies (first run takes a few minutes)...
python -m pip install --disable-pip-version-check -q -r backend\requirements.txt || (pause & exit /b 1)
if not exist .env copy .env.example .env >nul
python scripts\hardware_report.py

start "" http://127.0.0.1:8420
python -m backend.app
pause

@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" python -m venv .venv
if not exist ".venv\Scripts\python.exe" (echo Failed to create .venv. Is Python installed? & pause & exit /b 1)
rem install dependencies only if the marker is missing or requirements.txt is newer
".venv\Scripts\python.exe" -c "import os,sys; m='.venv/.req-installed'; sys.exit(0 if os.path.exists(m) and os.path.getmtime(m)>=os.path.getmtime('requirements.txt') else 1)"
if errorlevel 1 (
  echo Installing dependencies, please wait...
  ".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt
  if errorlevel 1 (
    echo Failed to install dependencies. Check the internet connection and run again.
    pause
    exit /b 1
  )
  type nul > ".venv\.req-installed"
)
rem no console window: server runs under pythonw and writes %LOCALAPPDATA%\FileSorter\logs\server.log
start "" "%~dp0.venv\Scripts\pythonw.exe" -m sorter.main
exit /b 0

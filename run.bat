@echo off
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo Python was not found. Install Python 3.10 or newer, tick "Add Python to PATH", then run this file again.
  pause
  exit /b 1
)
if not exist ".deps_ok" (
  echo First run: installing the required libraries ...
  python -m pip install -r requirements.txt
  if errorlevel 1 (
    echo Library installation failed. Check the internet connection / proxy and try again.
    pause
    exit /b 1
  )
  echo ok> .deps_ok
)
python main.py
echo.
pause

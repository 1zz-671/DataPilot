@echo off
setlocal
cd /d "%~dp0"
set "PYTHON=.venv\python.exe"
if not exist "%PYTHON%" set "PYTHON=.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
    echo Python environment missing. See README.md for setup.
    pause
    exit /b 1
)
echo DataPilot - http://127.0.0.1:8011/
echo Press Ctrl+C to stop the server.
"%PYTHON%" -X utf8 -m uvicorn datapilot.main:app --host 127.0.0.1 --port 8011
if errorlevel 1 pause

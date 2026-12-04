@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment...
    python -m venv .venv
)
".venv\Scripts\python.exe" -c "import fastapi, uvicorn, pydantic" 2>nul
if errorlevel 1 (
    echo Installing dependencies...
    ".venv\Scripts\python.exe" -m ensurepip --default-pip >nul 2>&1
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)
echo Starting Satisfactory Blueprint Maker...
".venv\Scripts\python.exe" app.py
pause

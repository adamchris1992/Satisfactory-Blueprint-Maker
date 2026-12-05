@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" -c "pass" >nul 2>&1
if errorlevel 1 (
    if exist ".venv" (
        echo Recreating virtual environment for this PC...
        rmdir /s /q .venv
    ) else (
        echo Creating virtual environment...
    )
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

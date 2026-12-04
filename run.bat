@echo off
setlocal
cd /d "%~dp0"
if errorlevel 1 exit /b 1
REM No-Docker launch for Windows. Needs Python 3.10+ on PATH.
python -m venv .venv || exit /b 1
call .venv\Scripts\activate.bat || exit /b 1
python -m pip install -r requirements.txt || exit /b 1
python -m app.cli reset || exit /b 1
start "API" cmd /k ".venv\Scripts\activate.bat && uvicorn app.main:app --host 0.0.0.0 --port 8000"
timeout /t 4 >nul
set API_URL=http://localhost:8000
python -m streamlit run ui\app.py --server.port 8501 --server.headless true

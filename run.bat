@echo off
setlocal
cd /d "%~dp0"
if errorlevel 1 exit /b 1
REM No-Docker launch for Windows. Needs Python 3.10+ on PATH.
python -m venv .venv || exit /b 1
call .venv\Scripts\activate.bat || exit /b 1
python -m pip install -r requirements.txt || exit /b 1
python -m app.cli reset || exit /b 1
start "API" /b "%VIRTUAL_ENV%\Scripts\python.exe" -m uvicorn app.main:app --host 0.0.0.0 --port 8000
curl.exe --noproxy "*" --fail --silent --show-error --retry 60 --retry-connrefused --retry-delay 1 --max-time 3 http://127.0.0.1:8000/health >nul || exit /b 1
set API_URL=http://localhost:8000
python -m streamlit run ui\app.py --server.port 8501 --server.headless true

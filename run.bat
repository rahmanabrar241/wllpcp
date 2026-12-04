@echo off
REM No-Docker launch for Windows. Needs Python 3.10+ on PATH.
cd /d "%~dp0"
python -m venv .venv
call .venv\Scripts\activate.bat
pip install -q -r requirements.txt
python -m app.cli reset
start "API" cmd /k ".venv\Scripts\activate.bat && uvicorn app.main:app --host 0.0.0.0 --port 8000"
timeout /t 4 >nul
set API_URL=http://localhost:8000
streamlit run ui\app.py --server.port 8501

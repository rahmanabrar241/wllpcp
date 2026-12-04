#!/usr/bin/env bash
# No-Docker launch (equivalent short sequence). Needs Python 3.10+.
set -e
cd "$(dirname "$0")"
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m app.cli reset
uvicorn app.main:app --host 0.0.0.0 --port 8000 &
API_PID=$!
trap "kill $API_PID" EXIT
sleep 3
curl -s localhost:8000/health || true
export API_URL=http://localhost:8000
python -m streamlit run ui/app.py --server.port 8501 --server.headless true

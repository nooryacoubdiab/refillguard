#!/usr/bin/env bash
cd "$(dirname "$0")"
PY=$(command -v python3 || command -v python) || { echo "Python is not installed (need 3.10+)"; exit 1; }
echo "Installing requirements (first time takes a minute)..."
"$PY" -m pip install -q -r requirements.txt
"$PY" -m streamlit run app.py --browser.gatherUsageStats false

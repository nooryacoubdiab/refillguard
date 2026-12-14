@echo off
cd /d "%~dp0"
python --version >nul 2>nul
if errorlevel 1 (
  echo Python is not installed. Install Python 3.12 from python.org and tick "Add python.exe to PATH".
  pause
  exit /b 1
)
echo Installing requirements (first time takes a minute)...
python -m pip install -q -r requirements.txt
echo Starting RefillGuard... close this window to stop.
python -m streamlit run app.py --browser.gatherUsageStats false
pause

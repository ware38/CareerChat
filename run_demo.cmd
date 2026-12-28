@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Create .venv and install requirements-a.txt first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m streamlit run frontend/recommendation.py --server.address 127.0.0.1 --server.headless false --server.port 18081
if errorlevel 1 pause

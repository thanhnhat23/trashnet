@echo off
rem Standalone Dataset Capture + Auto-Bounding + Model Prediction Review Server (http://localhost:8010)
cd /d "%~dp0server"
if not exist ".venv" (
  echo Virtual environment not found. Run run_server.bat first.
  pause
  exit /b 1
)
call .venv\Scripts\activate.bat
echo Starting TrashNet Dataset Collector at http://localhost:8010 ...
python collect_app.py --host 0.0.0.0 --port 8010

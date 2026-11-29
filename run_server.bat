@echo off
rem Start the TrashNet server + web UI at http://localhost:8000
rem   run_server.bat           normal start (pip runs only when requirements.txt changed)
rem   run_server.bat --setup   force reinstall of the requirements
cd /d "%~dp0server"
set "FORCE=0"
if /i "%~1"=="--setup" set "FORCE=1"
if not exist ".venv" python -m venv .venv && set "FORCE=1"
call .venv\Scripts\activate.bat
set "STAMP=.venv\requirements.installed"
if not exist "%STAMP%" set "FORCE=1"
if "%FORCE%"=="0" fc /b requirements.txt "%STAMP%" >nul 2>&1 || set "FORCE=1"
if "%FORCE%"=="1" (
  echo Installing requirements ...
  pip install -q -r requirements.txt && copy /y requirements.txt "%STAMP%" >nul
)
python main.py --host 0.0.0.0 --port 8000

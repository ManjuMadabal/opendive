@echo off
setlocal
cd /d "%~dp0\.."

if not exist ".venv" (
  echo Creating Python virtual environment (.venv)...
  python -m venv .venv
)

call .venv\Scripts\activate.bat
python -m pip install --quiet --upgrade pip
python -m pip install --quiet -r requirements.txt

echo Starting OpenDive Desktop...
python -m opendive.desktop_app %*

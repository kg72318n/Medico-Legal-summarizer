@echo off
title Medico-Legal Summarizer
cd /d "%~dp0"
set PY=python
where python >nul 2>nul || set PY=py
%PY% --version >nul 2>nul || (
  echo Python is not installed. Install Python 3.11 from https://www.python.org/downloads/
  echo During setup tick "Add Python to PATH", then double-click this file again.
  pause & exit /b 1
)
if not exist .venv (
  echo First run: setting up, this takes a few minutes...
  %PY% -m venv .venv
)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip >nul
python -m pip install -r requirements.txt
echo.
echo Starting the app. It will open in your browser at http://localhost:8501
echo Keep this window open while you use it. Close it to stop the app.
python -m streamlit run streamlit_app.py
pause

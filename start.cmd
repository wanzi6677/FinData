@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" research.py --cache
) else (
  python research.py
)
if errorlevel 1 pause

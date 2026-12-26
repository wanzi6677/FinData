@echo off
cd /d "%~dp0"
python research.py
if errorlevel 1 pause

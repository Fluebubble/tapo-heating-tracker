@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" -m tracker.collect --force --verbose
pause

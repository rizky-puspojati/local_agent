@echo off
title WALLE - Local AI Productivity Agent
cd /d "%~dp0"
echo Menjalankan WALLE AI Dashboard...
"%~dp0venv\Scripts\python.exe" "%~dp0app.py"
pause

@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start_bilgedive.ps1" -Voice
if errorlevel 1 pause

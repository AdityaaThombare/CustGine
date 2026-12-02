@echo off
title Customs Clearance Engine - stop
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" -Stop
echo.
echo Stopped. Your data is kept. Run "Launch Customs Portal.bat" to start again.
pause

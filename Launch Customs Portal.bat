@echo off
title Customs Clearance Engine - launcher
cd /d "%~dp0"
echo ============================================================
echo  Customs Clearance Engine - starting (first run takes a few
echo  minutes while images build; later runs are quick)
echo ============================================================
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" -Auto -ExamData -Open
if errorlevel 1 (
  echo.
  echo Something went wrong - see the message above.
) else (
  echo.
  echo The portal is running in Docker. You can close this window.
  echo DBMS demos and the read-only viewer setup are in:
  echo   DBMS Features Demo.bat
)
echo.
pause

@echo off
setlocal EnableExtensions
title Customs Clearance Engine - DBMS Features
cd /d "%~dp0"

:MENU
cls
echo ============================================================
echo   Customs Clearance Engine - DBMS Features Demo
echo ============================================================
echo.
echo   [1] Deadlock and lock-ordering demo
echo   [2] Transaction isolation demo
echo   [3] Create read-only PostgreSQL reporting login: viewer / Anjali
echo   [0] Exit
echo.
echo   Requires the PostgreSQL service. Start the app first with
echo   "Launch Customs Portal.bat". The isolation demo uses a
echo   scratch table and removes it when complete.
echo.
set "CHOICE="
set /p "CHOICE=Choose an option [0-3]: "
if not defined CHOICE exit /b 0

if "%CHOICE%"=="0" exit /b 0
if "%CHOICE%"=="1" goto DEADLOCK
if "%CHOICE%"=="2" goto ISOLATION
if "%CHOICE%"=="3" goto VIEWER
echo Invalid choice.
pause
goto MENU

:DEADLOCK
call :DETECT_RUNNER || goto DONE
call :RUN_MANAGE dbms_demo deadlock
if errorlevel 1 goto ERROR
goto DONE

:ISOLATION
call :DETECT_RUNNER || goto DONE
call :RUN_MANAGE dbms_demo isolation
if errorlevel 1 goto ERROR
goto DONE

:VIEWER
echo.
echo This creates the PostgreSQL login "viewer" with display label "Anjali".
echo Its password comes from DEMO_PASSWORD in .env or the process environment.
echo This grants read access only to approved aggregate reporting views.
echo Continue on the local/demo database only?
set "CONFIRM="
set /p "CONFIRM=Type Y to continue: "
if /i not "%CONFIRM%"=="Y" goto MENU
call :DETECT_RUNNER || goto DONE
call :RUN_MANAGE create_reporting_role
if errorlevel 1 goto ERROR
goto DONE

:DETECT_RUNNER
set "RUNNER_KIND="
set "DOCKER_UP="
where docker >nul 2>nul
if errorlevel 1 goto LOCAL_RUNNER
for /f "delims=" %%i in ('docker compose ps -q web 2^>nul') do set "DOCKER_UP=%%i"
if defined DOCKER_UP (
  set "RUNNER_KIND=DOCKER"
  echo [Using running Docker web service]
  exit /b 0
)

:LOCAL_RUNNER
if exist "%~dp0.venv\Scripts\python.exe" (
  set "RUNNER_KIND=LOCAL"
  echo [Using local .venv Python]
  echo Make sure its PostgreSQL connection is running and DEMO_PASSWORD is set in .env for the viewer option.
  exit /b 0
)
echo No running Docker web service or local .venv was found.
echo Run "Launch Customs Portal.bat" first.
exit /b 1

:RUN_MANAGE
if /i "%RUNNER_KIND%"=="DOCKER" (
  docker compose exec web python manage.py %*
) else (
  "%~dp0.venv\Scripts\python.exe" manage.py %*
)
exit /b %errorlevel%

:ERROR
echo.
echo [ERROR] Command failed. See output above.
:DONE
echo.
pause
goto MENU

@echo off
setlocal EnableExtensions
title Customs Clearance Engine - ML Retrain ^& Live Test
cd /d "%~dp0"

:MENU
cls
echo ============================================================
echo   Customs Clearance Engine - ML Retrain ^& Live Test
echo ============================================================
echo.
echo   [1] Full Sync  (Migrate + Seed 60 HS Codes + Live Retrain + Live Test)
echo   [2] Retrain ML Models on Live Database  (ml_retrain_live)
echo   [3] Test ML Models on Live Database     (ml_test_live --record)
echo   [4] Test a Single Live Input            (interactive scorer)
echo   [5] Seed 60 HS Codes into Database      (seed_hscodes)
echo   [6] Local Offline Check                 (ml_check_artifacts + ml_evaluate + unit tests)
echo   [7] DBMS Features Demo                  (deadlock, isolation, viewer role)
echo   [0] Exit
echo.
set "CHOICE="
set /p "CHOICE=Choose an option [1-7, 0]: "

if "%CHOICE%"=="0" exit /b 0
if "%CHOICE%"=="1" goto FULL_SYNC
if "%CHOICE%"=="2" goto RETRAIN_LIVE
if "%CHOICE%"=="3" goto TEST_LIVE
if "%CHOICE%"=="4" goto TEST_INPUT
if "%CHOICE%"=="5" goto SEED_HS
if "%CHOICE%"=="6" goto OFFLINE_CHECK
if "%CHOICE%"=="7" goto DBMS_FEATURES
echo Invalid choice.
pause
goto MENU

:DETECT_RUNNER
set "RUNNER="
set "DOCKER_UP="
where docker >nul 2>nul
if %errorlevel%==0 (
  for /f "delims=" %%i in ('docker compose ps -q web 2^>nul') do set "DOCKER_UP=%%i"
)
if defined DOCKER_UP (
  set "RUNNER=docker compose exec web python manage.py"
  echo [Using running Docker container: web]
  echo.
  exit /b 0
)
if exist "%~dp0.venv\Scripts\python.exe" (
  echo [Docker 'web' container is not running.]
  set "START_DOCKER="
  set /p "START_DOCKER=Start Docker stack now? [y/N]: "
  if /i "%START_DOCKER%"=="y" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" -Auto
    if errorlevel 1 exit /b 1
    set "DOCKER_UP=1"
    set "RUNNER=docker compose exec web python manage.py"
    exit /b 0
  )
  set "RUNNER="%~dp0.venv\Scripts\python.exe" manage.py"
  echo [Falling back to local .venv Python]
  echo.
  exit /b 0
)
echo Neither a running Docker 'web' container nor .venv was found.
echo Run "Launch Customs Portal.bat" first.
exit /b 1

:FULL_SYNC
call :DETECT_RUNNER || goto DONE
echo --^> Applying migrations...
%RUNNER% migrate --noinput || goto ERR
echo --^> Seeding 60 HS codes...
%RUNNER% seed_hscodes || goto ERR
echo --^> Retraining ML models on live DB + anchor replay...
%RUNNER% ml_retrain_live || goto ERR
echo --^> Evaluating active models on live DB records...
%RUNNER% ml_test_live --record || goto ERR
echo --^> Checking artifacts...
%RUNNER% ml_check_artifacts || goto ERR
goto DONE

:RETRAIN_LIVE
call :DETECT_RUNNER || goto DONE
set "FORCE_FLAG="
set /p "ASK_FORCE=Force promote even if live holdout metrics match/tie? [y/N]: "
if /i "%ASK_FORCE%"=="y" set "FORCE_FLAG=--force"
%RUNNER% ml_retrain_live %FORCE_FLAG% || goto ERR
goto DONE

:TEST_LIVE
call :DETECT_RUNNER || goto DONE
set "DAYS_ARG="
set /p "ASK_DAYS=Filter last N days (leave blank for all live records): "
if not "%ASK_DAYS%"=="" set "DAYS_ARG=--days %ASK_DAYS%"
%RUNNER% ml_test_live %DAYS_ARG% --record || goto ERR
goto DONE

:TEST_INPUT
call :DETECT_RUNNER || goto DONE
set "P_DESC=lithium ion ev battery pack"
set "P_HS="
set "P_VAL=160000"
set "P_QTY=10"
set "P_COUNTRY=Japan"
set "P_PORT=JNPT Nhava Sheva"
set "P_DIR=IMPORT"

set /p "P_DESC=Product description [%P_DESC%]: "
set /p "P_HS=HS code (blank = auto-suggest): "
set /p "P_VAL=Declared value INR [%P_VAL%]: "
set /p "P_QTY=Quantity [%P_QTY%]: "
set /p "P_COUNTRY=Country (Japan/USA/South Korea) [%P_COUNTRY%]: "
set /p "P_PORT=Port [%P_PORT%]: "
set /p "P_DIR=Direction (IMPORT/EXPORT) [%P_DIR%]: "

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$payload = @{ product_description = $env:P_DESC; hs_code = $env:P_HS; declared_value_inr = [double]$env:P_VAL; quantity = [double]$env:P_QTY; origin_country = $env:P_COUNTRY; port_of_entry = $env:P_PORT; direction = $env:P_DIR } | ConvertTo-Json -Compress;" ^
  "if ($env:DOCKER_UP) { $payload | docker compose exec -T web python manage.py ml_test_live --input-json - } else { $payload | & '%~dp0.venv\Scripts\python.exe' manage.py ml_test_live --input-json - }"
if errorlevel 1 goto ERR
goto DONE

:SEED_HS
call :DETECT_RUNNER || goto DONE
%RUNNER% seed_hscodes || goto ERR
goto DONE

:DBMS_FEATURES
call "%~dp0DBMS Features Demo.bat"
goto MENU

:OFFLINE_CHECK
if not exist "%~dp0.venv\Scripts\python.exe" (
  echo .venv not found at "%~dp0.venv".
  goto ERR
)
echo --^> Django system check...
"%~dp0.venv\Scripts\python.exe" manage.py check || goto ERR
echo --^> Checking ML artifacts...
"%~dp0.venv\Scripts\python.exe" manage.py ml_check_artifacts || goto ERR
echo --^> Evaluating shipped artifacts...
"%~dp0.venv\Scripts\python.exe" manage.py ml_evaluate || goto ERR
echo --^> Running non-DB ML pipeline tests...
"%~dp0.venv\Scripts\python.exe" manage.py test customs.tests.test_ml.TrainingPipelineTests || goto ERR
goto DONE

:ERR
echo.
echo [ERROR] Command failed. See output above.
pause
goto MENU

:DONE
echo.
echo Done.
pause
goto MENU

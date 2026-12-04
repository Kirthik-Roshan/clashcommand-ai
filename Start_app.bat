@echo off
setlocal
cd /d "%~dp0" || goto :failed
if not defined CLASH_PORT set "CLASH_PORT=8345"
set "APP_URL=http://127.0.0.1:%CLASH_PORT%"
set "APP_PYTHON=.venv\Scripts\python.exe"

if not exist "%APP_PYTHON%" (
    where py.exe >nul 2>&1
    if errorlevel 1 (
        python -m venv .venv || goto :failed
    ) else (
        py -3.12 -m venv .venv || goto :failed
    )
)

"%APP_PYTHON%" -c "import sys, urllib.request as u; sys.exit(0 if b'gemini_configured' in u.urlopen(sys.argv[1] + '/api/v1/config', timeout=2).read() else 1)" "%APP_URL%" >nul 2>&1
if not errorlevel 1 (
    echo ClashCommand is already running at %APP_URL%
    if not defined CLASH_NO_BROWSER start "" "%APP_URL%"
    exit /b 0
)

where npm.cmd >nul 2>&1
if errorlevel 1 (
    echo Install Node.js 22.12 or newer and run this file again.
    goto :failed
)
if not exist ".local\" mkdir ".local" || goto :failed

fc /b "backend\requirements.txt" ".local\start-app-python-requirements.txt" >nul 2>&1
if errorlevel 1 goto :install_python
"%APP_PYTHON%" -c "import fastapi, uvicorn, google.genai, av, cv2" >nul 2>&1
if not errorlevel 1 goto :frontend

:install_python
echo Installing Python dependencies...
"%APP_PYTHON%" -m pip install -r backend\requirements.txt || goto :failed
copy /y "backend\requirements.txt" ".local\start-app-python-requirements.txt" >nul || goto :failed

:frontend
if not exist "frontend\node_modules\.bin\vite.cmd" goto :install_frontend
fc /b "frontend\package-lock.json" ".local\start-app-package-lock.json" >nul 2>&1
if not errorlevel 1 goto :build

:install_frontend
echo Installing frontend dependencies...
call npm.cmd --prefix frontend ci || goto :failed
copy /y "frontend\package-lock.json" ".local\start-app-package-lock.json" >nul || goto :failed

:build
call npm.cmd --prefix frontend run build || goto :failed
echo Starting ClashCommand at %APP_URL%
echo Leave this window open. Press Ctrl+C to stop the app.
if not defined CLASH_NO_BROWSER start "" /b powershell.exe -NoLogo -NoProfile -WindowStyle Hidden -Command "for ($attempt = 0; $attempt -lt 30; $attempt++) { try { $status = Invoke-RestMethod '%APP_URL%/api/v1/health' -TimeoutSec 1; if ($status.status -eq 'ok') { Start-Process '%APP_URL%'; break } } catch {} Start-Sleep -Milliseconds 500 }"
"%APP_PYTHON%" -m uvicorn backend.app.main:app --host 127.0.0.1 --port %CLASH_PORT%
if errorlevel 1 goto :failed
exit /b 0

:failed
echo.
echo ClashCommand could not start. Check the error above.
if not defined CLASH_NO_BROWSER pause
exit /b 1

@echo off
setlocal
cd /d "%~dp0"

if "%PORT%"=="" set PORT=8765

call "installer\launch.bat" bootstrap
if errorlevel 1 exit /b 1

set APP_URL=http://127.0.0.1:%PORT%
set PYTHONDONTWRITEBYTECODE=1
start "" "%APP_URL%"
".venv\Scripts\python.exe" -B -m app.server --host 127.0.0.1 --port %PORT%

endlocal

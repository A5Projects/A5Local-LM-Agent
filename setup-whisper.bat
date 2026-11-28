@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run the app setup first to create .venv.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" "runtime\video\setup_whisper.py"
set "whisper_setup_status=%ERRORLEVEL%"
pause
exit /b %whisper_setup_status%

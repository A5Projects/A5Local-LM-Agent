@echo off
setlocal
if not exist "%~dp0.venv\Scripts\python.exe" (
  echo Run run.bat first to create the agent environment.
  exit /b 1
)
"%~dp0.venv\Scripts\python.exe" -I "%~dp0runtime\godot\install.py" %*
exit /b %errorlevel%

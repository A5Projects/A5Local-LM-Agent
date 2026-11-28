@echo off
setlocal
cd /d "%~dp0"

if "%PORT%"=="" set PORT=8765

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop-port.ps1" -Port %PORT%

endlocal

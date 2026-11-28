@echo off
setlocal
cd /d "%~dp0"
if not exist "runtime\execution\node\node.exe" (
  echo Set up the execution sandbox first. Its pinned Node runtime is required.
  pause
  exit /b 1
)
set "PATH=%~dp0runtime\execution\node;%PATH%"
cd runtime\video
call npm.cmd ci --no-audit --no-fund
if errorlevel 1 goto failed
node node_modules\ffmpeg-static\install.js
if errorlevel 1 goto failed
node setup.mjs
if errorlevel 1 goto failed
echo Local video runtime installed. Enable Video and Execution tools in Settings.
pause
exit /b 0
:failed
echo Video runtime setup failed. No model run will install missing dependencies automatically.
pause
exit /b 1

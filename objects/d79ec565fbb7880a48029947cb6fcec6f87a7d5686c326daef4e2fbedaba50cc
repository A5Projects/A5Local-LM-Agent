@echo off
setlocal
set "manager=%~dp0manage.py"
if exist "%~dp0..\.venv\Scripts\python.exe" (
  "%~dp0..\.venv\Scripts\python.exe" -I -B "%manager%" %*
) else (
  where py >nul 2>nul
  if not errorlevel 1 (
    py -3.13 -V >nul 2>nul
    if errorlevel 1 (
      py -3 -I -B "%manager%" %*
    ) else (
      py -3.13 -I -B "%manager%" %*
    )
  ) else (
    python -I -B "%manager%" %*
  )
)
exit /b %errorlevel%

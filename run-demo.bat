@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo [ERROR] Python virtual environment not found: .venv
  echo Follow README.md to create the environment first.
  pause
  exit /b 1
)
echo Starting Gou2 head-control demo from this desktop session...
echo Press c to calibrate and q to quit. Mouse movement is disabled by default.
".venv\Scripts\python.exe" "tools\head_demo.py" %*
set "DEMO_EXIT=%ERRORLEVEL%"
if not "%DEMO_EXIT%"=="0" (
  echo.
  echo [EXIT CODE %DEMO_EXIT%] See the error message above.
)
pause
exit /b %DEMO_EXIT%

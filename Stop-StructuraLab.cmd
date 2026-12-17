@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo This copy has not been set up. No service was stopped.
  exit /b 0
)
".venv\Scripts\python.exe" -B -X utf8 "scripts\manage.py" stop
if errorlevel 1 (
  if /I not "%~1"=="--batch" pause
  exit /b 1
)
exit /b 0

@echo off
setlocal
set "openFlag=--open"
if /I "%~1"=="--batch" set "openFlag="
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Please run Setup-StructuraLab.cmd first.
  if /I not "%~1"=="--batch" pause
  exit /b 1
)
".venv\Scripts\python.exe" -B -X utf8 "scripts\manage.py" start %openFlag%
if errorlevel 1 (
  if /I not "%~1"=="--batch" pause
  exit /b 1
)
exit /b 0

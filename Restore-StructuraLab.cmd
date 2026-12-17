@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run Setup-StructuraLab.cmd first.
  if /I not "%~1"=="--batch" if /I not "%~2"=="--batch" pause
  exit /b 1
)
if "%~1"=="" (
  echo Drag your own .slab.zip backup onto this file in a NEW installation before the first start.
  if /I not "%~1"=="--batch" if /I not "%~2"=="--batch" pause
  exit /b 1
)
".venv\Scripts\python.exe" -B -X utf8 "scripts\workspace_backup.py" restore "%~f1"
set "rc=%errorlevel%"
if /I not "%~1"=="--batch" if /I not "%~2"=="--batch" pause
exit /b %rc%

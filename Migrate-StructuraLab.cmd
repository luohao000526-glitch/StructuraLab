@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run Setup-StructuraLab.cmd first.
  if /I not "%~1"=="--batch" if /I not "%~2"=="--batch" pause
  exit /b 1
)
if "%~1"=="" (
  echo Shut down your old StructuraLab. Then drag its stopped schema-5 data folder onto this file.
  echo This works only in a NEW installation before the first start.
  if /I not "%~2"=="--batch" pause
  exit /b 1
)
".venv\Scripts\python.exe" -I -B -X utf8 "scripts\workspace_migrate.py" "%~f1"
set "rc=%errorlevel%"
if /I not "%~1"=="--batch" if /I not "%~2"=="--batch" pause
exit /b %rc%

@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run Setup-StructuraLab.cmd first.
  if /I not "%~1"=="--batch" pause
  exit /b 1
)
if exist "RELEASE.json" (
  ".venv\Scripts\python.exe" -B -X utf8 "scripts\check_release.py"
  if errorlevel 1 goto :failed
  ".venv\Scripts\python.exe" -I -m pip --isolated check
  if errorlevel 1 goto :failed
  ".venv\Scripts\python.exe" -I -B -X utf8 "scripts\setup_desktop.py" --check-versions
  if errorlevel 1 goto :failed
  echo Packaged files and installed dependencies verified.
  if /I not "%~1"=="--batch" pause
  exit /b 0
)
echo Stop StructuraLab before running this full acceptance check.
".venv\Scripts\python.exe" -B -X utf8 "scripts\verify_workbench.py"
if errorlevel 1 goto :failed
echo Acceptance passed. Use Start-StructuraLab.cmd to start your workspace.
if /I not "%~1"=="--batch" pause
exit /b 0
:failed
echo Verification failed. See the error above.
if /I not "%~1"=="--batch" pause
exit /b 1

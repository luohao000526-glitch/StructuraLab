@echo off
setlocal
cd /d "%~dp0"
if not exist "RELEASE.json" goto source
set "runner="
if defined STRUCTURALAB_PYTHON set "runner=%STRUCTURALAB_PYTHON%"
if defined runner goto python
if exist ".venv\Scripts\python.exe" set "runner=%CD%\.venv\Scripts\python.exe"
if defined runner goto python
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "runner=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if defined runner goto python
if exist "%USERPROFILE%\AppData\Local\Programs\Python\Python312\python.exe" set "runner=%USERPROFILE%\AppData\Local\Programs\Python\Python312\python.exe"
if defined runner goto python
if exist "%ProgramFiles%\Python312\python.exe" set "runner=%ProgramFiles%\Python312\python.exe"
if defined runner goto python
where.exe py.exe >nul 2>nul
if errorlevel 1 goto needpython
py.exe -3.12 -I -B -X utf8 "scripts\setup_desktop.py"
if errorlevel 1 goto failed
exit /b 0
:python
if not "%runner:~1,2%"==":\" goto needpython
if not exist "%runner%" goto needpython
"%runner%" -I -B -X utf8 "scripts\setup_desktop.py"
if errorlevel 1 goto failed
exit /b 0
:source
powershell.exe -NoProfile -File "%~dp0scripts\setup.ps1"
if errorlevel 1 goto failed
exit /b 0
:needpython
echo Windows x64 CPython 3.12 required. Set STRUCTURALAB_PYTHON to the full local python.exe path for this session.
:failed
echo Setup failed. See the error above.
if /I not "%~1"=="--batch" pause
exit /b 1

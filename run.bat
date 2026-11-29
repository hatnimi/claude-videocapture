@echo off
setlocal
cd /d "%~dp0"

rem ============================================================
rem  Video Region Capture - launcher
rem  First run: creates .venv and installs packages (a few minutes).
rem  Later runs: starts the program immediately.
rem ============================================================

set "VENV=%~dp0.venv"
set "MARK=%VENV%\installed.ok"

if exist "%MARK%" goto run

set "PY="
py -3 --version >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if not defined PY (
    python --version >nul 2>&1
    if not errorlevel 1 set "PY=python"
)
if not defined PY goto nopython

%PY% -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if errorlevel 1 goto oldpython

echo.
echo  [First run] Installing required packages. This takes a few minutes...
echo.
if exist "%VENV%" rmdir /s /q "%VENV%"
%PY% -m venv "%VENV%"
if errorlevel 1 goto fail
"%VENV%\Scripts\python.exe" -m pip install --upgrade pip
"%VENV%\Scripts\python.exe" -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 goto fail
echo ok> "%MARK%"

:run
start "" "%VENV%\Scripts\pythonw.exe" "%~dp0main.py" %*
exit /b 0

:nopython
echo.
echo  Python 3 is not installed.
echo  1. Download it from https://www.python.org/downloads/
echo  2. During setup, check "Add python.exe to PATH".
echo  3. Run this file (run.bat) again.
echo.
pause
exit /b 1

:oldpython
echo.
echo  Python 3.9 or newer is required. Please install the latest version
echo  from https://www.python.org/downloads/ and run this file again.
echo.
pause
exit /b 1

:fail
echo.
echo  Installation failed. Check your internet connection and run this file again.
echo.
if exist "%VENV%" rmdir /s /q "%VENV%"
pause
exit /b 1

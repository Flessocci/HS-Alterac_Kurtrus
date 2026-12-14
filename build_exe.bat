@echo off
REM ============================================================
REM  Build a single-file portable EXE. Run this on Windows.
REM  Output: dist\HearthHeightOverlay.exe
REM
REM  IMPORTANT: keep this file ASCII-only.
REM  cmd.exe reads a .bat using the console code page (GBK/936 on
REM  Chinese Windows). Non-ASCII text saved as UTF-8 would be shown
REM  as garbled characters, so all messages here are plain English.
REM ============================================================
setlocal
REM Always work in the folder that contains this script,
REM otherwise assets\ and the .spec file cannot be found.
cd /d "%~dp0"

REM ---- pick an interpreter: prefer "python", fall back to "py -3" ----
set "PY=python"
python --version >nul 2>&1
if not errorlevel 1 goto have_python
py -3 --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found.
    echo         Install Python 3.9+ and tick "Add python.exe to PATH".
    echo         Download: https://www.python.org/downloads/windows/
    pause
    exit /b 1
)
set "PY=py -3"

:have_python
echo [1/3] Interpreter:
%PY% --version
if errorlevel 1 (
    echo [ERROR] Cannot run the Python interpreter.
    pause
    exit /b 1
)

echo [2/3] Installing dependencies ...
%PY% -m pip install --upgrade pip
%PY% -m pip install -r requirements.txt
%PY% -m pip install "pyinstaller>=6.0"
if errorlevel 1 (
    echo [ERROR] Failed to install dependencies.
    pause
    exit /b 1
)

echo [3/3] Building with PyInstaller ...
%PY% -m PyInstaller --noconfirm --clean hearth_height_overlay.spec
if errorlevel 1 (
    echo [ERROR] Build failed. See the log above.
    pause
    exit /b 1
)

echo.
echo Done. Portable program: dist\HearthHeightOverlay.exe
echo Double-click it to run - no Python needed on the target machine.
pause

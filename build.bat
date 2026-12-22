@echo off
REM Build a standalone Windows .exe for icloud-archiver.
REM Run this on a Windows machine. The output is:  dist\icloud-archiver.exe
REM
REM Usage:  double-click build.bat  or run from cmd/PowerShell

setlocal enabledelayedexpansion
cd /d "%~dp0"

echo === icloud-archiver Windows build ===

REM Create venv if it doesn't exist
if not exist ".venv" (
    echo [1/4] Creating virtual environment...
    python -m venv .venv
    if errorlevel 1 (
        echo ERROR: Python not found. Install Python 3.11+ from https://python.org
        pause
        exit /b 1
    )
)

echo [2/4] Installing dependencies...
.venv\Scripts\python.exe -m pip install --quiet --upgrade pip
.venv\Scripts\pip.exe install --quiet -r requirements.txt
.venv\Scripts\pip.exe install --quiet "pyinstaller==6.21.0"

echo [3/4] Running PyInstaller...
REM Kill any running instances that might lock files
taskkill /F /IM icloud-archiver.exe 2>nul

REM Clean old build directory if possible (OneDrive or antivirus can lock it)
if exist "build" rmdir /s /q "build" 2>nul

REM Use %TEMP% for workpath to prevent OneDrive file-locking conflicts
.venv\Scripts\pyinstaller.exe icloud_archiver.spec --noconfirm --workpath "%TEMP%\pyi_icloud_archiver_build" --distpath "dist"
if errorlevel 1 (
    echo.
    echo ERROR: PyInstaller build failed. Check the error output above.
    pause
    exit /b 1
)

echo [4/4] Done.
echo.
echo Binary:  dist\icloud-archiver.exe
echo.
echo To distribute: copy  dist\icloud-archiver.exe  and  config.yaml  to the target machine.
echo The .exe has no dependencies - Python does not need to be installed.
echo.
pause

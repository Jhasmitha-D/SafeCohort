@echo off
rem Double-click to open SafeCohort, or drop a zip, folder or CSV files on this file to clean them first.
setlocal
set "FOUND="
for %%P in (py python python3) do if not defined FOUND (
    %%P -c "import sys; sys.exit(sys.version_info[:2] < (3, 11))" >nul 2>nul && set "FOUND=%%P"
)
if not defined FOUND (
    echo SafeCohort needs Python 3.11 or newer, which isn't on this computer.
    echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
    echo Then double-click start.bat again.
    pause
    exit /b 1
)
%FOUND% "%~dp0start.py" %*
if errorlevel 1 pause

@echo off
rem Diagnostic / command-line entry.
rem For a fully silent start (no console window), double-click the .vbs launcher.
cd /d "%~dp0"
if not exist "silent-start.vbs" (
    echo [x] silent-start.vbs not found
    pause
    exit /b 1
)
start "" wscript.exe "%~dp0silent-start.vbs"
exit /b 0

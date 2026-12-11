@echo off
setlocal
if not exist "%~dp0runtime\python.exe" (
    echo Extract the entire ZIP first, then double-click Install.cmd.
    pause
    exit /b 1
)
"%~dp0runtime\python.exe" "%~dp0install.py"
if errorlevel 1 (
    pause
    exit /b 1
)

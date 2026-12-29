@echo off
chcp 65001 >nul
cd /d "%~dp0.."
set "PYTHONPATH=%CD%"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
"%~dp0..\.venv\Scripts\python.exe" -m host.tools.capture_session %*
echo.
pause
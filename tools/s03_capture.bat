@echo off
chcp 65001 >nul
cd /d "%~dp0.."
set "PYTHONPATH=%CD%"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
echo Starting PhoneBot S03 guided capture tool...
"%~dp0..\.venv\Scripts\python.exe" -m host.tools.s03_capture %*
echo.
echo Capture tool stopped.
pause
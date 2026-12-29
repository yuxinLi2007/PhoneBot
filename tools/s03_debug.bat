@echo off
chcp 65001 >nul
cd /d "%~dp0.."
set "PYTHONPATH=%CD%"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
echo Starting PhoneBot S03 debug console...
echo Close this window or press Ctrl+C to stop.
"%~dp0..\.venv\Scripts\python.exe" -m host.ui.s03_debug --open %*
echo.
echo Debug console stopped.
pause
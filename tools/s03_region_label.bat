@echo off
chcp 65001 >nul
cd /d "%~dp0.."
set "PYTHONPATH=%CD%"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
echo Starting PhoneBot S03 region-label tool (local 127.0.0.1 only)...
"%~dp0..\.venv\Scripts\python.exe" -m host.ui.s03_region_label --open %*
echo.
echo Region-label tool stopped.
pause
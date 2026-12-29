@echo off
chcp 65001 >nul
cd /d "%~dp0.."
set "PYTHONPATH=%CD%"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
echo Starting PhoneBot S03 formal acceptance evaluator (offline)...
"%~dp0..\.venv\Scripts\python.exe" -m host.tools.s03_eval %*
echo.
echo Evaluator stopped.
pause
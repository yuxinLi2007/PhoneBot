@echo off
chcp 65001 >nul
cd /d "%~dp0.."
set "PYTHONPATH=%CD%"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

rem NET-01: the PC keeps its normal internet Wi-Fi; the board is reached over the local LAN (STA mode).
rem This script never switches or disconnects the PC Wi-Fi.
rem Device address is auto-discovered (mDNS phonebot.local -> last good address); override with: --url http://<board-ip>
echo ============================================================
echo  S02-B guided capture (same LAN, PC Wi-Fi is not touched)
echo  If discovery fails, first run: python -m host.network.device --url http://<board-ip>
echo ============================================================
echo.
"%~dp0..\.venv\Scripts\python.exe" -m host.tools.capture_session %*
echo.
echo Capture finished. Go back to Codex and say: done
echo.
pause
# PhoneBot: open a read-only USB serial monitor for the board (default port COM5).
# Usage:  .\tools\open-phonebot-serial.ps1        (or double-click open-phonebot-serial.cmd)
# Set $env:PHONEBOT_PORT to use another port.
# Uses --no-reset so the monitor itself does not restart the board.
# Typing "phonebot-ap" in this window prints the backup AP credentials on the board's UART.
# Never paste that output into chat, reports or GitHub.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$port = if ($env:PHONEBOT_PORT) { $env:PHONEBOT_PORT } else { 'COM5' }
$logDir = Join-Path $Root 'logs'
if (-not (Test-Path -LiteralPath $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
$log = Join-Path $logDir '_phonebot_serial_window.log'
"start $(Get-Date -Format o)" | Set-Content -LiteralPath $log -Encoding ASCII
$Host.UI.RawUI.WindowTitle = 'PhoneBot Serial - type phonebot-ap and press Enter'
. (Join-Path $PSScriptRoot 'init-idf.ps1')
"init ok $(Get-Date -Format o)" | Add-Content -LiteralPath $log -Encoding ASCII
Set-Location -LiteralPath (Join-Path $Root 'eye_wifi')
Write-Host ''
Write-Host "PhoneBot serial monitor on $port (uses --no-reset, so it does not restart the board)." -ForegroundColor Cyan
Write-Host 'Type this command and press Enter:  phonebot-ap' -ForegroundColor Yellow
Write-Host 'That shows the backup AP name/password. Do not share it, do not paste it into chat.' -ForegroundColor Yellow
Write-Host ''
& idf.py -p $port monitor --no-reset
"monitor exited $LASTEXITCODE $(Get-Date -Format o)" | Add-Content -LiteralPath $log -Encoding ASCII
# PhoneBot: compile eye_wifi firmware ONLY. This script never flashes, never erases flash.
# Usage:  .\tools\build-firmware.ps1
# Needs ESP-IDF v5.4.x. Set $env:PHONEBOT_IDF_PATH if it is not in the default location.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$proj = Join-Path $Root 'eye_wifi'
. (Join-Path $PSScriptRoot 'init-idf.ps1')
Set-Location -LiteralPath $proj
Write-Host ''
Write-Host 'Building eye_wifi (build only; nothing is written to the board) ...'
& idf.py build
if ($LASTEXITCODE -ne 0) { throw 'Firmware build failed.' }
$bin = Join-Path $proj 'build\eye_wifi.bin'
if (-not (Test-Path -LiteralPath $bin)) { throw "Build finished but $bin is missing." }
$size = (Get-Item -LiteralPath $bin).Length
Write-Host ''
Write-Host "BUILD OK: $bin ($size bytes)"
Write-Host 'Not flashed. Flashing requires explicit user confirmation and is done manually with: idf.py -p COM5 flash'
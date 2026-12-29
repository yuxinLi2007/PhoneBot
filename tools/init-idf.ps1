# PhoneBot: initialize ESP-IDF (esp32s3) in the CURRENT PowerShell session.
# Usage (dot-source is required so the environment stays in this session):
#   . .\tools\init-idf.ps1
# Then:
#   .\tools\build-firmware.ps1        # build only, never flashes
#
# ESP-IDF location: set $env:PHONEBOT_IDF_PATH, otherwise the default below is used.
# This script only prepares environment variables; it never calls idf.py flash.

$ErrorActionPreference = 'Stop'
$phonebotIdfRoot = if ($env:PHONEBOT_IDF_PATH) { $env:PHONEBOT_IDF_PATH } else { 'C:\Espressif\frameworks\esp-idf-v5.4.3' }
$phonebotIdfExport = Join-Path $phonebotIdfRoot 'export.ps1'

if (-not (Test-Path -LiteralPath $phonebotIdfExport)) {
    throw "ESP-IDF export script not found: $phonebotIdfExport . Install ESP-IDF v5.4.x or set PHONEBOT_IDF_PATH."
}

$env:IDF_TARGET = 'esp32s3'
. $phonebotIdfExport

if (-not $env:IDF_PATH) {
    throw 'ESP-IDF environment initialization failed: IDF_PATH is empty.'
}

Write-Host ''
Write-Host 'PhoneBot ESP-IDF environment ready.'
Write-Host "IDF_PATH=$env:IDF_PATH"
Write-Host "IDF_TARGET=$env:IDF_TARGET"
Write-Host "IDF_PYTHON_ENV_PATH=$env:IDF_PYTHON_ENV_PATH"
Write-Host 'Next: .\tools\build-firmware.ps1   (build only; this repo never auto-flashes)'
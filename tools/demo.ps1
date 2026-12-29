# PhoneBot: no-board demo of the S02-B screen detector on public synthetic images.
# Usage:  .\tools\demo.ps1
# It generates (if needed) a small deterministic synthetic set under .cache\ and writes
# the visual debug report to logs\demo\. No board, no camera, no photo of yours is used.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $Root
$env:PYTHONPATH = $Root
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONDONTWRITEBYTECODE = '1'
$python = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'Missing .venv. Run .\tools\setup.ps1 first.' }
& $python -m host.tools.screen_demo @args
exit $LASTEXITCODE
# PhoneBot: run the full automated host test suite (no board, no camera, no Wi-Fi changes).
# Usage:  .\tools\test.ps1            # all tests
#         .\tools\test.ps1 -Pattern s03_units
param(
    [string]$Pattern = ''
)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $Root
$env:PYTHONPATH = $Root
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONDONTWRITEBYTECODE = '1'
$python = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'Missing .venv. Run .\tools\setup.ps1 first.' }

if ($Pattern) {
    & $python -m unittest discover -s host/tests -v -p "test_*$Pattern*.py"
} else {
    & $python -m unittest discover -s host/tests -v
}
exit $LASTEXITCODE
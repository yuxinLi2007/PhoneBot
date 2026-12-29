# PhoneBot: one-time Python environment setup (creates .venv and installs pinned deps).
# Usage:  powershell -ExecutionPolicy Bypass -File .\tools\setup.ps1
# Re-running is safe: it reuses an existing .venv and only (re)installs the pinned packages.
param(
    [string]$Python = ''
)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $Root

if (-not $Python) {
    $hasPy311 = $false
    if (Get-Command py -ErrorAction SilentlyContinue) {
        try { & py -3.11 -V *> $null; $hasPy311 = ($LASTEXITCODE -eq 0) } catch { $hasPy311 = $false }
    }
    $Python = if ($hasPy311) { 'py -3.11' } else { 'python' }
}

Write-Host "PhoneBot root : $Root"
Write-Host "Python source : $Python"

$venvPython = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $venvPython)) {
    Write-Host 'Creating virtual environment .venv ... (projected Python 3.11)'
    $parts = $Python -split ' '
    if ($parts.Count -ge 2) { & $parts[0] $parts[1] -m venv .venv } else { & $parts[0] -m venv .venv }
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $venvPython)) {
        throw 'Failed to create .venv . Install 64-bit Python 3.11 and retry, or pass -Python <path-to-python.exe>.'
    }
}

$ver = & $venvPython -c "import sys; print('%d.%d' % sys.version_info[:2])"
if ($ver -ne '3.11') { Write-Host "WARNING: .venv is Python $ver ; this project was developed and pinned on Python 3.11." -ForegroundColor Yellow }

& $venvPython -m pip install --upgrade pip
& $venvPython -m pip install -r (Join-Path $Root 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed. Check network access and retry.' }

& $venvPython -c "import sys, cv2, numpy, PIL, onnxruntime, rapidocr_onnxruntime; print('deps ok: python', sys.version.split()[0], '| opencv', cv2.__version__, '| numpy', numpy.__version__, '| onnxruntime', onnxruntime.__version__)"
if ($LASTEXITCODE -ne 0) { throw 'Dependency self-check failed.' }
Write-Host ''
Write-Host 'Done. Next: .\tools\demo.ps1   (no board needed)'
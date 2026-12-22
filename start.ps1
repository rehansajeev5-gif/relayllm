param([int]$Port = 8000, [switch]$Demo)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (-not (Test-Path .venv/Scripts/python.exe)) {
    python -m venv .venv
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
$relayPython = '.venv/Scripts/python.exe'
& $relayPython -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
if ($Demo) { $env:RELAY_DEMO = '1' }
Write-Host "RelayLLM dashboard: http://127.0.0.1:$Port"
& $relayPython -m uvicorn app:app --host 127.0.0.1 --port $Port

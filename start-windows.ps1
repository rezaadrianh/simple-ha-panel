$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (!(Test-Path ".venv\Scripts\python.exe")) {
    py -3 -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "Install Python 3.11 or newer." }
}
$Python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
& $Python -m pip install -r simple_ha_panel/requirements.txt
if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed." }
$env:PANEL_DATA_DIR = Join-Path $PSScriptRoot "private"
& $Python simple_ha_panel/bootstrap.py
if ($LASTEXITCODE -ne 0) { throw "Could not initialize access." }
Write-Host "Open http://127.0.0.1:8099/ and sign in as admin."
Write-Host "Passwords are in private/access.json. Press Ctrl+C to stop."
Set-Location simple_ha_panel
& (Join-Path $PSScriptRoot ".venv\Scripts\waitress-serve.exe") --listen=127.0.0.1:8099 --call portable:create_app

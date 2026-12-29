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
$env:PANEL_LOCAL_HTTP = "1"
& $Python simple_ha_panel/bootstrap.py
if ($LASTEXITCODE -ne 0) { throw "Could not initialize access." }
Write-Host "Open http://127.0.0.1:8099/ and unlock setup as admin."
Write-Host "The bootstrap admin password is in private/access.json. Create your panel account in the wizard."
Write-Host "Press Ctrl+C to stop."
Set-Location simple_ha_panel
& (Join-Path $PSScriptRoot ".venv\Scripts\waitress-serve.exe") --listen=127.0.0.1:8099 --call portable:create_app

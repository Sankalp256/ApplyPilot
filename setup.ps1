# One-time setup on a new machine/VM. Run from the project folder:
#   powershell -ExecutionPolicy Bypass -File .\setup.ps1
$ErrorActionPreference = "Stop"
python --version
python -m venv .venv
.\.venv\Scripts\python -m pip install --upgrade pip
.\.venv\Scripts\python -m pip install -r requirements.txt
if (-not (Test-Path "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")) {
    Write-Warning "Microsoft Edge not found. Install Edge, or run: .\.venv\Scripts\python -m playwright install msedge"
}
Write-Host "`nSetup done. Always run ApplyPilot through the launcher (it uses .venv):"
if (-not (Test-Path config\profile.yaml)) {
    Write-Host "  .\applypilot.cmd init `"Your Name`"     # creates config\profile.yaml"
}
Write-Host "  .\applypilot.cmd login --site linkedin      # optional"
Write-Host "  .\applypilot.cmd run"

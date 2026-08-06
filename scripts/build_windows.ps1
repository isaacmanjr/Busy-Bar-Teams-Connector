param(
    [switch]$Clean
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

if ($Clean) {
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue build, dist
}

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
    if ($LASTEXITCODE -ne 0) {
        throw "Python 3.11 or newer is required."
    }
    py -3 -m venv .venv
}

$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
& $Python -m pip install --upgrade pip
& $Python -m pip install ".[build]"

$Common = @(
    "--noconfirm",
    "--clean",
    "--onefile",
    "--paths", "src",
    "--collect-all", "busylib",
    "--collect-all", "msal_extensions",
    "--collect-all", "pystray"
)

& $Python -m PyInstaller @Common --console --name BusyBarTeams tools\console_entry.py
& $Python -m PyInstaller @Common --windowed --name BusyBarTeamsTray tools\tray_entry.py

Write-Host "Built dist\BusyBarTeams.exe and dist\BusyBarTeamsTray.exe"
Write-Host "Keep both executables in the same directory so tray-based sign-in works."

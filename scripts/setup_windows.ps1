param(
    [switch]$SkipStartup
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
    if ($LASTEXITCODE -ne 0) {
        throw "Python 3.11 or newer is required."
    }
    py -3 -m venv .venv
}

$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$PythonW = Join-Path $ProjectRoot ".venv\Scripts\pythonw.exe"
& $Python -m pip install --upgrade pip
& $Python -m pip install .
& $Python -m busybar_teams setup
$Config = (& $Python -m busybar_teams show-config | ConvertFrom-Json)
if ($Config.teams.source -eq "graph") {
    & $Python -m busybar_teams login
}
& $Python -m busybar_teams doctor

if (-not $SkipStartup) {
    $Startup = [Environment]::GetFolderPath("Startup")
    $ShortcutPath = Join-Path $Startup "BUSY Bar Teams Connector.lnk"
    $Shell = New-Object -ComObject WScript.Shell
    $Shortcut = $Shell.CreateShortcut($ShortcutPath)
    $Shortcut.TargetPath = $PythonW
    $Shortcut.Arguments = '-m busybar_teams tray'
    $Shortcut.WorkingDirectory = $ProjectRoot
    $Shortcut.Description = "Mirror Microsoft Teams presence to BUSY Bar"
    $Shortcut.Save()
    Write-Host "Startup shortcut created: $ShortcutPath"
}

Start-Process $PythonW -ArgumentList "-m", "busybar_teams", "tray" -WorkingDirectory $ProjectRoot
Write-Host "BUSY Bar Teams Connector is running in the notification area."

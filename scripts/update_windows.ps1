param(
    [switch]$SkipStartup
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

# Do not stop unrelated Python applications or leave two connector instances running.
$RunningConnectors = Get-CimInstance Win32_Process | Where-Object {
    $_.ProcessId -ne $PID -and (
        ($_.Name -match '^pythonw?\.exe$' -and
         $_.CommandLine -match '-m\s+busybar_teams\s+(tray|run)(?:\s|$)') -or
        $_.Name -in @('BusyBarTeamsTray.exe', 'BusyBarTeams.exe')
    )
}
if ($RunningConnectors) {
    throw "Choose Exit from the existing BUSY Bar Teams connector tray menu, then run this script again."
}

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
    if ($LASTEXITCODE -ne 0) { throw "Python 3.11 or newer is required." }
    py -3 -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "Could not create the Python environment." }
}

$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$PythonW = Join-Path $ProjectRoot ".venv\Scripts\pythonw.exe"
& $Python -m pip install --upgrade .
if ($LASTEXITCODE -ne 0) { throw "Connector installation failed." }

$ConnectorConfigPath = (& $Python -m busybar_teams config-path)
if ($LASTEXITCODE -ne 0) { throw "Could not resolve the existing configuration." }
if (-not (Test-Path -LiteralPath $ConnectorConfigPath)) {
    throw "No existing connector configuration was found. Run .\scripts\setup_windows.ps1 instead."
}

# This command reads the existing configuration; it does not run setup or rewrite it.
& $Python -m busybar_teams doctor
if ($LASTEXITCODE -ne 0) {
    throw "Diagnostics failed. Resolve the reported issue, then run this script again."
}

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
    Write-Host "Updated the Windows startup shortcut."
}

& $Python -m busybar_teams --version
if ($LASTEXITCODE -ne 0) { throw "Could not verify the installed version." }
& $Python -c "from importlib.metadata import version; print('busylib ' + version('busylib'))"
if ($LASTEXITCODE -ne 0) { throw "Could not verify the installed BUSY Bar library." }
Start-Process -FilePath $PythonW -ArgumentList "-m", "busybar_teams", "tray" -WorkingDirectory $ProjectRoot
Write-Host "Connector updated and started. Existing configuration was preserved."

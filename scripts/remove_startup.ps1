$ErrorActionPreference = "Stop"
$Startup = [Environment]::GetFolderPath("Startup")
$ShortcutPath = Join-Path $Startup "BUSY Bar Teams Connector.lnk"

if (Test-Path $ShortcutPath) {
    Remove-Item $ShortcutPath
    Write-Host "Removed startup shortcut: $ShortcutPath"
} else {
    Write-Host "No startup shortcut was found."
}

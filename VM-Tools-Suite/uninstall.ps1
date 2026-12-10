# VM Tools Suite uninstaller
[CmdletBinding()]
param([string]$InstallDir = "")
$ErrorActionPreference = "Stop"
if (-not $InstallDir) { $InstallDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
Write-Host "== VM Tools Suite Uninstall ==" -ForegroundColor Yellow
Write-Host "Target: $InstallDir"
$confirm = Read-Host "Hapus instalasi ini? (y/N)"
if ($confirm -notin @('y','Y','yes','YES')) { Write-Host "Dibatalkan."; exit 0 }

$desk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'VM Tools Suite.lnk'
$sm = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\VM Tools Suite.lnk'
foreach ($p in @($desk,$sm)) { if (Test-Path $p) { Remove-Item $p -Force -ErrorAction SilentlyContinue; Write-Host "Removed: $p" } }

# Remove files but keep parent if it's current dir
if (Test-Path $InstallDir) {
  Get-ChildItem -LiteralPath $InstallDir -Force | Where-Object { $_.Name -ne 'uninstall.ps1' -and $_.Name -ne 'uninstall.cmd' } | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
  Write-Host "Files removed from: $InstallDir"
}
Write-Host "Uninstall selesai. Folder instalasi bisa dihapus manual jika masih ada." -ForegroundColor Green

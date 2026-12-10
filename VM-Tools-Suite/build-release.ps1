# Build distributable package for VM Tools Suite
[CmdletBinding()]
param([switch]$BuildExe)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$dist = Join-Path $root 'dist'
$pkgName = 'VM-Tools-Suite-portable'
$pkgDir = Join-Path $dist $pkgName
$zip = Join-Path $dist 'VM-Tools-Suite-portable.zip'

if (Test-Path $dist) { Remove-Item $dist -Recurse -Force }
New-Item -ItemType Directory -Force -Path $pkgDir | Out-Null

$exclude = @('dist','build','__pycache__','.git','.venv','venv')
Get-ChildItem -LiteralPath $root -Force | Where-Object { $exclude -notcontains $_.Name } | ForEach-Object {
  Copy-Item -LiteralPath $_.FullName -Destination $pkgDir -Recurse -Force
}
# do not ship local config with secrets; ship default only
$cfg = Join-Path $pkgDir 'config.json'
$def = Join-Path $pkgDir 'config.default.json'
if (Test-Path $def) { Copy-Item $def $cfg -Force }
# include deps/readme; actual python installer is optional large file
Write-Host "Catatan: untuk paket offline, jalankan download-python-deps.cmd sebelum build, atau salin python-*-amd64.exe ke deps\." -ForegroundColor Yellow

Compress-Archive -Path $pkgDir -DestinationPath $zip -Force
Write-Host "Portable package: $pkgDir" -ForegroundColor Green
Write-Host "Zip: $zip" -ForegroundColor Green

if ($BuildExe) {
  $pyi = Get-Command pyinstaller -ErrorAction SilentlyContinue
  if (-not $pyi) {
    Write-Warning "PyInstaller tidak ditemukan. Install: pip install pyinstaller"
  } else {
    Push-Location $root
    try {
      pyinstaller --noconfirm --clean --onefile --windowed --name VM-Tools-Suite vm_tools_suite.py
      Write-Host "EXE: $root\dist\VM-Tools-Suite.exe" -ForegroundColor Green
    } finally { Pop-Location }
  }
}

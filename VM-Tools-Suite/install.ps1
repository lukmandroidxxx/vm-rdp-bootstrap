# VM Tools Suite installer for new devices
[CmdletBinding()]
param(
  [string]$InstallDir = "",
  [switch]$NoDesktopShortcut,
  [switch]$NoStartMenuShortcut,
  [switch]$SkipPythonInstall,
  [string]$PythonVersion = "3.12.10"
)
$ErrorActionPreference = "Stop"
$src = Split-Path -Parent $MyInvocation.MyCommand.Path

function Test-Admin {
  return ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

if (-not $InstallDir) {
  if (Test-Admin) { $InstallDir = Join-Path $env:ProgramFiles "VM-Tools-Suite" }
  else { $InstallDir = Join-Path $env:LOCALAPPDATA "VM-Tools-Suite" }
}

Write-Host "== VM Tools Suite Installer ==" -ForegroundColor Cyan
Write-Host "Source : $src"
Write-Host "Target : $InstallDir"
Write-Host ""

function Refresh-PathEnv {
  $machine = [Environment]::GetEnvironmentVariable('Path','Machine')
  $user = [Environment]::GetEnvironmentVariable('Path','User')
  $env:Path = (($machine, $user | Where-Object { $_ }) -join ';')
}

function Get-PythonCmd {
  Refresh-PathEnv
  foreach ($name in @('python','py')) {
    $cmd = Get-Command $name -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
  }
  $candidates = @(
    "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
    "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
    "$env:ProgramFiles\Python312\python.exe",
    "$env:ProgramFiles\Python311\python.exe"
  )
  foreach ($c in $candidates) { if (Test-Path $c) { return $c } }
  return $null
}

function Test-Tkinter([string]$PythonExe) {
  if (-not $PythonExe) { return $false }
  try {
    & $PythonExe -c "import tkinter" 2>$null | Out-Null
    return ($LASTEXITCODE -eq 0)
  } catch { return $false }
}

function Install-Python {
  param([string]$Version)
  Write-Host "== Instalasi Python $Version ==" -ForegroundColor Yellow
  $isAdmin = Test-Admin
  $majorMinor = ($Version -split '\.')[0..1] -join ''
  $arch = 'amd64'
  $exeName = "python-$Version-$arch.exe"
  $url = "https://www.python.org/ftp/python/$Version/$exeName"

  # 1) Local bundled installer
  $local = Join-Path $src "deps\$exeName"
  if (-not (Test-Path $local)) {
    $local = Get-ChildItem -LiteralPath (Join-Path $src 'deps') -Filter 'python-*-amd64.exe' -File -ErrorAction SilentlyContinue | Sort-Object Name -Descending | Select-Object -First 1 -ExpandProperty FullName
  }

  # 2) Winget
  $winget = Get-Command winget -ErrorAction SilentlyContinue
  if ($winget) {
    Write-Host "Mencoba install Python via winget..." -ForegroundColor Cyan
    $pkg = "Python.Python.$($Version.Split('.')[0]).$($Version.Split('.')[1])"
    $args = @('install','--id',$pkg,'-e','--source','winget','--accept-package-agreements','--accept-source-agreements','--silent','--override',"InstallAllUsers=$(if($isAdmin){1}else{0}) PrependPath=1 Include_tkinter=1 Include_test=0 SimpleInstall=1")
    try {
      & winget @args
      if ($LASTEXITCODE -eq 0) { Refresh-PathEnv; return }
      Write-Warning "winget install paket $pkg gagal (exit $LASTEXITCODE), mencoba installer resmi..."
    } catch { Write-Warning "winget gagal: $($_.Exception.Message)" }
  }

  # 3) Download official installer if no local
  $installer = $local
  if (-not $installer -or -not (Test-Path $installer)) {
    $tmp = Join-Path $env:TEMP $exeName
    Write-Host "Mengunduh Python installer resmi: $url" -ForegroundColor Cyan
    try {
      $ProgressPreference = 'SilentlyContinue'
      Invoke-WebRequest -Uri $url -OutFile $tmp -UseBasicParsing
      $installer = $tmp
    } catch {
      throw "Gagal mengunduh Python installer. Periksa koneksi internet atau letakkan $exeName di folder deps\. Error: $($_.Exception.Message)"
    }
  } else {
    Write-Host "Menggunakan installer lokal: $installer" -ForegroundColor Cyan
  }

  $allUsers = if ($isAdmin) { '1' } else { '0' }
  $installArgs = @('/quiet',"InstallAllUsers=$allUsers",'PrependPath=1','Include_tkinter=1','Include_test=0','SimpleInstall=1','Include_pip=1','Include_launcher=1')
  Write-Host "Menjalankan installer Python (silent)..." -ForegroundColor Cyan
  $p = Start-Process -FilePath $installer -ArgumentList $installArgs -Wait -PassThru
  if ($p.ExitCode -ne 0) {
    throw "Installer Python gagal dengan exit code $($p.ExitCode). Coba jalankan install.cmd sebagai Administrator."
  }
  Refresh-PathEnv
}

# Check/Install Python
$pyExe = Get-PythonCmd
if ($pyExe) {
  Write-Host "Python ditemukan: $pyExe" -ForegroundColor Green
  try { & $pyExe --version } catch {}
} elseif ($SkipPythonInstall) {
  Write-Warning "Python tidak ditemukan dan -SkipPythonInstall dipakai. Aplikasi membutuhkan Python 3.10+."
} else {
  Install-Python -Version $PythonVersion
  $pyExe = Get-PythonCmd
  if (-not $pyExe) {
    Write-Warning "Python terpasang tetapi belum terdeteksi di PATH sesi ini. Buka terminal baru setelah instalasi."
  } else {
    Write-Host "Python terpasang: $pyExe" -ForegroundColor Green
    try { & $pyExe --version } catch {}
  }
}

# Tkinter check
if ($pyExe) {
  if (Test-Tkinter -PythonExe $pyExe) {
    Write-Host "Tkinter: OK" -ForegroundColor Green
  } else {
    Write-Warning "Tkinter tidak terdeteksi. Instal ulang Python dengan opsi Tcl/Tk (Include_tkinter=1)."
  }
}

# VMware vmrun check (external dependency)
$vmrunCandidates = @(
  "$env:ProgramFiles(x86)\VMware\VMware Workstation\vmrun.exe",
  "$env:ProgramFiles\VMware\VMware Workstation\vmrun.exe"
)
$vmrunFound = $vmrunCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($vmrunFound) { Write-Host "VMware vmrun: $vmrunFound" -ForegroundColor Green }
else { Write-Warning "vmrun.exe tidak ditemukan. Install VMware Workstation, lalu set path vmrun.exe di aplikasi." }

# Copy files
Write-Host "Menyalin file aplikasi..." -ForegroundColor Cyan
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
$exclude = @('.git','dist','build','__pycache__','.venv','venv','deps')
Get-ChildItem -LiteralPath $src -Force | Where-Object { $exclude -notcontains $_.Name } | ForEach-Object {
  Copy-Item -LiteralPath $_.FullName -Destination $InstallDir -Recurse -Force
}

# Ensure user config exists, but don't overwrite
$defaultCfg = Join-Path $InstallDir 'config.default.json'
$cfg = Join-Path $InstallDir 'config.json'
if ((Test-Path $defaultCfg) -and -not (Test-Path $cfg)) { Copy-Item $defaultCfg $cfg -Force }

# Create shortcuts
$WshShell = New-Object -ComObject WScript.Shell
$targetBat = Join-Path $InstallDir 'Run-VM-Tools-Suite.bat'
if (-not $NoDesktopShortcut) {
  $desk = [Environment]::GetFolderPath('Desktop')
  $lnk = Join-Path $desk 'VM Tools Suite.lnk'
  $sc = $WshShell.CreateShortcut($lnk)
  $sc.TargetPath = $targetBat
  $sc.WorkingDirectory = $InstallDir
  $sc.Description = 'VM Tools Suite - VMware Workstation'
  $sc.IconLocation = "$env:SystemRoot\System32\shell32.dll,220"
  $sc.Save()
  Write-Host "Shortcut desktop: $lnk"
}
if (-not $NoStartMenuShortcut) {
  $sm = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'
  New-Item -ItemType Directory -Force -Path $sm | Out-Null
  $lnk = Join-Path $sm 'VM Tools Suite.lnk'
  $sc = $WshShell.CreateShortcut($lnk)
  $sc.TargetPath = $targetBat
  $sc.WorkingDirectory = $InstallDir
  $sc.Description = 'VM Tools Suite - VMware Workstation'
  $sc.IconLocation = "$env:SystemRoot\System32\shell32.dll,220"
  $sc.Save()
  Write-Host "Shortcut Start Menu: $lnk"
}

Write-Host ""
Write-Host "Instalasi selesai." -ForegroundColor Green
Write-Host "Jalankan: $targetBat"
if (-not $pyExe) { Write-Warning "Python belum siap. Install Python 3.10+ lalu jalankan ulang installer." }

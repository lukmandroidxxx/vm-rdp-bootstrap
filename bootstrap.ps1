#requires -version 5.1
<#
.SYNOPSIS
  Bootstrap a fresh Windows RDP for VM + EarnApp tooling.

.DESCRIPTION
  - Installs Git/Python via winget (best effort)
  - Clones/updates this repo to C:\Tools\vm-rdp-bootstrap (when run via irm|iex)
  - Installs VM-Tools-Suite locally
  - Optionally installs VMware Workstation from an OFFICIAL installer you provide

  Safety: no EarnApp auto-pair/link, no fake UUID generation, no secrets.

.PARAMETER InstallVMware
  Install VMware Workstation if installer is provided/found.

.PARAMETER VmwareInstaller
  Path to official VMware Workstation full installer .exe (recommended).

.PARAMETER VmwareUrl
  Direct URL to VMware installer (only if you have a trusted/direct URL).

.PARAMETER VmwareSilentArgs
  Silent install args for VMware installer. Default uses common Workstation silent flags.
  You are responsible for accepting VMware license/EULA terms.

.PARAMETER SetupLocalEarnApp
  Also run local Proxifier+EarnApp one-click setup on this RDP.

.PARAMETER RepoUrl
  Git repo URL to clone.

.PARAMETER InstallDir
  Target directory for repo clone.
#>
[CmdletBinding()]
param(
  [switch]$InstallVMware,
  [string]$VmwareInstaller = "",
  [string]$VmwareUrl = "",
  [string]$VmwareSilentArgs = '/s /v"/qn EULAS_AGREED=1 AUTOSOFTWAREUPDATE=1 DATACOLLECTION=0"',
  [switch]$SetupLocalEarnApp,
  [string]$RepoUrl = "https://github.com/lukmandroidxxx/vm-rdp-bootstrap.git",
  [string]$InstallDir = "C:\Tools\vm-rdp-bootstrap"
)

$ErrorActionPreference = "Stop"
function Log([string]$m){ Write-Host "[bootstrap] $m" -ForegroundColor Cyan }
function Warn([string]$m){ Write-Host "[bootstrap][WARN] $m" -ForegroundColor Yellow }
function Ok([string]$m){ Write-Host "[bootstrap][OK] $m" -ForegroundColor Green }
function Fail([string]$m){ throw "[bootstrap] $m" }

# Admin check
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  Fail "Run as Administrator. Right-click PowerShell/CMD -> Run as administrator."
}

function Has-Cmd([string]$name){ return [bool](Get-Command $name -ErrorAction SilentlyContinue) }

function Install-WithWinget([string]$id, [string]$name){
  if (-not (Has-Cmd winget)) { return $false }
  Log "Installing $name via winget ($id)..."
  try {
    winget install --id $id -e --source winget --accept-package-agreements --accept-source-agreements --silent | Out-Host
    return $true
  } catch {
    Warn "winget install failed for ${name}: $($_.Exception.Message)"
    return $false
  }
}

function Refresh-Path {
  $machine = [Environment]::GetEnvironmentVariable('Path','Machine')
  $user = [Environment]::GetEnvironmentVariable('Path','User')
  $env:Path = ($machine + ';' + $user).Trim(';')
}

# 1) Ensure Git
if (-not (Has-Cmd git)) {
  Log "Git not found. Installing..."
  $ok = Install-WithWinget "Git.Git" "Git"
  Refresh-Path
  if (-not (Has-Cmd git)) {
    Warn "Git still not found. Install manually: https://git-scm.com/download/win then re-run."
  } else { Ok "Git ready." }
} else { Ok "Git already installed: $((git --version) 2>$null)" }

# 2) Ensure Python
$pyOk = $false
if (Has-Cmd python) {
  try { $v = & python --version 2>&1; if($v -match 'Python 3\.(1[1-9]|[2-9]\d)'){ $pyOk=$true; Ok "Python already installed: $v" } else { Warn "Python found but version may be old: $v" } } catch {}
}
if (-not $pyOk) {
  Log "Python 3.11+ not found/old. Installing..."
  $null = Install-WithWinget "Python.Python.3.12" "Python 3.12"
  Refresh-Path
  if (Has-Cmd python) { Ok "Python ready: $((& python --version) 2>&1)" } else { Warn "Python still not found. Install manually: https://www.python.org/downloads/windows/" }
}

# 3) Resolve repo location
$scriptPath = $MyInvocation.MyCommand.Path
$scriptDir = $null
if ($scriptPath) { $scriptDir = Split-Path -Parent $scriptPath }
$runningFromRepo = $false
if ($scriptDir -and (Test-Path (Join-Path $scriptDir 'VM-Tools-Suite\vm_tools_suite.py'))) {
  $runningFromRepo = $true
  $repoDir = $scriptDir
  Log "Running from repo: $repoDir"
} else {
  $repoDir = $InstallDir
  if (-not (Test-Path $repoDir)) {
    if (-not (Has-Cmd git)) { Fail "Git is required to clone repo. Install Git then re-run." }
    New-Item -ItemType Directory -Force -Path (Split-Path $repoDir -Parent) | Out-Null
    Log "Cloning repo to $repoDir ..."
    git clone $RepoUrl $repoDir | Out-Host
  } else {
    Log "Repo dir exists: $repoDir"
    if (Test-Path (Join-Path $repoDir '.git')) {
      try { Push-Location $repoDir; git pull --ff-only | Out-Host; Pop-Location } catch { Warn "git pull failed (continuing): $($_.Exception.Message)"; try{Pop-Location}catch{} }
    }
  }
}

if (-not (Test-Path (Join-Path $repoDir 'VM-Tools-Suite\install.ps1'))) {
  Fail "VM-Tools-Suite not found in $repoDir. Check repo URL/contents."
}

# 4) Install VM-Tools-Suite
Log "Installing VM-Tools-Suite..."
$vmSuite = Join-Path $repoDir 'VM-Tools-Suite'
$installScript = Join-Path $vmSuite 'install.ps1'
powershell -NoProfile -ExecutionPolicy Bypass -File $installScript -InstallPythonIfMissing | Out-Host
Ok "VM-Tools-Suite install step finished."

# 5) Optional VMware Workstation install
function Find-Vmrun {
  $cands = @(
    "$env:ProgramFiles(x86)\VMware\VMware Workstation\vmrun.exe",
    "$env:ProgramFiles\VMware\VMware Workstation\vmrun.exe"
  )
  foreach($c in $cands){ if(Test-Path $c){ return $c } }
  $reg = @('HKLM:\SOFTWARE\WOW6432Node\VMware, Inc.\VMware Workstation','HKLM:\SOFTWARE\VMware, Inc.\VMware Workstation')
  foreach($r in $reg){ try { $ip=(Get-ItemProperty -Path $r -ErrorAction Stop).InstallPath; if($ip){ $x=Join-Path $ip 'vmrun.exe'; if(Test-Path $x){ return $x } } } catch {} }
  return $null
}

$vmrun = Find-Vmrun
if ($vmrun) { Ok "VMware Workstation detected (vmrun): $vmrun" }

if ($InstallVMware -or $VmwareInstaller -or $VmwareUrl) {
  if ($vmrun) {
    Ok "VMware already present; skipping install."
  } else {
    $installed = $false

    # A) User-provided local installer
    $installer = $VmwareInstaller
    if (-not $installer) {
      $guess = @(Get-ChildItem -Path "$env:USERPROFILE\Downloads" -Filter "VMware-workstation*.exe" -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1)
      if ($guess) { $installer = $guess.FullName; Log "Found installer in Downloads: $installer" }
    }

    # B) Direct URL (trusted/official) provided by user
    if (-not $installer -and $VmwareUrl) {
      $dlDir = Join-Path $env:ProgramData 'VMToolsSuite\installers'
      New-Item -ItemType Directory -Force -Path $dlDir | Out-Null
      $installer = Join-Path $dlDir 'vmware-workstation-installer.exe'
      Log "Downloading VMware installer from provided URL..."
      try {
        Invoke-WebRequest -Uri $VmwareUrl -OutFile $installer -UseBasicParsing
      } catch {
        Warn "Failed to download VMware installer URL: $($_.Exception.Message)"
        $installer = ""
      }
    }

    # C) Best-effort package manager (may or may not have Workstation package depending on catalog/policy)
    if (-not $installer) {
      if (Has-Cmd winget) {
        Log "Trying winget for VMware Workstation (best effort)..."
        $wingetIds = @('VMware.WorkstationPro','VMware.WorkstationPlayer')
        foreach($id in $wingetIds){
          try {
            Log "winget install $id ..."
            winget install --id $id -e --source winget --accept-package-agreements --accept-source-agreements --silent | Out-Host
            Refresh-Path
            $vmrun = Find-Vmrun
            if ($vmrun) { Ok "VMware installed via winget ($id): $vmrun"; $installed=$true; break }
          } catch { Warn "winget id $id failed: $($_.Exception.Message)" }
        }
      }
      if (-not $installed -and (Has-Cmd choco)) {
        Log "Trying Chocolatey for VMware Workstation (best effort)..."
        foreach($pkg in @('vmwareworkstation','vmware-workstation-player')){
          try {
            choco install $pkg -y --ignore-checksums | Out-Host
            Refresh-Path
            $vmrun = Find-Vmrun
            if ($vmrun) { Ok "VMware installed via choco ($pkg): $vmrun"; $installed=$true; break }
          } catch { Warn "choco pkg $pkg failed: $($_.Exception.Message)" }
        }
      }
    }

    # D) Run local installer if we have it
    if (-not $installed -and $installer -and (Test-Path $installer)) {
      Log "Installing VMware Workstation from installer (silent)..."
      Log "Args: $VmwareSilentArgs"
      Warn "Make sure you have rights/license and accept VMware EULA/terms."
      $p = Start-Process -FilePath $installer -ArgumentList $VmwareSilentArgs -Wait -PassThru
      Log "VMware installer exit code: $($p.ExitCode)"
      Start-Sleep -Seconds 3
      Refresh-Path
      $vmrun = Find-Vmrun
      if ($vmrun) { Ok "VMware installed/detected: $vmrun"; $installed=$true } else { Warn "VMware install finished but vmrun not detected yet. Reboot may be required." }
    }

    if (-not $installed -and -not $vmrun) {
      Warn "Auto-download/install VMware tidak bisa diselesaikan otomatis (butuh installer resmi/Broadcom login atau package manager yang menyediakan)."
      Warn "Cara manual yang paling pasti:"
      Warn "1) Download installer resmi VMware Workstation (Broadcom) di RDP."
      Warn "2) Jalankan: .\bootstrap.cmd -InstallVMware -VmwareInstaller \"C:\\path\\VMware-workstation-full.exe\""
      Warn "Atau jika punya direct URL resmi/trusted:"
      Warn "   .\bootstrap.cmd -InstallVMware -VmwareUrl \"https://...\""
      try { Start-Process "https://support.broadcom.com/group/ecx/productdownloads?subfamily=VMware%20Workstation%20Pro" | Out-Null } catch {}
    }
  }
} else {
  if (-not $vmrun) {
    Warn "VMware Workstation not detected. Untuk auto-install jalankan:"
    Warn "  .\bootstrap.cmd -InstallVMware -VmwareInstaller \"C:\\path\\VMware-workstation-full.exe\""
  }
}

# 6) Optional local EarnApp+Proxifier setup
if ($SetupLocalEarnApp) {
  $oneclick = Join-Path $repoDir 'oneclick-proxifier-earnapp.ps1'
  $ppx = Join-Path $repoDir 'profiles\BC.ppx'
  if (Test-Path $oneclick) {
    Log "Running local Proxifier+EarnApp setup..."
    if (Test-Path $ppx) {
      powershell -NoProfile -ExecutionPolicy Bypass -File $oneclick -ProfilePpx $ppx | Out-Host
    } else {
      powershell -NoProfile -ExecutionPolicy Bypass -File $oneclick | Out-Host
    }
  } else {
    Warn "oneclick-proxifier-earnapp.ps1 not found."
  }
}

Write-Host ""
Write-Host "=== BOOTSTRAP SELESAI ===" -ForegroundColor Green
Write-Host "Repo: $repoDir"
Write-Host "VM-Tools-Suite: $vmSuite\Run-VM-Tools-Suite.bat"
Write-Host ""
Write-Host "Next steps:" -ForegroundColor Yellow
Write-Host "1. Jika VMware baru diinstall, reboot RDP bila diminta." 
Write-Host "2. Buka VM-Tools-Suite, scan VM, isi guest user/pass." 
Write-Host "3. Tab Deploy / UUID: deploy Proxifier+EarnApp ke VM (link EarnApp tetap manual)." 
Write-Host "4. Jangan auto-pair/link akun EarnApp; ambil UUID read-only lalu link manual." 

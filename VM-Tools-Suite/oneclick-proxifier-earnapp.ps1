#requires -version 5.1
<#
One-click setup: Proxifier + profile (.ppx) + EarnApp (Windows)
- Jalankan sebagai Administrator.
- Tidak melakukan auto-pair/auto-link akun EarnApp. Linking tetap manual (resmi).
- Tidak menyimpan/menampilkan password/token/cookie.

Contoh:
  powershell -ExecutionPolicy Bypass -File .\oneclick-proxifier-earnapp.ps1
  powershell -ExecutionPolicy Bypass -File .\oneclick-proxifier-earnapp.ps1 -ProfilePpx .\profiles\BC.ppx -ProxifierSetup .\deps\ProxifierSetup.exe
#>
[CmdletBinding()]
param(
  [string]$ProfilePpx = "",
  [string]$ProxifierSetup = "",
  [string]$ProxifierUrl = "https://www.proxifier.com/download/ProxifierSetup.exe",
  [string]$EarnAppUrl = "https://earnapp.com/dashboard/download/win",
  [string]$WorkDir = "$env:ProgramData\VMToolsSuite\setup",
  [switch]$SkipProxifier,
  [switch]$SkipEarnApp,
  [switch]$NoStart
)

$ErrorActionPreference = "Stop"
function Log([string]$m){ Write-Host "[setup] $m" }
function Warn([string]$m){ Write-Host "[setup][WARN] $m" -ForegroundColor Yellow }
function Ok([string]$m){ Write-Host "[setup][OK] $m" -ForegroundColor Green }

# Admin check
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  throw "Jalankan sebagai Administrator."
}

New-Item -ItemType Directory -Force -Path $WorkDir | Out-Null
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

# Resolve profile
if (-not $ProfilePpx) {
  $candidates = @(
    (Join-Path $scriptDir "profiles\BC.ppx"),
    (Join-Path $scriptDir "BC.ppx"),
    (Join-Path $scriptDir "Default.ppx")
  )
  foreach($c in $candidates){ if(Test-Path $c){ $ProfilePpx=$c; break } }
}
if ($ProfilePpx -and -not (Test-Path $ProfilePpx)) { throw "Profile .ppx tidak ditemukan: $ProfilePpx" }

# Resolve proxifier installer
if (-not $ProxifierSetup) {
  $candidates = @(
    (Join-Path $scriptDir "deps\ProxifierSetup.exe"),
    (Join-Path $scriptDir "ProxifierSetup.exe")
  )
  foreach($c in $candidates){ if(Test-Path $c){ $ProxifierSetup=$c; break } }
}

$proxExeCandidates = @(
  "$env:ProgramFiles\Proxifier\Proxifier.exe",
  "${env:ProgramFiles(x86)}\Proxifier\Proxifier.exe"
)
function Find-ProxifierExe {
  foreach($p in $proxExeCandidates){ if(Test-Path $p){ return $p } }
  $reg = @(
    "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\Proxifier.exe",
    "HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\Proxifier.exe"
  )
  foreach($r in $reg){
    try { $v=(Get-ItemProperty -Path $r -ErrorAction Stop).'(default)'; if($v -and (Test-Path $v)){ return $v } } catch {}
  }
  return $null
}

# --- Proxifier ---
if (-not $SkipProxifier) {
  $proxExe = Find-ProxifierExe
  if (-not $proxExe) {
    if (-not $ProxifierSetup) {
      $ProxifierSetup = Join-Path $WorkDir "ProxifierSetup.exe"
      Log "Download Proxifier installer..."
      try {
        Invoke-WebRequest -Uri $ProxifierUrl -OutFile $ProxifierSetup -UseBasicParsing
      } catch {
        throw "Gagal download Proxifier. Sediakan file installer manual: -ProxifierSetup C:\path\ProxifierSetup.exe. Error: $($_.Exception.Message)"
      }
    }
    Log "Install Proxifier (silent)..."
    $p = Start-Process -FilePath $ProxifierSetup -ArgumentList "/VERYSILENT /NORESTART /SUPPRESSMSGBOXES /SP-" -Wait -PassThru
    Log "Proxifier installer exit code: $($p.ExitCode)"
    Start-Sleep -Seconds 2
    $proxExe = Find-ProxifierExe
  } else {
    Log "Proxifier sudah terpasang: $proxExe"
  }

  if ($ProfilePpx) {
    $targets = @(
      "$env:ProgramData\Proxifier\Default.ppx",
      "$env:APPDATA\Proxifier4\Profiles\Default.ppx",
      "$env:APPDATA\Proxifier\Profiles\Default.ppx"
    )
    foreach($t in $targets){
      try {
        New-Item -ItemType Directory -Force -Path (Split-Path $t -Parent) | Out-Null
        Copy-Item -Path $ProfilePpx -Destination $t -Force
        Log "Profile dipasang: $t"
      } catch {
        Warn "Gagal copy profile ke ${t}: $($_.Exception.Message)"
      }
    }

    if (-not $NoStart -and $proxExe) {
      Log "Load profile ke Proxifier..."
      try { Start-Process -FilePath $proxExe -ArgumentList "`"$ProfilePpx`" silent-load" -ErrorAction Stop | Out-Null } catch {
        try { Start-Process -FilePath $proxExe -ArgumentList "`"$ProfilePpx`"" -ErrorAction Stop | Out-Null } catch {}
      }
      Start-Sleep -Seconds 1
      if (-not (Get-Process -Name "Proxifier" -ErrorAction SilentlyContinue)) {
        try { Start-Process -FilePath $proxExe -ErrorAction Stop | Out-Null } catch {}
      }
    }
  } else {
    Warn "Profile .ppx tidak diberikan/ditemukan. Lewati deploy profile."
  }

  $proxExe = Find-ProxifierExe
  if ($proxExe) { Ok "Proxifier siap: $proxExe" } else { Warn "Proxifier exe belum terdeteksi." }
} else {
  Log "Skip Proxifier."
}

# --- EarnApp ---
function Find-EarnAppExe {
  $cands = @(
    "$env:ProgramFiles\EarnApp\earnapp.exe",
    "${env:ProgramFiles(x86)}\EarnApp\earnapp.exe",
    "$env:LOCALAPPDATA\Programs\EarnApp\earnapp.exe",
    "$env:LOCALAPPDATA\EarnApp\earnapp.exe"
  )
  foreach($c in $cands){ if(Test-Path $c){ return $c } }
  return $null
}

if (-not $SkipEarnApp) {
  $earnExe = Find-EarnAppExe
  if (-not $earnExe) {
    $eaSetup = Join-Path $WorkDir "earnapp-setup.exe"
    Log "Download EarnApp installer..."
    Invoke-WebRequest -Uri $EarnAppUrl -OutFile $eaSetup -UseBasicParsing
    Log "Install EarnApp (silent attempt /S)..."
    $p = Start-Process -FilePath $eaSetup -ArgumentList "/S" -Wait -PassThru
    Log "EarnApp installer exit code: $($p.ExitCode)"
    Start-Sleep -Seconds 3
    $earnExe = Find-EarnAppExe
    if (-not $earnExe) {
      Warn "EarnApp belum terdeteksi setelah /S. Coba jalankan installer manual jika perlu: $eaSetup"
    }
  } else {
    Log "EarnApp sudah terpasang: $earnExe"
  }

  if (-not $NoStart) {
    $earnExe = Find-EarnAppExe
    if ($earnExe) {
      if (-not (Get-Process -Name "earnapp" -ErrorAction SilentlyContinue)) {
        Log "Start EarnApp..."
        try { Start-Process -FilePath $earnExe -ErrorAction Stop | Out-Null } catch { Warn "Gagal start EarnApp: $($_.Exception.Message)" }
      } else {
        Log "EarnApp sudah running."
      }
    }
  }
  $earnExe = Find-EarnAppExe
  if ($earnExe) { Ok "EarnApp siap: $earnExe" } else { Warn "EarnApp exe belum terdeteksi." }
} else {
  Log "Skip EarnApp."
}

# --- Status / UUID (read-only, best effort) ---
Log "Cek status lokal (read-only)..."
$proxRunning = @(Get-Process -Name "Proxifier" -ErrorAction SilentlyContinue).Count -gt 0
$earnRunning = @(Get-Process -Name "earnapp" -ErrorAction SilentlyContinue).Count -gt 0
Log ("Proxifier running: " + $proxRunning)
Log ("EarnApp running:   " + $earnRunning)

# Best-effort UUID read from official local EarnApp files (no generation, no pairing)
$uuid = $null
$uuidSource = $null
$patterns = @(
  '(?i)(sdk-node-[a-f0-9]{32})',
  '(?i)\b([a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12})\b'
)
$paths = @()
foreach($root in @($env:APPDATA,$env:LOCALAPPDATA,$env:ProgramData)){
  if($root){
    $paths += Get-ChildItem -Path (Join-Path $root 'EarnApp*') -Recurse -File -ErrorAction SilentlyContinue |
      Where-Object { $_.Length -lt 5MB -and $_.Extension -in '.json','.txt','.log','.conf','.xml','.settings','.ini' } |
      Select-Object -ExpandProperty FullName
  }
}
$paths = $paths | Select-Object -Unique
foreach($path in $paths){
  try {
    $txt = Get-Content -Path $path -Raw -ErrorAction Stop
    foreach($pat in $patterns){
      $m = [regex]::Match($txt, $pat)
      if($m.Success){ $uuid = $m.Groups[1].Value; $uuidSource = $path; break }
    }
    if($uuid){ break }
  } catch {}
}
if($uuid){
  Ok "EarnApp UUID (read-only): $uuid"
  Log "Sumber: $uuidSource"
  Log "Link (manual): https://earnapp.com/r/$uuid"
  Log "Link (manual alt): https://earnapp.com/dashboard/link/$uuid"
} else {
  Warn "UUID EarnApp tidak ditemukan otomatis dari file lokal. Cek dashboard/app EarnApp (read-only) lalu copy UUID manual."
}

Write-Host ""
Write-Host "=== SELESAI ===" -ForegroundColor Green
Write-Host "Catatan penting:" -ForegroundColor Yellow
Write-Host "- Proxifier/EarnApp diusahakan auto-install + auto-start." 
Write-Host "- Linking device EarnApp ke akun TETAP MANUAL (jangan auto-pair/auto-link)." 
Write-Host "- Jika UUID ditemukan, gunakan link manual di atas untuk menautkan device." 

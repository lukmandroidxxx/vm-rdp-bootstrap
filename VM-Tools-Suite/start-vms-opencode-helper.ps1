# VM Power + EarnApp Check (OpenCode command helper)
# Jalankan dari PowerShell. Edit variabel sebelum menjalankan.

$vmrun = "C:\Program Files (x86)\VMware\VMware Workstation\vmrun.exe"
$vmList = @(& $vmrun -T ws list | Select-Object -Skip 1)
$exclude = @(
  # contoh: "C:\VMs\JanganNyalakan\vm.vmx"
)
$nogui = "nogui"  # atau "gui"

# Guest check (opsional, butuh VMware Tools + kredensial guest)
$guestCheck = $false
$gu = "Administrator"
$gp = "PASSWORD_GUEST"
$proxProc = "Proxifier.exe"
$proxPath = "C:\Program Files\Proxifier\Proxifier.exe"
$earnProc = "earnapp.exe"
$earnPath = "C:\Program Files\EarnApp\EarnApp.exe"
$guestWaitSec = 30
$pollSec = 5
$tries = 20

function Test-GuestProc($vmx, $name) {
  $out = & $vmrun -T ws -gu $gu -gp $gp listProcessesInGuest $vmx 2>&1
  if ($LASTEXITCODE -ne 0) { return $false }
  return (($out | Out-String).ToLower().Contains($name.ToLower()))
}

foreach ($vmx in $vmList) {
  $vmx = "$vmx".Trim()
  if (-not $vmx) { continue }
  if ($exclude -contains $vmx) { Write-Host "EXCLUDE $vmx"; continue }
  Write-Host "START $vmx"
  & $vmrun -T ws start $vmx $nogui | Out-Null
  if (-not $guestCheck) { continue }

  Start-Sleep -Seconds $guestWaitSec
  $proxOk = $false
  for ($i = 0; $i -lt $tries; $i++) {
    if (Test-GuestProc $vmx $proxProc) { $proxOk = $true; break }
    if ($i -eq 0 -and $proxPath) {
      & $vmrun -T ws -gu $gu -gp $gp -activeWindow -interactive runProgramInGuest $vmx $proxPath | Out-Null
    }
    Start-Sleep -Seconds $pollSec
  }
  if (-not $proxOk) {
    Write-Host "SKIP EarnApp (Proxifier belum running): $vmx"
    continue
  }

  if (-not (Test-GuestProc $vmx $earnProc)) {
    if ($earnPath) {
      & $vmrun -T ws -gu $gu -gp $gp -activeWindow -interactive runProgramInGuest $vmx $earnPath | Out-Null
      Write-Host "START EarnApp: $vmx"
    } else {
      Write-Host "EarnApp belum running, path kosong: $vmx"
    }
  } else {
    Write-Host "EarnApp sudah running: $vmx"
  }
}

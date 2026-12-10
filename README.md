# VM RDP Bootstrap (Windows)

One-command setup for a new Windows RDP to prepare:
- Python + Git (via winget/choco when available)
- VM-Tools-Suite (this repo)
- Optional: VMware Workstation install (requires **official installer you provide**)
- Proxifier + EarnApp guest deploy helpers (safe/manual EarnApp linking)

> Safety: This project **does not** auto-pair/auto-link EarnApp accounts, does **not** generate fake UUIDs, and does **not** store cookies/tokens/passwords.

## Quick start (after repo is on GitHub)

Open **PowerShell as Administrator** on the new RDP:

```powershell
Set-ExecutionPolicy Bypass -Scope Process -Force
git clone https://github.com/lukmandroidxxx/vm-rdp-bootstrap.git C:\Tools\vm-rdp-bootstrap
cd C:\Tools\vm-rdp-bootstrap
.\bootstrap.cmd
```

### One-liner (download bootstrap script only)
Use only after you trust the repo content:

```powershell
Set-ExecutionPolicy Bypass -Scope Process -Force; irm https://raw.githubusercontent.com/lukmandroidxxx/vm-rdp-bootstrap/master/bootstrap.ps1 | iex
```

## VMware Workstation (optional / semi-auto)

Link download yang Anda berikan (TechSpot, butuh klik manual karena Cloudflare/browser):
- https://www.techspot.com/downloads/189-vmware-workstation-for-windows.html#download_scroll

> Auto-download penuh dari TechSpot/Broadcom tidak bisa dibypass secara aman (Cloudflare/login/EULA). 
> Gunakan mode semi-otomatis: script membuka halaman download, Anda klik download di browser, lalu script mendeteksi file installer di `Downloads` dan meng-install silent otomatis.

### Mode semi-otomatis (disarankan)
```powershell
.\bootstrap.cmd -InstallVMware -VmwareAuto
```

### Mode manual (paling pasti)
1. Download installer resmi VMware Workstation (`VMware-workstation-full-*.exe`).
2. Jalankan:
```powershell
.\bootstrap.cmd -InstallVMware -VmwareInstaller "C:\Users\Administrator\Downloads\VMware-workstation-full-17.x.x.exe"
```

Optional silent args (sesuaikan versi/lisensi/EULA):
```powershell
.\bootstrap.cmd -InstallVMware -VmwareInstaller "C:\path\VMware-workstation-full.exe" -VmwareSilentArgs "/s /v`"/qn EULAS_AGREED=1 AUTOSOFTWAREUPDATE=1 DATACOLLECTION=0 DESKTOP_SHORTCUT=1 STARTMENU_SHORTCUT=1`""
```

## What gets installed/configured

- `VM-Tools-Suite/` GUI for VM inventory/power/clone/guest checks/deploy
- `profiles/BC.ppx` Proxifier profile (bundled)
- `oneclick-proxifier-earnapp.ps1` for local/guest setup (Proxifier + EarnApp)

## Deploy to VM (after VMware + VM Tools ready)

1. Open VM-Tools-Suite (`Run-VM-Tools-Suite.bat`).
2. Scan VMs, select target VM.
3. Fill guest user/pass (VMware Tools required).
4. Open **Deploy / UUID** tab.
5. Pick `profiles/BC.ppx`, then run Deploy.
6. Use **Cek Status + UUID** to get UUID read-only and copy manual link.
7. Link device manually in EarnApp dashboard (do not auto-pair).

## Notes

- `BC.ppx` contains proxy settings; keep repo **private** if this is sensitive.
- EarnApp linking must be manual/official.
- VMware `vmrun.exe` must exist (VMware Workstation installed).

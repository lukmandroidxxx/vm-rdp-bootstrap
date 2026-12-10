# VM Tools Suite (VMware Workstation)

Aplikasi desktop (Tkinter) untuk menggabungkan:
- **Clone Manager** (clone VM dari template)
- **Power/Start Manager** (start semua VM kecuali yang dikecualikan)
- **Guest Check (opsional)**: pastikan **Proxifier running dulu**, baru jalankan **EarnApp**

## Jalankan (mode development)
```powershell
cd VM-Tools-Suite
python vm_tools_suite.py
```

## Build / install di device Windows lain
1. Download dependency Python (sekali, saat ada internet):
   ```powershell
   .\download-python-deps.cmd
   ```
2. Build release folder:
   ```powershell
   .\build-release.cmd
   ```
3. Copy folder `dist\VM-Tools-Suite\` ke device target lalu jalankan `install.cmd`.

## Catatan penting
- Butuh **VMware Workstation + vmrun.exe**.
- Fitur guest check butuh **VMware Tools** + user/password guest.
- Jangan menyimpan password guest di repo publik. `config.json` lokal diabaikan oleh `.gitignore`.
- EarnApp hanya boleh di-start setelah Proxifier terdeteksi running (sesuai aturan workspace).

## Fix masalah clone: "moved/copied" + internet undefined (NIC/MAC bentrok)

Penyebab umum: saat clone/copy, VMware minta konfirmasi UUID/MAC. Jika MAC/identitas jaringan bentrok atau guest masih terikat ke MAC lama, guest bisa kehilangan koneksi (`undefined`/no internet).

**Yang dilakukan VM Tools Suite sekarang:**
- Saat clone sukses, otomatis patch file `.vmx` clone:
  - set `uuid.action = "create"` (VMware buat UUID baru saat boot berikutnya, tanpa popup moved/copied)
  - regenerate MAC (`ethernetX.addressType = "generated"` dan hapus MAC lama)
- Tombol **FIX NETWORK CLONE**: patch clone yang sudah terlanjur bermasalah (pilih dari manifest, atau pilih file `.vmx` manual).

**Cara pakai untuk clone yang sudah rusak:**
1. Matikan VM clone.
2. Buka VM Tools Suite > tab **Clone Manager**.
3. Pilih clone bermasalah lalu klik **FIX NETWORK CLONE** (atau pilih file `.vmx` saat diminta).
4. Start VM clone lagi. Jika guest masih "unidentified", lakukan renew DHCP di guest (`ipconfig /release` + `ipconfig /renew` di Windows, atau reconnect NetworkManager/netplan di Linux).

Catatan: ini memperbaiki sisi VMware/VMX (penyebab popup + MAC bentrok). Jika IP masih tidak dapat, cek juga Network Adapter VM (NAT/Bridged, Connected) dan service VMware NAT/DHCP di host.

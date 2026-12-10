@echo off
setlocal EnableExtensions
cd /d "%~dp0"
echo == VM Tools Suite Installer ==
echo.
echo Mencoba menjalankan installer (mungkin meminta akses Administrator untuk Python/Program Files)...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process PowerShell -Verb RunAs -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File \"%~dp0install.ps1\"' -Wait"
if %errorlevel% neq 0 (
  echo.
  echo [INFO] Jalankan sebagai user biasa (tanpa admin)...
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
)
echo.
pause

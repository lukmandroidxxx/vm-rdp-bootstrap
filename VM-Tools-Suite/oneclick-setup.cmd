@echo off
setlocal
cd /d "%~dp0"
set "PPX="
if exist "%~dp0profiles\BC.ppx" set "PPX=%~dp0profiles\BC.ppx"
if exist "%~dp0BC.ppx" set "PPX=%~dp0BC.ppx"

echo ==========================================
echo  VM Tools Suite - One Click Setup (Local)
echo  Proxifier + Profile + EarnApp (Windows)
echo ==========================================
echo.

net session >nul 2>&1
if %errorlevel% neq 0 (
  echo Meminta hak Administrator...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -Verb RunAs -WorkingDirectory '%~dp0'"
  exit /b
)

if not "%PPX%"=="" (
  echo Profile: %PPX%
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0oneclick-proxifier-earnapp.ps1" -ProfilePpx "%PPX%"
) else (
  echo Profile .ppx tidak ditemukan otomatis. Script akan tetap coba install.
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0oneclick-proxifier-earnapp.ps1"
)

echo.
echo Selesai. Jika EarnApp baru terpasang, lakukan linking akun secara MANUAL.
pause

@echo off
setlocal
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Python tidak ditemukan. Install Python 3.10+ dan centang "Add Python to PATH".
  echo Download: https://www.python.org/downloads/windows/
  pause
  exit /b 1
)
python "%~dp0vm_tools_suite.py" %*

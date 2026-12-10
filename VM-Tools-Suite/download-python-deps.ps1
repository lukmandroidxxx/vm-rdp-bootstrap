# Download Python installer for offline VM Tools Suite package
[CmdletBinding()]
param([string]$Version = "3.12.10")
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$deps = Join-Path $here 'deps'
New-Item -ItemType Directory -Force -Path $deps | Out-Null
$name = "python-$Version-amd64.exe"
$url = "https://www.python.org/ftp/python/$Version/$name"
$out = Join-Path $deps $name
Write-Host "Downloading $url" -ForegroundColor Cyan
$ProgressPreference = 'SilentlyContinue'
Invoke-WebRequest -Uri $url -OutFile $out -UseBasicParsing
Write-Host "Saved: $out" -ForegroundColor Green

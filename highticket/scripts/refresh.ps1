# Scheduled refresh for Windows (Task Scheduler). Same job as refresh.sh.
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
New-Item -ItemType Directory -Force -Path data\logs | Out-Null
$log = "data\logs\refresh-$(Get-Date -Format yyyy-MM).log"
& .\.venv\Scripts\python.exe -m supplier_intel refresh --all *>> $log

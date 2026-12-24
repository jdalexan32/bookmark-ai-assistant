# start_streamlit.ps1

$ErrorActionPreference = "Stop"

$repoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $repoRoot

$condaPath = "$env:USERPROFILE\anaconda3\Scripts\conda.exe"

# Logs (simple rolling-by-date approach)
$logDir = Join-Path $repoRoot "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$stamp  = Get-Date -Format "yyyyMMdd_HHmmss"
$logOut = Join-Path $logDir "streamlit_service_$stamp.out.log"
$logErr = Join-Path $logDir "streamlit_service_$stamp.err.log"

& $condaPath run -n ai-env streamlit run desktop/app.py --server.address 0.0.0.0 --server.port 8502 1>> $logOut 2>> $logErr

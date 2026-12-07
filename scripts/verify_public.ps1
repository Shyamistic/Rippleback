# One command: pull a receipt bundle from the public endpoint and run rb-verify on it here.
#   .\scripts\verify_public.ps1 [-Url <mcp url>] [-Incident <id>] [-Out <folder>]
# Needs Python 3.12+ with `pip install mcp`, and rb-verify (`pip install .\verify`). See verify_public.py.
param(
    [string]$Url = 'https://rippleback-35-154-156-136.sslip.io/mcp',
    [string]$Incident = '',
    [string]$Out = 'verify-public-out'
)
$root = Split-Path -Parent $PSScriptRoot
$venv = Join-Path $root '.venv\Scripts\python.exe'
$python = if (Test-Path $venv) { $venv } else { 'python' }
$args2 = @((Join-Path $PSScriptRoot 'verify_public.py'), '--url', $Url, '--out', $Out)
if ($Incident) { $args2 += @('--incident', $Incident) }
& $python @args2
exit $LASTEXITCODE

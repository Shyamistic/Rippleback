$ErrorActionPreference = 'Continue'
Set-Location (Resolve-Path "$PSScriptRoot\..\..")
$end = (Get-Date).AddMinutes(18)
do { $g = (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1MB; if ($g -ge 3) { break }; Start-Sleep 30 } while ((Get-Date) -lt $end)
"FreeGB at start: $g"
if ($g -lt 3) { "GATE: still under 3 GB, stack not started"; exit 9 }
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
function Secret { $b = New-Object byte[] 18; $rng.GetBytes($b); (($b | ForEach-Object { $_.ToString('x2') }) -join '') }
$env:RB_PG_PASSWORD = Secret
$env:RB_WITNESS_PG_PASSWORD = Secret
$env:RB_CONTAINER_PREFIX = 'rb-r4'
$env:RB_PG_PORT = '55417'
$env:RB_WITNESS_PORT = '18600'
$files = @('-f', 'deploy/compose.yaml', '-f', 'deploy/compose.hostports.yaml', '-f', 'deploy/compose.witness.yaml')
try {
    docker compose -p rb-r4 @files up -d --build postgres witness 2>&1 | Select-Object -Last 8
    $env:RB_TEST_PG_DSN = "postgresql://rippleback:$($env:RB_PG_PASSWORD)@127.0.0.1:55417/rippleback"
    $env:RB_TEST_WITNESS_URL = 'http://127.0.0.1:18600'
    .\.venv\Scripts\python.exe -c "import os; from rippleback.ledger import PostgresLedger; l=PostgresLedger(os.environ['RB_TEST_PG_DSN']); l.install_schema(); l.close(); print('schema installed')"
    Get-Content deploy\witness\create_role.sql | docker exec -i rb-r4-postgres psql -U rippleback -d rippleback -v ON_ERROR_STOP=1 -v "pw=$($env:RB_WITNESS_PG_PASSWORD)" -f -
    Start-Sleep 3
    docker ps --format "{{.Names}} {{.Status}}"
    .\.venv\Scripts\python.exe -m pytest tests/witness -v -p no:cacheprovider 2>&1 | Select-Object -Last 25
    "--- witness /health"
    (Invoke-WebRequest -UseBasicParsing http://127.0.0.1:18600/health).Content
    "--- witness logs"
    docker logs rb-r4-witness 2>&1 | Select-Object -Last 6 | ForEach-Object { $_ -replace '(witness key )\S+', '$1<pubkey>' }
}
finally {
    docker compose -p rb-r4 @files down -v 2>&1 | Select-Object -Last 4
    "FreeGB at end: " + (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1MB
}

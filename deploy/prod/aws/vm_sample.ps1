# Sample VM memory and container memory over SSH while a load test runs (R11).
#   .\deploy\prod\aws\vm_sample.ps1 -KeyPath <private key outside the repo> -Minutes 10 -Out vm_stats.txt
# Needs port 22 open to this machine's /32 (RUNBOOK section 1); close it again afterwards.
param(
    [Parameter(Mandatory = $true)][string]$KeyPath,
    [string]$StaticIp = '35.154.156.136',
    [int]$Minutes = 10,
    [int]$EverySeconds = 20,
    [Parameter(Mandatory = $true)][string]$Out
)
$ErrorActionPreference = 'Continue'
$deadline = (Get-Date).AddMinutes($Minutes)
while ((Get-Date) -lt $deadline) {
    "=== $((Get-Date).ToUniversalTime().ToString('o'))" | Out-File -Append -Encoding ascii $Out
    ssh -i $KeyPath -o StrictHostKeyChecking=accept-new -o ConnectTimeout=15 "ubuntu@$StaticIp" `
        "free -m | sed -n '1,3p'; top -b -n1 | sed -n 3p; docker stats --no-stream --format '{{.Name}} {{.MemUsage}} {{.CPUPerc}}' | sort -k2 -h | tail -6; uptime" 2>&1 |
        Out-File -Append -Encoding ascii $Out
    Start-Sleep -Seconds $EverySeconds
}

# Flip the public endpoint between the real stack and the simulation, in one command.
#
#   .\deploy\prod\fallback-to-simulation.ps1 -KeyPath C:\keys\lightsail.pem                 # to the simulation
#   .\deploy\prod\fallback-to-simulation.ps1 -KeyPath C:\keys\lightsail.pem -To gateway    # and back
#   .\deploy\prod\fallback-to-simulation.ps1 -DryRun                                       # print the plan only
#
# It sets RB_OPS_BACKEND in /opt/rippleback/deploy/.env on the VM and recreates only the `ops`
# container (the real stack keeps running, so flipping back is instant and loses nothing), then waits
# for ops to report healthy and, with -HealthUrl, reads the public /health to show which backend
# answers. The simulation is a stand-in: the tools stay up, and /health says "simulation" so nobody
# mistakes it for the real stack. -DryRun runs nothing remote and needs no key or AWS credential.
param(
    [string]$KeyPath = '',
    [ValidateSet('simulation', 'gateway')][string]$To = 'simulation',
    [string]$StaticIp = '',
    [string]$HealthUrl = '',
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
$env:AWS_PAGER = ''
$install = '/opt/rippleback'
$project = 'rippleback-prod'
$ops = 'rb-prod-ops'
$files = '-f deploy/compose.yaml -f deploy/prod/compose.yaml'
$remoteScript = @"
set -euo pipefail
cd $install
env_file=deploy/.env
test -s `$env_file
sudo cp -n `$env_file `$env_file.before-fallback
if sudo grep -q '^RB_OPS_BACKEND=' `$env_file; then
  sudo sed -i 's/^RB_OPS_BACKEND=.*/RB_OPS_BACKEND=$To/' `$env_file
else
  echo 'RB_OPS_BACKEND=$To' | sudo tee -a `$env_file >/dev/null
fi
sudo docker compose --project-name $project --env-file `$env_file $files up -d --no-build --no-deps --force-recreate ops
for i in `$(seq 1 40); do
  state=`$(sudo docker inspect -f '{{.State.Health.Status}}' $ops 2>/dev/null || echo missing)
  echo "ops: `$state"
  [ "`$state" = healthy ] && exit 0
  sleep 3
done
echo 'ops did not become healthy in 120 s' >&2
exit 1
"@
if ($DryRun) {
    Write-Host "DRY RUN: nothing is sent to the VM."
    Write-Host "Target: ubuntu@$(if ($StaticIp) { $StaticIp } else { '<the rippleback-primary-ip static address>' })"
    Write-Host "Flip RB_OPS_BACKEND to '$To' and recreate only the ops container. The remote script:"
    Write-Host $remoteScript
    if ($HealthUrl) { Write-Host "Then read $HealthUrl and show its backend." }
    return
}
if (-not $KeyPath) { throw 'Pass -KeyPath (the private key stays outside the repository), or -DryRun.' }
if (-not $StaticIp) {
    $StaticIp = ($null | aws lightsail get-static-ip --static-ip-name rippleback-primary-ip `
        --profile rippleback --region ap-south-1 --cli-read-timeout 30 `
        --query 'staticIp.ipAddress' --output text).Trim()
}
$sshOpts = @('-i', $KeyPath, '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
    '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=20')
$remoteScript.Replace("`r`n", "`n") | ssh @sshOpts "ubuntu@$StaticIp" 'bash -s'
if ($LASTEXITCODE -ne 0) { throw "the flip to $To failed; the VM's .env was saved as deploy/.env.before-fallback" }
if ($HealthUrl) {
    $health = Invoke-RestMethod -Uri $HealthUrl -TimeoutSec 20
    Write-Host "public health says backend: $($health.backend)"
}
Write-Host "RB_OPS_BACKEND is now $To."

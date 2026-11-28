# Deploy the committed HEAD to the Lightsail primary over SSH. Run from the worktree root.
# The private key must stay outside the repository: pass it with -KeyPath. No AWS credential
# is copied to the VM; the profile is used only to look up the static IP.
param(
    [Parameter(Mandatory = $true)][string]$KeyPath,
    [string]$StaticIp = ''
)
$ErrorActionPreference = 'Stop'
$env:AWS_PAGER = ''
if (-not $StaticIp) {
    $StaticIp = ($null | aws lightsail get-static-ip --static-ip-name rippleback-primary-ip `
        --profile rippleback --region ap-south-1 --cli-read-timeout 30 `
        --query 'staticIp.ipAddress' --output text).Trim()
}
$archive = Join-Path $env:TEMP 'rippleback-src.tar.gz'
git archive --format=tar.gz -o $archive HEAD
if ($LASTEXITCODE -ne 0) { throw 'git archive failed' }
$sshOpts = @('-i', $KeyPath, '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
    '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=20')
$remote = "ubuntu@$StaticIp"
scp @sshOpts $archive "${remote}:/tmp/rippleback-src.tar.gz"
if ($LASTEXITCODE -ne 0) { throw 'scp archive failed' }
scp @sshOpts 'deploy/prod/aws/install-vm.sh' "${remote}:/tmp/rippleback-install-vm.sh"
if ($LASTEXITCODE -ne 0) { throw 'scp installer failed' }
ssh @sshOpts $remote 'sudo bash /tmp/rippleback-install-vm.sh && rm -f /tmp/rippleback-install-vm.sh'
if ($LASTEXITCODE -ne 0) { throw 'install failed' }
Remove-Item $archive

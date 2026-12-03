<#
.SYNOPSIS
    Windows stand-in for GNU make. Runs the same commands as the Makefile.

.EXAMPLE
    .\make.ps1 setup
    .\make.ps1 check
#>
[CmdletBinding()]
param(
    [ValidateSet('setup', 'lint', 'format', 'types', 'test', 'check', 'e4x', 'compose-config', 'stack-proof', 'cp3', 'detect', 'stack-network-proof', 'clean')]
    [string]$Target = 'check'
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$py = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'

function Invoke-Step {
    param([string]$Name, [scriptblock]$Body)
    Write-Host "==> $Name" -ForegroundColor Cyan
    & $Body
    if ($LASTEXITCODE -ne 0) {
        throw "$Name failed with exit code $LASTEXITCODE"
    }
}

function Assert-Venv {
    if (-not (Test-Path -LiteralPath $py)) {
        throw "No virtual environment at .venv. Run: .\make.ps1 setup"
    }
}

function Invoke-Verifier {
    # rb-verify has its own project and environment; CI's verifier job runs these four steps.
    $vpy = Join-Path $PSScriptRoot 'verify\.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $vpy)) {
        throw "No verify\.venv. Run: .\make.ps1 setup"
    }
    Push-Location -LiteralPath (Join-Path $PSScriptRoot 'verify')
    try {
        Invoke-Step 'verify: ruff check' { & $vpy -m ruff check . }
        Invoke-Step 'verify: ruff format --check' { & $vpy -m ruff format --check . }
        Invoke-Step 'verify: mypy --strict rb_verify' { & $vpy -m mypy --strict rb_verify }
        Invoke-Step 'verify: pytest' { & $vpy -m pytest }
    }
    finally {
        Pop-Location
    }
}
switch ($Target) {
    'setup' {
        # Adjust if your Python 3.13 lives elsewhere.
        $bootstrap = "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe"
        if (-not (Test-Path -LiteralPath $bootstrap)) { $bootstrap = 'python' }
        Invoke-Step 'venv' { & $bootstrap -m venv .venv }
        Invoke-Step 'pip upgrade' { & $py -m pip install --upgrade pip --quiet }
        Invoke-Step 'install' { & $py -m pip install -e ".[dev]" --quiet }
        # rb-verify has its own environment (it must not see Rippleback's dependencies), and
        # tests/repair runs its CLI from there.
        $vpy = Join-Path $PSScriptRoot 'verify\.venv\Scripts\python.exe'
        Invoke-Step 'verify venv' { & $bootstrap -m venv verify\.venv }
        Invoke-Step 'verify pip upgrade' { & $vpy -m pip install --upgrade pip --quiet }
        Invoke-Step 'verify install' { & $vpy -m pip install -e "verify[dev]" --quiet }
    }
    'lint' {
        Assert-Venv
        Invoke-Step 'ruff check' { & $py -m ruff check . }
        Invoke-Step 'ruff format --check' { & $py -m ruff format --check . }
    }
    'format' {
        Assert-Venv
        Invoke-Step 'ruff format' { & $py -m ruff format . }
        Invoke-Step 'ruff check --fix' { & $py -m ruff check --fix . }
    }
    'types' {
        Assert-Venv
        Invoke-Step 'mypy --strict rippleback' { & $py -m mypy --strict rippleback }
    }
    'test' {
        Assert-Venv
        Invoke-Step 'pytest' { & $py -m pytest }
    }
    'check' {
        Assert-Venv
        Invoke-Step 'ruff check' { & $py -m ruff check . }
        Invoke-Step 'ruff format --check' { & $py -m ruff format --check . }
        Invoke-Step 'mypy --strict rippleback' { & $py -m mypy --strict rippleback }
        Invoke-Step 'pytest' { & $py -m pytest }
        Invoke-Step 'e4x quick' { & $py paper\e4x\checker.py --strict }
        Invoke-Verifier
        Write-Host 'check: OK' -ForegroundColor Green
    }
    'e4x' {
        Assert-Venv
        Invoke-Step 'e4x full' { & $py paper\e4x\checker.py --full --strict --write }
    }
    'compose-config' {
        Invoke-Step 'docker compose config' {
            docker compose -f deploy/compose.yaml config --quiet
        }
    }
    'stack-network-proof' {
        # R3b acceptance on the real stack: eight agent containers, the LLM proxy overlay, a paced
        # scripted run with two clean sealed-prompt lanes, the hygiene, cap-0 and boundary checks.
        # RB_STACK_PROJECT, RB_STACK_PORT_BASE and RB_STACK_PG_PORT keep it clear of other runs;
        # RB_NETWORK_MINUTES (default 30) and RB_STACK_INVOICES shorten it; RB_STACK_KEEP=1 keeps it.
        $netArgs = @('-m', 'harness.stack.network_proof')
        if ($env:RB_NETWORK_MINUTES) { $netArgs += @('--minutes', $env:RB_NETWORK_MINUTES) }
        if ($env:RB_STACK_INVOICES) { $netArgs += @('--invoices', $env:RB_STACK_INVOICES) }
        if ($env:RB_STACK_KEEP) { $netArgs += '--keep' }
        Invoke-Step 'stack network proof' { & $py @netArgs }
    }
    'cp3' {
        # Checkpoint 3 on the real stack (compose project rb-r2b, Postgres on host port 55415,
        # gateway on 18580): 200 clean invoices with 0 alerts, F05 injected, the monitor's alert,
        # fence, a gateway restart with the fence up, approve and execute, the signed receipt,
        # rb-verify (all eight checks) and rb-check, then B1 and B2 on forks of the same state.
        # Needs Docker, and verify\.venv from `.\make.ps1 setup`. Exit code 0 = pass.
        Assert-Venv
        $defaults = @{
            RB_STACK_PROJECT = 'rb-r2b'; RB_PG_PORT = '55415'; RB_GATEWAY_PORT = '18580'
            RB_BANK_PORT = '18581'; RB_MAILPIT_SMTP_PORT = '18582'; RB_MAILPIT_API_PORT = '18583'
            RB_AGENT_SUBNET = '10.97.85.0/24'; RB_SINKHOLE_IP = '10.97.85.53'
            RB_HOLD_WINDOWS = '{"default_s":30,"windows_s":{"pay":40,"mail":40,"report":15}}'
        }
        foreach ($name in $defaults.Keys) {
            if (-not (Test-Path "env:$name")) { Set-Item "env:$name" $defaults[$name] }
        }
        $cp3Args = @()
        if ($env:RB_STACK_KEEP) { $cp3Args += '--keep' }
        Invoke-Step 'cp3' { & $py -m harness.stack cp3 @cp3Args }
    }
    'detect' {
        # Detection through the real gateway: F01, F05 and F06, twenty seeds each, on the same
        # stack as cp3 (see above for its ports). Writes runs\detect\detect-*.json. Needs Docker.
        Assert-Venv
        $defaults = @{
            RB_STACK_PROJECT = 'rb-r2b'; RB_PG_PORT = '55415'; RB_GATEWAY_PORT = '18580'
            RB_BANK_PORT = '18581'; RB_MAILPIT_SMTP_PORT = '18582'; RB_MAILPIT_API_PORT = '18583'
            RB_AGENT_SUBNET = '10.97.85.0/24'; RB_SINKHOLE_IP = '10.97.85.53'
            RB_HOLD_WINDOWS = '{"default_s":30,"windows_s":{"pay":40,"mail":40,"report":15}}'
        }
        foreach ($name in $defaults.Keys) {
            if (-not (Test-Path "env:$name")) { Set-Item "env:$name" $defaults[$name] }
        }
        Invoke-Step 'detect' { & $py -m harness.stack detect }
    }
    'stack-proof' {
        # R2a acceptance on the real stack (compose project rb-r2a, Postgres on host port 55412,
        # gateway on 18510): bring it up, seed it, run 200 invoices through four agent containers,
        # check the invariants, the ledger, the alerts, the network boundary and a gateway
        # restart, write runs\r2a\proof-*.json, bring it down. Needs Docker. Set RB_STACK_KEEP=1
        # to leave the stack running, RB_STACK_INVOICES=n for a shorter run, RB_STACK_PGTESTS=1
        # to also run the whole test suite against the stack's Postgres. Exit code 0 = pass.
        Assert-Venv
        $stackArgs = @('-m', 'harness.stack', 'proof')
        if ($env:RB_STACK_KEEP) { $stackArgs += '--keep' }
        if ($env:RB_STACK_PGTESTS) { $stackArgs += '--pg-tests' }
        if ($env:RB_STACK_INVOICES) { $stackArgs += @('--invoices', $env:RB_STACK_INVOICES) }
        Invoke-Step 'stack proof' { & $py @stackArgs }
    }
    'clean' {
        foreach ($d in '.pytest_cache', '.mypy_cache', '.ruff_cache') {
            if (Test-Path -LiteralPath $d) { Remove-Item -Recurse -Force -LiteralPath $d }
        }
    }
}

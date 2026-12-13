<#
.SYNOPSIS
  Dev launcher for the wall display on Windows.
.EXAMPLE
  .\dev.ps1                        # run the app and open the browser (auto re-renders on edits)
  .\dev.ps1 -Fresh                 # clear output/ first, then run
  .\dev.ps1 -Mode sample -Scenario busy
  .\dev.ps1 -Mode test             # ruff + pytest
  .\dev.ps1 -Mode check            # validate config
#>
[CmdletBinding()]
param(
    [ValidateSet('run', 'sample', 'test', 'check')]
    [string]$Mode = 'run',

    [ValidateSet('normal', 'busy', 'empty', 'long-titles', 'stale', 'offline', 'night')]
    [string]$Scenario = 'normal',

    [switch]$Fresh,
    [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

# Windows defaults to cp1252; force UTF-8 so emoji in config and output do not crash.
$env:PYTHONUTF8 = '1'
if (-not $env:PYTHONPATH -and (Test-Path 'src\dashboard')) {
    $env:PYTHONPATH = Join-Path $PSScriptRoot 'src'
}

$py = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) {
    Write-Host 'No .venv found. Create it with:' -ForegroundColor Yellow
    Write-Host '  py -3.11 -m venv .venv'
    Write-Host '  .venv\Scripts\Activate.ps1'
    Write-Host '  pip install -r requirements.txt -r requirements-dev.txt'
    exit 1
}

function Get-DashboardPort {
    $cfg = 'config\config.yaml'
    if (-not (Test-Path $cfg)) { return 8080 }
    $code = "import yaml;print(yaml.safe_load(open(r'$cfg',encoding='utf-8')).get('server',{}).get('port',8080))"
    $p = & $py -c $code 2>$null
    if ($LASTEXITCODE -eq 0 -and "$p" -match '^\d+$') { return [int]$p }
    return 8080
}

function Stop-StaleServer([int]$Port) {
    # Stop an old dashboard or http.server still holding the port (a common cause of "my changes don't show up").
    Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | ForEach-Object {
        $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$($_.OwningProcess)" -ErrorAction SilentlyContinue
        if ($proc -and $proc.CommandLine -match 'dashboard|http\.server') {
            Write-Host "Stopping stale process $($proc.ProcessId) on port $Port" -ForegroundColor Yellow
            Stop-Process -Id $proc.ProcessId -Force
            Start-Sleep -Milliseconds 500
        }
        elseif ($proc) {
            Write-Host "Port $Port is used by another program (PID $($proc.ProcessId)). Change server.port in config." -ForegroundColor Red
            exit 1
        }
    }
}

$port = Get-DashboardPort
$url = "http://localhost:$port"

function Open-BrowserSoon {
    if ($NoBrowser) { return }
    Start-Job -ScriptBlock { param($u) Start-Sleep -Seconds 3; Start-Process $u } -ArgumentList $url | Out-Null
}

try {
    switch ($Mode) {
        'check' {
            & $py -m dashboard --check-config
            exit $LASTEXITCODE
        }
        'test' {
            & $py -m ruff check .
            $lint = $LASTEXITCODE
            & $py -m pytest -q
            $tests = $LASTEXITCODE
            exit ([int]($lint -ne 0 -or $tests -ne 0))
        }
        'sample' {
            Stop-StaleServer $port
            & $py -m dashboard render --sample --scenario $Scenario
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
            Write-Host "Serving output/ ($Scenario) at $url  (Ctrl+C to stop)" -ForegroundColor Green
            Open-BrowserSoon
            & $py -m http.server $port --directory output
        }
        'run' {
            Stop-StaleServer $port
            if ($Fresh -and (Test-Path 'output')) {
                Remove-Item 'output' -Recurse -Force
                Write-Host 'Cleared output/'
            }
            # --dev re-renders automatically when templates/ or static/ files change.
            Write-Host "Starting dashboard at $url  (Ctrl+C to stop)" -ForegroundColor Green
            Open-BrowserSoon
            & $py -m dashboard run --dev
        }
    }
}
finally {
    Get-Job -ErrorAction SilentlyContinue | Remove-Job -Force -ErrorAction SilentlyContinue
}

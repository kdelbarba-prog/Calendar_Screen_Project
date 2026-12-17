<#
.SYNOPSIS
  Open the calendar admin page from Windows: starts a timed admin session on the Pi,
  sets up the SSH tunnel and opens your default browser.

.EXAMPLE
  .\deploy\connect-admin.ps1 -PiHost pi@192.168.1.50

.NOTES
  Close this window (or press Ctrl+C) to stop; the session also ends on its own after
  -Minutes. Set the CALENDAR_PI_HOST environment variable to avoid typing -PiHost.
  If double-clicking is blocked by PowerShell's execution policy, run it with:
    powershell -ExecutionPolicy Bypass -File deploy\connect-admin.ps1 -PiHost pi@192.168.1.50
#>
param(
  [string]$PiHost = $env:CALENDAR_PI_HOST,
  [int]$Minutes = 30,
  [int]$Port = 8081,
  [string]$AppDir = "/opt/calendar-screen",
  [string]$RunAs = "wallcalendar"
)

$ErrorActionPreference = "Stop"
if (-not $PiHost) { throw "Give the Pi's SSH address with -PiHost (for example pi@192.168.1.50)." }
if (-not (Get-Command ssh -ErrorAction SilentlyContinue)) { throw "The 'ssh' command was not found. Turn on the Windows 'OpenSSH Client' feature." }

# Files must be written by the account that runs the dashboard.
$sudo = if ($PiHost -like "$RunAs@*") { "" } else { "sudo -n -u $RunAs " }
$remote = "cd '$AppDir' && $($sudo).venv/bin/python -m dashboard admin --minutes $Minutes --port $Port --exit-on-stdin-eof"

$info = New-Object System.Diagnostics.ProcessStartInfo
$info.FileName = "ssh"
$info.Arguments = "-o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -L ${Port}:127.0.0.1:${Port} $PiHost `"$remote`""
$info.UseShellExecute = $false
$info.RedirectStandardOutput = $true
$process = [System.Diagnostics.Process]::Start($info)
try {
  while (-not $process.StandardOutput.EndOfStream) {
    $line = $process.StandardOutput.ReadLine()
    if ($line -match '^ADMIN_URL=(\S+)') {
      Write-Host "Opening the admin page in your browser. Close this window to stop."
      Start-Process $Matches[1]
    } else {
      Write-Host $line
    }
  }
} finally {
  if (-not $process.HasExited) { $process.Kill() }
}

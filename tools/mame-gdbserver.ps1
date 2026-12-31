# Start MAME with gdbstub for "Start Debugging" in the IDE (Windows version of mame-gdbserver.sh).
#
# cortex-debug starts cmd.exe in place of OpenOCD (debug.server in platform.txt)
# with the arguments for OpenOCD:
#   -c "gdb_port <port>" -c "tcl_port ..." -c "telnet_port ..."
#   -s "x <folder of this file> /d /v:on /c set Z80CORE_SERVER=!CMDCMDLINE!&powershell.exe ...&rem x"
#   -f <file of cortex-debug> -f <.COM file> -f --mame=... -f --rom-dir=... -f --python=...
#   -f --default-mame=... -f --default-python=...
# cmd.exe ignores the arguments before its options (/d /v:on /c) and executes the rest:
# "set" keeps the whole command line in Z80CORE_SERVER ("!" is expanded after the line is split
# into commands, so "&" in the paths does no harm), powershell.exe takes the folder from it and
# runs this file through "iex", and "rem" turns the other arguments into a comment.
# (powershell.exe in place of cmd.exe shows an error every time, because it takes "gdb_port" as
# the name of a command.)
#
# This file takes the port, the .COM file and the options of run-cpm.ps1 from the command line
# and starts run-cpm.ps1 through mame-gdbserver.py. See mame-gdbserver.py for what happens
# when debugging is started more than once, and for the end of MAME.
#
# Note: this file must contain ASCII characters only (see sdcc.ps1).
# Note: this file runs through iex, so $PSScriptRoot is empty. The folder of this file
# is in $Matches[1].

$tools = $Matches[1]
$line = $env:Z80CORE_SERVER
$env:Z80CORE_SERVER = $null
$port = ''
$com = ''
$opts = @()
$python = @()
$defaultPython = ''
if ($line -match ' -c "gdb_port (\d+)" ') { $port = $Matches[1] }
# An argument with spaces is in quotes, and "\" before the last quote is doubled
$rest = $line.Substring($line.IndexOf('&rem x"') + 7)
foreach ($m in [regex]::Matches($rest, ' -f (?:"([^"]*)"|(\S+))')) {
    $a = $m.Groups[2].Value
    if ($m.Groups[1].Success) { $a = $m.Groups[1].Value -replace '(\\+)\1$', '$1' }
    if ($a -like '*.com') { $com = $a }
    elseif ($a.StartsWith('--mame=') -or $a.StartsWith('--rom-dir=') -or $a.StartsWith('--python=') -or
        $a.StartsWith('--default-mame=') -or $a.StartsWith('--default-python=')) { $opts += $a }
    if ($a -like '--python=?*') { $python = @($a.Substring(9)) }
    if ($a.StartsWith('--default-python=')) { $defaultPython = $a.Substring(17) }
}
if (-not $port -or -not $com -or -not $tools) {
    [Console]::Error.WriteLine("mame-gdbserver: the port, the .COM file or the folder of this file is not in the arguments")
    exit 1
}

# Windows without Python has a python.exe that only shows how to install it from Microsoft Store and fails
function Test-Python {
    $found = Get-Command python -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $found) { return $false }
    $psi = New-Object System.Diagnostics.ProcessStartInfo -ArgumentList $found.Path, '--version'
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    try { $p = [System.Diagnostics.Process]::Start($psi) } catch { return $false }
    $p.WaitForExit()
    return $p.ExitCode -eq 0
}

# The same order as run-cpm.ps1
if (-not $python) {
    if ($env:Z80CORE_PYTHON) { $python = @($env:Z80CORE_PYTHON) }
    elseif ($defaultPython) { $python = @($defaultPython) }
    elseif (Test-Python) { $python = @('python') }
    else { $python = @('py', '-3') }
}

# run-cpm.ps1 runs in a new PowerShell process with -ExecutionPolicy Bypass, like run-cpm.bat.
# The new processes share the output of this process.
# If cortex-debug kills cmd.exe, mame-gdbserver.py notices it (--parent) and ends MAME.
# Quote only what needs it: py.exe does not take "-3" in quotes as its option, and passes it to Python.
function Quote([string]$s) {
    if ($s -and $s -notmatch '\s') { return $s }
    '"' + ($s -replace '(\\+)$', '$1$1') + '"'
}
$list = $python + @((Join-Path $tools 'mame-gdbserver.py'), "--parent=$PID", $port, $com,
    (Get-Process -Id $PID).Path, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $tools 'run-cpm.ps1')) +
    $opts + @($com)
$env:PYTHONIOENCODING = 'utf-8'  # cortex-debug reads the messages in UTF-8
$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = $list[0]
$psi.UseShellExecute = $false
$psi.Arguments = ($list[1..($list.Length - 1)] | ForEach-Object { Quote $_ }) -join ' '
try {
    $p = [System.Diagnostics.Process]::Start($psi)
} catch {
    [Console]::Error.WriteLine("mame-gdbserver: Python 3 not found (install Python 3 and add it to PATH, or set tools.mame.python in platform.local.txt or the environment variable Z80CORE_PYTHON)")
    exit 1
}
$p.WaitForExit()
exit $p.ExitCode

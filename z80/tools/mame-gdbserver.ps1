# Start MAME with gdbstub for "Start Debugging" in the IDE (Windows version of mame-gdbserver.sh).
#
# cortex-debug starts powershell.exe in place of OpenOCD (debug.server in platform.txt)
# with the arguments for OpenOCD:
#   -c "gdb_port <port>" -c "tcl_port ..." -c "telnet_port ..."
#   -s "x;iex(gc -raw '<this file>');#"
#   -f <file of cortex-debug> -f <.COM file> -f --mame=... -f --rom-dir=... -f --python=...
#   -f --default-mame=... -f --default-python=...
# PowerShell joins all the arguments after the first -c into one command. In that command,
# "gdb_port ..." fails (command not found) and the execution goes on, "iex" runs this file,
# and "#" turns the rest into a comment.
#
# This file takes the port, the .COM file and the options of run-cpm.ps1 from the arguments
# and starts run-cpm.ps1 through mame-gdbserver.py. See mame-gdbserver.py for what happens
# when debugging is started more than once, and for the end of MAME.
#
# Note: this file must contain ASCII characters only (see sdcc.ps1).
# Note: this file runs through iex, so $PSScriptRoot is empty. The folder of this file
# is taken from the arguments.

$all = [Environment]::GetCommandLineArgs()
$port = ''
$com = ''
$tools = ''
$opts = @()
$python = @()
$defaultPython = ''
for ($i = 0; $i -lt $all.Length; $i++) {
    $a = $all[$i]
    if ($a -match '^gdb_port (\d+)$') { $port = $Matches[1] }
    if ($a -match "iex\(gc -raw '([^']*)'\)") { $tools = Split-Path -Parent $Matches[1] }
    if ($i -gt 0 -and $all[$i - 1] -eq '-f') {
        if ($a -like '*.com') { $com = $a }
        elseif ($a.StartsWith('--mame=') -or $a.StartsWith('--rom-dir=') -or $a.StartsWith('--python=') -or
            $a.StartsWith('--default-mame=') -or $a.StartsWith('--default-python=')) { $opts += $a }
        if ($a -like '--python=?*') { $python = @($a.Substring(9)) }
        if ($a.StartsWith('--default-python=')) { $defaultPython = $a.Substring(17) }
    }
}
if (-not $port -or -not $com -or -not $tools) {
    [Console]::Error.WriteLine("mame-gdbserver: the port, the .COM file or the folder of this file is not in the arguments")
    exit 1
}

# The same order as run-cpm.ps1
if (-not $python) {
    if ($env:Z80CORE_PYTHON) { $python = @($env:Z80CORE_PYTHON) }
    elseif ($defaultPython) { $python = @($defaultPython) }
    elseif (Get-Command python -ErrorAction SilentlyContinue) { $python = @('python') }
    else { $python = @('py', '-3') }
}

# run-cpm.ps1 runs in a new PowerShell process with -ExecutionPolicy Bypass, like run-cpm.bat.
# The new processes share the output of this process.
# If cortex-debug kills this process, mame-gdbserver.py notices it (--parent) and ends MAME.
function Quote([string]$s) { '"' + ($s -replace '(\\+)$', '$1$1') + '"' }
$list = $python + @((Join-Path $tools 'mame-gdbserver.py'), "--parent=$PID", $port, $com,
    (Get-Process -Id $PID).Path, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $tools 'run-cpm.ps1')) +
    $opts + @($com)
$env:PYTHONIOENCODING = 'utf-8'  # cortex-debug reads the messages in UTF-8
$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = $list[0]
$psi.UseShellExecute = $false
$psi.Arguments = ($list[1..($list.Length - 1)] | ForEach-Object { Quote $_ }) -join ' '
$p = [System.Diagnostics.Process]::Start($psi)
$p.WaitForExit()
exit $p.ExitCode

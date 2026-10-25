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
# and starts run-cpm.ps1 with gdbstub. The GDB makes MAME exit when it disconnects.
#
# Note: this file must contain ASCII characters only (see sdcc.ps1).
# Note: this file runs through iex, so $PSScriptRoot is empty. The folder of this file
# is taken from the arguments.

$all = [Environment]::GetCommandLineArgs()
$port = ''
$com = ''
$tools = ''
$opts = @()
for ($i = 0; $i -lt $all.Length; $i++) {
    $a = $all[$i]
    if ($a -match '^gdb_port (\d+)$') { $port = $Matches[1] }
    if ($a -match "iex\(gc -raw '([^']*)'\)") { $tools = Split-Path -Parent $Matches[1] }
    if ($i -gt 0 -and $all[$i - 1] -eq '-f') {
        if ($a -like '*.com') { $com = $a }
        elseif ($a.StartsWith('--mame=') -or $a.StartsWith('--rom-dir=') -or $a.StartsWith('--python=') -or
            $a.StartsWith('--default-mame=') -or $a.StartsWith('--default-python=')) { $opts += $a }
    }
}
if (-not $port -or -not $com -or -not $tools) {
    [Console]::Error.WriteLine("mame-gdbserver: the port, the .COM file or the folder of this file is not in the arguments")
    exit 1
}

# run-cpm.ps1 runs in a new PowerShell process with -ExecutionPolicy Bypass, like run-cpm.bat.
# It is started without waiting, and shares the output of this process (MAME too).
function Quote([string]$s) { '"' + ($s -replace '(\\+)$', '$1$1') + '"' }
$list = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $tools 'run-cpm.ps1')) +
    $opts + @($com, '-debug', '-debugger', 'gdbstub', '-debugger_port', $port)
$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = (Get-Process -Id $PID).Path
$psi.UseShellExecute = $false
$psi.Arguments = ($list | ForEach-Object { Quote $_ }) -join ' '
$p = [System.Diagnostics.Process]::Start($psi)

# Tell cortex-debug that MAME has been started (overrideGDBServerStartedRegex in platform.txt).
# cortex-debug gives up if this does not appear within 10 seconds, and MAME may take longer
# than that to start waiting for the GDB (for example, the first start after copying the Core),
# so this is printed without waiting for MAME. Until MAME is ready, the GDB retries connecting
# (set tcp connect-timeout in the .gdb file).
[Console]::Out.WriteLine("mame-gdbserver: started on port $port")
[Console]::Out.Flush()
$p.WaitForExit()
exit $p.ExitCode

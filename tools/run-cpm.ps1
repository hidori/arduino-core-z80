# Run a .COM file on MAME's RC2014 Pro (the official RC2014 CP/M 2.2).
# Windows version of run-cpm.sh. Called from run-cpm.bat.
#
# Creates a CF card image that contains the .COM file, and starts MAME
# with a serial terminal. MAME's autoboot input (-autoboot_command) types CPM at
# the prompt (*) of the ROM monitor to boot CP/M, and runs the .COM file on the
# CF card (drive A:).
#
# Usage:
#   run-cpm.bat [--mame=<command>] [--rom-dir=<ROM folder>] [--python=<command>]
#               [--default-mame=<command>] [--default-python=<command>]
#               <.COM file> [MAME options...]
#
# --mame= etc. with an empty value are ignored (passed from tools.mame.* in platform.txt).
# --default-mame= and --default-python= are the tools installed with the Core by Boards Manager.
# They are used when neither --mame= / --python= nor the environment variables are set.
#
# Example (with the MAME debugger):
#   run-cpm.bat HelloWorld.ino.com -debug
#
# Also called by "Upload" in Arduino IDE / CLI (tools.mame in platform.txt).
#
# The file name on CP/M is the first 8 characters of the file name
# (without extension and "_") in upper case. Example: HelloWorld.ino.com -> HELLOWOR.COM
# It is run with "A:", so that a name of a built-in command of the CCP (DIR, TYPE, ...) works.
#
# Requires: MAME, Python 3
#
# Environment variables (specific to Z80 Core; the options take precedence):
#   Z80CORE_MAME     MAME command (default: --default-mame=, or mame in PATH)
#   Z80CORE_ROM_DIR  MAME ROM folder (default: see fetch-rc2014.ps1).
#                    The ROM and the CP/M system track are in rc2014pro\ in it.
#                    If they are missing, they are downloaded by fetch-rc2014.ps1.
#   Z80CORE_PYTHON   Python 3 command (default: --default-python=, python in PATH, or py -3)
#
# Work files (the disk image) are created in run-cpm\ next to the .COM file.
#
# Note: this file must contain ASCII characters only (see tools/sdcc.ps1).
# Arguments are read from the process command line for the same reason as sdcc.ps1.

$ErrorActionPreference = 'Stop'

# Arduino IDE / CLI read the messages in UTF-8, but PowerShell writes them in the code page of the
# console, so set the encoding, and write the messages that have the path of a folder to [Console].
$utf8 = New-Object Text.UTF8Encoding($false)
if ([Console]::IsOutputRedirected) {
    [Console]::SetOut((New-Object IO.StreamWriter([Console]::OpenStandardOutput(), $utf8) -Property @{ AutoFlush = $true }))
}
if ([Console]::IsErrorRedirected) {
    [Console]::SetError((New-Object IO.StreamWriter([Console]::OpenStandardError(), $utf8) -Property @{ AutoFlush = $true }))
}

function Fail([string]$msg) {
    [Console]::Error.WriteLine("run-cpm: $msg")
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

$all = [Environment]::GetCommandLineArgs()
$self = [IO.Path]::GetFileName($PSCommandPath)
$start = -1
for ($i = 0; $i -lt $all.Length; $i++) {
    if ([IO.Path]::GetFileName($all[$i]) -ieq $self) { $start = $i + 1; break }
}
if ($start -lt 0 -or $start -ge $all.Length) {
    Fail "usage: run-cpm.bat <.COM file> [MAME options...]"
}
$argv = @($all[$start..($all.Length - 1)])
$optMame = ''
$optRomDir = ''
$optPython = ''
$defaultMame = ''
$defaultPython = ''
while ($argv.Length -gt 0) {
    $a = $argv[0]
    if ($a.StartsWith('--mame=')) { $optMame = $a.Substring(7) }
    elseif ($a.StartsWith('--rom-dir=')) { $optRomDir = $a.Substring(10) }
    elseif ($a.StartsWith('--python=')) { $optPython = $a.Substring(9) }
    elseif ($a.StartsWith('--default-mame=')) { $defaultMame = $a.Substring(15) }
    elseif ($a.StartsWith('--default-python=')) { $defaultPython = $a.Substring(17) }
    else { break }
    if ($argv.Length -gt 1) { $argv = @($argv[1..($argv.Length - 1)]) } else { $argv = @() }
}
if ($argv.Length -lt 1) { Fail "usage: run-cpm.bat [--mame=...] [--rom-dir=...] [--python=...] <.COM file> [MAME options...]" }
$com = $argv[0]
$extra = @()
if ($argv.Length -gt 1) { $extra = @($argv[1..($argv.Length - 1)]) }
if (-not (Test-Path -LiteralPath $com -PathType Leaf)) { Fail "file not found: $com" }


$mame = $optMame
if (-not $mame) { $mame = $env:Z80CORE_MAME }
if (-not $mame) { $mame = $defaultMame }
if (-not $mame) { $mame = 'mame' }

$python = @()
if ($optPython) {
    $python = @($optPython)
} elseif ($env:Z80CORE_PYTHON) {
    $python = @($env:Z80CORE_PYTHON)
} elseif ($defaultPython) {
    $python = @($defaultPython)
} elseif (Test-Python) {
    $python = @('python')
} elseif (Get-Command py -ErrorAction SilentlyContinue) {
    $python = @('py', '-3')
} else {
    Fail "Python 3 not found (install Python 3 and add it to PATH, or set tools.mame.python in platform.local.txt or the environment variable Z80CORE_PYTHON)"
}

if ($optRomDir) {
    $romdir = $optRomDir
    $romdirFrom = '--rom-dir / tools.mame.rom_dir'
} elseif ($env:Z80CORE_ROM_DIR) {
    $romdir = $env:Z80CORE_ROM_DIR
    $romdirFrom = 'environment variable Z80CORE_ROM_DIR'
} else {
    $romdir = & (Join-Path $PSScriptRoot 'fetch-rc2014.ps1') -PrintDir
    $romdirFrom = 'default'
}

# Put the ROM in the default MAME layout. MAME looks for the ROM of rc2014pro in
# <ROM directory>\{rc2014pro,rc2014}\ and the .zip files of the same names
# (files placed directly in the ROM directory are not found).
# The CP/M system track (cpm22-systrack.bin) is in rc2014pro\ with the ROM.
# If the ROM or the system track is missing, download them to the ROM folder with fetch-rc2014.ps1.
$romset = Join-Path $romdir 'rc2014pro'
$systrack = Join-Path $romset 'cpm22-systrack.bin'
$hasRom = (Test-Path -LiteralPath (Join-Path $romset '24886009.bin') -PathType Leaf) -or
    (Test-Path -LiteralPath (Join-Path $romdir 'rc2014pro.zip') -PathType Leaf)
if (-not $hasRom -or -not (Test-Path -LiteralPath $systrack -PathType Leaf)) {
    [Console]::Out.WriteLine("Downloading the RC2014 ROM and the CP/M system track to the ROM folder ($romdirFrom): $romdir")
    & (Join-Path $PSScriptRoot 'fetch-rc2014.ps1') $romdir | ForEach-Object { [Console]::Out.WriteLine($_) }
    if ($LASTEXITCODE -ne 0) {
        Fail "failed to download to the ROM folder ($romdirFrom): $romdir (see the message above)"
    }
}

# The folder for the settings of MAME (such as the window position). Without this, MAME creates
# cfg\ in the current directory (that of the IDE, when it is started from the IDE).
$cfgdir = Join-Path (Join-Path ([Environment]::GetFolderPath('LocalApplicationData', 'DoNotVerify')) 'Z80Core') 'cfg'
New-Item -ItemType Directory -Force -Path $cfgdir | Out-Null

# File name on CP/M (8.3)
$base = [IO.Path]::GetFileName($com)
# The CCP of CP/M treats _ as a delimiter of the command name, so remove it.
$name = $base.Split('.')[0].Replace('_', '')
if ($name.Length -gt 8) { $name = $name.Substring(0, 8) }
$name = $name.ToUpperInvariant()
if (-not $name) { $name = 'SKETCH' }    # a name with only _

# The disk image of a running MAME cannot be deleted (for example, debugging is started while
# the MAME of "Upload" is open). In that case, use another folder.
$folder = Split-Path -Parent (Resolve-Path -LiteralPath $com)
for ($i = 1; ; $i++) {
    $work = Join-Path $folder $(if ($i -eq 1) { 'run-cpm' } else { "run-cpm-$i" })
    if (-not (Test-Path -LiteralPath $work)) { break }
    try { Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction Stop; break } catch { if ($i -ge 9) { throw } }
}
New-Item -ItemType Directory -Path $work | Out-Null
$target = Join-Path $work ($name + '.COM')
Copy-Item -LiteralPath $com -Destination $target
$img = Join-Path $work 'disk.hd'

# Create an image of drive A: of the CF card (MAME accepts images with the extension .hd).
$pyargs = @()
if ($python.Length -gt 1) { $pyargs = @($python[1..($python.Length - 1)]) }
$env:PYTHONIOENCODING = 'utf-8'  # Arduino IDE / CLI read the messages in UTF-8
try {
    & $python[0] @pyargs (Join-Path $PSScriptRoot 'mkdisk.py') "--system=$systrack" $img $target
} catch [System.Management.Automation.CommandNotFoundException] {
    Fail "Python 3 not found: $python (install Python 3 and add it to PATH, or set tools.mame.python in platform.local.txt or the environment variable Z80CORE_PYTHON)"
}
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Output "File on CP/M: A:$name.COM"
try {
    & $mame rc2014pro -rompath $romdir -cfg_directory $cfgdir -hard $img -bus:5:sio:rs232a terminal -skip_gameinfo -window -autoboot_delay 3 -autoboot_command ('CPM\nA:' + $name + '\n') @extra
} catch [System.Management.Automation.CommandNotFoundException] {
    Fail "MAME not found: $mame (install MAME and add it to PATH, or set tools.mame.mame in platform.local.txt or the environment variable Z80CORE_MAME)"
}
exit $LASTEXITCODE

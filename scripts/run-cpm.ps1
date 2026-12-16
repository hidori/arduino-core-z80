# Run a .COM file on MAME's RC2014 Zed Pro (CP/M 2.2 in RomWBW).
# Windows version of run-cpm.sh. Called from run-cpm.bat.
#
# Creates a CF card image that contains the .COM file, and starts MAME
# with a serial terminal. Press C at "Boot Selection?" to boot CP/M.
# The CF card is drive C:, so run the program as C:<name>.
#
# Usage:
#   scripts\run-cpm.bat <.COM file> [MAME options...]
#
# Example (with the MAME debugger):
#   scripts\run-cpm.bat HelloWorld.ino.com -debug
#
# The file name on CP/M is the first 8 characters of the file name
# (without extension) in upper case. Example: HelloWorld.ino.com -> HELLOWOR.COM
#
# Requires: MAME, Python 3
#
# Environment variables:
#   MAME          MAME command (default: mame in PATH)
#   PYTHON        Python 3 command (default: python in PATH, or py -3)
#   MAME_ROM_DIR  MAME ROM directory (default: .tools\roms, see fetch-romwbw.bat)
#
# Note: this file must contain ASCII characters only (see z80/tools/sdcc.ps1).
# Arguments are read from the process command line for the same reason as sdcc.ps1.

$ErrorActionPreference = 'Stop'

function Fail([string]$msg) {
    [Console]::Error.WriteLine("run-cpm: $msg")
    exit 1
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
$com = $argv[0]
$extra = @()
if ($argv.Length -gt 1) { $extra = @($argv[1..($argv.Length - 1)]) }
if (-not (Test-Path -LiteralPath $com -PathType Leaf)) { Fail "file not found: $com" }

$root = Split-Path -Parent $PSScriptRoot

$mame = $env:MAME
if (-not $mame) { $mame = 'mame' }

$python = @()
if ($env:PYTHON) {
    $python = @($env:PYTHON)
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $python = @('python')
} elseif (Get-Command py -ErrorAction SilentlyContinue) {
    $python = @('py', '-3')
} else {
    Fail "Python 3 not found (set PYTHON)"
}

$romdir = $env:MAME_ROM_DIR
if (-not $romdir) { $romdir = Join-Path $root '.tools\roms' }

# File name on CP/M (8.3)
$base = [IO.Path]::GetFileName($com)
$name = $base.Split('.')[0]
if ($name.Length -gt 8) { $name = $name.Substring(0, 8) }
$name = $name.ToUpperInvariant()

$work = Join-Path $root 'build\run-cpm'
if (Test-Path -LiteralPath $work) { Remove-Item -LiteralPath $work -Recurse -Force }
New-Item -ItemType Directory -Path $work | Out-Null
$target = Join-Path $work ($name + '.COM')
Copy-Item -LiteralPath $com -Destination $target
$img = Join-Path $work 'disk.img'

# Create an image of one RomWBW hard disk slice.
$pyargs = @()
if ($python.Length -gt 1) { $pyargs = @($python[1..($python.Length - 1)]) }
& $python[0] @pyargs (Join-Path $root 'scripts\mkdisk.py') $img $target
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Output "File on CP/M: C:$name.COM"
& $mame rc2014zedp -rompath $romdir -bus:5 cf -hard $img -bus:4:sio:rs232a terminal -skip_gameinfo @extra
exit $LASTEXITCODE

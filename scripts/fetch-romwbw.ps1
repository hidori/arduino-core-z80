# Download the RC2014 ROM from the official RomWBW release and put it in
# the MAME ROM directory. Windows version of fetch-romwbw.sh.
# Called from fetch-romwbw.bat.
#
# RomWBW (https://github.com/wwarthen/RomWBW) is licensed under AGPL-3.0.
# The ROM contains CP/M 2.2.
#
# Usage:
#   scripts\fetch-romwbw.bat [<ROM directory>]
#
# Creates <ROM directory>\rc2014zedp\rcz80_std_3_0_1.rom.
# The default <ROM directory> is .tools\roms in the repository (ignored by git),
# or MAME_ROM_DIR if it is set.
# The file name and SHA1 match the definition in MAME's rc2014 driver.
#
# Note: this file must contain ASCII characters only (see z80/tools/sdcc.ps1).

param([string]$RomDir)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$root = Split-Path -Parent $PSScriptRoot
if (-not $RomDir) { $RomDir = $env:MAME_ROM_DIR }
if (-not $RomDir) { $RomDir = Join-Path $root '.tools\roms' }

$version = '3.0.1'
$url = "https://github.com/wwarthen/RomWBW/releases/download/v$version/RomWBW-v$version-Package.zip"
$sha1 = '5c642cb3113bc0a51562dc92c8b46bde414adb6c'

$destDir = Join-Path $RomDir 'rc2014zedp'
$dest = Join-Path $destDir 'rcz80_std_3_0_1.rom'

function Get-Sha1([string]$path) {
    return (Get-FileHash -LiteralPath $path -Algorithm SHA1).Hash.ToLowerInvariant()
}

if ((Test-Path -LiteralPath $dest) -and ((Get-Sha1 $dest) -eq $sha1)) {
    Write-Output "RomWBW ROM already exists: $dest"
    exit 0
}

$tmp = Join-Path ([IO.Path]::GetTempPath()) ([IO.Path]::GetRandomFileName())
New-Item -ItemType Directory -Path $tmp | Out-Null
try {
    Write-Output "download: $url"
    $zip = Join-Path $tmp 'romwbw.zip'
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing

    $x = Join-Path $tmp 'x'
    Expand-Archive -LiteralPath $zip -DestinationPath $x
    # Search by file name (expected location: Binary\RCZ80_std.rom).
    $rom = Get-ChildItem -LiteralPath $x -Recurse -File -Filter 'RCZ80_std.rom' | Select-Object -First 1
    if (-not $rom) { throw "RCZ80_std.rom not found in the package" }
    if ((Get-Sha1 $rom.FullName) -ne $sha1) { throw "SHA1 mismatch: RCZ80_std.rom" }

    New-Item -ItemType Directory -Path $destDir -Force | Out-Null
    Copy-Item -LiteralPath $rom.FullName -Destination $dest -Force
    Write-Output "RomWBW ROM installed: $dest"
} catch {
    [Console]::Error.WriteLine("error: $_")
    exit 1
} finally {
    Remove-Item -LiteralPath $tmp -Recurse -Force
}

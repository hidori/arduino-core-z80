# Download the Z80 GDB (z80-unknown-elf-gdb) and put it in tools\gdb of the Core.
# Windows version of fetch-gdb.sh. Called from fetch-gdb.bat.
#
# "Start Debugging" in Arduino IDE uses tools\gdb\bin\z80-unknown-elf-gdb.exe
# of the Core (platform.txt).
# GDB is licensed under GPL-3.0. The GitHub Releases of this repository have
# the executables built by scripts/build-gdb.sh and their sources
# (made by .github/workflows/package.yml). The downloaded file is checked with
# SHA256SUMS of the release.
#
# Usage:
#   fetch-gdb.bat [<tools directory>]
#
# The default <tools directory> is the folder of this script (tools of the Core;
# the GDB goes to <tools>\gdb, which is ignored by git in the repository).
# sdcc.ps1 calls this script at build time (elf) when the GDB is missing.
#
# Note: this file must contain ASCII characters only (see z80/tools/sdcc.ps1).

param([string]$ToolsDir)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

if (-not $ToolsDir) { $ToolsDir = $PSScriptRoot }

$release = 'z80-gdb-18.1-2'
$asset = "$release-windows-x86_64.zip"
$base = "https://github.com/hidori/arduino-core-z80/releases/download/$release"
$url = "$base/$asset"

$dest = Join-Path $ToolsDir 'gdb'
$marker = Join-Path $dest 'release'
# Also check that the GDB for Windows exists (a GDB for another OS may have been copied here).
$exe = Join-Path $dest 'bin\z80-unknown-elf-gdb.exe'
if ((Test-Path -LiteralPath $marker) -and ((Get-Content -LiteralPath $marker -TotalCount 1) -eq $release) -and
    (Test-Path -LiteralPath $exe -PathType Leaf)) {
    Write-Output "GDB already exists: $dest"
    exit 0
}

$tmp = Join-Path ([IO.Path]::GetTempPath()) ([IO.Path]::GetRandomFileName())
New-Item -ItemType Directory -Path $tmp | Out-Null
try {
    Write-Output "download: $url"
    $zip = Join-Path $tmp $asset
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
    $sums = Join-Path $tmp 'SHA256SUMS'
    Invoke-WebRequest -Uri "$base/SHA256SUMS" -OutFile $sums -UseBasicParsing
    $sha256 = $null
    foreach ($line in Get-Content -LiteralPath $sums) {
        $f = $line -split '\s+'
        if ($f.Length -ge 2 -and $f[1] -eq $asset) { $sha256 = $f[0].ToLowerInvariant() }
    }
    # Not Get-FileHash and Expand-Archive: Windows PowerShell cannot find them when it is started from
    # PowerShell 7 (it inherits PSModulePath).
    $hasher = [Security.Cryptography.SHA256]::Create()
    $sum = [BitConverter]::ToString($hasher.ComputeHash([IO.File]::ReadAllBytes($zip))).Replace('-', '').ToLowerInvariant()
    if ((-not $sha256) -or ($sum -ne $sha256)) { throw "SHA256 does not match SHA256SUMS: $asset" }

    # The archive contains a single directory z80-gdb\ (the same layout as a Boards Manager tool).
    $x = Join-Path $tmp 'x'
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory($zip, $x)
    if (Test-Path -LiteralPath $dest) { Remove-Item -LiteralPath $dest -Recurse -Force }
    New-Item -ItemType Directory -Path $ToolsDir -Force | Out-Null
    Move-Item -LiteralPath (Join-Path $x 'z80-gdb') -Destination $dest
    Set-Content -LiteralPath $marker -Value $release
    Write-Output "GDB installed: $(Join-Path $dest 'bin\z80-unknown-elf-gdb.exe')"
} catch {
    [Console]::Error.WriteLine("error: $_")
    exit 1
} finally {
    Remove-Item -LiteralPath $tmp -Recurse -Force
}
exit 0

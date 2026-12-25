# Download the files to run CP/M 2.2 on MAME's rc2014pro (RC2014 Pro) from the
# official RC2014 repository (https://github.com/RC2014Z80/RC2014).
# Windows version of fetch-rc2014.sh. Called from fetch-rc2014.bat.
#
#   - ROM: ROMs/Factory/24886009.BIN (the factory ROM of the RC2014 Pro)
#   - CP/M 2.2 system track: the first track (16384 bytes; CP/M 2.2 and the CBIOS
#     by Grant Searle) of the CF image in CPM/SIO2/CPM Inc Transient Apps SIO2.img.zip
#
# Neither has a clear license (the CBIOS is for non-commercial use only), so they are
# not put in the repository.
#
# Usage:
#   fetch-rc2014.bat [<ROM directory>]
#   fetch-rc2014.bat -PrintDir     (only prints the default <ROM directory>)
#
# Creates <ROM directory>\rc2014pro\24886009.bin and cpm22-systrack.bin
# (the ROM is in the default MAME layout; its file name and SHA1 match the definition
# in MAME's rc2014 driver).
# The default <ROM directory> is Z80CORE_ROM_DIR if it is set, or
# %LOCALAPPDATA%\Z80Core\roms. It is outside the Core because Boards Manager deletes
# the folder of the Core when it updates the Core.
# run-cpm.ps1 and sdcc.ps1 call this script when the ROM is missing.
# The files are taken from a fixed commit of the official repository and checked by SHA1.
#
# Note: this file must contain ASCII characters only (see z80/tools/sdcc.ps1).

param([string]$RomDir, [switch]$PrintDir)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

if (-not $RomDir) { $RomDir = $env:Z80CORE_ROM_DIR }
if (-not $RomDir) {
    $data = [Environment]::GetFolderPath('LocalApplicationData', 'DoNotVerify')
    $RomDir = Join-Path (Join-Path $data 'Z80Core') 'roms'
}
if ($PrintDir) {
    Write-Output $RomDir
    exit 0
}

$commit = '6eea4589b1b88b1505a2f532d8e87abc9504bf35'
$base = "https://raw.githubusercontent.com/RC2014Z80/RC2014/$commit"
$romUrl = "$base/ROMs/Factory/24886009.BIN"
$romSha1 = 'e9ac663cb85de4e3e041bce444712c00f46b6eb2'
$imgUrl = "$base/CPM/SIO2/CPM%20Inc%20Transient%20Apps%20SIO2.img.zip"
$imgZipSha1 = '92802767275100cf7e5064112eee589f5ff76290'
$systrackSize = 16384
$systrackSha1 = 'cc3a05b39cf0abec6f390b06d3f5a41dcaf5f4a7'

$destDir = Join-Path $RomDir 'rc2014pro'
$rom = Join-Path $destDir '24886009.bin'
$systrack = Join-Path $destDir 'cpm22-systrack.bin'

function Test-Sha1([string]$path, [string]$sha1) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { return $false }
    # Not Get-FileHash: Windows PowerShell cannot find it when it is started from
    # PowerShell 7 (it inherits PSModulePath).
    $hash = [Security.Cryptography.SHA1]::Create().ComputeHash([IO.File]::ReadAllBytes($path))
    return [BitConverter]::ToString($hash).Replace('-', '').ToLowerInvariant() -eq $sha1
}

function Get-File([string]$url, [string]$file) {
    Write-Output "download: $url"
    # Try again when the server is busy (5xx), as "curl --retry 6" in fetch-rc2014.sh does.
    for ($i = 1; ; $i++) {
        try {
            Invoke-WebRequest -Uri $url -OutFile $file -UseBasicParsing
            return
        } catch {
            $response = $_.Exception.Response
            if ($i -gt 6 -or -not $response -or [int]$response.StatusCode -lt 500) { throw }
            Start-Sleep -Seconds ([Math]::Pow(2, $i - 1))
        }
    }
}

if ((Test-Sha1 $rom $romSha1) -and (Test-Sha1 $systrack $systrackSha1)) {
    Write-Output "The RC2014 ROM and the CP/M system track already exist: $destDir"
    exit 0
}

$tmp = Join-Path ([IO.Path]::GetTempPath()) ([IO.Path]::GetRandomFileName())
New-Item -ItemType Directory -Path $tmp | Out-Null
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    New-Item -ItemType Directory -Path $destDir -Force | Out-Null

    if (-not (Test-Sha1 $rom $romSha1)) {
        $t = Join-Path $tmp 'rom.bin'
        Get-File $romUrl $t
        if (-not (Test-Sha1 $t $romSha1)) { throw "SHA1 mismatch: 24886009.BIN" }
        Copy-Item -LiteralPath $t -Destination $rom -Force
        Write-Output "ROM installed: $rom"
    }

    if (-not (Test-Sha1 $systrack $systrackSha1)) {
        $zip = Join-Path $tmp 'img.zip'
        Get-File $imgUrl $zip
        if (-not (Test-Sha1 $zip $imgZipSha1)) { throw "SHA1 mismatch: CPM Inc Transient Apps SIO2.img.zip" }

        # Read only the system track at the start of the CF image (about 124 MB) without extracting it.
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $archive = [IO.Compression.ZipFile]::OpenRead($zip)
        try {
            $entry = $archive.Entries | Where-Object { $_.Name -like '*.img' } | Select-Object -First 1
            if (-not $entry) { throw "no .img file in the zip" }
            $stream = $entry.Open()
            try {
                $buf = New-Object byte[] $systrackSize
                $n = 0
                while ($n -lt $systrackSize) {
                    $r = $stream.Read($buf, $n, $systrackSize - $n)
                    if ($r -le 0) { break }
                    $n += $r
                }
                if ($n -ne $systrackSize) { throw "the CF image is too short" }
            } finally {
                $stream.Dispose()
            }
        } finally {
            $archive.Dispose()
        }
        $t = Join-Path $tmp 'systrack.bin'
        [IO.File]::WriteAllBytes($t, $buf)
        if (-not (Test-Sha1 $t $systrackSha1)) { throw "SHA1 mismatch: CP/M system track" }
        Copy-Item -LiteralPath $t -Destination $systrack -Force
        Write-Output "CP/M system track installed: $systrack"
    }
} catch {
    [Console]::Error.WriteLine("error: $_")
    exit 1
} finally {
    Remove-Item -LiteralPath $tmp -Recurse -Force
}
exit 0

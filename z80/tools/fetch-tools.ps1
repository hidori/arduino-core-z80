# Download the tools used by the Core from their distributors, as listed in tools.txt,
# and put them in deps\ next to this script (Windows version of fetch-tools.sh).
#
# Usage:
#   fetch-tools.bat [sdcc] [mame] [gdb] [python]
#
# Without arguments, it installs all of them. If they are already there, it does nothing.
#
#   deps\bin\sdcc.exe, sdar.exe, sdasz80.exe, makebin.exe     SDCC
#   deps\bin\mame.exe                                         MAME
#   deps\bin\z80-unknown-elf-gdb.exe (also objdump and nm)    GDB
#   deps\bin\python3.exe                                      Python 3
#
# The distributors are MSYS2 (packages of the ucrt64 environment) and MAME.
# MSYS2 does not have to be installed, and an installed one is not used.
# The packages are extracted with 7-Zip, which is downloaded to a temporary folder.
#
# Called from:
#   - the installation by Boards Manager (post_install.bat)
#   - sdcc.ps1, when the above failed. In the Core of the repository, only for the GDB
#     (SDCC, MAME and Python 3 are searched in PATH)
#
# Note: this file must contain ASCII characters only (see z80/tools/sdcc.ps1).

param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Tools)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$platform = 'windows-x86_64'
$dir = $PSScriptRoot
$deps = Join-Path $dir 'deps'
$known = @('sdcc', 'mame', 'gdb', 'python')

function Get-File([string]$package, [string]$sha256, [string]$url) {
    # Not Get-FileHash: Windows PowerShell cannot find it when it is started from PowerShell 7.
    $file = Join-Path $tmp ([IO.Path]::GetFileName(([Uri]$url).LocalPath))
    Write-Output "download: $package" | Out-Host
    for ($i = 1; ; $i++) {
        try {
            (New-Object Net.WebClient).DownloadFile($url, $file)
            break
        } catch {
            if ($i -ge 4) { throw "cannot download: $package ($url): $_" }
            Start-Sleep -Seconds 2
        }
    }
    $stream = [IO.File]::OpenRead($file)
    try {
        $hash = [Security.Cryptography.SHA256]::Create().ComputeHash($stream)
    } finally {
        $stream.Dispose()
    }
    if ([BitConverter]::ToString($hash).Replace('-', '') -ne $sha256) {
        throw "SHA256 does not match: $package ($url)"
    }
    return $file
}

function Expand-File([string]$file, [string]$dest, [string[]]$options) {
    & $sevenZip x -y "-o$dest" $file @options | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "cannot extract: $file" }
}

# The programs of MSYS2 handle the names of files in the ANSI code page, so they cannot open a file if its
# path has a character that is not in the code page (such as a Japanese user name on English Windows).
# activeCodePage in the manifest makes the code page of the program UTF-8 (Windows 10 version 1903 or later).
# The new manifest is written over the old one, which is longer, so the rest of the file does not change.
$manifest = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
    '<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">' +
    '<trustInfo xmlns="urn:schemas-microsoft-com:asm.v3"><security><requestedPrivileges>' +
    '<requestedExecutionLevel level="asInvoker"/></requestedPrivileges></security></trustInfo>' +
    '<compatibility xmlns="urn:schemas-microsoft-com:compatibility.v1"><application>' +
    '<supportedOS Id="{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}"/></application></compatibility>' +
    '<application xmlns="urn:schemas-microsoft-com:asm.v3"><windowsSettings>' +
    '<activeCodePage xmlns="http://schemas.microsoft.com/SMI/2019/WindowsSettings">UTF-8</activeCodePage>' +
    '</windowsSettings></application></assembly>'

function Set-Utf8([string]$exe) {
    $latin1 = [Text.Encoding]::GetEncoding(28591)
    $data = [IO.File]::ReadAllBytes($exe)
    $text = $latin1.GetString($data)
    # GDB has other XML before the manifest, so search from the end.
    $end = $text.LastIndexOf('</assembly>', [StringComparison]::Ordinal)
    $start = -1
    if ($end -ge 0) { $start = $text.LastIndexOf('<?xml ', $end, [StringComparison]::Ordinal) }
    $size = $end + '</assembly>'.Length - $start
    if ($start -lt 0 -or $size -gt 4096 -or $size -lt $manifest.Length) { throw "no manifest to change: $exe" }
    $latin1.GetBytes($manifest.PadRight($size)).CopyTo($data, $start)
    [IO.File]::WriteAllBytes($exe, $data)
}

if (-not $Tools) { $Tools = $known }
foreach ($tool in $Tools) {
    if ($known -notcontains $tool) {
        [Console]::Error.WriteLine("error: unknown tool: $tool")
        exit 1
    }
}

# The packages needed. deps\ is made again as a whole, with the tools already there.
$toolsFile = Join-Path $deps 'tools'
$packagesFile = Join-Path $deps 'packages'
$installed = @()
if (Test-Path -LiteralPath $toolsFile) { $installed = @([IO.File]::ReadAllLines($toolsFile)) }
$Tools = @(@($installed) + @($Tools) | Sort-Object -Unique)
$rows = @()
$extractors = @{}
foreach ($line in [IO.File]::ReadAllLines((Join-Path $dir 'tools.txt'))) {
    $row = $line.Split(' ')
    if ($row[0] -ne $platform) { continue }
    if ($row[1] -eq '7zip') { $extractors[$row[2].Split('/')[0]] = $row; continue }
    if (@($row[1].Split(',') | Where-Object { $Tools -contains $_ }).Length -gt 0) { $rows += $line }
}
if ((Test-Path -LiteralPath $packagesFile) -and
    (($Tools -join ' ') -eq ($installed -join ' ')) -and
    (($rows -join "`n") -eq ([IO.File]::ReadAllLines($packagesFile) -join "`n"))) {
    exit 0
}

$tmp = Join-Path $dir ('tmp-' + [IO.Path]::GetRandomFileName())
$new = Join-Path $tmp 'ucrt64'
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    New-Item -ItemType Directory -Path $new | Out-Null

    # 7zr.exe extracts only .7z; the installer of 7-Zip is a self-extracting .7z.
    $sevenZip = Get-File $extractors['7zr'][2] $extractors['7zr'][3] $extractors['7zr'][4]
    $installer = Get-File $extractors['7zip'][2] $extractors['7zip'][3] $extractors['7zip'][4]
    Expand-File $installer (Join-Path $tmp '7zip') @()
    $sevenZip = Join-Path $tmp '7zip\7z.exe'

    foreach ($line in $rows) {
        $row = $line.Split(' ')
        $file = Get-File $row[2] $row[3] $row[4]
        if ($row[2].StartsWith('mame/')) {
            Expand-File $file (Join-Path $tmp 'mame') @('mame.exe', 'COPYING', 'docs\legal')
            New-Item -ItemType Directory -Force -Path (Join-Path $new 'bin') | Out-Null
            New-Item -ItemType Directory -Force -Path (Join-Path $new 'share\licenses') | Out-Null
            Move-Item -LiteralPath (Join-Path $tmp 'mame\mame.exe') -Destination (Join-Path $new 'bin')
            Move-Item -LiteralPath (Join-Path $tmp 'mame') -Destination (Join-Path $new 'share\licenses')
        } else {
            # .pkg.tar.zst: everything is in ucrt64\
            Expand-File $file $tmp @()
            $tar = $file -replace '\.zst$', ''
            Expand-File $tar $tmp @('ucrt64', '-x!ucrt64\include', '-xr!*.a', '-xr!__pycache__',
                '-x!ucrt64\lib\python3*\test', '-x!ucrt64\share\doc', '-x!ucrt64\share\man',
                '-x!ucrt64\share\info')
            Remove-Item -LiteralPath $tar
        }
        Remove-Item -LiteralPath $file
    }

    $bin = Join-Path $new 'bin'
    if ($Tools -contains 'gdb') {
        foreach ($n in @(@('gdb-multiarch', 'gdb'), @('objdump', 'objdump'), @('nm', 'nm'))) {
            $exe = Join-Path $bin ('z80-unknown-elf-' + $n[1] + '.exe')
            Copy-Item -LiteralPath (Join-Path $bin ($n[0] + '.exe')) -Destination $exe
            Set-Utf8 $exe
            # sdcc.ps1 chooses between objdump.exe / nm.exe and these.
            if ($n[1] -ne 'gdb') { Copy-Item -LiteralPath $exe -Destination (Join-Path $bin ($n[1] + '-utf8.exe')) }
        }
    }
    if ($Tools -contains 'sdcc') {
        foreach ($n in 'sdcc', 'sdcpp', 'sdasz80', 'sdldz80', 'sdar', 'makebin') { Set-Utf8 (Join-Path $bin "$n.exe") }
        Get-ChildItem -LiteralPath (Join-Path $new 'libexec\sdcc') -Recurse -Filter 'cc1.exe' |
            ForEach-Object { Set-Utf8 $_.FullName }
    }
    [IO.File]::WriteAllLines((Join-Path $new 'tools'), [string[]]$Tools)
    [IO.File]::WriteAllLines((Join-Path $new 'packages'), [string[]]$rows)

    if (Test-Path -LiteralPath $deps) { Move-Item -LiteralPath $deps -Destination (Join-Path $tmp 'old') }
    Move-Item -LiteralPath $new -Destination $deps
    Write-Output "installed: $deps ($($Tools -join ' '))"
} catch {
    [Console]::Error.WriteLine("error: $_")
    exit 1
} finally {
    if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force }
}
exit 0

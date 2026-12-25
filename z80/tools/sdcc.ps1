# Wrapper to run SDCC from Arduino CLI recipes (Windows version of sdcc.sh).
#
# Arduino CLI treats the sketch as .cpp, objects as .o and archives as .a.
# SDCC does not accept .cpp, and its linker needs the .rel / .lib extensions,
# so this script bridges the differences.
#
# Usage (called from platform.txt):
#   powershell -NoProfile -ExecutionPolicy Bypass -File sdcc.ps1 <command> [--bin=<DIR>] <args...>
#
#   cc   --bin=<DIR> <sdcc options...> <source> -o <object>
#   pp   --bin=<DIR> <sdcc options...> <source> -o <output>
#   as   --bin=<DIR> <source> <object>
#   ar   --bin=<DIR> <archive> <object>
#   link --bin=<DIR> <sdcc options...> <inputs...> -o <output .ihx>
#   com  --bin=<DIR> <input .ihx> <output .com>
#   hex  <input .ihx> <output .hex>
#   size <file>
#   elf  [--python=<command>] [--default-python=<command>] [--rom-dir=<ROM folder>]
#        [--gdb-dir=<GDB folder>] <input .ihx> <output .elf> [cdb2elf.py options...]
#
# elf creates an ELF file for GDB with cdb2elf.py (requires Python 3).
#   Python 3 is --python=, then $env:Z80CORE_PYTHON, then --default-python=
#   (installed with the Core by Boards Manager), then python, then py -3.
# If Python 3 is not found or the conversion fails, it prints a warning and
# does not create the ELF (the build does not fail).
#   It also downloads what "Start Debugging" in the IDE uses, if missing (only a warning on failure):
#   - the GDB: if it is not in --gdb-dir= (fetch-tools.ps1)
#   - the MAME ROM and the CP/M system track: --rom-dir=, then $env:Z80CORE_ROM_DIR, then the
#     default folder (fetch-rc2014.ps1)
#   ("Start Debugging" waits only 10 seconds for MAME, and it fails before starting MAME
#   without the GDB, so they are downloaded at build time.)
#
# <DIR> is the directory of the SDCC executables (with a trailing separator).
# If empty, they are searched in PATH.
# In the Core installed by Boards Manager, it is deps\bin of z80-tools. If SDCC is not there (the
# download at the installation failed), all the tools are downloaded by fetch-tools.ps1 of z80-tools.
#
# Note: this file must contain ASCII characters only. Windows PowerShell 5.1
# reads a script without BOM in the system code page (CP932 on Japanese Windows).
#
# Note: PowerShell splits arguments such as "-IC:\path" or "--bin=C:\path"
# at the colon when it binds them to $args. To receive the arguments exactly
# as Arduino CLI passed them, this script reads the process command line.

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
    [Console]::Error.WriteLine("sdcc.ps1: $msg")
    exit 1
}

# Arguments after this script's path in the command line.
$all = [Environment]::GetCommandLineArgs()
$self = [IO.Path]::GetFileName($PSCommandPath)
$start = -1
for ($i = 0; $i -lt $all.Length; $i++) {
    if ([IO.Path]::GetFileName($all[$i]) -ieq $self) { $start = $i + 1; break }
}
if ($start -lt 0) { Fail "cannot find the script path in the command line" }
$argv = @()
if ($start -lt $all.Length) { $argv = @($all[$start..($all.Length - 1)]) }

if ($argv.Length -lt 1) { Fail "missing command" }
$cmd = $argv[0]
$rest = @()
if ($argv.Length -gt 1) { $rest = @($argv[1..($argv.Length - 1)]) }

$bin = ''
if ($rest.Length -ge 1 -and $rest[0].StartsWith('--bin=')) {
    $bin = $rest[0].Substring(6)
    if ($rest.Length -gt 1) { $rest = @($rest[1..($rest.Length - 1)]) } else { $rest = @() }
}

# <DIR>\..\..\fetch-tools.ps1 (when <DIR> is deps\bin, where fetch-tools.ps1 puts the tools)
if ($bin -ne '' -and -not (Test-Path -LiteralPath (Join-Path $bin 'sdcc.exe') -PathType Leaf)) {
    $fetch = Join-Path (Split-Path -Parent (Split-Path -Parent $bin.TrimEnd('/', '\'))) 'fetch-tools.ps1'
    if (Test-Path -LiteralPath $fetch -PathType Leaf) {
        [Console]::Error.WriteLine('Downloading the tools used by the Core (only the first time)')
        & $fetch | ForEach-Object { [Console]::Error.WriteLine($_) }
        if ($LASTEXITCODE -ne 0) { Fail 'cannot download the tools (see the message above)' }
    }
}

# The preprocessor of SDCC (sdcpp) searches PATH for its main program (cc1) and the DLLs of it.
if ($bin -ne '') { $env:PATH = $bin.TrimEnd('/', '\') + [IO.Path]::PathSeparator + $env:PATH }

# SDCC of MSYS2 cannot find its headers and libraries (share\sdcc) by itself when it is started
# outside MSYS2, so tell it where they are.
# sdcpp cannot find cc1 from its own path if the path has a character whose second byte is 0x5C
# (a backslash) in CP932, such as U+5341 or U+8868, so add the folder of cc1 to PATH.
$sdcc = Get-Command -Name 'sdcc.exe' -CommandType Application -ErrorAction SilentlyContinue |
    Select-Object -First 1
if ($sdcc) {
    $prefix = Split-Path -Parent (Split-Path -Parent $sdcc.Path)
    if ($prefix -and (Test-Path -LiteralPath (Join-Path $prefix 'share\sdcc\lib') -PathType Container)) {
        $env:SDCC_HOME = $prefix
        $cc1 = Get-Item -Path ([Management.Automation.WildcardPattern]::Escape($prefix) + '\libexec\sdcc\*\*\cc1.exe') |
            Select-Object -First 1
        if ($cc1) { $env:PATH += [IO.Path]::PathSeparator + $cc1.DirectoryName }
    }
}

function Tool([string]$name) {
    if ($bin -ne '') { return (Join-Path $bin $name) }
    return $name
}

function Invoke-Tool([string]$name, [string[]]$toolArgs) {
    & (Tool $name) @toolArgs
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

# The debugger of Arduino IDE starts objdump and nm by itself to list the global variables. They receive
# the path of the ELF file in the ANSI code page, but read it in the encoding of LC_ALL or LANG (the IDE has
# the same variables as this script), so the list is empty if the encoding is UTF-8 (Git Bash sets LANG)
# and the path is not ASCII. In that case, make their code page UTF-8 with activeCodePage in the manifest.
# They are the copies that fetch-tools.ps1 made of objdump.exe and nm.exe; the originals are not changed.
function Set-SymbolToolEncoding([string]$dir) {
    $locale = @($env:LC_ALL, $env:LC_CTYPE, $env:LANG) | Where-Object { $_ } | Select-Object -First 1
    $utf8 = "$locale" -match '\.utf-?8$'
    $mark = Join-Path $dir 'z80-unknown-elf-utf8'
    if ($utf8 -eq (Test-Path -LiteralPath $mark)) { return }
    $manifest = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
        '<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">' +
        '<trustInfo xmlns="urn:schemas-microsoft-com:asm.v3"><security><requestedPrivileges>' +
        '<requestedExecutionLevel level="asInvoker"/></requestedPrivileges></security></trustInfo>' +
        '<application xmlns="urn:schemas-microsoft-com:asm.v3"><windowsSettings>' +
        '<activeCodePage xmlns="http://schemas.microsoft.com/SMI/2019/WindowsSettings">UTF-8</activeCodePage>' +
        '</windowsSettings></application></assembly>'
    $latin1 = [Text.Encoding]::GetEncoding(28591)
    foreach ($name in 'objdump', 'nm') {
        $data = [IO.File]::ReadAllBytes((Join-Path $dir "$name.exe"))
        if ($utf8) {
            $text = $latin1.GetString($data)
            $start = $text.IndexOf('<?xml version="1.0"', [StringComparison]::Ordinal)
            $end = $text.IndexOf('</assembly>', [Math]::Max($start, 0), [StringComparison]::Ordinal) + 11
            if ($start -lt 0 -or $end - $start -lt $manifest.Length) { throw "no manifest to change: $name.exe" }
            $latin1.GetBytes($manifest.PadRight($end - $start)).CopyTo($data, $start)
        }
        [IO.File]::WriteAllBytes((Join-Path $dir "z80-unknown-elf-$name.exe"), $data)
    }
    if ($utf8) { [IO.File]::WriteAllText($mark, '') } else { Remove-Item -LiteralPath $mark }
}

switch ($cmd) {
    { $_ -eq 'cc' -or $_ -eq 'pp' } {
        # Replace the sketch source (.cpp, or .cpp.merged used for prototype
        # generation) with a copy named .c in a temporary directory.
        # (A .c file in the build directory would be picked up as a sketch source.)
        $out = $null
        $skip = $false
        $tmpdir = $null
        $list = New-Object System.Collections.Generic.List[string]
        for ($i = 0; $i -lt $rest.Length; $i++) {
            $a = $rest[$i]
            if ($a -eq '-o') {
                if ($i + 1 -ge $rest.Length) { Fail "missing value for -o" }
                $out = $rest[$i + 1]
                $i++
                continue
            }
            # Arduino CLI adds "-MMD -MF <file>" when detecting libraries.
            # SDCC would write a .d file in the current directory, so drop them.
            if ($a -eq '-MMD') { continue }
            if ($a -eq '-MF') { $i++; continue }
            if (-not $a.StartsWith('-') -and ($a.EndsWith('.cpp') -or $a.EndsWith('.cpp.merged'))) {
                if ($null -eq $tmpdir) {
                    $tmpdir = Join-Path ([IO.Path]::GetTempPath()) ([IO.Path]::GetRandomFileName())
                    New-Item -ItemType Directory -Path $tmpdir | Out-Null
                }
                $base = [IO.Path]::GetFileName($a)
                $base = $base.Substring(0, $base.IndexOf('.cpp'))
                $tmpc = Join-Path $tmpdir ($base + '.c')
                Copy-Item -LiteralPath $a -Destination $tmpc
                # Let #include "..." find the headers in the folder of the original file.
                $list.Add('-I' + [IO.Path]::GetDirectoryName($a))
                $a = $tmpc
            }
            # When detecting the libraries (pp). A .S file is not preprocessed, so the output is empty.
            if (-not $a.StartsWith('-') -and $a.EndsWith('.S')) { $skip = $true }
            $list.Add($a)
        }
        if ($null -eq $out) { Fail "missing -o" }
        if ($skip) {
            if ($out -ine 'nul') { [IO.File]::WriteAllText($out, '') }
            exit 0
        }
        try {
            if ($cmd -eq 'cc') {
                $list.Insert(0, '-c')
                $list.Add('-o')
                $list.Add($out)
                & (Tool 'sdcc') @($list.ToArray())
                $code = $LASTEXITCODE
            } else {
                $list.Insert(0, '-E')
                $text = & (Tool 'sdcc') @($list.ToArray())
                $code = $LASTEXITCODE
                # Arduino CLI passes "nul" when it only looks for the libraries
                # (.NET cannot open it as a file).
                if ($code -eq 0 -and $out -ine 'nul') {
                    $enc = New-Object System.Text.UTF8Encoding($false)
                    [IO.File]::WriteAllLines($out, [string[]]@($text), $enc)
                }
            }
        } finally {
            if ($null -ne $tmpdir) { Remove-Item -LiteralPath $tmpdir -Recurse -Force }
        }
        exit $code
    }
    'as' {
        if ($rest.Length -ne 2) { Fail "invalid arguments for as" }
        # Arduino CLI adds a #line line at the top of the .S files of the sketch when it
        # copies them to the build folder. sdasz80 cannot read it, so remove it.
        $tmpdir = Join-Path ([IO.Path]::GetTempPath()) ([IO.Path]::GetRandomFileName())
        New-Item -ItemType Directory -Path $tmpdir | Out-Null
        try {
            $src = Join-Path $tmpdir ([IO.Path]::GetFileName($rest[0]))
            $latin1 = [Text.Encoding]::GetEncoding(28591)
            $text = [IO.File]::ReadAllText($rest[0], $latin1)
            [IO.File]::WriteAllText($src, ($text -replace '(?m)^#line [^\n]*\n', ''), $latin1)
            & (Tool 'sdasz80') -plosgff -o $rest[1] $src
            $code = $LASTEXITCODE
        } finally {
            Remove-Item -LiteralPath $tmpdir -Recurse -Force
        }
        exit $code
    }
    'ar' {
        if ($rest.Length -ne 2) { Fail "invalid arguments for ar" }
        # sdar receives the paths in the ANSI code page, but reads them in the encoding of LC_ALL,
        # LANG (set by Git Bash) or the regional format of the user. "C" means the ANSI code page.
        $env:LC_ALL = 'C'
        Invoke-Tool 'sdar' @('rc', $rest[0], $rest[1])
        exit 0
    }
    'link' {
        # The SDCC linker decides the file type by its extension,
        # so pass .o as .rel and .a as .lib.
        $list = New-Object System.Collections.Generic.List[string]
        foreach ($a in $rest) {
            if (-not $a.StartsWith('-') -and $a.EndsWith('.o')) {
                $r = $a.Substring(0, $a.Length - 2) + '.rel'
                Copy-Item -LiteralPath $a -Destination $r -Force
                $a = $r
            } elseif (-not $a.StartsWith('-') -and $a.EndsWith('.a')) {
                $r = $a.Substring(0, $a.Length - 2) + '.lib'
                Copy-Item -LiteralPath $a -Destination $r -Force
                $a = $r
            }
            $list.Add($a)
        }
        Invoke-Tool 'sdcc' @($list.ToArray())
        exit 0
    }
    'com' {
        if ($rest.Length -ne 2) { Fail "invalid arguments for com" }
        # Cut out from 0100h (a CP/M .COM file is loaded at 0100h, the start of the TPA).
        Invoke-Tool 'makebin' @('-s', '65536', '-p', '-o', '0x100', $rest[0], $rest[1])
        exit 0
    }
    'hex' {
        if ($rest.Length -ne 2) { Fail "invalid arguments for hex" }
        Copy-Item -LiteralPath $rest[0] -Destination $rest[1] -Force
        exit 0
    }
    'size' {
        if ($rest.Length -ne 1) { Fail "invalid arguments for size" }
        $len = (Get-Item -LiteralPath $rest[0]).Length
        Write-Output "Program size: $len bytes"
        exit 0
    }
    'elf' {
        $optPython = ''
        $optRomDir = ''
        $defaultPython = ''
        $gdbBin = ''
        while ($rest.Length -ge 1) {
            if ($rest[0].StartsWith('--python=')) { $optPython = $rest[0].Substring(9) }
            elseif ($rest[0].StartsWith('--rom-dir=')) { $optRomDir = $rest[0].Substring(10) }
            elseif ($rest[0].StartsWith('--default-python=')) { $defaultPython = $rest[0].Substring(17) }
            elseif ($rest[0].StartsWith('--gdb-dir=')) { $gdbBin = $rest[0].Substring(10) }
            else { break }
            if ($rest.Length -gt 1) { $rest = @($rest[1..($rest.Length - 1)]) } else { $rest = @() }
        }
        if ($rest.Length -lt 2) { Fail "invalid arguments for elf" }
        if (-not $gdbBin) { $gdbBin = Join-Path $PSScriptRoot 'deps\bin' }
        if (-not (Test-Path -LiteralPath (Join-Path $gdbBin 'z80-unknown-elf-gdb.exe') -PathType Leaf)) {
            Write-Output 'Downloading the GDB for debugging'
            & (Join-Path $PSScriptRoot 'fetch-tools.ps1') gdb | ForEach-Object { [Console]::Out.WriteLine($_) }
            if ($LASTEXITCODE -ne 0) {
                [Console]::Error.WriteLine("sdcc.ps1: warning: failed to download the GDB (Start Debugging fails without the GDB)")
            }
        }
        if (Test-Path -LiteralPath (Join-Path $gdbBin '..\packages') -PathType Leaf) {
            try {
                Set-SymbolToolEncoding $gdbBin
            } catch {
                [Console]::Error.WriteLine("sdcc.ps1: warning: the global variables may not be listed when debugging: $_")
            }
        }
        $romdir = $optRomDir
        if (-not $romdir) { $romdir = & (Join-Path $PSScriptRoot 'fetch-rc2014.ps1') -PrintDir }
        $set = Join-Path $romdir 'rc2014pro'
        if (((-not (Test-Path -LiteralPath (Join-Path $set '24886009.bin') -PathType Leaf)) -and
             (-not (Test-Path -LiteralPath (Join-Path $romdir 'rc2014pro.zip') -PathType Leaf))) -or
            (-not (Test-Path -LiteralPath (Join-Path $set 'cpm22-systrack.bin') -PathType Leaf))) {
            [Console]::Out.WriteLine("Downloading the RC2014 ROM and the CP/M system track: $romdir")
            & (Join-Path $PSScriptRoot 'fetch-rc2014.ps1') $romdir | ForEach-Object { [Console]::Out.WriteLine($_) }
            if ($LASTEXITCODE -ne 0) {
                [Console]::Error.WriteLine("sdcc.ps1: warning: failed to download the ROM: $romdir (upload downloads it again)")
            }
        }
        $python = @()
        if ($optPython) {
            $python = @($optPython)
        } elseif ($env:Z80CORE_PYTHON) {
            $python = @($env:Z80CORE_PYTHON)
        } elseif ($defaultPython) {
            $python = @($defaultPython)
        } elseif (Get-Command python -ErrorAction SilentlyContinue) {
            $python = @('python')
        } elseif (Get-Command py -ErrorAction SilentlyContinue) {
            $python = @('py', '-3')
        } else {
            [Console]::Error.WriteLine("sdcc.ps1: warning: Python 3 not found; the ELF file for debugging is not created")
            exit 0
        }
        $pyargs = @()
        if ($python.Length -gt 1) { $pyargs = @($python[1..($python.Length - 1)]) }
        & $python[0] @pyargs (Join-Path $PSScriptRoot 'cdb2elf.py') @rest
        if ($LASTEXITCODE -ne 0) {
            [Console]::Error.WriteLine("sdcc.ps1: warning: failed to create the ELF file for debugging (exit code $LASTEXITCODE)")
        }
        exit 0
    }
    default {
        Fail "unknown command: $cmd"
    }
}

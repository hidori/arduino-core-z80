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
#   link --bin=<DIR> <sdcc options...> <inputs...> -o <output .ihx>
#   com  --bin=<DIR> <input .ihx> <output .com>
#   hex  <input .ihx> <output .hex>
#   size <file>
#
# <DIR> is the directory of the SDCC executables (with a trailing separator).
# If empty, they are searched in PATH.
#
# Note: this file must contain ASCII characters only. Windows PowerShell 5.1
# reads a script without BOM in the system code page (CP932 on Japanese Windows).
#
# Note: PowerShell splits arguments such as "-IC:\path" or "--bin=C:\path"
# at the colon when it binds them to $args. To receive the arguments exactly
# as Arduino CLI passed them, this script reads the process command line.

$ErrorActionPreference = 'Stop'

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

function Tool([string]$name) {
    if ($bin -ne '') { return (Join-Path $bin $name) }
    return $name
}

function Invoke-Tool([string]$name, [string[]]$toolArgs) {
    & (Tool $name) @toolArgs
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

switch ($cmd) {
    { $_ -eq 'cc' -or $_ -eq 'pp' } {
        # Replace the sketch source (.cpp, or .cpp.merged used for prototype
        # generation) with a copy named .c in a temporary directory.
        # (A .c file in the build directory would be picked up as a sketch source.)
        $out = $null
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
                $a = $tmpc
            }
            $list.Add($a)
        }
        if ($null -eq $out) { Fail "missing -o" }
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
                if ($code -eq 0) {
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
        Invoke-Tool 'sdasz80' @('-plosgff', '-o', $rest[1], $rest[0])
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
    default {
        Fail "unknown command: $cmd"
    }
}

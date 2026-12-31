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
#   as   --bin=<DIR> <options...> <source> -o <object>
#   ar   --bin=<DIR> [<options...>] <archive> <object>
#   link --bin=<DIR> <sdcc options...> <inputs...> -o <output .ihx>
#   com  --bin=<DIR> <input .ihx> <output .com>
#   hex  <input .ihx> <output .hex>
#   size [--max=<limit> --max-memory=<limit>] <file .com> <linker output .noi>
#   elf  [--python=<command>] [--default-python=<command>] [--rom-dir=<ROM folder>]
#        [--gdb-dir=<GDB folder>] <input .ihx> <output .elf> [cdb2elf.py options...]
#   export <.elf of the build> <export folder ("build" in the sketch folder)> <FQBN>
#
# These options of cc, pp and as are not options of SDCC, and are processed here (the same as GCC):
#   -w          show no warnings
#   -MMD        write the list of the included files (.d). Arduino CLI reads it, and does not compile the
#               files that have not changed
#   -MF <name>  the name of the .d file (the default is the name of -o with the extension .d)
# as preprocesses the source if its extension is .S (not if it is .s) before assembling it.
# link finds lib<name>.a of -l<name> in the folders of -L (precompiled libraries).
# size with the limits writes the sizes of the program and the variables in the JSON of recipe.advanced_size.
#
# elf creates an ELF file for GDB with cdb2elf.py (requires Python 3).
#   Python 3 is --python=, then $env:Z80CORE_PYTHON, then --default-python=
#   (installed with the Core by Boards Manager), then python, then py -3.
# If Python 3 is not found or the conversion fails, it prints a warning and
# does not create the ELF (the build does not fail). The .elf and .gdb files of the previous build are not
# left (a new program would be debugged with the lines and the variables of the previous one).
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

# When <DIR> is deps\bin, where fetch-tools.ps1 puts the tools (the SDCC installed with the Core)
$fetch = ''
if ($bin -match '^(.+[/\\])deps[/\\]bin[/\\]*$') { $fetch = $Matches[1] + 'fetch-tools.ps1' }
if ($fetch -ne '' -and (Test-Path -LiteralPath $fetch -PathType Leaf)) {
    # SDCC uses the preprocessor, the headers and the libraries in the folders of these variables before its own
    # (src/SDCCmain.c of SDCC 4.6.0). If the user sets them for another SDCC, the build fails, so do not use them.
    # They may be for the SDCC in compiler.path or PATH, so keep them for it.
    Remove-Item -Path 'Env:SDCC_HOME', 'Env:SDCC_INCLUDE', 'Env:SDCC_LIB' -ErrorAction SilentlyContinue
    if (-not (Test-Path -LiteralPath (Join-Path $bin 'sdcc.exe') -PathType Leaf)) {
        [Console]::Error.WriteLine('Downloading the tools used by the Core (only the first time)')
        & $fetch | ForEach-Object { [Console]::Error.WriteLine($_) }
        if ($LASTEXITCODE -ne 0) { Fail 'cannot download the tools (see the message above)' }
    }
}

# The preprocessor of SDCC (sdcpp) searches PATH for its main program (cc1) and the DLLs of it.
if ($bin -ne '') { $env:PATH = $bin.TrimEnd('/', '\') + [IO.Path]::PathSeparator + $env:PATH }

# SDCC of MSYS2 cannot find its headers and libraries (share\sdcc) by itself when it is started
# outside MSYS2, so tell it where they are.
# If the code page of sdcpp is not UTF-8 (see Set-Utf8 in fetch-tools.ps1), it cannot find cc1 from its
# own path if the path has a character whose second byte is 0x5C (a backslash) in CP932, such as U+5341
# or U+8868, so add the folder of cc1 to PATH.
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

# Run a tool, and return the exit code and the output. PowerShell reads the output of a program in the code page
# of the console, but SDCC writes the paths in UTF-8 (see Set-Utf8 in fetch-tools.ps1) or in the ANSI code page.
function Get-ToolOutput([string]$name, [string[]]$toolArgs) {
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = Tool $name
    if (Test-Path -LiteralPath ($info.FileName + '.exe') -PathType Leaf) { $info.FileName += '.exe' }
    $info.Arguments = (@($toolArgs | ForEach-Object {
        if ($_ -ne '' -and $_ -notmatch '[\s"]') { $_ }
        else { '"' + (($_ -replace '(\\*)"', '$1$1\"') -replace '(\\+)$', '$1$1') + '"' }
    }) -join ' ')
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.WorkingDirectory = (Get-Location -PSProvider FileSystem).ProviderPath
    $process = [Diagnostics.Process]::Start($info)
    $err = New-Object IO.MemoryStream
    $task = $process.StandardError.BaseStream.CopyToAsync($err)
    $out = New-Object IO.MemoryStream
    $process.StandardOutput.BaseStream.CopyTo($out)
    $task.Wait()
    $process.WaitForExit()
    $strict = New-Object Text.UTF8Encoding($false, $true)
    $text = @($out, $err) | ForEach-Object {
        try { $strict.GetString($_.ToArray()) } catch { [Text.Encoding]::Default.GetString($_.ToArray()) }
    }
    return @{ Code = $process.ExitCode; Out = $text[0].Replace("`r`n", "`n"); Err = $text[1].Replace("`r`n", "`n") }
}

# Write the .d file $path from $text, the output of -MM of sdcc or sdcpp, with the object file and the source
# file (it may be a temporary file) in it replaced by $object and $source.
# Arduino CLI for Windows reads the file in the ANSI code page first.
function Write-Deps([string]$path, [string]$object, [string]$source, [string]$text) {
    $quote = { param($s) ($s -replace '([\\ #])', '\$1').Replace('$', '$$') }
    $deps = (@($text.Split("`n") | ForEach-Object { ($_ -replace ' *\\$', '').Trim() }) -join ' ').Trim()
    $deps = ($deps -replace '^[^:]*: *', '') -replace '^([^\\ ]|\\.)*', ''
    $deps = (& $quote $object) + ': ' + (& $quote $source) + $deps + "`n"
    [IO.File]::WriteAllText($path, $deps, [Text.Encoding]::Default)
}

# Preprocess the assembly source ($mode = pp), or make the object file (as). Returns the exit code.
function Invoke-Assembly([string]$mode, [string[]]$list) {
    $out = $null
    $src = $null
    $deps = $null
    $mmd = $false
    $cppArgs = New-Object System.Collections.Generic.List[string]
    for ($i = 0; $i -lt $list.Length; $i++) {
        $a = $list[$i]
        if (@('-o', '-MF', '-D', '-U', '-I') -ccontains $a) {
            if ($i + 1 -ge $list.Length) { Fail "missing value for $a" }
            $i++
            if ($a -ceq '-o') { $out = $list[$i] }
            elseif ($a -ceq '-MF') { $deps = $list[$i] }
            else { $cppArgs.Add($a); $cppArgs.Add($list[$i]) }
        }
        elseif ($a -ceq '-MMD') { $mmd = $true }
        elseif ($a -cmatch '^-[DUI]' -or $a -ceq '-w') { $cppArgs.Add($a) }
        elseif (-not $a.StartsWith('-')) { $src = $a }     # the others are options of the compiler of SDCC
    }
    if (-not $src -or -not $out) { Fail "invalid arguments for $mode" }
    $lines = @()
    $tmpdir = Join-Path ([IO.Path]::GetTempPath()) ([IO.Path]::GetRandomFileName())
    New-Item -ItemType Directory -Path $tmpdir | Out-Null
    try {
        $code = Join-Path $tmpdir ([IO.Path]::GetFileName($src))
        if ($src.EndsWith('.S')) {
            # sdcc does not accept .S, so use its preprocessor (sdcpp), which knows that it is assembly by the extension
            $dirs = (Get-ToolOutput 'sdcc' @('-mz80', '--print-search-dirs')).Out
            $dirs = ($dirs -creplace '(?s)^.*?\nincludedir:[^\n]*\n', '') -creplace '(?s)\nlibdir:.*$', ''
            foreach ($dir in $dirs.Split("`n")) { $cppArgs.Add('-isystem'); $cppArgs.Add($dir) }
            $cppArgs = @('-nostdinc', '-D__SDCC', '-D__SDCC_z80') + $cppArgs.ToArray() + @($src)
            $result = Get-ToolOutput 'sdcpp' $cppArgs
            [Console]::Error.Write($result.Err)
            if ($result.Code -ne 0) { return $result.Code }
            if ($mode -eq 'pp') {
                if ($out -ine 'nul') { [IO.File]::WriteAllText($out, $result.Out, $utf8) }
            } else {
                # Remove the #line lines, which sdasz80 cannot read, and use them to show where the errors are
                $file = $src
                $line = 1
                $text = New-Object System.Collections.Generic.List[string]
                $lines = New-Object System.Collections.Generic.List[string]
                foreach ($l in $result.Out.Split("`n")) {
                    if ($l -cmatch '^#(?:line)? *([0-9]+) "(.*)"') {
                        $line = [int]$Matches[1]
                        $file = $Matches[2].Replace('\\', '\')
                    } else {
                        $text.Add($l)
                        $lines.Add("${file}:$line")
                        $line++
                    }
                }
                [IO.File]::WriteAllText($code, ($text.ToArray() -join "`n"), $utf8)
            }
            if ($deps -or ($mode -eq 'as' -and $mmd)) {
                $result = Get-ToolOutput 'sdcpp' (@('-MM', '-w') + $cppArgs)
                if (-not $deps) { $deps = [IO.Path]::ChangeExtension($out, '.d') }
                if ($result.Code -eq 0) { Write-Deps $deps $out $src $result.Out }
            }
            if ($mode -eq 'pp') { return 0 }
        } else {
            Copy-Item -LiteralPath $src -Destination $code
        }
        $result = Get-ToolOutput 'sdasz80' @('-plosgff', '-o', $out, $code)
        [Console]::Out.Write($result.Out)
        foreach ($l in $result.Err.TrimEnd("`n").Split("`n")) {
            if ($l.StartsWith($code + ':') -and $l.Substring($code.Length) -match '^:([0-9]+)(.*)$') {
                $n = [int]$Matches[1]
                $where = if ($n -ge 1 -and $n -le $lines.Count) { $lines[$n - 1] } else { "${src}:$n" }
                $l = $where + $Matches[2]
            }
            if ($l) { [Console]::Error.WriteLine($l) }
        }
        return $result.Code
    } finally {
        Remove-Item -LiteralPath $tmpdir -Recurse -Force
    }
}

# The size from 0100h to the end of the variables, from the linker output (.noi and .cdb). SDCC truncates
# the size of a variable of 64 KB or more to 16 bits in .noi, so add the lost part, which is known from .cdb.
function Get-MemorySize([string]$noi) {
    $start = @{}
    $size = @{}
    foreach ($l in [IO.File]::ReadAllLines($noi)) {
        if ($l -cmatch '^DEF ([sl])__(\w+) 0x([0-9A-F]+)$') {
            $value = [Convert]::ToInt64($Matches[3], 16)
            if ($Matches[1] -ceq 's') { $start[$Matches[2]] = $value } else { $size[$Matches[2]] = $value }
        }
    }
    $last = 256
    foreach ($area in $size.Keys) {
        if ($size[$area] -gt 0) { $last = [Math]::Max($last, $start[$area] + $size[$area]) }
    }
    $cdb = [IO.Path]::ChangeExtension($noi, '.cdb')
    if (Test-Path -LiteralPath $cdb -PathType Leaf) {
        $lost = @{}
        foreach ($m in [regex]::Matches([IO.File]::ReadAllText($cdb), '(?m)^(S:[^(\n]*)\(\{([0-9]{5,})\}')) {
            $bytes = [long]$m.Groups[2].Value
            $lost[$m.Groups[1].Value] = $bytes - $bytes % 65536
        }
        foreach ($bytes in $lost.Values) { $last += $bytes }
    }
    return $last - 256
}

# The debugger of Arduino IDE starts objdump and nm by itself to list the global variables. fetch-tools.ps1
# made them receive the path of the ELF file in UTF-8, but they read it in the encoding of LC_ALL or LANG
# if set (the IDE has the same variables as this script), so the list is empty if the encoding is not UTF-8
# (LANG=ja_JP) and the path is not ASCII. In that case, use the original programs (the ANSI code page).
function Set-SymbolToolEncoding([string]$dir) {
    $locale = @($env:LC_ALL, $env:LC_CTYPE, $env:LANG) | Where-Object { $_ } | Select-Object -First 1
    $ansi = "$locale" -notmatch '^(|C|POSIX)$|\.utf-?8$'
    $mark = Join-Path $dir 'z80-unknown-elf-ansi'
    if ($ansi -eq (Test-Path -LiteralPath $mark)) { return }
    foreach ($name in 'objdump', 'nm') {
        $from = if ($ansi) { "$name.exe" } else { "$name-utf8.exe" }
        Copy-Item -LiteralPath (Join-Path $dir $from) -Destination (Join-Path $dir "z80-unknown-elf-$name.exe") -Force
    }
    if ($ansi) { [IO.File]::WriteAllText($mark, '') } else { Remove-Item -LiteralPath $mark }
}

# Delete the ELF file for debugging $elf, and its .gdb file. A file that GDB has open cannot be deleted, so
# make it empty.
function Remove-DebugFiles([string]$elf) {
    foreach ($file in $elf, [IO.Path]::ChangeExtension($elf, '.gdb')) {
        try { [IO.File]::Delete($file) } catch { [IO.File]::WriteAllText($file, '') }
    }
}

switch ($cmd) {
    { $_ -eq 'cc' -or $_ -eq 'pp' } {
        # Replace the sketch source (.cpp, or .cpp.merged used for prototype
        # generation) with a copy named .c in a temporary directory.
        # (A .c file in the build directory would be picked up as a sketch source.)
        if (@($rest | Where-Object { -not $_.StartsWith('-') -and $_.EndsWith('.S') }).Length -gt 0) {
            exit (Invoke-Assembly 'pp' $rest)       # when detecting the libraries
        }
        $out = $null
        $src = $null
        $deps = $null
        $mmd = $false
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
            if ($a -ceq '-MMD') { $mmd = $true; continue }
            if ($a -ceq '-MF') {
                if ($i + 1 -ge $rest.Length) { Fail "missing value for -MF" }
                $deps = $rest[$i + 1]
                $i++
                continue
            }
            if ($a -ceq '-w') {
                $list.Add('-Wp,-w')
                # Disable all the warnings of SDCC by number (SDCC ignores the numbers that are not of a warning)
                if ($cmd -eq 'cc') { foreach ($n in 1..399) { $list.Add('--disable-warning'); $list.Add("$n") } }
                continue
            }
            if (-not $a.StartsWith('-') -and $a -match '\.(c|cpp|cpp\.merged)$') { $src = $a }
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
            $list.Add($a)
        }
        if ($null -eq $out) { Fail "missing -o" }
        $sdccArgs = $list.ToArray()
        try {
            if ($cmd -eq 'cc') {
                $list.Insert(0, '-c')
                $list.Add('-o')
                $list.Add($out)
                # --dump-ast writes the syntax tree to the standard output. Put it next to the other .dump* files.
                $text = & (Tool 'sdcc') @($list.ToArray())
                $code = $LASTEXITCODE
                $enc = New-Object System.Text.UTF8Encoding($false)
                [IO.File]::WriteAllLines([IO.Path]::ChangeExtension($out, '.dumpast'), [string[]]@($text), $enc)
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
            if ($code -eq 0 -and ($deps -or ($cmd -eq 'cc' -and $mmd))) {
                # Without the options for the debug information (sdcc -MM would write a .adb file in the current directory)
                $sdccArgs = @($sdccArgs | Where-Object { $_ -notmatch '^--(debug|dump-.*|i-code-in-asm)$' })
                $result = Get-ToolOutput 'sdcc' (@('-MM', '-Wp,-w') + $sdccArgs)
                if (-not $deps) { $deps = [IO.Path]::ChangeExtension($out, '.d') }
                if ($result.Code -eq 0) { Write-Deps $deps $out $src $result.Out }
            }
        } finally {
            if ($null -ne $tmpdir) { Remove-Item -LiteralPath $tmpdir -Recurse -Force }
        }
        exit $code
    }
    'as' {
        exit (Invoke-Assembly 'as' $rest)
    }
    'ar' {
        if ($rest.Length -lt 2) { Fail "invalid arguments for ar" }
        # sdar receives the paths in its code page (see Set-Utf8 in fetch-tools.ps1), but reads them in the
        # encoding of LC_ALL, LANG or the regional format of the user. "C" means its code page.
        $env:LC_ALL = 'C'
        Invoke-Tool 'sdar' (@('rc') + $rest)
        exit 0
    }
    'link' {
        # The SDCC linker decides the file type by its extension,
        # so pass .o as .rel and .a as .lib.
        $list = New-Object System.Collections.Generic.List[string]
        $o = [Array]::IndexOf($rest, '-o')
        if ($o -lt 0 -or $o + 1 -ge $rest.Length) { Fail "missing -o" }
        $outdir = [IO.Path]::GetDirectoryName($rest[$o + 1])
        $libs = @()
        foreach ($a in $rest) {
            if ($a -cmatch '^-l(.+)$') {
                # A precompiled library. Arduino CLI may pass the same name twice.
                $name = 'lib' + $Matches[1]
                if ($libs -ccontains $name) { continue }
                foreach ($dir in $rest) {
                    if (-not $dir.StartsWith('-L') -or $dir.Length -eq 2) { continue }
                    $lib = Join-Path $dir.Substring(2) ($name + '.a')
                    if (Test-Path -LiteralPath $lib -PathType Leaf) {
                        $a = Join-Path $outdir ($name + '.lib')
                        Copy-Item -LiteralPath $lib -Destination $a -Force
                        $libs += $name
                        break
                    }
                }
            } elseif (-not $a.StartsWith('-') -and $a.EndsWith('.o')) {
                $r = $a.Substring(0, $a.Length - 2) + '.rel'
                Copy-Item -LiteralPath $a -Destination $r -Force
                $a = $r
            } elseif (-not $a.StartsWith('-') -and $a.EndsWith('.a')) {
                $r = $a.Substring(0, $a.Length - 2) + '.lib'
                if (-not $a.StartsWith($outdir) -and [IO.Path]::GetFileName($a) -ne 'core.a') {
                    $r = Join-Path $outdir ([IO.Path]::GetFileName($r))     # do not write in the folder of a precompiled library
                }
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
        $max = 0
        $maxMemory = 0
        while ($rest.Length -gt 2) {
            if ($rest[0].StartsWith('--max=')) { $max = [long]$rest[0].Substring(6) }
            elseif ($rest[0].StartsWith('--max-memory=')) { $maxMemory = [long]$rest[0].Substring(13) }
            else { break }
            $rest = @($rest[1..($rest.Length - 1)])
        }
        if ($rest.Length -ne 2) { Fail "invalid arguments for size" }
        $text = (Get-Item -LiteralPath $rest[0]).Length
        $data = [Math]::Max(0, (Get-MemorySize $rest[1]) - $text)
        if (-not $max) {
            Write-Output "Program size: $text bytes"
            Write-Output "Data size: $data bytes"
            exit 0
        }
        # The same messages as Arduino CLI for recipe.size. The variables and the stack use the rest of the memory.
        $room = $maxMemory - $text
        $left = $room - $data
        $room = [Math]::Max(1, $room)
        $see = 'see https://support.arduino.cc/hc/en-us/articles/360013825179 for tips on reducing'
        $output = "Sketch uses $text bytes ($([Math]::Floor($text * 100 / $max))%) of program storage space. Maximum is $max bytes."
        $output += "\nGlobal variables use $data bytes ($([Math]::Floor($data * 100 / $room))%) of dynamic memory, leaving $left bytes for local variables. Maximum is $room bytes."
        $severity = 'info'
        $message = ''
        if ($text -gt $max) {
            $severity = 'error'
            $output += "\nSketch too big; $see it."
            $message = 'text section exceeds available space in board'
        } elseif ($left -lt 0) {
            $severity = 'error'
            $output += "\nNot enough memory; $see your footprint."
            $message = 'data section exceeds available space in board'
        } elseif ($left -lt 512) {
            $severity = 'warning'
            $output += '\nLow memory available, stability problems may occur.'
        }
        $sections = '{"name": "text", "size": ' + $text + ', "max_size": ' + $max + '}, ' +
            '{"name": "data", "size": ' + $data + ', "max_size": ' + $room + '}'
        [Console]::Out.WriteLine('{"output": "' + $output + '", "severity": "' + $severity + '", "error": "' + $message +
            '", "sections": [' + $sections + ']}')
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
        Remove-DebugFiles $rest[1]
        if (-not $gdbBin) { $gdbBin = Join-Path $PSScriptRoot 'deps\bin' }
        if (-not (Test-Path -LiteralPath (Join-Path $gdbBin 'z80-unknown-elf-gdb.exe') -PathType Leaf)) {
            Write-Output 'Downloading the GDB for debugging'
            & (Join-Path $PSScriptRoot 'fetch-tools.ps1') gdb | ForEach-Object { [Console]::Out.WriteLine($_) }
            if ($LASTEXITCODE -ne 0) {
                [Console]::Error.WriteLine("sdcc.ps1: warning: failed to download the GDB (Start Debugging fails unless you specify another GDB)")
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
        } elseif (Test-Python) {
            $python = @('python')
        } elseif (Get-Command py -ErrorAction SilentlyContinue) {
            $python = @('py', '-3')
        }
        # The command may be missing also when it is specified. Get-Command cannot find a path with "[".
        if ($python.Length -eq 0 -or -not ((Test-Path -LiteralPath $python[0] -PathType Leaf) -or
                (Get-Command -Name $python[0] -ErrorAction SilentlyContinue))) {
            [Console]::Error.WriteLine("sdcc.ps1: warning: Python 3 not found; the ELF file for debugging is not created")
            exit 0
        }
        # Addresses over 64 KB cannot be in the ELF. The build fails in the check of the size after this (size).
        if ((Get-MemorySize ([IO.Path]::ChangeExtension($rest[0], '.noi'))) -gt 65280) { exit 0 }
        $pyargs = @()
        if ($python.Length -gt 1) { $pyargs = @($python[1..($python.Length - 1)]) }
        $env:PYTHONIOENCODING = 'utf-8'
        & $python[0] @pyargs (Join-Path $PSScriptRoot 'cdb2elf.py') @rest
        if ($LASTEXITCODE -ne 0) {
            [Console]::Error.WriteLine("sdcc.ps1: warning: failed to create the ELF file for debugging (exit code $LASTEXITCODE)")
        }
        exit 0
    }
    'export' {
        # Before the export: if the build did not create the .elf (missing, or made empty by Remove-DebugFiles),
        # delete the previous .elf and .gdb in the export folder (Arduino CLI only overwrites the files that were
        # created). The 4th part of the FQBN (the selections of the menus) is not in the name of the folder.
        if ($rest.Length -ne 3) { Fail "invalid arguments for export" }
        $old = [IO.Path]::Combine($rest[1], ($rest[2].Split(':')[0..2] -join '.'), [IO.Path]::GetFileName($rest[0]))
        $elf = New-Object IO.FileInfo($rest[0])
        if (-not ($elf.Exists -and $elf.Length) -and [IO.Directory]::Exists([IO.Path]::GetDirectoryName($old))) {
            Remove-DebugFiles $old
        }
        exit 0
    }
    default {
        Fail "unknown command: $cmd"
    }
}

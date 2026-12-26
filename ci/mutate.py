"""項目ごとに Core（か前提）を壊し、テストが失敗することを確かめる。usage: mutate.py <出力フォルダ> [id...]"""
import os, re, shutil, subprocess, sys, json, threading, time
from concurrent.futures import ThreadPoolExecutor
WIN=os.name=='nt'; R=os.environ.get('REPO') or os.getcwd(); OUT=os.path.abspath(sys.argv[1]); ONLY=[a for x in sys.argv[2:] for a in x.split()]
sys.stdout.reconfigure(encoding='utf-8')
RET=["実行/BdosInput","実行/BdosOutput","実行/Large","実行/StaticInit","実行/UserMain","実行/BDOS/examples/UserMain","書き込み/BDOS/examples/UserMain"]
TERM=["実行/BdosTerm","実行/Debug","実行/Loop","実行/StdLib","実行/multi_file-1","実行/BDOS/examples/HelloWorld","書き込み/BDOS/examples/HelloWorld","書き込み/multi_file-1"]
ALL=['Args','Registers','BdosInput','BdosOutput','BdosTerm','Debug','HelloWorld','Large','Loop','Runtime','StaticInit','Step','StdLib','UserMain','multi_file-1','BDOS/examples/HelloWorld','BDOS/examples/UserMain']
B=["ビルド/"+x for x in ALL]; L=["行の対応/"+x for x in ALL]; X=["実行/"+x for x in ALL]
DBG=["Debug","コマンドライン","ブレークポイントなし","末尾呼び出しの行","操作","スケッチの.cファイル","一時停止と実行中の操作","レジスタ","連打とデバッグ中の開始","MAMEの起動が遅いとき","1行ずつ","ステップオーバーとステップアウト","IDEが終わったとき"]
F=["取得の失敗/ツール","取得の失敗/ROM","取得の失敗/ビルドと書き込み"]
D=["デバッグ/"+x for x in DBG]; W=["書き込み/BDOS/examples/HelloWorld","書き込み/BDOS/examples/UserMain","書き込み/multi_file-1","書き込み/MAME内蔵デバッガ"]
SET=['設定/メニュー','設定/platform.local.txt','設定/run-cpm']+([] if WIN else ['設定/make'])
T='z80/tools/'; C='z80/variants/cpm/crt0.s'; S='z80/libraries/BDOS/src/'
# id: (説明, [(ファイル, 前, 後)], 環境変数, 失敗すべき項目)
M={
 'none':("壊さない（合格しなければならない）",[],{},[]),
 'crt0-return':("main() から戻っても CP/M に戻らない",[(C,"\tjp\t0x0000","1000$:\tjr\t1000$")],{},RET),
 'termcpm':("p_termcpm() が何もしない",[(S+'p_termcpm.c',"    bdos(0, 0);","")],{},TERM),
 'bss':("初期値なしの静的変数を 0 にしない",[(C,"\tld\tbc, #l__DATA\n","\tld\tbc, #0\n")],{},["実行/StaticInit"]),
 'init':("静的変数の初期値をコピーしない",[(C,"\tld\tbc, #l__INITIALIZER\n","\tld\tbc, #0\n")],{},["実行/StaticInit","実行/Loop"]),
 'loop-once':("loop() を 1 回しか呼ばない",[('z80/cores/z80/main.c',"    for (;;) {\n        loop();\n    }","    loop();")],{},["実行/HelloWorld","実行/Loop"]),
 'setup-twice':("setup() を 2 回呼ぶ",[('z80/cores/z80/main.c',"    setup();\n","    setup();\n    setup();\n")],{},["実行/HelloWorld","実行/Loop"]),
 'writestr-twice':("c_writestr() が 2 回表示する",[(S+'c_writestr.c',"    bdos(9, (unsigned int)s);","    bdos(9, (unsigned int)s);\n    bdos(9, (unsigned int)s);")],{},["実行/HelloWorld","実行/UserMain","実行/BDOS/examples/UserMain","書き込み/BDOS/examples/UserMain"]),
 'stat':("c_stat() がいつも 0 以外",[(S+'c_stat.c',"(unsigned char)bdos(11, 0)","1")],{},["実行/BdosInput"]),
 'readstr':("c_readstr() が読まない",[(S+'c_readstr.c',"    bdos(10, (unsigned int)buf);","    buf[1] = 0;")],{},["実行/BdosInput"]),
 'bdos-hl':("bdos() が HL を返さない",[(S+'bdos.c',"        ex   de, hl\n","")],{},["実行/BdosOutput","実行/BdosInput"]),
 'mkdisk':("ディスクイメージに 16 KB までしか入らない",[(T+'mkdisk.py',"            data = f.read()\n","            data = f.read()[:16384]\n")],{},["実行/Large"]),
 'dot-d':("ビルドのカレントフォルダに .d を作る",[(T+'sdcc.sh','if [ "$a" = "-MMD" ]; then','if false; then'),(T+'sdcc.sh','if [ "$prev" = "-MF" ]; then','if false; then'),(T+'sdcc.sh','|| [ "$a" = "-MF" ]; then','; then')],{},["ビルド/HelloWorld"]),
 'mame-cfg':("MAME の設定をカレントフォルダに作る",[(T+'run-cpm.sh','-cfg_directory "$cfg_dir"','')],{},["書き込み/multi_file-1"]),
 'link-all':("使わないライブラリの関数も .COM に入る",[('z80/libraries/BDOS/library.properties',"dot_a_linkage=true","dot_a_linkage=false")],{},["ビルド/HelloWorld","ビルド/BDOS/examples/UserMain"]),
 'rom-folder':("ROM を置く場所が違う",[(T+'fetch-rc2014.sh',".local/share}/Z80Core/roms",".local/share}/Z80Core/rom"),(T+'fetch-rc2014.sh',"default_dir=\"$HOME/Library/Application Support/Z80Core/roms","default_dir=\"$HOME/Library/Application Support/Z80Core/rom")],{},["ROMフォルダ"]),
 'c_read':("c_read() が働かない",[(S+'c_read.c','    return (char)bdos(1, 0);','    return 1;')],{},["実行/BdosInput"]),
 'c_write':("c_write() が働かない",[(S+'c_write.c','    bdos(2, (unsigned char)c);','    ;')],{},["実行/BdosOutput"]),
 'c_rawio':("c_rawio() が働かない",[(S+'c_rawio.c','    return (char)bdos(6, e);','    return 1;')],{},["実行/BdosInput"]),
 's_bdosver':("s_bdosver() が働かない",[(S+'s_bdosver.c','    return bdos(12, 0);','    return 1;')],{},["実行/BdosOutput"]),
 'max-size':("最大サイズを大きくしすぎる",[('z80/boards.txt',"maximum_size=52864","maximum_size=65000")],{},["ビルドの失敗/TooLarge"]),
 'cc-error':("コンパイルのエラーで失敗しない",[(T+'sdcc.sh','"${bin}sdcc" -c "$@" -o "$out"','"${bin}sdcc" -c "$@" -o "$out" 2>/dev/null || true')],{},["ビルドの失敗/UndefinedName"]),
 'lib-arch':("ライブラリの対応アーキテクチャが違う",[('z80/libraries/BDOS/library.properties',"architectures=z80","architectures=avr")],{},["スケッチ例"]),
 'elf':("デバッグ用の ELF を作れない",[(T+'cdb2elf.py',"def main(argv):\n","def main(argv):\n    return 1\n")],{},B+["エクスポート"]+L+D),
 'warning':("ビルドで SDCC の警告が出る",[('z80/libraries/BDOS/src/bdos.h',"#ifndef","#warning test\n#ifndef")],{},B),
 'no-link':("リンクに失敗する",[(T+'sdcc.sh','\t"${bin}sdcc" "$@" --nostdlib -L "$lib" -l z80\n','\tfalse\n')],{},B+X+W[:1]),
 'std-lib':("SDCC が探すフォルダの最初だけを見る",[(T+'sdcc.sh','\t\tif [ -f "$dir/z80.lib" ]; then','\t\tif [ "$dir" != libdir: ]; then'),(T+'sdcc.sh','\t[ -n "$lib" ] ||','\t: ||')],{},["標準ライブラリ"]),
 'autoboot':("「書き込み」でプログラムを実行しない",[(T+'run-cpm.sh','"CPM\\\\nA:$name\\\\n"','"CPM\\\\n"')],{},W),
 'cpm-name':("CP/M のファイル名から _ を除かない",[(T+'run-cpm.sh',' | tr -d _','')],{},["書き込み/multi_file-1"]),
 'menu-builtin':("メニューの「MAME 内蔵デバッガ」が効かない",[('z80/boards.txt',"builtin.upload.mame_flags=-debug","builtin.upload.mame_flags=")],{},["書き込み/MAME内蔵デバッガ"]),
 'menu-gdbstub':("メニューの「gdbstub」が効かない",[('z80/boards.txt',"mame_flags=-debug -debugger gdbstub -debugger_port 23946","mame_flags=")],{},["デバッグ/コマンドライン"]),
 'fullscreen':("書き込みとデバッグの MAME をウィンドウで開かない",[(T+'run-cpm.sh',"\t-window \\\n","")],{},["デバッグ/コマンドライン"]),
 'gdb-mame':(".gdb の mame コマンドのポートが違う",[(T+'cdb2elf.py','"--relay", str(port)]','"--relay", "1"]')],{},["デバッグ/コマンドライン"]),
 'line-off':("行の対応が 1 行ずれる",[(T+'cdb2elf.py',"        rows = sorted(per_file[fname], key=lambda r: r[0])","        rows = sorted(((a, n + 1) for a, n in per_file[fname]), key=lambda r: r[0])")],{},L+["デバッグ/Debug","デバッグ/コマンドライン","デバッグ/末尾呼び出しの行","デバッグ/操作","デバッグ/スケッチの.cファイル","デバッグ/一時停止と実行中の操作"]),
 'no-debug':("スケッチの行の記録がない",[('z80/platform.txt',"compiler.c.debug_flags=--debug","compiler.c.debug_flags=")],{},L),
 'registers':("MAME のレジスタの定義を差し替えない",[(T+'cdb2elf.py',"  set tdesc filename {tdesc}\n","")],{},["デバッグ/Debug","デバッグ/操作"]),
 'static':("static 変数がシンボル表にない",[(T+'cdb2elf.py',"        local_symbols += [v for _, v in sorted(statics[fname].items())]\n","")],{},["デバッグ/スケッチの.cファイル"]),
 'wait-cpm':("CP/M の起動を待たない",[(T+'cdb2elf.py',"  tbreak *0xD000\n  continue\nend\n","end\n")],{},["デバッグ/Debug","デバッグ/操作"]),
 'restart':("「再起動」が効かない",[('z80/platform.txt',"overrideRestartCommands.1=z80core-restart","overrideRestartCommands.1=-gdb-set confirm off")],{},["デバッグ/操作"]),
 'stop':("「停止」で MAME が終わらない",[(T+'mame-gdbserver.py',"    os._exit(main(sys.argv[1:]))","    main(sys.argv[1:])\n    time.sleep(60)"),(T+'mame-gdbserver.py',"            machine.kill()\n    return 0","            pass\n    return 0"),(T+'cdb2elf.py',"define hook-disconnect\n  kill\nend","")],{},["デバッグ/ブレークポイントなし","デバッグ/一時停止と実行中の操作","デバッグ/MAMEの起動が遅いとき","デバッグ/連打とデバッグ中の開始"]),
 'again':("デバッグ中の開始で、MAME を 2 つ起動する",[(T+'mame-gdbserver.py',"        if self.locks.take(self.sketch):\n","        if True:\n")],{},["デバッグ/連打とデバッグ中の開始"]),
 'close':("MAME を閉じてもデバッグが終わらない",[(T+'mame-gdbserver.py',"                    if link:\n                        link.finish()\n                        ended = True\n","")],{},["デバッグ/連打とデバッグ中の開始"]),
 'late-start':("起動の印を、MAME が起動してから出す",[(T+'mame-gdbserver.py','    say("started on port %d" % port)\n','    time.sleep(12)\n    say("started on port %d" % port)\n')],{},["デバッグ/MAMEの起動が遅いとき"]),
 'extra-stop':("ブレークポイントがなくても止まる",[('z80/platform.txt',"debug.cortex-debug.custom.overrideLaunchCommands.0=-gdb-set confirm off","debug.cortex-debug.custom.overrideLaunchCommands.0=-gdb-set confirm off\ndebug.cortex-debug.custom.runToEntryPoint=main")],{},["デバッグ/ブレークポイントなし","デバッグ/一時停止と実行中の操作"]),
 'gdb-broken':("前提：GDB が起動できない",[('GDB','','#!/bin/sh\necho broken >&2\nexit 1\n')],{},L+D),
 'gdb-none':("前提：GDB を取得できない",[('NOGDB','',''),(T+'fetch-tools.sh',"set -eu\n","set -eu\necho 'cannot download' >&2; exit 1\n")],{},B+L+D),
 'mame-none':("前提：MAME がない",[],{'Z80CORE_MAME':os.path.join(OUT,'nonexistent','mame')},X+W+D),
 'rom-none':("前提：ROM を取得できない",[(T+'fetch-rc2014.sh',"set -eu\n","set -eu\n[ \"$1\" = --print-dir ] || { echo 'cannot download' >&2; exit 1; }\n")],{'Z80CORE_ROM_DIR':os.path.join(OUT,'no-rom')},B+X+W+D),
}
exec(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),'mutdefs2.py'),encoding='utf-8').read())
W1={ # Windows では .ps1 を壊す
 'std-lib':[(T+'sdcc.ps1',"        Invoke-Tool 'sdcc' @($list.ToArray())","        $d = @(& (Tool 'sdcc') -mz80 --print-search-dirs | Where-Object { Test-Path -LiteralPath (Join-Path $_ 'z80.lib') })[0]\n        $c = [IO.Path]::GetFullPath($rest[$rest.Length - 1]) + '.lib2'; New-Item -ItemType Directory -Force $c | Out-Null; Copy-Item (Join-Path $d 'z80.lib') $c\n        $list.Add('-L'); $list.Add($c)\n        Invoke-Tool 'sdcc' @($list.ToArray())")],
 'cc-error':[(T+'sdcc.ps1',"                & (Tool 'sdcc') @($list.ToArray())\n                $code = $LASTEXITCODE","                & (Tool 'sdcc') @($list.ToArray()) 2>$null | Out-Null\n                $code = 0")],
 'no-link':[(T+'sdcc.ps1',"        Invoke-Tool 'sdcc' @($list.ToArray())","        exit 1")],
 'autoboot':[(T+'run-cpm.ps1',"('CPM\\nA:' + $name + '\\n')","'CPM\\n'")],
 'cpm-name':[(T+'run-cpm.ps1',".Replace('_', '')","")],
 'fullscreen':[(T+'run-cpm.ps1'," -skip_gameinfo -window "," -skip_gameinfo ")],
 'gdb-none':[('NOGDB','',''),(T+'fetch-tools.ps1',"$ErrorActionPreference = 'Stop'\n","$ErrorActionPreference = 'Stop'\n[Console]::Error.WriteLine('cannot download'); exit 1\n")],
 'rom-none':[(T+'fetch-rc2014.ps1',"$commit = '6eea","[Console]::Error.WriteLine('cannot download'); exit 1\n$commit = '6eea")],
}
if WIN:
    W1['dot-d']=[(T+'sdcc.ps1',"\nswitch ($cmd) {\n","\nif ($cmd -eq 'cc') { [IO.File]::WriteAllText((Join-Path (Get-Location) 't.d'), '') }\nswitch ($cmd) {\n")]   # Windows の SDCC は -MMD でも .d をカレントフォルダに作らない
    W1['mame-cfg']=[(T+'run-cpm.ps1'," -cfg_directory $cfgdir","")]
    W1['rom-folder']=[(T+'fetch-rc2014.ps1',"'Z80Core') 'roms'","'Z80Core') 'rom'")]
    for k,e in W1.items(): M[k]=(M[k][0],e)+M[k][2:]
M['control']=("壊さない。この実行のすべての壊し方と同じ項目が、合格しなければならない",[],{},[]); CONTROL=[]
lock=threading.Lock()
def run(id):
    desc,edits,env,want=M[id]; d=os.path.join(OUT,id); os.makedirs(d)
    for f in ('Makefile','README.md','.env.example','scripts','tests','z80'):
        shutil.copytree(f'{R}/{f}',f'{d}/{f}',symlinks=True) if os.path.isdir(f'{R}/{f}') else shutil.copy(f'{R}/{f}',f'{d}/{f}')
    shutil.copytree(R+'/build/test-cpm/data',d+'/build/test-cpm/data',symlinks=True)
    os.path.exists(R+'/build/test-cpm/sdcc/deps') and shutil.copytree(R+'/build/test-cpm/sdcc',d+'/build/test-cpm/sdcc',symlinks=True)
    for f,a,b in edits:
        if f=='GDB': os.makedirs(d+'/z80/tools/deps/bin',exist_ok=True); g=d+'/z80/tools/deps/bin/z80-unknown-elf-gdb'+('.exe' if WIN else ''); os.path.exists(g) and os.remove(g); open(g,'w').write(b); os.chmod(g,0o755); continue
        if f=='NOGDB': os.path.exists(d+'/z80/tools/deps') and os.rename(d+'/z80/tools/deps',d+'/deps-removed'); continue
        p=d+'/'+f; s=open(p,encoding='utf-8').read()
        if s.count(a)<1: return id,'BAD MUTATION: not found '+f+': '+a,[]
        open(p,'w',encoding='utf-8',newline='\n').write(s.replace(a,b,1))
    e=dict(os.environ,**env); e.pop('PYTHONUNBUFFERED',None)
    port="デバッグ/コマンドライン" in (want or CONTROL)
    if port: lock.acquire()
    try: r=subprocess.run([sys.executable,'scripts/test-cpm.py']+(want or id=='control' and CONTROL or ['ビルド/HelloWorld','行の対応/HelloWorld','実行/HelloWorld','デバッグ/Debug','書き込み/multi_file-1','書き込み/MAME内蔵デバッガ','ビルドの失敗/TooLarge','ビルドの失敗/UndefinedName','スケッチ例','エクスポート','ROMフォルダ']),cwd=d,env=e,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
    finally:
        if port: lock.release()
    o=r.stdout.decode('utf-8','replace'); open(d+'/test.txt','w',encoding='utf-8').write(o)
    failed=set(re.findall(r'^\[\d+/\d+\] FAIL: (.+?)（[\d.]+ 秒）',o,re.M))
    miss=[w for w in want if w not in failed]
    if want and r.returncode==0: miss.append('終了コードが 0')
    if not want and (r.returncode or failed): miss.append('壊していないのに失敗：%s'%sorted(failed))
    ev=[l for l in o.splitlines() if re.match(r'\[\d+/\d+\] (PASS|FAIL)',l) or l.startswith('passed:')]
    if miss: ev+=['----']+o.splitlines()[-150:]
    if not os.environ.get('KEEP'):
        for x in ('z80','build','scripts','tests','deps-removed'): shutil.rmtree(d+'/'+x,ignore_errors=True)
    return id,desc+'\n     '+'\n     '.join(ev),miss
if __name__=='__main__':
    t0=time.time(); ids=[i for i in ONLY if i in M] or list(M); print('この OS にはない壊し方：',[i for i in ONLY if i not in M]); covered=set(); bad=0
    CONTROL.extend(sorted({w for i in ids for w in M[i][3]})); ids=['control']*bool(CONTROL)+[i for i in ids if i!='control']
    with ThreadPoolExecutor(int(os.environ.get('JOBS','3'))) as ex:
        for id,desc,miss in ex.map(run,ids):
            print(('OK  ' if not miss and not desc.startswith('BAD') else 'NG  ')+id,desc,'／失敗しなかった：'+' '.join(miss) if miss else '',flush=True)
            covered|=set(M[id][3])-set(miss); bad+=bool(miss) or desc.startswith('BAD')
    everything=set(B+L+X+D+W+F+["標準ライブラリ","エクスポート","スケッチ例","ROMフォルダ","ビルドの失敗/TooLarge","ビルドの失敗/UndefinedName"]+SET)
    print('壊して失敗を確かめた項目：%d / %d'%(len(covered&everything),len(everything)),'残り：',sorted(everything-covered)); print('%.0f 秒'%(time.time()-t0))
    sys.exit(1 if bad else 0)

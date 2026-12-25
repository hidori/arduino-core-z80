"""Boards Manager の導入のテスト（scripts/test-package.py）を、インストールした Core を壊して動かし、失敗することを確かめる。
usage: mutpkg.py <work> <files> <組の番号>"""
import importlib.util, io, json, os, re, shutil, sys, contextlib, tarfile, time
sys.stdout.reconfigure(encoding='utf-8')
R=os.getcwd(); WIN=os.name=='nt'
spec=importlib.util.spec_from_file_location('tp',os.path.join(R,'scripts','test-package.py')); tp=importlib.util.module_from_spec(spec); spec.loader.exec_module(tp)
tc,dc=tp.test_cpm,tp.debugcheck
work,files,group=os.path.abspath(sys.argv[1]),os.path.abspath(sys.argv[2]),sys.argv[3]
os.makedirs(work,exist_ok=True); V=tp.OLD_VERSION
results=[]
def report(ok,name,what,detail=''):
    results.append(ok); print(('OK  ' if ok else 'NG  ')+name+' '+what+('\n     '+detail.replace('\n','\n     ') if detail else ''),flush=True)
def expect(name,what,fn,regex):
    buf=io.StringIO(); err=None; t0=time.time()
    with contextlib.redirect_stdout(buf):
        try: fn()
        except (tp.Failure,dc.DebugError) as e: err=str(e)
    out=buf.getvalue()+('\nFAIL: '+err if err else '')
    if regex is None: report(err is None and 'ERROR' not in out,name,what,'' if err is None else out[-3000:]); return
    m=err is not None and re.search(regex,out)
    line=next((l for l in out.splitlines() if re.search(regex,l)),'') if m else ''
    report(bool(m),name,what+'（%.0f 秒）'%(time.time()-t0),line[:300] if m else out[-3000:])
class patched:
    def __init__(self,base,edits): self.base,self.edits=base,edits; self.old={}
    def __enter__(self):
        for f,a,b in self.edits:
            p=os.path.join(self.base,f); s=open(p,'rb').read(); self.old.setdefault(p,s)
            a,b=a.encode(),b.encode(); s=open(p,'rb').read(); a,b=(a.replace(b'\n',b'\r\n'),b.replace(b'\n',b'\r\n')) if b'\r\n' in s else (a,b); assert s.count(a)>=1,(f,a); open(p,'wb').write(s.replace(a,b,1))
    def __exit__(self,*x):
        for p,s in self.old.items(): open(p,'wb').write(s)
tp.make_local_index(files,work); tp.serve(os.path.join(work,'www'))
url='http://127.0.0.1:%d/%s'%(tp.SERVER_PORT,tp.INDEX)
def tester(name):
    w=os.path.join(work,name); os.makedirs(w,exist_ok=True); shutil.copytree(os.path.join(work,'www'),os.path.join(w,'www'),dirs_exist_ok=True)
    t=tp.Tester(w,url,False); t.lock(); return t
def rebuild(name,edits):   # z80-tools を壊したものを配る
    www=os.path.join(work,'www'); idx=json.load(open(os.path.join(www,tp.INDEX),encoding='utf-8')); tool=idx['packages'][0]['tools'][-1]
    a=tool['systems'][0]['archiveFileName']; src=os.path.join(files,a); dst=os.path.join(www,a)
    with tarfile.open(src) as s, tarfile.open(dst,'w:bz2') as d:
        for i in s:
            data=s.extractfile(i).read()
            for f,x,y in edits:
                if i.name.endswith('/'+f): assert x.encode() in data,(f,x); data=data.replace(x.encode(),y.encode(),1)
            i.size=len(data); d.addfile(i,io.BytesIO(data))
    bp=tp.load('build_package','build-package.py')
    for e in tool['systems']: e.update(bp.file_entry(dst,'http://127.0.0.1:%d/%s'%(tp.SERVER_PORT,a)))
    json.dump(idx,open(os.path.join(www,tp.INDEX),'w',encoding='utf-8'))
def install(t):
    t.run(['core','update-index'],'update-index')
    o=t.run(['core','install','--run-post-install','%s@%s'%(tp.CORE,V)],'install',timeout=1800)
    if 'WARNING' in o: raise tp.Failure('post_install が失敗しました\n'+o[-3000:])
    if not t.has_tools(): raise tp.Failure('インストールのときに、ツールがダウンロードされませんでした')
P='platform.txt'
SH,RUN,ROM=('tools/sdcc.ps1','tools/run-cpm.ps1','tools/fetch-rc2014.ps1') if WIN else ('tools/sdcc.sh','tools/run-cpm.sh','tools/fetch-rc2014.sh')
w=lambda a,b: b if WIN else a
if group=='1':
    post=w('post_install.sh','post_install.bat'); call=w('exec sh "$(dirname "$0")/fetch-tools.sh"','call "%~dp0fetch-tools.bat"')
    rebuild('a',[(post,call,w('exit 0','ver >nul'))]); expect('post-install-none','インストールのときにツールを取得しない',lambda: install(tester('a')),'ツールがダウンロードされませんでした')
    rebuild('b',[(post,call,w('exit 1','cmd /c exit 1'))]); expect('post-install-fail','インストールのときのツールの取得に失敗する',lambda: install(tester('b')),'post_install が失敗しました')
    if WIN: rebuild('c',[(post,'chcp 65001 >nul','ver >nul')]); expect('post-install-codepage','インストールのときの表示が UTF-8 でない',lambda: install(tester('Jürgen 十河')),'UTF-8 でない文字')
    rebuild('d',[]); t=tester('main'); expect('none-install','壊さない（合格しなければならない）',lambda: install(t),None)
    core=t.core_dir(V)
    t.remove_tools(); hello=os.path.join(core,'libraries','BDOS','examples','HelloWorld')
    with patched(core,[(SH,*w(('sh "$fetch" >&2 ||','false ||'),("& $fetch | ForEach-Object { [Console]::Error.WriteLine($_) }","cmd /c exit 1")))]): expect('first-build','最初のビルドでツールを取得できない',lambda: t.compile(hello,'m0'),'arduino-cli が失敗しました')
if group=='4':
    t=tester('main'); install(t); core=t.core_dir(V)
    with patched(core,[(SH,*w(('tools=$(cd "$(dirname "$0")" && pwd)','tools=$(cd "$(dirname "$0")" && pwd); : >"$tools/x.tmp"'),("        if (-not $gdbBin) {","        [IO.File]::WriteAllText((Join-Path $PSScriptRoot 'x.tmp'), '')\n        if (-not $gdbBin) {")))]): expect('tree','Core のフォルダに書き込む',lambda: t.check(V,'tree'),'Core のフォルダの中身が変わりました')
    t.errors=0; os.remove(os.path.join(core,'tools','x.tmp'))
    t.cwd=os.path.join(t.work,'cwd'); os.mkdir(t.cwd)
    with patched(core,[(SH,*w(('size)\n','size)\n\t: >x.tmp\n'),("    'size' {\n","    'size' {\n        [IO.File]::WriteAllText((Join-Path (Get-Location).Path 'x.tmp'), '')\n")))]): expect('cwd','カレントフォルダにファイルを作る',lambda: t.check(V,'cwd'),'カレントフォルダにファイルができました')
if group in '23':
    t=tester('main'); install(t); core=t.core_dir(V)
    if group=='3': t.lock()
    sk=os.path.join(t.work,'sketches'); os.makedirs(sk,exist_ok=True)
    def sketch(name,src):
        d=os.path.join(sk,name); os.path.isdir(d) or shutil.copytree(src,d); return d
    ex=os.path.join(core,'libraries','BDOS','examples'); T=os.path.join(R,'tests','cpm')
    new=os.path.join(sk,'sketch_dec24a'); os.makedirs(new,exist_ok=True); shutil.copy(os.path.join(ex,'HelloWorld','HelloWorld.ino'),os.path.join(new,'sketch_dec24a.ino'))
    hello=sketch('example/HelloWorld',os.path.join(ex,'HelloWorld')); multi=sketch('multi_file-1',T+'/multi_file-1'); debug=sketch('Debug',T+'/Debug'); loop=sketch('HelloWorld',T+'/HelloWorld'); std=sketch('StdLib',T+'/StdLib'); um=sketch('UserMain',os.path.join(ex,'UserMain'))
    exp=lambda n: os.path.join(R,'tests','examples','BDOS',n,'expected.txt')
    n=[0]
    def build(s): n[0]+=1; return t.compile(s,'m%d'%n[0])[0]
    def up(s,e): return lambda: t.upload(s,build(s),e,'m%d'%n[0])
    def dbg(s,sc): return lambda: t.debug(sc.__name__,s,build(s),sc,'m%d'%n[0])
    def m(name,what,edits,fn,regex):
        with patched(core,edits): expect(name,what,fn,regex)
if group=='2':
    m('none','壊さない（合格しなければならない）',[],lambda: [f() for f in (up(new,exp('HelloWorld')),up(um,exp('UserMain')),up(std,T+'/StdLib/expected.txt'),dbg(debug,tc.scenario_operations))],None)
    auto=(RUN,*w(('"CPM\\\\nA:$name\\\\n"','"CPM\\\\n"'),("('CPM\\nA:' + $name + '\\n')","'CPM\\n'")))
    for s,e in ((new,exp('HelloWorld')),(um,exp('UserMain')),(std,T+'/StdLib/expected.txt')): m('autoboot '+os.path.basename(s),'「書き込み」でプログラムを実行しない',[auto],up(s,e),'画面|出力')
    m('sdcc-other','インストールされた SDCC を使わない',[(P,'compiler.path={runtime.tools.z80-tools.path}/deps/bin/','compiler.path=')],lambda: build(hello),'一緒にインストールされた SDCC を使っていません|arduino-cli が失敗しました')
    m('mame-other','インストールされた MAME を使わない',[(P,'tools.mame.default_mame'+w('=','.windows=')+'{runtime.tools.z80-tools.path}','tools.mame.default_mame'+w('=','.windows=')+'{runtime.platform.path}')],lambda: t.upload(hello,build(hello),exp('HelloWorld'),'mame',env=t.env),'arduino-cli が失敗しました')
    m('gdb-other','インストールされた GDB を使わない',[(P,'debug.toolchain.path={runtime.tools.z80-tools.path}/deps/bin/','debug.toolchain.path={runtime.platform.path}/tools/deps/bin/')],dbg(debug,tc.scenario_operations),'GDB を使っていません'); shutil.rmtree(os.path.join(core,'tools','deps'),ignore_errors=True)
    m('warning','ビルドの出力に警告が出る',[('libraries/BDOS/src/bdos.h','#ifndef','#warning test\n#ifndef')],lambda: (build(hello),t.errors and (_ for _ in ()).throw(tp.Failure('ERROR が %d 件'%t.errors))),'ビルドの出力にエラーか警告があります'); t.errors=0
    m('entry','ブレークポイントがなくても止まる',[(P,'debug.cortex-debug.custom.overrideLaunchCommands.0=','debug.cortex-debug.custom.runToEntryPoint=main\ndebug.cortex-debug.custom.overrideLaunchCommands.0=')],dbg(hello,tc.scenario_no_breakpoint),'ブレークポイントがないのに')
    m('line-rank','末尾呼び出しの行が違う',[('tools/cdb2elf.py','                    return (2, line)','                    return (-1, line)')],dbg(hello,tc.scenario_tail_call),'FAIL')
    m('static','static 変数がシンボル表にない',[('tools/cdb2elf.py','        local_symbols += [v for _, v in sorted(statics[fname].items())]\n','')],dbg(multi,tc.scenario_tab),'FAIL')
    m('restart','「再起動」が効かない',[(P,'overrideRestartCommands.1=z80core-restart','overrideRestartCommands.1=-gdb-set confirm off')],dbg(debug,tc.scenario_operations),'FAIL')
    m('registers','MAME のレジスタの定義を差し替えない（一時停止）',[('tools/cdb2elf.py','  set tdesc filename {tdesc}\n','')],dbg(loop,tc.scenario_running),'FAIL')
    m('again','デバッグ中の開始で、MAME を 2 つ起動する',[('tools/mame-gdbserver.py','        if self.locks.take(self.sketch):\n','        if True:\n')],dbg(debug,tc.scenario_again),'FAIL')
if group=='3':
    s=lambda: t.settings(V)
    m('none-settings','壊さない（合格しなければならない）',[],s,None)
    m('env-rom','Z80CORE_ROM_DIR が効かない',[(ROM,*w(('default_dir=${Z80CORE_ROM_DIR:-$default_dir}',':'),('$RomDir = $env:Z80CORE_ROM_DIR','$RomDir = $env:Z80CORE_X')))],s,'環境変数 Z80CORE_ROM_DIR か')
    m('env-python','Z80CORE_PYTHON が効かない',[(SH,*w(('${Z80CORE_PYTHON:-${default_python:-python3}}','${default_python:-python3}'),('elseif ($env:Z80CORE_PYTHON) {','elseif ($env:Z80CORE_X) {')))],s,'環境変数 Z80CORE_ROM_DIR か')
    m('env-mame','Z80CORE_MAME が効かない',[(RUN,*w(('${Z80CORE_MAME:-$default_mame}','$default_mame'),('$mame = $env:Z80CORE_MAME','$mame = $env:Z80CORE_X')))],s,'Z80CORE_MAME が効いていません|画面|arduino-cli が失敗')
    m('local-rom','tools.mame.rom_dir が効かない',[(P,'"--rom-dir={tools.mame.rom_dir}" "--gdb-dir','"--rom-dir=" "--gdb-dir')],s,'tools.mame.rom_dir か')
    m('local-python','tools.mame.python が効かない',[(P,'elf "--python={tools.mame.python}"','elf "--python="')],s,'tools.mame.rom_dir か')
    m('local-mame','tools.mame.mame が効かない',[(RUN,*w(('--mame=*) opt_mame=${1#--mame=} ;;','--mame=*) ;;'),("$optMame = $a.Substring(7)","$optMame = ''")))],s,'arduino-cli が失敗しました|tools.mame.mame が')
    m('local-gdb','debug.cortex-debug.custom.gdbPath が効かない',[(P,'debug.cortex-debug.custom.gdbPath={tools.gdb.path}','debug.cortex-debug.custom.gdbPath={tools.gdb.path}\ndebug.cortex-debug.custom.gdbPath.%s={tools.gdb.path}'%{'win32':'windows','darwin':'macosx','linux':'linux'}[sys.platform])],s,'gdbPath が効いていません')
    m('local-sdcc','compiler.path が効かない',[(SH,*w(('bin=${1#--bin=}','bin=$(ls -d "$(dirname "$0")"/../../../../tools/z80-tools/*/deps/bin)/'),("$bin = $rest[0].Substring(6)","$bin = (Get-Item (Join-Path $PSScriptRoot '..\\..\\..\\..\\tools\\z80-tools\\*\\deps\\bin')).FullName + '\\'")))],s,'compiler.path が効いていません|arduino-cli が失敗しません')
print('OK %d / %d'%(sum(results),len(results))); sys.exit(0 if all(results) else 1)

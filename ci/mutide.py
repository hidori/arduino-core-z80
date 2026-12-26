"""IDE のテストの項目ごとに、Core（かインデックス）を壊し、失敗することを確かめる。
mutide.py apply <id>            今の作業ツリーを壊して、files/ にパッケージを作る
mutide.py check <id> <ログ>     失敗すべき項目が、すべて失敗したかを調べる"""
import os, re, subprocess, sys
sys.stdout.reconfigure(encoding='utf-8')
mode, id, *rest = sys.argv[1:]
sys.argv=[sys.argv[0],'/tmp/x']
exec(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),'mutate.py'),encoding='utf-8').read().split("if WIN:\n    W1['dot-d']")[0])
P_='z80/platform.txt'
BPS=['2 つ目のタブのブレークポイント','デバッグを開始すると','ステップイン','ステップオーバーすると','ステップアウト','止まっている間に追加した','ブレークポイントを外して','実行中に再起動','止まっている間に再起動','「Reset device」']
START=['ミリ秒ごとに 5 回','ミリ秒ごとに 2 回','ミリ秒ごとに 4 回','デバッグ中に「デバッグを開始」','停止してすぐ開始','0.8 秒後に停止し、すぐ','2.5 秒後に停止し、すぐ','5 秒後に停止し、すぐ','デバッグ中にソースを変えて']
STOPS=['停止すると、MAME が終わる（','停止すると、MAME が終わる（2）','の 1 秒後に停止すると','の 2.5 秒後に停止すると','の 5 秒後に停止すると']
V={
 'index':([], ['ボードマネージャーで']),
 'index-none':([('scripts/test-package.py','        print(url, flush=True)','        print(url.replace("8765/", "8765/none/"), flush=True)')], ['環境設定に URL']),
 'post-install':([(T+'post_install.sh','exec sh "$(dirname "$0")/fetch-tools.sh"','exit 0')], ['ボードマネージャーで']),
 'board':([('z80/boards.txt','cpm.name=Generic CP/M','cpm.name=Generic CPM')], ['multi_file-1 を開いて']),
 'ls':([], ['multi_file-1 を開いて']),
 'port':([('z80/boards.txt','cpm.upload.wait_for_upload_port=true\n','')], ['multi_file-1 を書き込む']),
 'console':(M['tdesc'][1], ['エラーと警告がない','エラーと警告がない（2）']),
 'warning':(M['warning'][1], ['multi_file-1 を検証','StdLib を検証','Debug を検証']),
 'output':(M['autoboot'][1]+M['static'][1]+[(P_,'recipe.objcopy.hex.pattern=','#recipe.objcopy.hex.pattern=')], ['multi_file-1 を書き込む','StdLib を書き込む','2 つ目のタブの','コンパイルしたファイル']),
 'line-off':(M['line-off'][1], [x for x in BPS if x not in ('ステップオーバーすると','ステップアウト')]+START+['実行中に MAME を閉じる','止まっている間に MAME を閉じる','「書き込み」の MAME を開いた','デバッグ中に IDE を閉じる']),
 'gdb-path':([(P_,'debug.cortex-debug.custom.gdbPath={tools.gdb.path}','debug.cortex-debug.custom.gdbPath=/nonexistent/gdb')], BPS+START+STOPS[:3]+['ウォッチ式','レジスタの値']),
 'stop':(M['stop'][1], STOPS+['デバッグ中に IDE を閉じる']),
 'again':(M['again'][1], START[:4]),
 'close':(M['close'][1], ['実行中に MAME を閉じる','止まっている間に MAME を閉じる']),
 'vars':(M['restart'][1]+[(T+'cdb2elf.py','[] if addr is not None else variables.find(sym)','[]')]+M['registers'][1], ['ウォッチ式','ステップオーバーすると','実行中に再起動','止まっている間に再起動','「Reset device」']),
 'old-program':([(T+'mame-gdbserver.py','self.program = sketch, sketch + "\\n" + program','self.program = sketch, sketch + "\\n"')], ['デバッグ中にソースを変えて']),
}
edits,want=V[id]
if mode=='apply':
    for f,a,b in edits:
        s=open(f,encoding='utf-8',newline='').read(); assert a in s,(f,a)
        open(f,'w',encoding='utf-8',newline='').write(s.replace(a,b,1))
    if id=='ls':  # スケッチの補完などをする clangd が、起動しても続かないようにする
        subprocess.Popen(['sh','-c','while sleep 1; do pkill -x "clangd|clangd.main"; done'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
    subprocess.run(['git','diff','--stat'])
    subprocess.run([sys.executable,'scripts/build-package.py','--out','files'],check=True)
    if id=='index':
        import json; p='files/package_z80core_index.json'; j=json.load(open(p)); j['packages'][0]['maintainer']=1; json.dump(j,open(p,'w'))   # 型が違うので、IDE が読めない
else:
    o=open(rest[0],encoding='utf-8',errors='replace').read()
    res=re.findall(r'^\[\d+\] (PASS|FAIL): (.+)$',o,re.M); bad=0
    for w in want:
        r=[a for a,n in res if w in n]; ok=bool(r) and 'PASS' not in r; bad+=not ok
        print('OK ' if ok else 'NG ',id,w,r)
    print('失敗した項目：',sum(a=='FAIL' for a,_ in res),'/',len(res)); sys.exit(1 if bad else 0)

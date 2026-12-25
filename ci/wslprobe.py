"""WSL の、待ち受けの重複・ロック・接続の動作を調べる"""
import socket, fcntl, os, tempfile, select, time
def L(fam,a,reuse=1):
    s=socket.socket(fam); s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,reuse); s.bind(a); s.listen(1); return s
for fam,h in ((socket.AF_INET,'127.0.0.1'),(socket.AF_INET6,'::1')):
    for reuse in (1,0):
        try:
            a=L(fam,(h,0),reuse); p=a.getsockname()[1]
        except OSError as e: print(h,'listen 失敗',e); continue
        try: b=L(fam,(h,p),reuse); print(h,'reuse',reuse,'同じポートで 2 つ目の listen：できる'); 
        except OSError as e: print(h,'reuse',reuse,'同じポートで 2 つ目の listen：できない',e)
        c=socket.create_connection((h,p)); r=select.select([a],[],[],2)[0]; print('  accept できる：',bool(r))
        if r:
            g=a.accept()[0]; a.close()
            try: d=L(fam,(h,p),reuse); print('  接続が残っていて待ち受けだけ閉じた後の listen：できる')
            except OSError as e: print('  閉じた後の listen：できない',e)
            try: x=socket.create_connection((h,p),2); print('  その後の接続：できる')
            except OSError as e: print('  その後の接続：',e)
# fork した子とのバイト単位のロック
f=tempfile.NamedTemporaryFile(); fd=os.open(f.name,os.O_RDWR); fcntl.lockf(fd,fcntl.LOCK_EX|fcntl.LOCK_NB,1,1000000007,0)
if os.fork()==0:
    n=0; g=os.open(f.name,os.O_RDWR)
    for i in range(20000):
        for off in (1000000007,5):
            try: fcntl.lockf(g,fcntl.LOCK_EX|fcntl.LOCK_NB,1,off,0); fcntl.lockf(g,fcntl.LOCK_UN,1,off,0); n+=off!=5
            except OSError: n+=0
    print('他のプロセスのロックを取れた回数（0 が正しい）：',n,flush=True); os._exit(0)
os.wait()
def child(take):
    r=os.fork()
    if r==0:
        try: take(); os._exit(1)
        except OSError: os._exit(0)
    return os.waitstatus_to_exitcode(os.waitpid(r,0)[1])==0
for d in ('/tmp',os.path.expanduser('~')):
    p=os.path.join(d,'probe.lock')
    for off in (0,5,1000000007):
        a=os.open(p,os.O_RDWR|os.O_CREAT); fcntl.lockf(a,fcntl.LOCK_EX|fcntl.LOCK_NB,1,off,0)
        print(d,'fcntl offset',off,'ほかのプロセスは取れない：',child(lambda: fcntl.lockf(os.open(p,os.O_RDWR),fcntl.LOCK_EX|fcntl.LOCK_NB,1,off,0))); os.close(a)
    a=os.open(p,os.O_RDWR); fcntl.lockf(a,fcntl.LOCK_EX|fcntl.LOCK_NB); print(d,'fcntl 全体',child(lambda: fcntl.lockf(os.open(p,os.O_RDWR),fcntl.LOCK_EX|fcntl.LOCK_NB))); os.close(a)
    a=os.open(p,os.O_RDWR); fcntl.flock(a,fcntl.LOCK_EX|fcntl.LOCK_NB); print(d,'flock',child(lambda: fcntl.flock(os.open(p,os.O_RDWR),fcntl.LOCK_EX|fcntl.LOCK_NB))); os.close(a); os.unlink(p)

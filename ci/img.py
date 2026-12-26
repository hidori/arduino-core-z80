import sys,os,base64
d=sys.argv[1]
sys.stdout.reconfigure(encoding='utf-8')
p=os.path.join(d,'ide.log')
if os.path.exists(p):
    import re
    L=[l for l in open(p,encoding='utf-8',errors='replace') if re.search(r'language|clangd|EPIPE|ERROR|WARN',l)]
    for l in L[-250:]: print('IDELOG',l.rstrip()[:400])
for r,_,fs in sorted(os.walk(d)):
    for n in sorted(fs):
        if n.endswith(('.jpg','.png')):
            b=base64.b64encode(open(os.path.join(r,n),'rb').read()).decode()
            k=os.path.relpath(os.path.join(r,n),d).replace(os.sep,'_')
            for i in range(0,len(b),4000): print('IMG',k,i//4000,b[i:i+4000])

import sys,os,base64
sys.stdout.reconfigure(encoding='utf-8')
for d,_,fs in sorted(os.walk(sys.argv[1])):
    if '/data' in d.replace(os.sep,'/') or 'sketchbook' in d: continue
    for f in sorted(fs):
        p=os.path.join(d,f); r=os.path.relpath(p,sys.argv[1]).replace(os.sep,'/')
        if f.endswith('.png'):
            b=base64.b64encode(open(p,'rb').read()).decode()
            for i in range(0,len(b),4000): print('IMG',r.replace('/','__').replace(' ','_'),i//4000,b[i:i+4000])
        elif f.endswith('.log') or f in('output.txt','mame-args.txt'):
            t=open(p,encoding='utf-8',errors='replace').read(); print('@@@@ '+r+' (%d)'%len(t)); print(t[-20000:])

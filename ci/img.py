import sys,os,base64
d=sys.argv[1]
for r,_,fs in sorted(os.walk(d)):
    for n in sorted(fs):
        if n.endswith(('.jpg','.png')):
            b=base64.b64encode(open(os.path.join(r,n),'rb').read()).decode()
            k=os.path.relpath(os.path.join(r,n),d).replace(os.sep,'_')
            for i in range(0,len(b),4000): print('IMG',k,i//4000,b[i:i+4000])

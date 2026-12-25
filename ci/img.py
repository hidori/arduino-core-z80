import sys,os,base64
d=sys.argv[1]
for n in sorted(os.listdir(d)):
    if n.endswith('.jpg'):
        b=base64.b64encode(open(os.path.join(d,n),'rb').read()).decode()
        for i in range(0,len(b),4000): print('IMG',n,i//4000,b[i:i+4000])

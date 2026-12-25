import importlib.util,sys,os,time,shutil
R=os.getcwd(); sys.path.insert(0,os.path.join(R,'scripts'))
spec=importlib.util.spec_from_file_location('tp',os.path.join(R,'scripts','test-package.py')); t=importlib.util.module_from_spec(spec); spec.loader.exec_module(t)
print(t.make_local_index(sys.argv[1],sys.argv[2]),t.SERVER_PORT,flush=True); t.serve(os.path.join(sys.argv[2],'www'))
while True: time.sleep(60)

"""公開しているインデックスから今のリリースを入れ、ビルドと書き込みを確かめる：released.py <作業フォルダ> <URL>"""
import importlib.util, os, shutil, sys
sys.stdout.reconfigure(encoding="utf-8")
R = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
s = importlib.util.spec_from_file_location("tp", os.path.join(R, "scripts", "test-package.py"))
tp = importlib.util.module_from_spec(s); s.loader.exec_module(tp)
work, url = os.path.abspath(sys.argv[1]), sys.argv[2]
os.makedirs(work, exist_ok=True)
tp.UPLOAD_OUTPUT = '.'      # 0.0.3 は、Linux で音のエラーを表示する（直したが、公開はしていない）。画面だけを確かめる
t = tp.Tester(work, url, True); t.lock()
t.run(["core", "update-index"], "update-index")
out = t.run(["core", "install", "--run-post-install", tp.CORE], "install", timeout=1800)
print(out[-1500:])
v = os.listdir(os.path.dirname(t.core_dir("")))[0]
print("版:", v, "ツール:", t.has_tools())
hello = os.path.join(work, "HelloWorld")
shutil.copytree(os.path.join(t.core_dir(v), "libraries", "BDOS", "examples", "HelloWorld"), hello)
build, out = t.compile(hello, "released"); print(out[-800:])
t.upload(hello, build, os.path.join(R, "tests", "examples", "BDOS", "HelloWorld", "expected.txt"), "released")
print("PASS: released", v)

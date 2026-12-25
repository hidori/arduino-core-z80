#!/usr/bin/env python3
"""Boards Manager で配布する Core の導入テスト。

scripts/build-package.py で作ったものを、利用者と同じく Arduino CLI でインストールし、
ビルド、MAME での実行（「書き込み」）、GDB でのデバッグ、Core の更新を確かめる。
SDCC・MAME・GDB・Python 3 は、Core と一緒にインストールされる z80-tools が、配布元からダウンロードしたものを使う。

使い方：
  scripts/test-package.py --work <ディレクトリ> --files <ディレクトリ> install
      インデックスとアーカイブ（<files>）をこの PC の HTTP サーバーで配り、古い版（内容は同じで、版だけ
      0.0.0 にしたもの）をインストールして確かめる。ツールは、IDE と同じく、インストールのときに
      ダウンロードする（post_install）。その後ツールを消し、post_install が失敗したときと同じく、
      最初のビルドのときにダウンロードされることも確かめる。
  scripts/test-package.py --work <ディレクトリ> --files <ディレクトリ> upgrade
      install の続き。新しい版に更新して、もう一度確かめる。インターネットにつながらない状態で実行する
      （ツールと ROM を取得し直さず、Core を更新しても動くことを確かめるため。つながるときはエラーにする）。
  scripts/test-package.py --work <ディレクトリ> --url <インデックスの URL> public
      公開したインデックスからインストールして確かめる。post_install を実行せず、最初のビルドのときに
      ツールがダウンロードされることも確かめる（CLI は、端末につながっていないと post_install を実行しない）。

確かめること：
  - 書き込めないフォルダで実行しても、エラーを表示せず、余計なファイルを作らないこと
    （全ユーザー用にインストールした Windows の IDE と同じ条件）
  - インストールした後の Core のフォルダに、何も書き込まないこと
  - 「書き込み」で MAME が起動し、CP/M の画面に HelloWorld の出力が出ること
  - 「デバッグを開始」からの操作（scripts/test-cpm.py と同じ。ブレークポイント、ステップ、変数、
    一時停止、再起動、停止）ができること

画面が必要（MAME のウィンドウを開く）。必要なツール：arduino-cli、Python 3（macOS・Linux では curl、unzip も）
"""

import argparse
import functools
import http.server
import importlib.util
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FQBN = "Z80Core:z80:cpm"
CORE = "Z80Core:z80"
INDEX = "package_z80core_index.json"
OLD_VERSION = "0.0.0"
SERVER_PORT = 8765
WINDOWS = os.name == "nt"


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "scripts", file))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


test_cpm = load("test_cpm", "test-cpm.py")
debugcheck = test_cpm.debugcheck


class Failure(Exception):
    pass


# ---------------------------------------------------------------------------
# 配布（この PC の HTTP サーバー）


def make_old_core(path, version, out):
    """Core のアーカイブから、版だけを OLD_VERSION に変えたものを作る"""
    old = os.path.join(out, "z80core-%s.tar.bz2" % OLD_VERSION)
    with tarfile.open(path) as src, tarfile.open(old, "w:bz2") as dst:
        for info in src:
            data = src.extractfile(info).read()
            top, name = info.name.split("/", 1)
            if name == "platform.txt":
                data = data.replace(("\nversion=%s\n" % version).encode(),
                                    ("\nversion=%s\n" % OLD_VERSION).encode())
                info.size = len(data)
            info.name = "z80core-%s/%s" % (OLD_VERSION, name)
            dst.addfile(info, io.BytesIO(data))
    return old


def make_local_index(files, work):
    """配布するインデックスから、URL をこの PC のサーバーに変え、古い版を加えたものを作る。
    新しい版の番号を返す"""
    build_package = load("build_package", "build-package.py")
    www = os.path.join(work, "www")
    os.makedirs(www, exist_ok=True)
    base = "http://127.0.0.1:%d/" % SERVER_PORT
    with open(os.path.join(files, INDEX), encoding="utf-8") as f:
        index = json.load(f)
    package = index["packages"][0]
    new = package["platforms"][-1]
    package["platforms"] = [new]
    archives = [new] + [s for t in package["tools"] for s in t["systems"]]
    for a in archives:
        source = os.path.join(files, a["archiveFileName"])
        if os.path.exists(source):
            shutil.copy(source, www)
            a.update(build_package.file_entry(source, base + a["archiveFileName"]))
    path = make_old_core(os.path.join(files, new["archiveFileName"]), new["version"], www)
    old = dict(new, version=OLD_VERSION)
    old.update(build_package.file_entry(path, base + os.path.basename(path)))
    package["platforms"].insert(0, old)
    with open(os.path.join(www, INDEX), "w", encoding="utf-8") as f:
        json.dump(index, f)
    return new["version"]


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def serve(directory):
    handler = functools.partial(QuietHandler, directory=directory)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", SERVER_PORT), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()


# ---------------------------------------------------------------------------
# 画面（MAME が終わるときに保存する画像）の確認


def read_png(path):
    """PNG（8 ビットの RGB / RGBA）を (幅, 高さ, [行ごとの、画素が明るいか]) にする"""
    with open(path, "rb") as f:
        data = f.read()
    pos, idat = 8, b""
    while pos < len(data):
        size = int.from_bytes(data[pos:pos + 4], "big")
        kind, body = data[pos + 4:pos + 8], data[pos + 8:pos + 8 + size]
        if kind == b"IHDR":
            width, height = int.from_bytes(body[:4], "big"), int.from_bytes(body[4:8], "big")
            if body[8] != 8 or body[9] not in (2, 6):
                raise Failure("対応していない形式の PNG です：%s" % path)
            bpp = 3 if body[9] == 2 else 4
        elif kind == b"IDAT":
            idat += body
        pos += 12 + size
    raw = zlib.decompress(idat)
    stride = width * bpp
    prev, rows = bytearray(stride), []
    for y in range(height):
        start = y * (stride + 1)
        kind, line = raw[start], bytearray(raw[start + 1:start + 1 + stride])
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b = prev[x]
            c = prev[x - bpp] if x >= bpp else 0
            if kind == 1:
                p = a
            elif kind == 2:
                p = b
            elif kind == 3:
                p = (a + b) // 2
            elif kind == 4:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                p = a if pa <= pb and pa <= pc else b if pb <= pc else c
            else:
                p = 0
            line[x] = (line[x] + p) & 0xFF
        rows.append([max(line[x:x + 3]) > 127 for x in range(0, stride, bpp)])
        prev = line
    return width, height, rows


def check_screen(path):
    """端末（80 文字 x 24 行）の画面に、sketch_dec24a の出力が出ていることを確かめる。

        Z80 CP/M BIOS 1.0 ...
        （空行）
        CP/M 2.2 Copyright ...
        （空行）
        A>A:SKETCHDE
        HELLO, CP/M!

    文字の形は、同じ画面にある別の行の同じ文字と比べる。"""
    width, height, rows = read_png(path)
    if (width, height) != (640, 240):
        raise Failure("画面の大きさが違います（%d x %d）：%s" % (width, height, path))

    def text(row, col, n):
        return [[rows[row * 10 + y][(col + i) * 8:(col + i) * 8 + 8] for y in range(10)]
                for i in range(n)]

    def blank(cell):
        return not any(any(line) for line in cell)

    line = text(5, 0, 80)
    ok = (line[0:2] == [text(4, 9, 1)[0], text(4, 11, 1)[0]]   # HE（A>A:SKETCHDE）
          and line[2] == line[3] and line[2] not in line[0:2]  # LL
          and line[4] == text(0, 11, 1)[0]              # O（BIOS）
          and line[7:11] == text(2, 0, 4)               # CP/M（CP/M 2.2 Copyright）
          and not any(blank(c) for c in line[0:6] + line[7:12])
          and all(blank(c) for c in [line[6]] + line[12:]))
    if not ok:
        raise Failure("画面に「HELLO, CP/M!」がありません：%s" % path)


# ---------------------------------------------------------------------------
# デバッグ


class Session(debugcheck.DebugSession):
    """Windows と macOS でも動くようにした DebugSession"""

    def add_breakpoint(self, path, line):
        # cortex-debug と同じく、\ を \\ にして送る
        r = self.mi('break-insert "%s:%d"' % (path.replace("\\", "\\\\"), line))
        m = re.search(r'number="(\d+)"', r or "")
        if m:
            self.bps[(os.path.basename(path), line)] = m.group(1)
        return r

    def stop(self, running):
        super().stop(running)
        # サーバーのスクリプトは、MAME が終わるまで待つ
        try:
            self.server.wait(timeout=20)
            return True
        except subprocess.TimeoutExpired:
            return False


# ---------------------------------------------------------------------------


def check_usermain(path):
    width, height, rows = read_png(path)
    if (width, height) != (640, 240):
        raise Failure("画面の大きさが違います：%s" % path)
    cell = lambda r, c: [rows[r * 10 + y][c * 8:c * 8 + 8] for y in range(10)]
    a = [cell(5, i) for i in range(80)]; b = [cell(4, i) for i in range(80)]
    blank = lambda c: not any(any(l) for l in c)
    # A>A:USERMAIN / HELLO, USERMAIN!
    ok = (a[7:15] == b[4:12] and a[1] == b[6] and a[2] == a[3] and a[4] == cell(0, 11) and blank(a[6])
          and not any(blank(c) for c in a[0:6] + a[7:16]) and all(blank(c) for c in a[16:])
          and b[0] == b[2] and all(blank(c) for c in b[12:]))
    print("UserMain の画面：%s" % ("OK" if ok else "NG"), flush=True)
    import base64
    print("IMG um-%s.png 0 %s" % (os.path.basename(os.path.dirname(os.path.dirname(path))), base64.b64encode(open(path, "rb").read()).decode()), flush=True)
    if not ok:
        raise Failure("画面に「HELLO, USERMAIN!」がありません：%s" % path)


test_cpm.SCENARIO_BREAKPOINTS["scenario_usermain"] = [("UserMain.ino", 15)]


def scenario_usermain(s, sketch):
    ino = os.path.join(sketch, "UserMain.ino")
    def want(name, stop, file, lines):
        print("  %s：%s" % (name, stop), flush=True)
        return None if stop and stop[1] == file and stop[2] in lines else "%s：%s:%s で止まるべきが %s" % (name, file, lines, stop)
    e = want("開始", s.wait_stop(60), "UserMain.ino", [15])
    e = e or want("ステップイン", s.step("exec-step"), "c_writestr.c", [9, 10, 11])
    e = e or want("ステップアウト", s.step("exec-finish"), "UserMain.ino", [15, 16])
    if e: return e
    s.restart(running=False)
    e = want("再起動", s.wait_stop(60), "UserMain.ino", [15]) or want("ステップオーバー", s.step("exec-next"), "UserMain.ino", [16]) or want("ステップオーバー", s.step("exec-next"), "UserMain.ino", [17])
    if e: return e
    s.cont()
    stop = s.wait_stop(5)
    if stop: return "続行の後に止まりました：%s" % (stop,)
    stop = s.pause()
    print("  一時停止：%s" % (stop,), flush=True)
    if not stop or stop[3] is None or stop[3] < 0xD000: return "CP/M に戻っていません：%s" % (stop,)
    return test_cpm.check_stop(s, False)


class Tester:
    def __init__(self, work, index_url):
        self.work = work
        self.cli = shutil.which("arduino-cli")
        if not self.cli:
            raise Failure("arduino-cli がありません")
        self.data = os.path.join(work, "data")
        self.artifacts = os.path.join(work, "artifacts")
        self.locked = os.path.join(work, "locked")
        os.makedirs(self.artifacts, exist_ok=True)
        self.tools = os.path.join(self.data, "packages", "Z80Core", "tools", "z80-tools")
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("Z80CORE_") and not k.startswith("ARDUINO_")}
        env.update(ARDUINO_DIRECTORIES_DATA=self.data,
                   ARDUINO_DIRECTORIES_USER=os.path.join(work, "user"),
                   ARDUINO_BOARD_MANAGER_ADDITIONAL_URLS=index_url)
        for name in ("NO_PROXY", "no_proxy"):
            env[name] = ",".join(filter(None, [env.get(name), "127.0.0.1", "localhost"]))
        if sys.platform == "darwin":
            # ターミナルと同じ文字コードにする。macOS の sh（bash 3.2）は、このとき「$name（」のように
            # 変数名のすぐ後にある日本語を、変数名の一部として扱う
            env["LC_ALL"] = "en_US.UTF-8"
        if os.name == "nt":
            env["LANG"] = "ja_JP.UTF-8"     # Git Bash から起動すると設定されている
        self.env = env
        self.errors = 0

    def error(self, message):
        """失敗を表示して、続ける（1 回の実行で、ほかの失敗も分かるようにするため）"""
        print("ERROR: %s" % message, flush=True)
        self.errors += 1

    def attempt(self, method, *args):
        try:
            method(*args)
        except Failure as e:
            self.error(e)

    def core_dir(self, version):
        return os.path.join(self.data, "packages", "Z80Core", "hardware", "z80", version)

    def has_tools(self):
        """依存ツールがダウンロードされているか"""
        return any(os.path.exists(os.path.join(self.tools, v, "deps", "packages"))
                   for v in os.listdir(self.tools))

    def remove_tools(self):
        for v in os.listdir(self.tools):
            shutil.rmtree(os.path.join(self.tools, v, "deps"))

    def lock(self):
        """書き込めないフォルダを用意する（Windows の Program Files の代わり）"""
        if not os.path.isdir(self.locked):
            os.makedirs(self.locked)
            if WINDOWS:
                subprocess.run(["icacls", self.locked, "/deny", "*S-1-1-0:(WD,AD)"], check=True,
                               stdout=subprocess.DEVNULL)
            else:
                os.chmod(self.locked, 0o555)
        path = os.path.join(self.locked, "test")
        for create in (lambda: open(path, "w").close(), lambda: os.mkdir(path)):
            try:
                create()
            except OSError:
                continue
            raise Failure("書き込めないフォルダを用意できません（root や、管理者の特権では実行できません）")

    def run(self, args, name, timeout=1200):
        """arduino-cli を実行し、出力を返す。出力は artifacts/<name>.log にも残す"""
        cmd = [self.cli] + args
        print("$ arduino-cli " + " ".join(args), flush=True)
        log = os.path.join(self.artifacts, name + ".log")
        # Windows では IDE と同じように、端末のない状態で実行する（端末があると、その端末の
        # 文字コードが使われ、Windows の文字コードで起きる問題を見つけられない）
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        with open(log, "wb") as f:
            try:
                code = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, env=self.env,
                                      cwd=self.locked, timeout=timeout, creationflags=flags).returncode
            except subprocess.TimeoutExpired:
                code = "%d 秒で打ち切り" % timeout
        with open(log, encoding="utf-8", errors="replace") as f:
            output = f.read()
        if code != 0:
            raise Failure("arduino-cli が失敗しました（%s）\n%s" % (code, output[-6000:]))
        # IDE は、インストールのときに UTF-8 でない文字を受け取ると、インストールを失敗にする
        if args[0] == "core" and "\ufffd" in output:
            raise Failure("UTF-8 でない文字が表示されました\n" + output[-6000:])
        return output

    def tree(self, version):
        top = self.core_dir(version)
        return sorted(os.path.relpath(os.path.join(d, f), top)
                      for d, _, files in os.walk(top) for f in files)

    def build_dir(self, name):
        return os.path.join(self.work, "build", name)

    def compile(self, sketch, phase):
        name = os.path.basename(sketch)
        build = self.build_dir(phase + "-" + name)
        output = self.run(["compile", "-v", "-b", FQBN, "--build-path", build, sketch],
                          "%s-compile-%s" % (phase, name))
        if self.tools not in output.replace("/", os.sep):
            raise Failure("一緒にインストールされた SDCC を使っていません")
        if "\ufffd" in output:
            self.error("ビルドの出力に、UTF-8 でない文字があります\n" + output[-6000:])
        bad = [l for l in output.splitlines()
               if re.search(r"\berror\b|warning:|-warning-|警告|\.adb'", l, re.I)]
        if bad:
            self.error("ビルドの出力にエラーか警告があります：\n%s\n---- 出力の終わりの部分\n%s"
                       % ("\n".join(bad[:20]), output[-6000:]))
        for ext in (".ino.com", ".ino.elf", ".ino.gdb"):
            if not os.path.exists(os.path.join(build, name + ext)):
                self.error("%s%s が作られていません" % (name, ext))
        return build, output

    def upload(self, sketch, build, phase):
        """「書き込み」。MAME を 25 秒分だけ動かし、終わるときの画面を確かめる"""
        snap = os.path.join(self.artifacts, phase + "-screen")
        output = self.run(
            ["upload", "-v", "-b", FQBN, "--input-dir", build, "--upload-property",
             'upload.mame_flags=-seconds_to_run 25 -snapshot_directory "%s"' % snap, sketch],
            phase + "-upload", timeout=180)
        if self.tools not in output.replace("/", os.sep):
            raise Failure("一緒にインストールされた MAME を使っていません")
        shots = [os.path.join(d, f) for d, _, files in os.walk(snap) for f in files]
        if len(shots) != 1:
            raise Failure("MAME の画面が保存されていません\n" + output[-3000:])
        (check_usermain if sketch.endswith("UserMain") else check_screen)(shots[0])

    def debug(self, label, sketch, build, scenario, phase):
        print("debug: %s" % label, flush=True)
        log = os.path.join(self.artifacts, "%s-debug-%s.log" % (phase, scenario.__name__))
        conf = debugcheck.debug_info(self.cli, FQBN, build, sketch, self.env)
        gdb = debugcheck.gdb_path_of(conf)
        if not os.path.normpath(conf["toolchainPath"]).startswith(self.tools) or not os.path.exists(gdb):
            raise Failure("一緒にインストールされた GDB を使っていません：%s、%s" % (conf["toolchainPath"], gdb))
        breakpoints = [(os.path.join(sketch, f), l) for f, l in
                       test_cpm.SCENARIO_BREAKPOINTS.get(scenario.__name__, [])]
        s = Session(conf, self.locked, self.env, log, gdb_cwd=sketch)
        try:
            error = s.start(breakpoints) or scenario(s, sketch)
        finally:
            s.close()
        if error:
            with open(log, encoding="utf-8", errors="replace") as f:
                tail = f.read()[-6000:]
            raise Failure("%s：%s\n%s" % (label, error, tail))

    def check(self, version, phase):
        """インストールした Core で、ビルド・実行・デバッグを確かめる"""
        core = self.core_dir(version)
        before = self.tree(version)
        sketches = os.path.join(self.work, "sketches")
        hello = os.path.join(sketches, "example", "HelloWorld")
        # IDE が付ける新しいスケッチの名前（sketch_<月><日>a）。_ は、CP/M のコマンド名では使えない
        new = os.path.join(sketches, "sketch_dec24a")
        multi = os.path.join(sketches, "multi_file-1")
        debug = os.path.join(sketches, "Debug")
        loop = os.path.join(sketches, "HelloWorld")
        stdlib = os.path.join(sketches, "StdLib")
        if not os.path.isdir(sketches):
            shutil.copytree(os.path.join(core, "libraries", "BDOS", "examples", "HelloWorld"), hello)
            os.mkdir(new)
            shutil.copy(os.path.join(hello, "HelloWorld.ino"), os.path.join(new, "sketch_dec24a.ino"))
            shutil.copytree(os.path.join(ROOT, "tests", "cpm", "multi_file-1"), multi)
            shutil.copytree(os.path.join(ROOT, "tests", "cpm", "Debug"), debug)
            shutil.copytree(os.path.join(ROOT, "tests", "cpm", "HelloWorld"), loop)
            shutil.copytree(os.path.join(ROOT, "tests", "cpm", "StdLib"), stdlib)

        examples = sorted(os.listdir(os.path.join(core, "libraries", "BDOS", "examples")))
        print("同梱サンプル：%s" % examples, flush=True)
        if examples != ["HelloWorld", "UserMain"]:
            raise Failure("同梱サンプルが違います：%s" % examples)
        um = os.path.join(sketches, "example", "UserMain")
        if not os.path.isdir(um):
            shutil.copytree(os.path.join(core, "libraries", "BDOS", "examples", "UserMain"), um)
        hello_build, output = self.compile(hello, phase + "-example")
        um_build, _ = self.compile(um, phase + "-example")
        self.attempt(self.upload, um, um_build, phase + "-UserMain")
        self.attempt(self.debug, "UserMain：ブレークポイントなし", um, um_build, test_cpm.scenario_no_breakpoint, phase + "-UserMain")
        self.attempt(self.debug, "UserMain：全操作", um, um_build, scenario_usermain, phase + "-UserMain")
        # わざと壊したサンプルで、上と同じ確認が失敗すること
        for kind, a, b, check, want in [
                ("文字列違い", "HELLO, USERMAIN!", "HELLO, MAIN!", "upload", "画面に「HELLO, USERMAIN!」がありません"),
                ("行ずれ", "\nint main(void)", "\n\nint main(void)", "debug", "UserMain.ino:[15] で止まるべきが")]:
            bad = os.path.join(sketches, "broken-" + check, "UserMain"); ino = os.path.join(bad, "UserMain.ino")
            if not os.path.isdir(bad):
                shutil.copytree(um, bad)
                with open(ino, encoding="utf-8", newline="") as f: s = f.read()
                assert s.count(a) == 1, (kind, s.count(a))
                with open(ino, "w", encoding="utf-8", newline="") as f: f.write(s.replace(a, b))
            bad_build, _ = self.compile(bad, phase + "-broken-" + check)
            try:
                if check == "upload": self.upload(bad, bad_build, phase + "-broken")
                else: self.debug("壊した UserMain（%s）" % kind, bad, bad_build, scenario_usermain, phase + "-broken")
            except Failure as e:
                m = str(e).splitlines()[0]
                if want not in m: raise Failure("壊した場合（%s）：別の理由で失敗しました：%s" % (kind, e))
                print("壊した場合（%s）：想定どおり失敗：%s" % (kind, m), flush=True)
            else:
                self.error("壊した場合（%s）：失敗しませんでした" % kind)
        fetched = "24886009.BIN" in output
        new_build, _ = self.compile(new, phase)
        self.attempt(self.upload, new, new_build, phase)
        multi_build, _ = self.compile(multi, phase)
        debug_build, _ = self.compile(debug, phase)
        loop_build, _ = self.compile(loop, phase)
        self.compile(stdlib, phase)
        self.attempt(self.debug, "ブレークポイントなし", hello, hello_build,
                     test_cpm.scenario_no_breakpoint, phase)
        self.attempt(self.debug, "スケッチの .c のブレークポイント", multi, multi_build,
                     test_cpm.scenario_tab, phase)
        self.attempt(self.debug, "ステップ・変数・続行・再起動・停止", debug, debug_build,
                     test_cpm.scenario_operations, phase)
        self.attempt(self.debug, "一時停止・実行中のブレークポイント", loop, loop_build,
                     test_cpm.scenario_running, phase)
        self.attempt(self.debug, "「デバッグを開始」の連打・デバッグ中の開始", debug, debug_build,
                     test_cpm.scenario_again, phase)

        after = self.tree(version)
        if after != before:
            raise Failure("Core のフォルダの中身が変わりました：%s"
                          % sorted(set(after) ^ set(before))[:20])
        if os.listdir(self.locked):
            raise Failure("作業フォルダにファイルができました：%s" % os.listdir(self.locked))
        if self.errors:
            raise Failure("%d 件の失敗があります（上の ERROR）" % self.errors)
        return fetched


def online():
    try:
        socket.create_connection(("raw.githubusercontent.com", 443), timeout=5).close()
        return True
    except OSError:
        return False


def main():
    # Windows の日本語以外のコードページでも表示できるようにする
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--work", required=True)
    parser.add_argument("--files")
    parser.add_argument("--url")
    parser.add_argument("phase", choices=["install", "upgrade", "public"])
    args = parser.parse_args()
    work = os.path.abspath(args.work)
    os.makedirs(work, exist_ok=True)

    url = args.url or "http://127.0.0.1:%d/%s" % (SERVER_PORT, INDEX)
    try:
        t = Tester(work, url)
        t.lock()
        if args.phase == "public":
            t.run(["core", "update-index"], "update-index")
            t.run(["core", "install", "--skip-post-install", CORE], "install")
            if t.has_tools():
                raise Failure("post_install を実行していないのに、ツールがあります")
            versions = os.listdir(os.path.dirname(t.core_dir("")))
            t.check(versions[0], "public")
        elif args.phase == "install":
            make_local_index(args.files, work)
            serve(os.path.join(work, "www"))
            t.run(["core", "update-index"], "update-index")
            output = t.run(["core", "install", "--run-post-install", "%s@%s" % (CORE, OLD_VERSION)],
                           "install", timeout=1800)
            if "WARNING" in output:
                raise Failure("post_install が失敗しました\n" + output[-3000:])
            if not t.has_tools():
                raise Failure("インストールのときに、ツールがダウンロードされませんでした")
            t.remove_tools()
            t.check(OLD_VERSION, "install")
        else:
            if online():
                raise Failure("インターネットにつながらない状態で実行してください")
            with open(os.path.join(work, "www", INDEX), encoding="utf-8") as f:
                version = json.load(f)["packages"][0]["platforms"][-1]["version"]
            serve(os.path.join(work, "www"))
            t.run(["core", "upgrade", CORE], "upgrade")
            if os.path.exists(t.core_dir(OLD_VERSION)):
                raise Failure("古い版の Core が残っています（更新されていません）")
            if t.check(version, "upgrade"):
                raise Failure("Core の更新の後に ROM を取得し直しました")
    except Failure as e:
        print("FAIL: %s: %s" % (args.phase, e), flush=True)
        return 1
    print("PASS: %s" % args.phase, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

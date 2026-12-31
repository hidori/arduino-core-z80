#!/usr/bin/env python3
"""Boards Manager で配布する Core の導入テスト。

extras/build-package.py で作ったものを、利用者と同じく Arduino CLI でインストールし、
ビルド、MAME での実行（「書き込み」）、GDB でのデバッグ、Core の更新を確かめる。
SDCC・MAME・GDB・Python 3 は、Core と一緒にインストールされる z80-tools が、配布元からダウンロードしたものを使う。

使い方：
  extras/test-package.py --work <ディレクトリ> --files <ディレクトリ> install
      インデックスとアーカイブ（<files>）をこの PC の HTTP サーバーで配り、古い版（内容は同じで、版だけ
      0.0.0 にしたもの）をインストールして確かめる。ツールは、IDE と同じく、インストールのときに
      ダウンロードする（post_install）。その後ツールを消し、post_install が失敗したときと同じく、
      最初のビルドのときにダウンロードされることも確かめる。
  extras/test-package.py --work <ディレクトリ> --files <ディレクトリ> upgrade
      install の続き。新しい版に更新して、もう一度確かめる。インターネットにつながらない状態で実行する
      （ツールと ROM を取得し直さず、Core を更新しても動くことを確かめるため。つながるときはエラーにする）。
  extras/test-package.py --work <ディレクトリ> --files <ディレクトリ> serve
      install と同じインデックスとアーカイブを配り、その URL を表示する。標準入力が閉じると終わる
      （extras/test-ide.js が使う）。

確かめること：
  - 書き込めないフォルダで実行しても、エラーを表示しないこと（全ユーザー用にインストールした Windows の
    IDE と同じ条件）。書き込めるフォルダで実行しても（upgrade）、余計なファイルを作らないこと
  - インストールした後の Core のフォルダに、何も書き込まないこと
  - 「書き込み」で MAME が起動し、CP/M の画面にプログラムの出力だけが出て、CP/M に戻ること。MAME などの
    エラーが表示されないこと
  - 「デバッグの開始」からの操作（extras/test-cpm.py と同じ。ブレークポイント、ステップ、変数、コールスタック、
    一時停止、再起動、停止）ができること
  - README.md の「設定」の platform.local.txt と環境変数が、書いてあるとおりに効くこと。利用者が別の SDCC のために
    設定した環境変数（SDCC_HOME など）で、ビルドが失敗しないこと（install だけ）

MAME は、extras/test-cpm.py と同じく、画面と音を使わずに動かす。--window を付けると、利用者と同じ起動方法で、
ウィンドウを開いて動かす（自動テストで使う。手元の画面には、MAME のウィンドウが次々に開く）。

必要なツール：arduino-cli、Python 3（macOS・Linux では curl、unzip も）
"""

import argparse
import functools
import glob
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

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FQBN = "Z80Core:z80:cpm"
CORE = "Z80Core:z80"
INDEX = "package_z80core_index.json"
OLD_VERSION = "0.0.0"
SERVER_PORT = 8765
WINDOWS = os.name == "nt"
# 「書き込み」で表示されるもの：コマンド、CP/M のファイル名、終わるときの速度、書き込みの後のポート（Arduino CLI が
# 表示する）。最後の 1 つは、GitHub Actions の Windows など、画面の明るさの調整ができないグラフィックスで、MAME が
# 表示するもの
UPLOAD_OUTPUT = (r'run-cpm\.(sh|bat)" "--mame=|A:\w+\.COM$|^Average speed: |^New upload port: '
                 r"|device does not support full screen gamma correction\.$")


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "extras", file))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


test_cpm = load("test_cpm", "test-cpm.py")
debugcheck = test_cpm.debugcheck
screencheck = test_cpm.screencheck
Failure = test_cpm.Failure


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
    if re.match("arduino", package["maintainer"], re.I):
        raise Failure("the maintainer of %s looks like that of an official Core: %s" % (INDEX, package["maintainer"]))
    new, = package["platforms"]
    for a in [new] + [s for t in package["tools"] for s in t["systems"]]:
        source = os.path.join(files, a["archiveFileName"])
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


class Tester:
    def __init__(self, work, index_url, window):
        self.work, self.window = work, window
        self.cli = shutil.which("arduino-cli")
        if not self.cli:
            raise Failure("arduino-cli not found")
        self.data = os.path.join(work, "data")
        self.artifacts = os.path.join(work, "artifacts")
        self.locked = os.path.join(work, "locked")
        self.cwd = self.locked
        os.makedirs(self.artifacts, exist_ok=True)
        self.tools = os.path.join(self.data, "packages", "Z80Core", "tools", "z80-tools")
        test_cpm.drop_user_settings()
        env = {k: v for k, v in os.environ.items() if not k.startswith("Z80CORE_")}
        env.update(ARDUINO_DIRECTORIES_DATA=self.data,
                   ARDUINO_DIRECTORIES_USER=os.path.join(work, "user"),
                   ARDUINO_DIRECTORIES_DOWNLOADS=os.path.join(self.data, "staging"),
                   ARDUINO_BUILD_CACHE_PATH=os.path.join(work, "cache"),
                   ARDUINO_BOARD_MANAGER_ADDITIONAL_URLS=index_url)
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
        except (Failure, debugcheck.DebugError) as e:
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
            raise Failure("cannot prepare a read-only folder (this does not work as root or an administrator)")

    def deps_bin(self, name):
        """一緒にインストールされたツールのコマンド"""
        found = glob.glob(os.path.join(glob.escape(self.tools), "*", "deps", "bin", name + (".exe" if WINDOWS else "")))
        if len(found) != 1:
            raise Failure("missing tool: %s: %s" % (name, found))
        return found[0]

    def mame_env(self, name, *flags):
        """MAME を動かすときの環境変数。--window がなければ、画面と音を使わずに動かす"""
        return self.env if self.window else self.wrapped_mame(name, *flags)

    def wrapped_mame(self, name, *flags, slow=0):
        """一緒にインストールされた MAME を、引数を記録し、画面と音を使わずに動かす"""
        return test_cpm.quiet_mame(self.deps_bin("mame"), os.path.join(self.work, "mame", name), self.env, slow, flags)

    def run(self, args, name, timeout=1200, env=None, fail=False):
        """arduino-cli を実行し、出力を返す。出力は artifacts/<name>.log にも残す。
        fail なら、失敗しなければならない"""
        cmd = [self.cli] + args
        print("$ arduino-cli " + " ".join(args), flush=True)
        log = os.path.join(self.artifacts, name + ".log")
        # Windows では IDE と同じように、端末のない状態で実行する（端末があると、その端末の
        # 文字コードが使われ、Windows の文字コードで起きる問題を見つけられない）
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        with open(log, "wb") as f:
            try:
                code = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, env=env or self.env,
                                      cwd=self.cwd, timeout=timeout, creationflags=flags).returncode
            except subprocess.TimeoutExpired:
                code = "stopped after %d seconds" % timeout
        with open(log, encoding="utf-8", errors="replace") as f:
            output = f.read()
        if code != 0 and not (fail and isinstance(code, int)):
            raise Failure("arduino-cli failed (%s)\n%s" % (code, output[-6000:]))
        if code == 0 and fail:
            raise Failure("arduino-cli did not fail\n%s" % output[-6000:])
        # IDE は、インストールのときに UTF-8 でない文字を受け取ると、インストールを失敗にする
        if args[0] == "core" and "\ufffd" in output:
            raise Failure("the output has characters that are not UTF-8\n" + output[-6000:])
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
        output = self.run(["compile", "-v", "--warnings", "all", "-b", FQBN, "--build-path", build, sketch],
                          "%s-compile-%s" % (phase, name))
        if self.tools not in output.replace("/", os.sep):
            raise Failure("the SDCC installed with the Core is not used")
        if "\ufffd" in output:
            self.error("the build output has characters that are not UTF-8\n" + output[-6000:])
        bad = [l for l in output.splitlines()
               if re.search(r"\berror\b|warning:|-warning-|\.adb'", l, re.I)]
        if bad:
            self.error("the build output has errors or warnings:\n%s\n---- end of the output\n%s"
                       % ("\n".join(bad[:20]), output[-6000:]))
        for ext in (".ino.com", ".ino.elf", ".ino.gdb"):
            if not os.path.exists(os.path.join(build, name + ext)):
                self.error("%s%s was not created" % (name, ext))
        return build, output

    def rebuild(self, sketch, build, phase):
        """何も変えずにもう一度ビルドすると、コンパイルし直さない"""
        def objects():
            found = glob.glob(os.path.join(glob.escape(build), "**", "*.o"), recursive=True)
            return {p: os.stat(p).st_mtime_ns for p in found}

        if WINDOWS:
            try:
                build.encode("mbcs", "strict")
            except UnicodeEncodeError:
                return      # Arduino CLI は、Windows の文字コードで書けないフォルダでは、いつもコンパイルし直す
        before = objects()
        self.compile(sketch, phase)
        changed = sorted(os.path.relpath(p, build) for p, time in objects().items() if before.get(p) != time)
        if not before or changed:
            self.error("unchanged files were compiled again: %s" % " ".join(changed))

    def upload(self, sketch, build, expected, phase, env=None):
        """「書き込み」。MAME を 25 秒分だけ動かし、終わるときの画面を確かめる。-v は、使う MAME を確かめるために付ける。
        MAME の詳細な表示は、余計な出力を見つけられなくなるので止める"""
        name = "%s-upload-%s" % (phase, os.path.basename(sketch))
        snap = os.path.join(self.artifacts, name + "-screen")
        shutil.rmtree(snap, ignore_errors=True)
        output = self.run(
            ["upload", "-v", "-b", FQBN, "--input-dir", build, "--upload-property",
             'upload.mame_flags=-seconds_to_run 25 -snapshot_directory "%s"' % snap,
             "--upload-property", "upload.params.verbose=", sketch],
            name, timeout=180, env=env or self.mame_env(name))
        if self.tools not in output.replace("/", os.sep):
            raise Failure("the MAME installed with the Core is not used")
        noise = [l for l in output.splitlines() if l.strip() and not re.search(UPLOAD_OUTPUT, l)]
        if noise:
            raise Failure("unexpected output\n" + test_cpm.tail("\n".join(noise)))
        shots = [os.path.join(d, f) for d, _, files in os.walk(snap) for f in files]
        if len(shots) != 1:
            raise Failure("the screen of MAME was not saved\n" + output[-3000:])
        error = screencheck.check_screen(shots[0], os.path.basename(sketch), test_cpm.read_text(expected))
        if error:
            raise Failure("%s: %s" % (error, shots[0]))

    def debug(self, label, sketch, build, scenario, phase):
        print("debug: %s" % label, flush=True)
        name = "%s-debug-%s" % (phase, scenario.__name__)
        log = os.path.join(self.artifacts, name + ".log")
        conf = debugcheck.debug_info(self.cli, FQBN, build, sketch, self.env)
        gdb = debugcheck.gdb_path_of(conf)
        if not os.path.normpath(conf["toolchainPath"]).startswith(self.tools) or not os.path.exists(gdb):
            raise Failure("the GDB installed with the Core is not used: %s, %s" % (conf["toolchainPath"], gdb))
        breakpoints = [(os.path.join(sketch, f), l) for f, l in
                       test_cpm.SCENARIO_BREAKPOINTS.get(scenario.__name__, [])]
        s = debugcheck.DebugSession(conf, self.cwd, self.mame_env(name), log, gdb_cwd=sketch)
        s.slow_env = self.wrapped_mame(name + "-slow", slow=test_cpm.SLOW_START)
        try:
            error = s.start(breakpoints) or scenario(s, sketch)
        except debugcheck.DebugError as e:
            error = str(e)
        finally:
            s.close()
        if error:
            raise Failure("%s: %s\n%s" % (label, error, test_cpm.read_text(log)[-6000:]))

    def settings(self, version):
        """README.md の「設定」。値が使われることを、使わなければ起きない結果で確かめる"""
        sketch = os.path.join(self.work, "sketches", "sketch_dec24a")
        build = self.build_dir("settings")
        local = os.path.join(self.core_dir(version), "platform.local.txt")
        missing = os.path.join(self.work, "missing")
        compile_args = ["compile", "-b", FQBN, "--build-path", build, sketch]
        elf = os.path.join(build, "sketch_dec24a.ino.elf")

        def write(values):
            with open(local, "w", encoding="utf-8", newline="\n") as f:
                f.write("".join("%s=%s\n" % (k, v.replace("\\", "/")) for k, v in values.items()))

        def rom(name):
            return os.path.exists(os.path.join(self.work, name, "rc2014pro", "24886009.bin"))

        print("settings", flush=True)
        for d in (build, os.path.join(self.work, "rom env"), os.path.join(self.work, "rom local"),
                  os.path.join(self.work, "mame")):
            shutil.rmtree(d, ignore_errors=True)
        try:
            # SDCC の環境変数を、利用者が別の SDCC のために設定していても、一緒にインストールされた SDCC には使わない
            for name, value in test_cpm.other_sdcc(os.path.join(self.work, "other sdcc")).items():
                output = self.run(compile_args + ["--clean"], "settings-" + name, env=dict(self.env, **{name: value}))
                if "othersdcc" in re.sub(r"\s", "", output):     # PowerShell は途中で改行する
                    raise Failure("the SDCC of the environment variable %s was used\n%s" % (name, output[-3000:]))
            # 環境変数：ROM は指定したフォルダに取得する。Python がなければ、デバッグ用の ELF を作らず警告を出す
            env = dict(self.env, Z80CORE_ROM_DIR=os.path.join(self.work, "rom env"), Z80CORE_PYTHON=missing)
            output = self.run(compile_args, "settings-env", env=env)
            if not rom("rom env") or os.path.exists(elf) or not re.search("warning", output, re.I):
                raise Failure("the environment variable Z80CORE_ROM_DIR or Z80CORE_PYTHON has no effect\n" + output[-3000:])
            # platform.local.txt は、環境変数より優先する
            write({"tools.mame.rom_dir": os.path.join(self.work, "rom local"),
                   "tools.mame.python": self.deps_bin("python3"),
                   "compiler.path": os.path.dirname(self.deps_bin("sdcc")) + "/"})
            output = self.run(compile_args, "settings-local", env=env)
            if not rom("rom local") or not os.path.exists(elf):
                raise Failure("tools.mame.rom_dir or tools.mame.python in platform.local.txt has no effect\n" + output[-3000:])
            # MAME：環境変数だけのときと、両方のときに、指定した MAME が動く
            first, second = self.wrapped_mame("env"), self.wrapped_mame("local")
            started = [os.path.join(e["Z80TEST_DIR"], "mame-args.txt") for e in (first, second)]
            expected = os.path.join(ROOT, "tests", "examples", "CPM", "HelloWorld", "expected.txt")
            os.remove(local)
            self.upload(sketch, build, expected, "settings-env", env=first)
            if [os.path.exists(f) for f in started] != [True, False]:
                raise Failure("the environment variable Z80CORE_MAME has no effect")
            os.remove(started[0])
            write({"tools.mame.mame": second["Z80CORE_MAME"], "debug.cortex-debug.custom.gdbPath": missing})
            self.upload(sketch, build, expected, "settings-local", env=dict(second, Z80CORE_MAME=missing))
            if not os.path.exists(started[1]):
                raise Failure("tools.mame.mame in platform.local.txt has no effect")
            gdb = debugcheck.gdb_path_of(debugcheck.debug_info(self.cli, FQBN, build, sketch, self.env))
            if os.path.normpath(gdb) != os.path.normpath(missing):
                raise Failure("debug.cortex-debug.custom.gdbPath in platform.local.txt has no effect: %s" % gdb)
            # SDCC：ないフォルダを指定すると、そのフォルダから探して失敗する
            write({"compiler.path": missing + "/"})
            output = self.run(compile_args, "settings-no-sdcc", fail=True)
            if "missing/sdcc" not in re.sub(r"\s", "", output).replace("\\", "/"):   # PowerShell は途中で改行する
                raise Failure("compiler.path in platform.local.txt has no effect\n" + output[-3000:])
            os.remove(local)
            # スケッチブックに手動でコピーした Core があれば、そちらを使う
            if not os.path.samefile(self.used_core(sketch, "settings-installed"), self.core_dir(version)):
                raise Failure("the installed Core is not used")
            copied = os.path.join(self.env["ARDUINO_DIRECTORIES_USER"], "hardware")
            shutil.copytree(self.core_dir(version), os.path.join(copied, "Z80Core", "z80"), symlinks=True)
            try:
                if not os.path.samefile(self.used_core(sketch, "settings-copied"), os.path.join(copied, "Z80Core", "z80")):
                    raise Failure("the Core copied to the sketchbook by hand is not used")
            finally:
                shutil.rmtree(copied)
        finally:
            if os.path.exists(local):
                os.remove(local)

    def used_core(self, sketch, name):
        """使われる Core のフォルダ"""
        output = self.run(["compile", "-b", FQBN, "--show-properties=expanded", sketch], name)
        return re.search(r"^runtime\.platform\.path=(.+?)\r?$", output, re.M).group(1)

    def check(self, version, phase):
        """インストールした Core で、ビルド・実行・デバッグを確かめる。
        OS にもインストールのしかたにもよらない動き（標準ライブラリ、行の対応など）は、test-cpm.py で確かめる"""
        core = self.core_dir(version)
        before = self.tree(version)
        sketches = os.path.join(self.work, "sketches")
        hello = os.path.join(sketches, "example", "HelloWorld")
        # IDE が付ける新しいスケッチの名前（sketch_<月><日>a）。_ は、CP/M のコマンド名では使えない
        new = os.path.join(sketches, "sketch_dec24a")
        multi = os.path.join(sketches, "multi_file-1")
        debug = os.path.join(sketches, "Debug")
        loop = os.path.join(sketches, "HelloWorld")
        user_main = os.path.join(sketches, "UserMain")
        expected = os.path.join(ROOT, "tests", "examples", "CPM")
        if not os.path.isdir(sketches):
            shutil.copytree(os.path.join(core, "libraries", "CPM", "examples", "HelloWorld"), hello)
            os.mkdir(new)
            shutil.copy(os.path.join(hello, "HelloWorld.ino"), os.path.join(new, "sketch_dec24a.ino"))
            shutil.copytree(os.path.join(ROOT, "tests", "cpm", "multi_file-1"), multi)
            shutil.copytree(os.path.join(ROOT, "tests", "cpm", "Debug"), debug)
            shutil.copytree(os.path.join(ROOT, "tests", "cpm", "HelloWorld"), loop)
            shutil.copytree(os.path.join(core, "libraries", "CPM", "examples", "UserMain"), user_main)

        hello_build, output = self.compile(hello, phase + "-example")
        fetched = "24886009.BIN" in output
        self.attempt(self.rebuild, hello, hello_build, phase + "-example")
        new_build, _ = self.compile(new, phase)
        self.attempt(self.upload, new, new_build, os.path.join(expected, "HelloWorld", "expected.txt"), phase)
        main_build, _ = self.compile(user_main, phase)
        self.attempt(self.upload, user_main, main_build, os.path.join(expected, "UserMain", "expected.txt"), phase)
        self.compile(multi, phase)      # .c と .S。.S は、一緒にインストールされる sdcpp を使う
        debug_build, _ = self.compile(debug, phase)
        loop_build, _ = self.compile(loop, phase)
        self.attempt(self.debug, "step, variables, continue, restart, stop", debug, debug_build,
                     test_cpm.scenario_operations, phase)
        self.attempt(self.debug, "pause, breakpoints while running", loop, loop_build,
                     test_cpm.scenario_running, phase)
        self.attempt(self.debug, "repeated Start Debugging, start while debugging", debug, debug_build,
                     test_cpm.scenario_again, phase)

        after = self.tree(version)
        if after != before:
            raise Failure("the contents of the Core folder changed: %s"
                          % sorted(set(after) ^ set(before))[:20])
        if os.listdir(self.cwd):
            raise Failure("files were created in the current folder: %s" % os.listdir(self.cwd))
        if self.errors:
            raise Failure("%d errors (see ERROR above)" % self.errors)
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
    parser.add_argument("--files", required=True)
    parser.add_argument("--window", action="store_true")
    parser.add_argument("phase", choices=["install", "upgrade", "serve"])
    args = parser.parse_args()
    work = os.path.abspath(args.work)
    os.makedirs(work, exist_ok=True)

    url = "http://127.0.0.1:%d/%s" % (SERVER_PORT, INDEX)
    if args.phase == "serve":
        make_local_index(args.files, work)
        serve(os.path.join(work, "www"))
        print(url, flush=True)
        sys.stdin.read()        # 起動したプログラムが終わるまで
        return 0
    try:
        t = Tester(work, url, args.window)
        t.lock()
        if args.phase == "install":
            make_local_index(args.files, work)
            serve(os.path.join(work, "www"))
            t.run(["core", "update-index"], "update-index")
            output = t.run(["core", "install", "--run-post-install", "%s@%s" % (CORE, OLD_VERSION)],
                           "install", timeout=1800)
            if "WARNING" in output:
                raise Failure("post_install failed\n" + output[-3000:])
            if not t.has_tools():
                raise Failure("the tools were not downloaded at the installation")
            t.remove_tools()
            t.check(OLD_VERSION, "install")
            t.settings(OLD_VERSION)
        else:
            if online():
                raise Failure("run this without an Internet connection")
            with open(os.path.join(work, "www", INDEX), encoding="utf-8") as f:
                version = json.load(f)["packages"][0]["platforms"][-1]["version"]
            serve(os.path.join(work, "www"))
            t.cwd = os.path.join(work, "cwd")
            os.mkdir(t.cwd)
            t.run(["core", "upgrade", CORE], "upgrade")
            if os.path.exists(t.core_dir(OLD_VERSION)):
                raise Failure("the old version of the Core is left (not upgraded)")
            if t.check(version, "upgrade"):
                raise Failure("the ROM was downloaded again after the Core was upgraded")
    except (Failure, debugcheck.DebugError) as e:
        print("FAIL: %s: %s" % (args.phase, e), flush=True)
        return 1
    print("PASS: %s" % args.phase, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

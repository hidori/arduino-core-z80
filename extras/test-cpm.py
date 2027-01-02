#!/usr/bin/env python3
"""CP/M 向けの E2E テスト。

リポジトリの Core を使い、利用者と同じく Arduino CLI でビルドして、MAME の RC2014 Pro
（RC2014 公式の CP/M 2.2）で実行し、GDB でデバッグする。確かめることは次のとおり：

  build/<名前>         tests/cpm/ のスケッチと、Core 同梱ライブラリのサンプル（libraries/*/examples/）を
                       ビルドできること。警告が 1 つでも出たら失敗にする。bdos.h の使わない関数が入らないこと
  standard-library     SDCC の標準ライブラリを、1 つの場所からだけリンクすること
  export               「コンパイル済みバイナリをエクスポート」で、README.md にあるファイルができ、内容が合っていること
  old-debug-files      デバッグ用の .elf を作れなかったビルドで、前のビルドの .elf と .gdb が、ビルドフォルダにも、
                       エクスポート先にも残らないこと
  library-examples     サンプルが、このボードのスケッチ例として出ること
  rom-folder           ROM を置く場所が README.md のとおりであること
  build-error/<名前>   tests/compile-error/ のスケッチのビルドが、原因を示して失敗すること
  build-options/<対象> 公式の Core と同じ設定が使えること（警告、オプションを足す設定、ライブラリ）。
                       variable-size は、メモリーに入らない変数を、1 バイト多いところから失敗にすること。
                       rebuild は、変わっていないファイルをコンパイルし直さないこと。binary-constants は、
                       binary.h の値が名前のとおりであること
  run/<名前>           .COM を CP/M で実行し、コンソールの出力が expected.txt と完全に同じであること
  upload/<名前>        「書き込み」（arduino-cli upload）で MAME が起動し、プログラムの出力が端末の画面に出て、
                       CP/M に戻ること（extras/screencheck.py）
  settings/<対象>      README.md の「設定」（platform.local.txt、boards.local.txt、環境変数、.env）と、run-cpm.sh の
                       オプションが使われること。menu は、「ツール → MAME debugger」の選択で、「デバッグの開始」の
                       設定が変わらないこと。user-settings は、利用者の設定があっても、このテストの結果が変わらず、
                       設定のファイルも変えないこと。deploy は、make deploy が、日本語のフォルダにも Core を
                       入れられ、途中や失敗したときに、前の Core がなくならないこと（Windows のコマンドは代わりの
                       スクリプトを使う）
  lines/<名前>         GDB が表示する行が、SDCC の行の記録と同じであること（extras/debugcheck.py）
  fetch-error/<対象>   ツールや ROM を取得できないときや、中身が違うときに、理由を示して失敗し、壊れたファイルを
                       残さないこと（extras/fetchcheck.py）
  debug/<操作>         IDE の「デバッグの開始」と同じ引数と手順で MAME と GDB を起動し、デバッグ画面の
                       操作ができること（extras/debugcheck.py）。command-line は README.md の手順

Linux では、全部の項目を確かめる。Windows と macOS では、OS によって違う処理（.sh と .ps1・.bat のスクリプト、パス、
引用符、文字コード、プロセス、ソケット）を使う項目だけを確かめる。ほかの項目は、Z80 のプログラムの中身、.elf の中身、
GDB とのやり取りで、OS によって変わらない。Windows の SDCC は、同じプログラムから違う命令を作ることがあるので、
Windows では、いちばん行の多いスケッチの lines/Step と debug/step-by-step も確かめる。

確かめられなかった項目は、飛ばさずに失敗にする（MAME・ROM・GDB がないときや、起動できないときも）。
ROM と GDB は、利用者と同じく、最初のビルドが取得する。

スケッチは、Boards Manager で Core と一緒にインストールされる版の SDCC でビルドする（build/test-cpm/sdcc/ に取得する）。
どの OS でも実行する 2 個（EVERY_OS）と、build と standard-library のほかの項目が行うビルド（エクスポート、設定、
失敗など）では、README.md の手順のとおり、PATH の SDCC を使う。

実行中、画面と音は使わない（MAME のウィンドウを開かない）。作るファイルは build/test-cpm/ に置き、
利用者のスケッチブック、Arduino CLI や MAME の設定には触れない。例外は、ビルドが取得する GDB
（tools/deps/）と ROM（README.md の「ROM の取得」のフォルダ）だけ。

テストの結果は、利用者の設定によって変わらない。platform.local.txt と boards.local.txt、Arduino CLI・GDB・MAME の
設定ファイル、drop_user_settings() の環境変数は使わない。使うのは、下の環境変数だけ。

tests/cpm/<名前>/ の内容：
  <名前>.ino        スケッチ
  expected.txt      A>TEST で実行してからの、コンソールの出力。最後の行が A> なら、CP/M に戻ることも確かめる。
                    そうでなければ、プログラムが終わらず、それ以上は何も出力しないことを確かめる。
                    CR LF 以外の改行は、出力の CR を <CR>、LF を <LF> と書く
  input.txt         （任意）コンソールへの入力。プログラムが READY の行を出力したら、
                    その内容を 1 文字ずつ送る（改行 LF は CR に変換する）
  command.txt       （任意）A>TEST の後に付ける引数
  gdb.txt           （任意）GDB のコマンド。debug/<名前> として、MAME を gdbstub 付きで起動し、GDB を
                    つないで実行する。プログラムのコンソールの出力も expected.txt と比べる
  gdb-expected.txt  GDB の出力に、この順に含まれるべき行の正規表現（1 行に 1 つ）
  steps.txt         （Step だけ）ステップインを繰り返したときに止まる行と、変数の値。作り方はファイルの先頭にある
サンプルの expected.txt は tests/examples/<ライブラリ>/<サンプル>/ に置く。
tests/compile-error/<名前>/expected.txt は、ビルドの出力に含まれるべき文字列（1 行に 1 つ）。
tests/build-options/ は、build-options で使うスケッチとライブラリ。

使い方：
  extras/test-cpm.py [<項目>...]
      <項目> はrun/HelloWorld のような項目の名前か、その / より後（HelloWorld など）。
      指定しなければ、すべてを確かめる。

環境変数：
  Z80CORE_MAME       MAME のコマンド（既定 mame、PATH になければ /usr/games/mame）
  Z80CORE_ROM_DIR    MAME の ROM ディレクトリ（既定は tools/fetch-rc2014.* と同じ）
  Z80CORE_PYTHON     ビルドと MAME の起動で使う Python 3（既定は tools/ のスクリプトと同じ）
  Z80CORE_GDB        Z80 用の GDB（既定は IDE のデバッグと同じ GDB）

必要なツール：arduino-cli、SDCC、MAME、Python 3
（Windows では make を使わず、python extras\\test-cpm.py で実行する）
"""

import functools
import glob
import importlib.util
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

sys.dont_write_bytecode = True   # 読み込むモジュールのフォルダに __pycache__ を作らない
sys.path.insert(0, os.path.join(ROOT, "tools"))
import mkdisk  # noqa: E402  tools/mkdisk.py
sys.path.insert(0, os.path.join(ROOT, "extras"))
import debugcheck  # noqa: E402  extras/debugcheck.py
import fetchcheck  # noqa: E402  extras/fetchcheck.py
import screencheck  # noqa: E402  extras/screencheck.py
_spec = importlib.util.spec_from_file_location("build_package", os.path.join(ROOT, "extras", "build-package.py"))
build_package = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build_package)
FQBN = "Z80Core:z80:cpm"
MACHINE = "rc2014pro"
WINDOWS, LINUX = os.name == "nt", sys.platform.startswith("linux")

# 起動から CP/M のプロンプトが出るまでの上限（秒）
BOOT_TIMEOUT = 60
# プログラムが CP/M に戻るまでの上限（秒）
RUN_TIMEOUT = 20
# 終わらないプログラムが、それ以上何も出力しないことを確かめる時間（秒）
IDLE_TIME = 5
# MAME の起動を遅らせる秒数（cortex-debug がサーバーの起動を待つ 10 秒より長く）
SLOW_START = 12
# 「ツール → MAME debugger」の gdbstub（boards.txt）と、.gdb の mame コマンドのポート
GDBSTUB_PORT = 23946

# MAME を、テストを実行している人の画面・音・設定に触れずに動かすオプション。
#   -video none       描画しない。Windows では、これだけでウィンドウが表示されない
#   -videodriver dummy  Linux と macOS の MAME（SDL）は、-video none でも全画面のウィンドウを開くため、
#                     画面のないドライバーにする（Windows の MAME には、このオプションがない）
#   -noreadconfig     利用者の mame.ini を読まない（設定やスナップショットの置き場所を変えられないように）
MAME_FLAGS = (["-video", "none", "-sound", "none", "-noreadconfig"]
              + ([] if WINDOWS else ["-videodriver", "dummy"]))

# どの OS でも実行するスケッチ：.ino・.c・.h・.S のファイルがあるものと、.COM がいちばん大きいもの
EVERY_OS = ("multi_file-1", "Large")


class Failure(Exception):
    """確認の失敗"""


def drop_user_settings():
    """テストの結果を変える、利用者の環境変数を除く。Z80CORE_ で始まるものは、使う MAME などの指定なので残す"""
    for name in list(os.environ):
        # Arduino CLI、Python、SDCC、make（make -j から実行したときに引き継ぐものを含む）の設定と、
        # SDCC のプリプロセッサがヘッダーを探す場所（GCC と同じ）
        if name.upper().startswith(("ARDUINO_", "PYTHON", "SDCC_", "MAKE")) or \
                name in ("MFLAGS", "GNUMAKEFLAGS", "CPATH", "C_INCLUDE_PATH"):
            del os.environ[name]
    # この PC のサーバーには、プロキシーを使わない
    for name in ("NO_PROXY", "no_proxy"):
        os.environ[name] = ",".join(filter(None, [os.environ.get(name), "127.0.0.1", "localhost"]))


def other_sdcc(folder):
    """利用者が別の SDCC を使うときの環境変数。folder に作るファイルが使われると、ビルドが失敗するか、警告に folder が出る"""
    data = os.path.join(folder, "share", "sdcc")
    for path, text in (("include/stdlib.h", "#error SDCC_INCLUDE\n"), ("lib/z80/z80.lib", "module\n")):
        path = os.path.join(data, *path.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    # 失敗するプリプロセッサ
    os.makedirs(os.path.join(folder, "bin"), exist_ok=True)
    shutil.copy(shutil.which("where" if WINDOWS else "false"), os.path.join(folder, "bin", "sdcpp" + (".exe" if WINDOWS else "")))
    return {"SDCC_HOME": folder, "SDCC_INCLUDE": os.path.join(data, "include"), "SDCC_LIB": os.path.join(data, "lib")}


def find_mame():
    for name in filter(None, (os.environ.get("Z80CORE_MAME"), "mame", "/usr/games/mame")):
        path = shutil.which(name)
        if path:
            return path
        if name == os.environ.get("Z80CORE_MAME"):
            raise Failure("the MAME of Z80CORE_MAME does not exist: %s" % name)
    raise Failure("MAME not found (add it to PATH, or set Z80CORE_MAME)")


def print_rom_dir(env):
    """tools/fetch-rc2014.* が使う ROM フォルダ"""
    script = os.path.join(ROOT, "tools", "fetch-rc2014")
    if WINDOWS:
        # 出力の文字コードを UTF-8 にする（既定は Windows の言語によって違い、Python が仮定するものと違うことがある）
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
               "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false; & '%s.ps1' -PrintDir"
               % script.replace("'", "''")]
    else:
        cmd = ["sh", script + ".sh", "--print-dir"]
    return os.fsdecode(subprocess.run(cmd, stdout=subprocess.PIPE, check=True, env=env).stdout).strip()


def find_rom_dir():
    """ROM フォルダ（既定の場所は tools/fetch-rc2014.* と同じ）"""
    rom_dir = os.environ.get("Z80CORE_ROM_DIR") or print_rom_dir(None)
    # MAME の既定のレイアウト（ROM と CP/M のシステムトラックは rc2014pro/ に置く）
    for f in ("24886009.bin", "cpm22-systrack.bin"):
        path = os.path.join(rom_dir, MACHINE, f)
        if not os.path.exists(path):
            raise Failure("the ROM file does not exist (the build could not download it): %s" % path)
    return rom_dir


def check_gdb(gdb):
    """GDB が起動して、Z80 に対応していることを確かめる"""
    try:
        r = subprocess.run([gdb, "-nh", "-batch", "-ex", "set architecture z80"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Failure("cannot start GDB: %s: %s" % (gdb, e))
    if r.returncode != 0 or b"Undefined item" in r.stdout:
        raise Failure("cannot use GDB: %s (exit code %d): %s"
                      % (gdb, r.returncode, r.stdout.decode("utf-8", "replace").strip()))
    return gdb


# Ctrl+C を arduino-cli に届けない。先に終わると、arduino-cli が起動した MAME を見つけて終わらせられない
OWN_GROUP = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {"start_new_session": True}

# quiet_mame() を使ったとき、MAME のカレントフォルダにできるファイル
MAME_FILES = ["mame.cmd" if WINDOWS else "mame.sh", "mame-args.txt", "cfg"]
UPLOAD_FILES = MAME_FILES + ["upload.log", "debug.log", "snap"]


def quiet_mame(mame, work, env, slow=0, flags=()):
    """MAME_FLAGS と flags を付けて MAME を起動するスクリプトを作り、それを Z80CORE_MAME にした環境変数を返す。
    <work>/mame-args.txt の 1 行目に MAME に渡された引数、2 行目に環境変数 ALSA_CONFIG_DIR を残す。
    slow は、起動を遅らせる秒数"""
    os.makedirs(work, exist_ok=True)
    script = os.path.join(work, "mame.cmd" if WINDOWS else "mame.sh")
    flags = " ".join(MAME_FLAGS + list(flags))
    if WINDOWS:
        # パスは、.cmd の文字コードによらず使えるように、環境変数で渡す
        text = "@echo off\r\n"
        text += '>"%Z80TEST_DIR%\\mame-args.txt" echo %*\r\n'
        text += '>>"%Z80TEST_DIR%\\mame-args.txt" echo -\r\n'
        text += "ping -n %d 127.0.0.1 >nul\r\n" % (slow + 1) if slow else ""
        text += '"%%Z80TEST_MAME%%" %%* -cfg_directory "%%Z80TEST_DIR%%\\cfg" %s\r\n' % flags
    else:
        text = '#!/bin/sh\nprintf "%s\\n" "$*" "${ALSA_CONFIG_DIR:-}" >"$Z80TEST_DIR/mame-args.txt"\n'
        text += "sleep %d\n" % slow if slow else ""
        text += 'exec "$Z80TEST_MAME" "$@" -cfg_directory "$Z80TEST_DIR/cfg" %s\n' % flags
    with open(script, "w", newline="") as f:
        f.write(text)
    os.chmod(script, 0o755)
    return dict(env, Z80CORE_MAME=script, Z80TEST_MAME=mame, Z80TEST_DIR=work)


def logging_program(work, name, program):
    """<work>/<name>-args.txt に引数を残してから program を起動するスクリプトを作り、そのパスを返す"""
    script = os.path.join(work, name + (".cmd" if WINDOWS else ".sh"))
    if WINDOWS:
        text = '@echo off\r\n>>"%%Z80TEST_DIR%%\\%s-args.txt" echo %%*\r\n"%s" %%*\r\n' % (name, program)
    else:
        text = '#!/bin/sh\nprintf "%%s\\n" "$*" >>"$Z80TEST_DIR/%s-args.txt"\nexec %s "$@"\n' % (name, shlex.quote(program))
    with open(script, "w", newline="") as f:
        f.write(text)
    os.chmod(script, 0o755)
    return script


def store_python(folder, py=False):
    """python が使えない Windows と同じ PATH を返す：Microsoft Store を案内して失敗するだけの python.exe がある。
    py（Python を公式のインストーラーで入れると使える）は、py=True のときだけ残す"""
    os.makedirs(folder, exist_ok=True)
    shutil.copy(shutil.which("where"), os.path.join(folder, "python.exe"))      # 必ず失敗するプログラム
    return os.pathsep.join([folder] + [name for name in os.environ["PATH"].split(os.pathsep)
                                       if py or not os.path.exists(os.path.join(name, "py.exe"))])


def read_hex(path):
    """Intel HEX のファイルの内容：{アドレス: 値}"""
    memory = {}
    for line in read_text(path).splitlines():
        data = bytes.fromhex(line[1:])
        if line[:1] != ":" or sum(data) & 0xFF or len(data) != data[0] + 5 or data[3] > 1:
            raise Failure("not an Intel HEX line: %s: %s" % (path, line))
        memory.update(enumerate(data[4:-1], data[1] << 8 | data[2]))
    return memory


def check_files(directory, expected):
    """directory に、expected（テストが作るもの）以外のファイルができていないことを確かめる"""
    extra = sorted(set(os.listdir(directory)) - set(expected))
    if extra:
        raise Failure("unexpected files were created: %s (%s)" % (" ".join(extra), directory))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def read_text(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def tail(text, n=30):
    return "".join("  | %s\n" % line for line in text.splitlines()[-n:])


class Console:
    """MAME のシリアルポート（null_modem + bitbanger の TCP ソケット）"""

    def __init__(self, conn):
        self.conn = conn
        self.conn.settimeout(0.2)
        self.buf = b""
        self.mark = 0

    def poll(self):
        try:
            data = self.conn.recv(4096)
        except socket.timeout:
            return True
        except OSError:
            return False
        self.buf += data
        return bool(data)

    def collect(self, seconds):
        """seconds 秒間、出力を集める"""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and self.poll():
            pass

    def wait_for(self, text, timeout):
        """前回の位置以降に text が現れるまで待つ。"""
        deadline = time.monotonic() + timeout
        needle = text.encode()
        while True:
            i = self.buf.find(needle, self.mark)
            if i >= 0:
                self.mark = i + len(needle)
                return True
            if time.monotonic() > deadline or not self.poll():
                return False

    def send(self, text):
        # 1 文字ずつ、間をあけて送る（受信側の取りこぼしを防ぐ）。
        data = text if isinstance(text, bytes) else text.encode()
        for ch in data:
            self.conn.sendall(bytes([ch]))
            time.sleep(0.02)

    def text(self, start=0):
        """出力。CR LF を改行にし、それ以外の CR と LF は、違いが見えるように <CR> と <LF> にする"""
        text = self.buf[start:].decode("latin-1")
        parts = [re.sub("\n", "<LF>\n", part.replace("\r", "<CR>")) for part in text.split("\r\n")]
        return "\n".join(parts)


class Sketch:
    """ビルドするスケッチ。name は項目の名前に使う"""

    def __init__(self, name, path, out, expected):
        self.name, self.path, self.out, self.expected = name, path, out, expected
        self.build = os.path.join(out, "build")
        self.log = os.path.join(out, "test.log")
        self.error = "not built yet"

    def file(self, ext):
        """ビルドしたファイル（ext は .com など）"""
        return os.path.join(self.build, os.path.basename(self.path) + ".ino" + ext)


class Tester:
    def __init__(self, work, env):
        self.work, self.env = work, env
        self.core = os.path.join(env["ARDUINO_DIRECTORIES_USER"], "hardware", "Z80Core", "z80")
        self.cli = shutil.which("arduino-cli")
        if not self.cli:
            raise Failure("arduino-cli not found")
        self._cache = {}

    def _once(self, key, find):
        """find() の結果を覚えておく。失敗したときも、同じ理由で失敗にする"""
        if key not in self._cache:
            try:
                self._cache[key] = find()
            except Failure as e:
                self._cache[key] = e
        value = self._cache[key]
        if isinstance(value, Failure):
            raise Failure(*value.args)
        return value

    def mame(self):
        return self._once("mame", find_mame)

    def rom_dir(self):
        return self._once("rom_dir", find_rom_dir)

    def sdcc_dir(self):
        """Boards Manager で Core と一緒にインストールされる SDCC のフォルダ。なければ取得する"""
        def fetch():
            folder = os.path.join(self.work, "sdcc")
            os.makedirs(folder, exist_ok=True)
            for path in glob.glob(os.path.join(glob.escape(os.path.join(ROOT, "tools")), "*tools.*")):
                shutil.copy2(path, folder)
            code, output = fetchcheck.run(folder, "fetch-tools", ["sdcc"], self.env, timeout=900)
            if code != 0:
                raise Failure("cannot download SDCC (%d)\n%s" % (code, tail(output)))
            return os.path.join(folder, "deps", "bin").replace("\\", "/") + "/"
        return self._once("sdcc_dir", fetch)

    def gdb(self, sketch):
        """IDE のデバッグと同じ GDB（Z80CORE_GDB があれば、その GDB）。
        ビルドのときに取得されるので、ビルドの後に使う"""
        conf = self.debug_info(sketch)
        return self._once("gdb", lambda: check_gdb(debugcheck.gdb_path_of(conf)))

    def debug_info(self, sketch):
        for e in (".elf", ".gdb"):
            if not os.path.exists(sketch.file(e)):
                raise Failure("the build did not create the file for debugging: %s" % sketch.file(e))
        conf = debugcheck.debug_info(self.cli, FQBN, sketch.build, sketch.path, self.env)
        if os.environ.get("Z80CORE_GDB"):
            gdb = shutil.which(os.environ["Z80CORE_GDB"])
            if not gdb:
                raise Failure("the GDB of Z80CORE_GDB does not exist: %s" % os.environ["Z80CORE_GDB"])
            conf["gdbPath"] = gdb
        return conf

    # --- ビルド ---------------------------------------------------------------

    def compile(self, path, out, env=None, compiler=None, warnings="all", options=(), again=False):
        """ビルドして、(成功したか, 出力) を返す。compiler は、使う SDCC のフォルダ（末尾に / を付ける）。
        warnings は「コンパイラの警告」の設定。again なら、前のビルドを残したまま、もう一度ビルドする"""
        if not again:
            shutil.rmtree(out, ignore_errors=True)
            os.makedirs(os.path.join(out, "cwd"))
        cmd = [self.cli, "compile", "-b", FQBN, "--warnings", warnings, "--build-path", os.path.join(out, "build"),
               *options, path]
        env = env or self.env
        if compiler:
            cmd[2:2] = ["--build-property", "compiler.path=" + compiler]
            # PATH の SDCC でビルドした Core を使わない
            env = dict(env, ARDUINO_BUILD_CACHE_PATH=os.path.join(self.work, "cache", "sdcc"))
        log = os.path.join(out, "test.log")
        # 最初のビルドは、ツールの取得が終わるまで待つ
        limit = 300 if os.path.isdir(os.path.join(ROOT, "tools", "deps")) else 3600
        with open(log, "wb") as f:
            p = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT, env=env, cwd=os.path.join(out, "cwd"))
            try:
                ok = p.wait(limit) == 0
            except BaseException as e:
                debugcheck.kill_tree(p.pid)  # arduino-cli だけを終わらせると、SDCC などが残る
                p.wait()
                if not isinstance(e, subprocess.TimeoutExpired):
                    raise
                ok = False
                f.write(("\nstopped because it did not end within %d seconds\n" % limit).encode("utf-8"))
        with open(log, "r+", encoding="utf-8", errors="replace", newline="") as f:
            output = f.read()
            f.seek(0)
            f.write("$ %s\n%s" % (" ".join(shlex.quote(c) for c in cmd), output))
        return ok, output

    def check_build(self, sketch):
        ok, output = self.compile(sketch.path, sketch.out, compiler=None if sketch.name in EVERY_OS else self.sdcc_dir())
        sketch.error = "cannot be checked because the build failed"
        if not ok:
            raise Failure("the build failed (%s)\n%s" % (sketch.log, tail(output)))
        missing = [e for e in (".com", ".elf", ".gdb") if not os.path.exists(sketch.file(e))]
        if ".com" not in missing:
            sketch.error = None     # .COM があれば、警告が出ても、実行とデバッグは確かめる
        warnings = [line for line in output.splitlines() if re.search(r"\bwarning\b", line, re.I)]
        if warnings:
            raise Failure("the build showed warnings (%s)\n%s" % (sketch.log, tail("\n".join(warnings))))
        if missing:
            raise Failure("the build did not create a file (%s): %s" % (sketch.log, " ".join(missing)))
        check_files(os.path.join(sketch.out, "cwd"), [])
        # bdos.h の、スケッチで使わない関数は .COM に入らない
        source = "".join(read_text(p) for p in glob.glob(os.path.join(glob.escape(sketch.path), "*.*")))
        linked = re.findall(r"^DEF _(\w+) ", read_text(sketch.file(".noi")), re.M)
        library = glob.glob(os.path.join(ROOT, "libraries", "CPM", "src", "*.c"))
        library = [os.path.basename(p)[:-2] for p in library]
        unused = [f for f in library if f in linked and f != "bdos" and not re.search(r"\b%s\b" % f, source)]
        if unused:
            raise Failure("unused functions are in the .COM file: %s" % " ".join(unused))

    def check_build_error(self, path):
        """ビルドが、原因を示して失敗する"""
        out = os.path.join(self.work, "compile-error", os.path.basename(path))
        ok, output = self.compile(path, out)
        if ok:
            raise Failure("the build did not fail")
        for want in read_text(os.path.join(path, "expected.txt")).splitlines():
            if want not in output:
                raise Failure("\"%s\" is not in the build output\n%s" % (want, tail(output)))

    def build(self, path, out, **kwargs):
        """ビルドして、(出力, {名前: アドレス}) を返す。失敗したら、この項目も失敗にする"""
        ok, output = self.compile(path, out, **kwargs)
        if not ok:
            raise Failure("the build failed (%s)\n%s" % (out, tail(output)))
        noi = os.path.join(out, "build", os.path.basename(path) + ".ino.noi")
        return output, dict(re.findall(r"^DEF (\w+) (0x[0-9A-Fa-f]+)", read_text(noi), re.M))

    def check_warnings(self):
        """IDE の「コンパイラの警告」の設定で、出る警告が変わる"""
        path = os.path.join(ROOT, "tests", "build-options", "Warnings")
        usual = ["#warning", "warning 85:", "warning 259:"]
        full = ["#warning", "warning 85:", "warning 94:", "warning 259:"]
        for level, want in (("none", []), ("default", usual), ("more", full), ("all", full)):
            output, _ = self.build(path, os.path.join(self.work, "build", "Warnings-" + level), warnings=level)
            # sdcpp が表示するソースの行（番号 | 文）は数えない
            lines = [line for line in output.splitlines() if re.search(r"^(?! *\d+ \|).*\bwarning\b", line, re.I)]
            if len(lines) != len(want) or not all(any(w in line for line in lines) for w in want):
                raise Failure("%s: expected warnings: %s\n%s" % (level, want, tail(output)))

    def check_flags(self):
        """オプションを足す設定が、公式の Core と同じ種類のファイルに届く"""
        path = os.path.join(ROOT, "tests", "build-options", "Flags")
        out = os.path.join(self.work, "build", "Flags")
        properties = [
            "compiler.cpp.extra_flags=-DFROM_CPP", "compiler.c.extra_flags=-DFROM_C",
            "compiler.S.extra_flags=-DFROM_S", "build.extra_flags=-DFROM_BUILD"]
        options = [x for p in properties for x in ("--build-property", p)]
        want = {"cpp_from_cpp", "c_from_c", "s_from_s", "cpp_from_build", "c_from_build", "s_from_build"}
        _, symbols = self.build(path, out, options=options)
        found = {s.lstrip("_") for s in symbols if re.match(r"_\w+_from_", s)}
        if found != want:
            raise Failure("wrong settings were passed: %s" % " ".join(sorted(found)))
        _, symbols = self.build(path, out)
        found = [s for s in symbols if "from_" in s]
        if found:
            raise Failure("settings that were not specified were passed: %s" % " ".join(found))
        # sdar と、リンクの sdcc に届いたことは、ないオプションのエラーと警告で確かめる
        path = os.path.join(ROOT, "libraries", "CPM", "examples", "HelloWorld")
        for name, want in (("ar", "unrecognized option [`']--no-such-option'"),
                           ("c.elf", "unknown compiler option '--no-such-option'")):
            _, output = self.compile(path, out, options=["--build-property", "compiler.%s.extra_flags=--no-such-option" % name])
            if not re.search(want, output):
                raise Failure("compiler.%s.extra_flags was not passed\n%s" % (name, tail(output)))

    def check_memory(self, sketch):
        """変数が、使えるメモリーの上限までならビルドでき、1 バイト多いと、理由を示して失敗する"""
        limit = int(re.search(r"^cpm\.upload\.maximum_data_size=(\d+)", read_text(os.path.join(ROOT, "boards.txt")), re.M).group(1))
        out = os.path.join(self.work, "build", "Memory")

        def compile(size):
            ok, output = self.compile(sketch.path, out, options=["--build-property", "compiler.cpp.extra_flags=-DSIZE=%d" % size])
            used = re.search(r"Sketch uses (\d+) bytes", output), re.search(r"Global variables use (\d+) bytes", output)
            if not all(used):
                raise Failure("the sizes are not shown (%s)\n%s" % (out, tail(output)))
            return ok, output, [int(m.group(1)) for m in used]

        ok, output, (program, data) = compile(1000)
        if not ok or program != os.path.getsize(os.path.join(out, "build", "Memory.ino.com")) or data != 1000:
            raise Failure("with variables of 1000 bytes: the program is %d bytes and the variables are %d bytes\n%s" % (program, data, tail(output)))
        low = "Low memory available"
        for free, want_ok, want in ((512, True, None), (511, True, low), (0, True, low),
                                    (-1, False, "data section exceeds available space in board"),
                                    (limit - program - 65535, False, "data section exceeds available space in board")):
            ok, output, used = compile(limit - program - free)
            # 65535 バイトのときは、ループの比較が変わるので、プログラムの大きさが変わる
            if used != [os.path.getsize(os.path.join(out, "build", "Memory.ino.com")), limit - program - free]:
                raise Failure("with %d bytes left: the sizes shown are wrong\n%s" % (free, tail(output)))
            if ok != want_ok or (want and want not in output) or (not want and low in output):
                raise Failure("with %d bytes left: the build should %s, and \"%s\" should %s\n%s" % (
                    free, "succeed" if want_ok else "fail", want or low, "be shown" if want else "not be shown", tail(output)))

    def check_rebuild(self, sketch):
        """もう一度ビルドすると、変わったファイルと、変わったヘッダーを読み込むファイルだけをコンパイルする"""
        out = os.path.join(self.work, "build", "Rebuild")
        shutil.rmtree(out, ignore_errors=True)
        copy = os.path.join(out, "my sketch", os.path.basename(sketch.path))
        shutil.copytree(sketch.path, copy)
        top = os.path.join(out, "my build #1")

        def objects():
            found = glob.glob(os.path.join(glob.escape(os.path.join(top, "build")), "**", "*.o"), recursive=True)
            return {os.path.basename(p): os.stat(p).st_mtime_ns for p in found}

        def changed(again=True):
            before = objects()
            self.build(copy, top, again=again)
            return sorted(name for name, time in objects().items() if before.get(name) != time)

        name = os.path.basename(copy)
        every = changed(again=False)
        for path, want in ((None, []), ("values.h", [name + ".ino.cpp.o", "sum.S.o"]), ("sum.S", ["sum.S.o"]),
                           (name + ".ino", [name + ".ino.cpp.o"])):
            if path:
                with open(os.path.join(copy, path), "a", encoding="utf-8", newline="\n") as f:
                    f.write("\n")
            found = changed()
            if found != want or not set(want) < set(every):
                raise Failure("%s: files to compile: %s, files compiled: %s" % (
                    path + " changed" if path else "nothing changed", want, found))

    def check_binary(self):
        """B0〜B11111111 が、桁数の違うものも含めてすべてあり、値が名前のとおり"""
        found = re.findall(r"^#define (B[01]+) (\d+)$", read_text(os.path.join(ROOT, "cores", "arduino", "binary.h")), re.M)
        want = {("B" + format(value, "0%db" % digits), str(value)) for digits in range(1, 9) for value in range(1 << digits)}
        if len(found) != len(want) or set(found) != want:
            raise Failure("wrong constants: %s" % " ".join(sorted("%s=%s" % x for x in want ^ set(found))))

    def check_assembly_library(self):
        """アセンブリのファイル（.S）だけがヘッダーを読み込むライブラリも、見つかって使える"""
        options = os.path.join(ROOT, "tests", "build-options")
        library = os.path.join(options, "libraries", "AssemblyLibrary")
        _, symbols = self.build(os.path.join(options, "AssemblyLibrary"), os.path.join(self.work, "build", "AssemblyLibrary"),
                                options=["--library", library])
        if "_from_assembly_library" not in symbols:
            raise Failure("the assembly file is not in the program")

    def check_precompiled(self):
        """コンパイル済みのライブラリ（library.properties の precompiled と ldflags）をリンクできる"""
        path = os.path.join(ROOT, "tests", "build-options", "Precompiled")
        source = os.path.join(ROOT, "tests", "build-options", "libraries", "Precompiled")
        top = os.path.join(self.work, "build", "Precompiled")
        remove_tree(top)
        out = os.path.join(top, "source")
        self.build(path, out, options=["--library", source])
        library = os.path.join(top, "my libraries", "Precompiled")
        shutil.copytree(source, library)
        os.remove(os.path.join(library, "src", "precompiled.c"))
        os.mkdir(os.path.join(library, "src", "z80"))
        shutil.copy(os.path.join(out, "build", "libraries", "Precompiled", "Precompiled.a"),
                    os.path.join(library, "src", "z80", "libPrecompiled.a"))
        properties = os.path.join(library, "library.properties")
        text = read_text(properties).replace("dot_a_linkage=true\n", "precompiled=true\nldflags=-lPrecompiled\n")
        with open(properties, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        files = sorted(glob.glob(os.path.join(glob.escape(library), "**"), recursive=True))
        _, symbols = self.build(path, os.path.join(top, "precompiled"), options=["--library", library])
        if "_precompiled" not in symbols:
            raise Failure("the functions of the library are not in the program")
        programs = []
        for name in ("source", "precompiled"):
            with open(os.path.join(top, name, "build", "Precompiled.ino.com"), "rb") as f:
                programs.append(f.read())
        if programs[0] != programs[1]:
            raise Failure("the program is different from the one built from the source")
        if sorted(glob.glob(os.path.join(glob.escape(library), "**"), recursive=True)) != files:
            raise Failure("unexpected files were created in the library folder")

    def check_standard_library(self, sketch):
        """標準ライブラリを、1 つのフォルダからだけリンクする。SDCC が探すフォルダには、ないものや、別の SDCC の
        ものが入ることがある（リンクから起動した SDCC、Homebrew の SDCC と一緒にインストールされる SDCC）"""
        def folders(build):
            found = re.findall(r"^(.+)[/\\]z80\.lib\b", read_text(os.path.join(build, os.path.basename(sketch.path) + ".ino.map")), re.M)
            return sorted({os.path.realpath(f) for f in found})

        if len(folders(sketch.build)) != 1:
            raise Failure("the standard library is not in exactly one folder: %s" % folders(sketch.build))
        out = os.path.join(sketch.out, "library")
        programs = os.path.join(sketch.out, "library-sdcc")
        shutil.rmtree(programs, ignore_errors=True)
        os.mkdir(programs)
        for name in ("sdcc", "sdar", "sdasz80", "makebin"):
            command = shlex.quote(shutil.which(self.sdcc_dir() + name))
            with open(os.path.join(programs, name), "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\n")
                if name == "sdcc":      # 探すフォルダの最初に、ないフォルダを加える
                    f.write('case "$*" in *--print-search-dirs*)\n\t%s "$@" | awk \'{ print } /^libdir:/ '
                            '{ print "/nonexistent/lib/z80" }\'\n\texit ;;\nesac\n' % command)
                f.write('exec %s "$@"\n' % command)
            os.chmod(f.name, 0o755)
        ok, output = self.compile(sketch.path, out, compiler=programs + "/")
        warnings = [line for line in output.splitlines() if re.search(r"\bwarning\b", line, re.I)]
        if not ok or warnings:
            raise Failure("the build fails when the first search folder does not exist (%s)\n%s" % (out, tail(output)))
        if folders(os.path.join(out, "build")) != folders(sketch.build):
            raise Failure("another standard library was used: %s" % folders(os.path.join(out, "build")))

    def check_export(self, sketch):
        """「コンパイル済みバイナリをエクスポート」。スケッチのフォルダに書き込むので、複製で確かめる"""
        name = os.path.basename(sketch.path)
        copy = os.path.join(sketch.out, "export", name)
        shutil.rmtree(copy, ignore_errors=True)
        shutil.copytree(sketch.path, copy)
        r = subprocess.run([self.cli, "compile", "-b", FQBN, "--export-binaries", copy],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=self.env)
        if r.returncode != 0:
            raise Failure("the build failed\n" + tail(r.stdout.decode("utf-8", "replace")))
        folder = os.path.join(copy, "build", "Z80Core.z80.cpm")
        want = [name + ".ino" + e for e in (".cdb", ".com", ".elf", ".gdb", ".hex", ".ihx", ".map", ".noi")]
        missing = sorted(set(want) - set(os.listdir(folder)))
        if missing:
            raise Failure("missing file: %s" % " ".join(missing))
        # ほかのデバッガやツールのためのファイル（README.md の「ビルドで出力するファイル」）
        parts = [".rst", ".lst", ".adb", ".asm", ".dumpraw1", ".dumprassgn"]
        want = [os.path.join("sketch", name + ".ino.cpp" + e) for e in parts]
        crt0 = glob.glob(os.path.join(glob.escape(sketch.build), "**", "crt0*.rst"), recursive=True)
        missing = [f for f in want if not os.path.exists(os.path.join(sketch.build, f))
                   or not os.path.getsize(os.path.join(sketch.build, f))]
        if missing or not crt0:
            raise Failure("missing file in the build folder: %s" % " ".join(missing or [".rst of crt0"]))
        # .hex と .ihx は、0100h に置く .COM と同じ内容
        with open(os.path.join(folder, name + ".ino.com"), "rb") as f:
            program = f.read()
        for ext in (".hex", ".ihx"):
            memory = read_hex(os.path.join(folder, name + ".ino" + ext))
            if not program or memory != dict(enumerate(program, 0x100)):
                raise Failure("the contents of %s are different from .com (%d bytes and %d bytes)" % (ext, len(memory), len(program)))
        # .map・.noi・.cdb は、同じプログラムの main() のアドレスを示す
        address = {
            ".map": r"^ +([0-9A-F]{8})  _main ", ".noi": r"^DEF _main 0x([0-9A-F]+)$",
            ".cdb": r"^L:G\$main\$0\$0:([0-9A-F]+)$"}
        found = {ext: re.findall(pattern, read_text(os.path.join(folder, name + ".ino" + ext)), re.M)
                 for ext, pattern in address.items()}
        if any(len(f) != 1 for f in found.values()) or len({int(f[0], 16) for f in found.values()}) != 1:
            raise Failure("the address of main() is different between the files: %s" % found)

    def check_old_elf(self, sketch):
        """.elf を作れなかったビルドで、前の .elf と .gdb を残さない（新しいプログラムを、前の行と変数でデバッグしないように）"""
        name = os.path.basename(sketch.path)
        copy, build = (os.path.join(sketch.out, "old-elf", d) for d in (name, "build"))
        shutil.rmtree(os.path.dirname(copy), ignore_errors=True)
        shutil.copytree(sketch.path, copy)
        missing = os.path.join(sketch.out, "missing")
        files = [os.path.join(folder, name + ".ino" + ext) for ext in (".elf", ".gdb")
                 for folder in (build, os.path.join(copy, "build", "Z80Core.z80.cpm"))]

        def compile_sketch(env):
            r = subprocess.run([self.cli, "compile", "-b", FQBN + ":mamedebug=gdbstub", "--export-binaries",
                                "--build-path", build, copy], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               env=dict(self.env, **env))
            output = tail(r.stdout.decode("utf-8", "replace"))
            if r.returncode != 0:
                raise Failure("the build failed\n" + output)
            return output, [f for f in files if os.path.exists(f) and os.path.getsize(f)]

        # PYTHONHOME に Python がないと、Python は起動してすぐ失敗する
        cases = [("no Python 3", {"Z80CORE_PYTHON": missing}, "Python 3 not found"),
                 ("conversion failure", {"PYTHONHOME": missing}, "failed to create the ELF file")]
        if WINDOWS:
            path = store_python(os.path.join(sketch.out, "old-elf", "store"))
            cases.append(("python.exe of Microsoft Store", {"PATH": path, "Z80CORE_PYTHON": ""}, "Python 3 not found"))
        for what, env, warning in cases:
            output, found = compile_sketch({})
            if found != files:
                raise Failure("the files for debugging were not created\n" + output)
            # デバッグ中の GDB と同じように、.elf を開いておく（Windows では、開いているファイルを消せない）
            with open(files[0], "rb"):
                output, found = compile_sketch(env)
            if found or "warning: " + warning not in output:
                raise Failure("%s: the previous files are left, or no warning is shown: %s\n%s" % (what, " ".join(found), output))

    def check_rom_folder(self):
        """ROM を置く場所が、README.md の「ROM の取得」と同じ"""
        env = {k: v for k, v in self.env.items() if k not in ("Z80CORE_ROM_DIR", "XDG_DATA_HOME")}
        base = os.path.join(self.work, "rom-folder")
        if WINDOWS:
            cases = [({}, os.path.join(env["LOCALAPPDATA"], "Z80Core", "roms"))]
        elif sys.platform == "darwin":
            cases = [({"HOME": base}, base + "/Library/Application Support/Z80Core/roms")]
        else:
            cases = [({"HOME": base}, base + "/.local/share/Z80Core/roms"),
                     ({"HOME": base, "XDG_DATA_HOME": base + "/xdg"}, base + "/xdg/Z80Core/roms")]
        cases.append(({"Z80CORE_ROM_DIR": base}, base))
        for settings, want in cases:
            found = print_rom_dir(dict(env, **settings))
            if os.path.normcase(found) != os.path.normcase(want):
                raise Failure("with %s: should be %s, but is %s" % (settings or "no settings", want, found))

    def fetch_folder(self, name):
        """取得の失敗を確かめるフォルダを、空にして返す"""
        folder = os.path.join(self.work, "fetch", name)
        shutil.rmtree(folder, ignore_errors=True)
        os.makedirs(folder)
        return folder

    def check_fetch_tools(self):
        error = fetchcheck.check_tools(self.core, self.fetch_folder("tools"), self.env)
        if error:
            raise Failure(error)

    def check_fetch_rom(self):
        error = fetchcheck.check_rom(self.core, self.fetch_folder("rom"), self.env, self.rom_dir())
        if error:
            raise Failure(error)

    def check_fetch_build(self, sketch):
        """取得に失敗しても、ビルドは、警告を表示して成功する。書き込みは、理由を表示して失敗する。
        SDCC を取得できないとき（Boards Manager でのインストール）は、ビルドも、理由を表示して失敗する"""
        folder = self.fetch_folder("build")
        core = os.path.join(folder, "sketchbook", "hardware", "Z80Core", "z80")
        roms, out = os.path.join(folder, "roms"), os.path.join(folder, "out")
        env = dict(self.env, ARDUINO_DIRECTORIES_USER=os.path.join(folder, "sketchbook"), Z80CORE_ROM_DIR=roms)
        server = fetchcheck.Server()
        try:
            fetchcheck.copy_core(self.core, core, server.url)
            ok, output = self.compile(sketch.path, out, env)
            for want in ("failed to download the GDB",
                         "failed to download the ROM"):
                if not ok or not re.search(want, output):
                    raise Failure("the build should succeed with the warning \"%s\"\n%s" % (want, tail(output)))
            with open(os.path.join(out, "build", os.path.basename(sketch.file(".com"))), "rb") as f, \
                    open(sketch.file(".com"), "rb") as g:
                if f.read() != g.read():
                    raise Failure("the .com file is different when the download failed")
            mame = quiet_mame(self.mame(), os.path.join(folder, "mame"), env)
            r = subprocess.run([self.cli, "upload", "-b", FQBN, "--input-dir", os.path.join(out, "build"), sketch.path],
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=mame,
                               cwd=folder, timeout=120)
            output = r.stdout.decode("utf-8", "replace")
            want = "failed to download to the ROM folder"
            if r.returncode == 0 or not re.search(want, output):
                raise Failure("without the ROM, upload should show the reason and fail (%d)\n%s"
                              % (r.returncode, tail(output)))
            if os.path.exists(os.path.join(folder, "mame", "mame-args.txt")):
                raise Failure("MAME was started without the ROM")
            with open(os.path.join(core, "platform.local.txt"), "w", encoding="utf-8") as f:
                f.write("compiler.path={runtime.platform.path}/tools/deps/bin/\n")
            ok, output = self.compile(sketch.path, out, env)
            if ok or not re.search("cannot download the tools", output):
                raise Failure("without SDCC, the build should show the reason and fail\n%s" % tail(output))
        finally:
            server.close()

    def check_library_examples(self):
        r = subprocess.run([self.cli, "lib", "examples", "-b", FQBN, "--format", "json"],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env)
        text = r.stdout.decode("utf-8", "replace")
        # ボードに対応していないライブラリも一覧には入るので、対応しているものだけを数える
        examples = [os.path.normcase(e) for x in json.loads(text or "{}").get("examples") or []
                    if x["library"].get("compatible_with", {}).get(FQBN) for e in x.get("examples") or []]
        want = [os.path.join(os.path.basename(os.path.dirname(os.path.dirname(p))), "examples", os.path.basename(p))
                for p in glob.glob(os.path.join(ROOT, "libraries", "*", "examples", "*"))]
        missing = [w for w in want if not any(e.endswith(os.path.normcase(w)) for e in examples)]
        if not want or missing:
            raise Failure("not in the examples: %s\n%s%s" % (missing, text, r.stderr.decode("utf-8", "replace")))
        missing = [p for p in glob.glob(os.path.join(ROOT, "libraries", "*")) if not os.path.exists(os.path.join(p, "README.md"))]
        if missing:
            raise Failure("no README.md in the library: %s" % missing)

    # --- MAME での実行 --------------------------------------------------------

    def run_program(self, sketch, gdb=None):
        """CP/M で .COM を実行し、A>TEST の後のコンソールの出力を返す。

        gdb は、接続してからの GDB のコマンドのファイル。指定すると、MAME を gdbstub 付きで起動して GDB を
        つなぎ、(コンソールの出力, GDB の出力) を返す。"""
        out = os.path.join(sketch.out, "gdb" if gdb else "run")
        os.makedirs(out, exist_ok=True)
        # .COM を TEST.COM として入れた CF カードのイメージ。MAME は拡張子 .hd のイメージを受け付ける
        test_com, img = os.path.join(out, "TEST.COM"), os.path.join(out, "disk.hd")
        shutil.copy(sketch.file(".com"), test_com)
        with open(os.path.join(self.rom_dir(), MACHINE, "cpm22-systrack.bin"), "rb") as f:
            system = f.read()
        with open(img, "wb") as f:
            f.write(mkdisk.make_image([test_com], system))
        expected = read_text(sketch.expected)
        input_file = os.path.join(sketch.path, "input.txt")
        elf = sketch.file(".elf")
        gdb_path = self.gdb(sketch) if gdb else None

        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        cmd = [self.mame(), MACHINE, "-rompath", self.rom_dir(), "-hard", img,
               "-bus:5:sio:rs232a", "null_modem", "-bitb", "socket.127.0.0.1:%d" % srv.getsockname()[1],
               "-skip_gameinfo", "-nothrottle", "-seconds_to_run", "600"] + MAME_FLAGS
        port = free_port()
        if gdb:
            cmd += ["-debug", "-debugger", "gdbstub", "-debugger_port", str(port)]
        log = open(os.path.join(out, "mame.log"), "wb")
        gdb_out = open(os.path.join(out, "gdb.log"), "w+b")
        proc = gdb_proc = conn = None
        try:
            proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=out)
            if gdb:
                # MAME は、GDB の接続を待ってから動き出す。接続は、.gdb の mame コマンドと同じ。ポートだけを変える。
                # -nh は、利用者の .gdbinit を読まない指定
                script = elf[:-4] + ".gdb"
                connect = re.search(r'^  (target extended-remote \| .*\D)\d+("?)$', read_text(script), re.M)
                gdb_proc = subprocess.Popen(
                    [gdb_path, "-nh", "-q", "-batch", "-x", script,
                     "-ex", "%s%d%s" % (connect.group(1), port, connect.group(2)), "-x", gdb, elf],
                    stdin=subprocess.DEVNULL, stdout=gdb_out, stderr=subprocess.STDOUT, cwd=out)
            srv.settimeout(60)
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                raise Failure("MAME did not connect to the serial port (%s)\n%s" % (log.name, tail(read_text(log.name))))
            con = Console(conn)
            # ROM のモニタのプロンプト（*）で CPM を入力し、CF カードから CP/M 2.2 を起動する。
            # このとき A: は CF カードになる。
            if not con.wait_for("*", BOOT_TIMEOUT):
                raise Failure("no prompt of the ROM monitor\n" + tail(con.text()))
            con.send("CPM\r")
            if not con.wait_for("\nA>", BOOT_TIMEOUT):
                raise Failure("no prompt of CP/M\n" + tail(con.text()))
            command = "TEST"
            if os.path.exists(os.path.join(sketch.path, "command.txt")):
                command += " " + read_text(os.path.join(sketch.path, "command.txt")).rstrip("\n")
            con.send(command + "\r")
            if not con.wait_for(command + "\r", BOOT_TIMEOUT) or not con.wait_for("\n", BOOT_TIMEOUT):
                raise Failure("CP/M did not accept the command\n" + tail(con.text()))
            start = con.mark
            if os.path.exists(input_file):
                if not con.wait_for("READY\r\n", RUN_TIMEOUT):
                    raise Failure("READY was not output\n" + tail(con.text(start)))
                with open(input_file, "rb") as f:
                    con.send(f.read().replace(b"\r\n", b"\r").replace(b"\n", b"\r"))
            if gdb:
                try:
                    code = gdb_proc.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    raise Failure("GDB did not end\n" + tail(read_text(gdb_out.name)))
                if code != 0:
                    raise Failure("GDB failed (%d)\n%s" % (code, tail(read_text(gdb_out.name))))
            # CP/M に戻るまで待ち、その後に余計な出力がないことも確かめる
            if expected.endswith("A>\n"):
                con.wait_for("\nA>", RUN_TIMEOUT)
                con.collect(0.5)
            else:
                con.collect(IDLE_TIME)
                if proc.poll() is not None:
                    raise Failure("MAME ended too early (%s)\n%s" % (log.name, tail(read_text(log.name))))
            output = con.text(start)
        finally:
            for p in filter(None, (gdb_proc, proc)):
                p.kill()
                p.wait()
            for f in filter(None, (conn, srv, log, gdb_out)):
                f.close()
        with open(os.path.join(out, "output.txt"), "w", encoding="utf-8", newline="\n") as f:
            f.write(output)
        debugcheck.check_messages("MAME ", read_text(log.name).splitlines())
        if gdb:
            debugcheck.check_messages("GDB ", read_text(gdb_out.name).splitlines())
        return (output, read_text(gdb_out.name)) if gdb else output

    def compare(self, sketch, output):
        want = read_text(sketch.expected)
        if want.endswith("A>\n"):
            want = want[:-1]        # プロンプトの後に改行はない
        if output != want:
            raise Failure("wrong console output\n  --- expected\n%s  --- output\n%s"
                          % (tail(want), tail(output)))

    def check_run(self, sketch):
        if not os.path.exists(sketch.expected):
            raise Failure("no file of the expected output: %s" % sketch.expected)
        self.compare(sketch, self.run_program(sketch))

    def check_gdb_commands(self, sketch):
        output, gdb_output = self.run_program(sketch, os.path.join(sketch.path, "gdb.txt"))
        check_patterns(gdb_output, read_text(os.path.join(sketch.path, "gdb-expected.txt")).splitlines())
        self.compare(sketch, output)

    def check_upload(self, sketch, debugger=False):
        """「書き込み」。MAME を 15 秒分だけ動かし、エラーなどを表示しないことと、終わるときの画面を確かめる。
        debugger なら、「ツール → MAME debugger」で「MAME built-in debugger」を選ぶ"""
        self.rom_dir()
        out = os.path.join(sketch.out, "upload-builtin" if debugger else "upload")
        shutil.rmtree(out, ignore_errors=True)
        flags = ["-nothrottle", "-seconds_to_run", "15", "-snapshot_directory", "snap"]
        debug_log = os.path.join(out, "debug.log")
        if debugger:
            # デバッガの画面を開かずに動かす。debug.log は、-debug でデバッガが動いているときだけできる
            flags += ["-debugger", "none", "-debuglog"]
        env = quiet_mame(self.mame(), out, self.env, flags=flags)
        log = os.path.join(out, "upload.log")
        run_mame([self.cli, "upload", "-b", FQBN + (":mamedebug=builtin" if debugger else ""),
                  "--format", "json", "--input-dir", sketch.build, sketch.path], out, env, log)
        # IDE の「出力」に出るもの：run-cpm が示すファイルの名前と、MAME が終わるときの速度だけ
        output = json.loads(read_text(log))
        lines = output["stdout"].splitlines()
        if output["stderr"] or len(lines) != 2 or not re.search(r"A:\w+\.COM$", lines[0]) \
                or not lines[1].startswith("Average speed: "):
            raise Failure("unexpected output\n%s%s" % (tail(output["stdout"]), tail(output["stderr"])))
        args, alsa = read_text(os.path.join(out, "mame-args.txt")).splitlines()
        if "-cfg_directory" not in args.split(" -hard ")[0]:
            raise Failure("the folder of the MAME settings (-cfg_directory) is not specified")
        if "-verbose" in args:
            raise Failure("-verbose is passed to MAME without the setting to show details: %s" % args)
        # テストでは音を使わないので、Linux で音の設定のエラーを表示させない指定（run-cpm.sh）は、指定だけを確かめる
        if LINUX and ("-midiprovider none" not in args or os.path.exists("/usr/share/alsa/alsa.conf") and not alsa):
            raise Failure("the options to hide the sound setting errors are missing: %s (ALSA_CONFIG_DIR=%s)" % (args, alsa))
        check_files(out, UPLOAD_FILES)
        if debugger and not (os.path.exists(debug_log) and "MAME debugger" in read_text(debug_log)):
            raise Failure("the MAME debugger is not running: %s" % read_text(os.path.join(out, "mame-args.txt")))
        check_screen(sketch, out, log)

    # --- 設定（README.md の「設定」）---------------------------------------------

    def settings(self, folder, flags=()):
        """MAME・ROM フォルダ・Python 3 の設定に使う値と、環境変数を作る：({設定の名前: 値}, 環境変数)"""
        env = quiet_mame(self.mame(), folder, self.env, flags=flags)
        roms = os.path.join(folder, "roms")
        shutil.copytree(os.path.join(self.rom_dir(), MACHINE), os.path.join(roms, MACHINE))
        return {"mame": env["Z80CORE_MAME"], "rom_dir": roms,
                "python": logging_program(folder, "python", sys.executable)}, env

    def check_settings_used(self, folder, values, script):
        """設定した MAME・ROM フォルダ・Python 3 が使われたことを確かめ、記録を消す。script は Python で動かすもの"""
        logs = {name: os.path.join(folder, name + "-args.txt") for name in ("mame", "python")}
        for name, log in logs.items():
            if not os.path.exists(log):
                raise Failure("the specified %s is not used" % name)
        if values["rom_dir"] not in read_text(logs["mame"]):
            raise Failure("the specified ROM folder is not used: %s" % read_text(logs["mame"]))
        if script not in read_text(logs["python"]):
            raise Failure("%s did not run with the specified Python: %s" % (script, read_text(logs["python"])))
        for log in logs.values():
            os.remove(log)

    def check_platform_local(self, sketch):
        """platform.local.txt の設定が、ビルド・「書き込み」・デバッグで使われ、環境変数より優先される。boards.local.txt の
        CPU クロックと、IDE の「デバッグに最適化」と「より詳細な情報を表示する」（書き込み）の設定も確かめる。
        利用者のファイルに触れないように、Core の複製を使う"""
        top = os.path.join(self.work, "settings")
        remove_tree(top)
        core = os.path.join(top, "sketchbook", "hardware", "Z80Core", "z80")
        source = self.core
        shutil.copytree(source, core, ignore=shutil.ignore_patterns("deps"))
        deps = os.path.join(source, "tools", "deps")
        if os.path.isdir(deps):
            link_folder(deps, os.path.join(core, "tools", "deps"))
        folder = os.path.join(top, "my tools")
        values, env = self.settings(folder, ["-nothrottle", "-seconds_to_run", "15", "-snapshot_directory", "snap"])
        gdb = self.gdb(sketch)
        if not WINDOWS:     # Windows の cortex-debug は .cmd を起動できない
            gdb = logging_program(folder, "gdb", gdb)
        with open(os.path.join(core, "platform.local.txt"), "w", encoding="utf-8") as f:
            for name, value in values.items():
                f.write("tools.mame.%s=%s\n" % (name, value.replace("\\", "/") if WINDOWS else value))
            f.write("debug.cortex-debug.custom.gdbPath=%s\n" % gdb.replace("\\", "/"))
            f.write("compiler.optimization_flags.release=-DFROM_RELEASE\ncompiler.optimization_flags.debug=-DFROM_DEBUG\n")
        with open(os.path.join(core, "boards.local.txt"), "w", encoding="utf-8") as f:
            f.write("cpm.build.f_cpu=4000000L\n")
        if WINDOWS:
            values["rom_dir"] = values["rom_dir"].replace("\\", "/")
        env.update(ARDUINO_DIRECTORIES_USER=os.path.join(top, "sketchbook"),
                   ARDUINO_BUILD_CACHE_PATH=os.path.join(top, "cache"),
                   **{"Z80CORE_" + name: os.path.join(top, "none") for name in ("MAME", "ROM_DIR", "PYTHON")})
        ok, output = self.compile(sketch.path, os.path.join(top, "compile"), env, options=["-v", "--optimize-for-debug"])
        build = os.path.join(top, "compile", "build")
        if "-DF_CPU=4000000L " not in output or "-DF_CPU=7372800L " in output:
            raise Failure("the CPU clock in boards.local.txt is not used\n" + tail(output))
        if " -DFROM_DEBUG " not in output or " -DFROM_RELEASE " in output:
            raise Failure("the options of \"Optimize for Debugging\" are not used\n" + tail(output))
        if not ok or re.search(r"(?<!disable-)\bwarning\b", output, re.I):
            raise Failure("the build failed or showed warnings\n" + tail(output))
        if "cdb2elf.py" not in read_text(os.path.join(folder, "python-args.txt")):
            raise Failure("the build did not use the specified Python")

        out = os.path.join(top, "upload")
        os.mkdir(out)
        log = os.path.join(out, "upload.log")
        run_mame([self.cli, "upload", "-v", "-b", FQBN, "--input-dir", build, sketch.path], out, env, log)
        check_screen(sketch, out, log)
        if "-verbose" not in read_text(os.path.join(folder, "mame-args.txt")):
            raise Failure("-verbose is not passed to MAME with the setting to show details")
        self.check_settings_used(folder, values, "mkdisk.py")

        out = os.path.join(top, "debug")
        os.mkdir(out)
        conf = debugcheck.debug_info(self.cli, FQBN, build, sketch.path, env)
        if conf.get("gdbPath") != gdb.replace("\\", "/"):
            raise Failure("the specified GDB is not used: %s" % conf.get("gdbPath"))
        ino = os.path.join(sketch.path, os.path.basename(sketch.path) + ".ino")
        line = read_text(ino).splitlines().index("    p_termcpm();") + 1
        s = debugcheck.DebugSession(conf, out, env, os.path.join(out, "debug.log"), gdb_cwd=out)
        try:
            error = s.start([(ino, line)])
            stop = None if error else s.wait_stop(60)
            if not error and (not stop or stop[:3] != ("breakpoint-hit", os.path.basename(ino), line)):
                error = "should stop at line %d, but got %s" % (line, stop)
            error = error or s.stop(False)
        finally:
            s.close()
        if error:
            raise Failure("debug: %s (%s)" % (error, os.path.join(out, "debug.log")))
        self.check_settings_used(folder, values, "mame-gdbserver.py")

    def check_menu(self, sketch):
        """「ツール → MAME debugger」のどれを選んでも、「デバッグの開始」で使う設定は同じ。表示は、どの言語の IDE でも読める英語にする"""
        menu = "menu.mamedebug."
        text = read_text(os.path.join(ROOT, "boards.txt"))
        options = re.findall(r"^cpm\.%s(\w+)=" % re.escape(menu), text, re.M)
        found = {option: debugcheck.debug_info(self.cli, "%s:mamedebug=%s" % (FQBN, option), sketch.build, sketch.path, self.env)
                 for option in options}
        labels = re.findall(r"^(?:menu\.\w+|cpm\.menu\.\w+\.\w+)=(.*)$", text, re.M)
        if len(labels) != len(options) + 1 or not all(label.isascii() for label in labels):
            raise Failure("the menu labels are not in English: %s" % labels)
        want = debugcheck.debug_info(self.cli, FQBN, sketch.build, sketch.path, self.env)
        if want["toolchain"] != "gcc":
            raise Failure("wrong debug.toolchain: %s" % want["toolchain"])
        if len(found) < 3 or any(conf != want for conf in found.values()):
            raise Failure("the menu selection changes the debug settings: %s\nno selection: %s" % (found, want))

    def check_make(self):
        """README.md の「設定」の環境変数が、.env に書いたものも、環境変数にしたものも、make から渡る"""
        out = os.path.join(self.work, "make")
        shutil.rmtree(out, ignore_errors=True)
        os.makedirs(os.path.join(out, "extras"))
        shutil.copy(os.path.join(ROOT, "Makefile"), out)
        names = sorted(set(re.findall(r"`(Z80CORE_\w+)`", read_text(os.path.join(ROOT, "README.md")))))
        example = read_text(os.path.join(ROOT, ".env.example"))
        missing = [n for n in names if not re.search(r"^#?%s=" % n, example, re.M)]
        if not names or missing:
            raise Failure("not in .env.example: %s" % " ".join(missing))
        with open(os.path.join(out, "extras", "test-cpm.py"), "w") as f:
            f.write("import os\n[print(k, v) for k, v in sorted(os.environ.items()) if k.startswith('Z80CORE_') and v]\n")
        clean = {k: v for k, v in self.env.items() if k not in names}
        values = {n: "/my tools/" + n for n in names}
        for case, env in (("environment", dict(clean, **values)), (".env", clean), ("none", clean)):
            env_file = os.path.join(out, ".env")
            if case == ".env":
                with open(env_file, "w") as f:
                    f.write("".join("%s=%s\n" % v for v in values.items()))
            elif os.path.exists(env_file):
                os.remove(env_file)
            r = subprocess.run(["make", "-s", "test"], cwd=out, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            got = r.stdout.decode("utf-8", "replace").splitlines()
            if r.returncode != 0 or got != ([] if case == "none" else ["%s %s" % v for v in sorted(values.items())]):
                raise Failure("%s: wrong environment variables from make\n%s" % (case, tail("\n".join(got))))

    def check_deploy(self):
        """make deploy（WSL から Windows 側の Arduino15 へ Core をコピーする）"""
        out = os.path.join(self.work, "deploy")
        shutil.rmtree(out, ignore_errors=True)
        source, drive, commands = (os.path.join(out, name) for name in ("repository", "drive", "bin"))
        # 手元の .env の配置先に触れないように、複製で実行する
        os.makedirs(os.path.join(source, "extras"))
        shutil.copy(os.path.join(ROOT, "Makefile"), source)
        shutil.copy(os.path.join(ROOT, "extras", "win-arduino-dir.sh"), os.path.join(source, "extras"))
        want = {"1.2/" + (name if "." in name or name == "LICENSE" else name + "/file")
                for name in build_package.CORE_FILES}
        for name in want:
            path = os.path.join(source, name[4:])
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write("version=1.2\n")
        # make tools や最初のビルドで取得したものと、取得が途中で止まって残ったもの。どちらも、一度もコピーしない
        for name in ("deps", "tmp-abcdef"):
            os.mkdir(os.path.join(source, "tools", name))
            open(os.path.join(source, "tools", name, "file"), "w").close()
        # Windows のコマンドの代わり。日本語版の Windows と同じく、出力の文字コードは、指定しなければ CP932。
        # cp は、コピーの間も前の Core があることを確かめる。取得したツールをコピーすると、失敗する（Windows のフォルダには、
        # 大文字と小文字だけが違う名前のファイルを置けない）。mv と rm は、MV_FAIL と RM_FAIL の名前のフォルダでは
        # 失敗する（Windows で、使用中のファイルがあるとき）
        home, user = "C:\\Users\\十河 表", os.path.join(drive, "Users", "十河 表")
        # IDE の設定がないときと、あるときの、Arduino15 とスケッチブック
        default = os.path.join(user, "AppData", "Local", "Arduino15"), os.path.join(user, "ドキュメント", "Arduino")
        custom = os.path.join(drive, "データ"), os.path.join(drive, "スケッチ")
        core, copy = (os.path.join(top, "Z80Core", *names, "z80") for top, names in (
            (os.path.join(custom[0], "packages"), ["hardware"]), (os.path.join(custom[1], "hardware"), [])))
        windows = "#!%s\nimport os, sys\ncommand = ' '.join(sys.argv[1:])\n" % sys.executable
        scripts = {
            "powershell.exe": windows + "text = %r + ('\\\\ドキュメント' if 'MyDocuments' in command else "
                              "'\\\\AppData\\\\Local' if 'LocalApplicationData' in command else '')\n"
                              "code = 'utf-8' if 'OutputEncoding' in command and 'UTF8' in command else 'cp932'\n"
                              "sys.stdout.buffer.write((text + '\\r\\n').encode(code))\n" % home,
            "wslpath": windows + "path = os.fsencode(sys.argv[2])\nassert path.startswith(b'C:'), path\n"
                       "sys.stdout.buffer.write(os.fsencode(%r) + path[2:].replace(b'\\\\', b'/') + b'\\n')\n" % drive,
            "cp": "#!/bin/sh\n[ ! -e '%s/deploying' ] || [ -e '%s/1.2/boards.txt' ] || { echo 'the Core is missing' >&2; exit 1; }\n"
                  "/bin/cp \"$@\" || exit 1\nfor to; do :; done\nfor got in \"${to%%/tools/}\"/tools/deps \"${to%%/tools/}\"/tools/tmp-*; do\n"
                  "[ ! -e \"$got\" ] || { echo \"cp: $got/file: File exists\" >&2; exit 1; }\ndone\n" % (out, core),
            "mv": "#!/bin/sh\ncase \" $MV_FAIL \" in *\" $(basename \"$1\") \"*) echo 'Permission denied' >&2; exit 1 ;; esac\n"
                  "exec /bin/mv \"$@\"\n",
            "rm": windows + "import subprocess\npaths = [p for p in sys.argv[2:] if os.path.lexists(p)]\n"
                  "busy = [p for p in paths if os.path.basename(p) in os.environ['RM_FAIL'].split()]\n"
                  "subprocess.run(['/bin/rm', '-rf', *(p for p in paths if p not in busy)], check=True)\n"
                  "if busy:\n    sys.exit('Permission denied')\n",
            "sleep": "#!/bin/sh\n"}
        os.makedirs(commands)
        for name, text in scripts.items():
            path = os.path.join(commands, name)
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            os.chmod(path, 0o755)
        env = {k: v for k, v in self.env.items() if not k.startswith("Z80CORE_")}
        # WSL では、PATH にある本物の powershell.exe が使われないように外す
        folders = [name for name in env["PATH"].split(os.pathsep) if not os.path.exists(os.path.join(name, "powershell.exe"))]
        env.update(PATH=os.pathsep.join([commands] + folders), WSL_DISTRO_NAME="test", PYTHONUTF8="1")
        config = os.path.join(user, ".arduinoIDE", "arduino-cli.yaml")
        os.makedirs(os.path.dirname(config))

        def files(top):
            return {os.path.relpath(os.path.join(d, f), top) for d, _, names in os.walk(top) for f in names}

        def write(*paths):
            for path in paths:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                open(path, "w").close()

        def deploy(case, core_files, rest="", mv="", rm="", text=None, ok=None, book=""):
            """make deploy の後に、Core のファイルが core_files で、隣に残るフォルダが rest、スケッチブックの
            hardware/Z80Core に残るフォルダが book であること。text は、失敗か警告のときの案内"""
            r = subprocess.run(["make", "-s", "deploy"], cwd=source, env=dict(env, MV_FAIL=mv, RM_FAIL=rm),
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            output = r.stdout.decode("utf-8", "replace")
            got = files(core)
            others = " ".join(sorted(set(os.listdir(os.path.dirname(core))) - {"z80"}))
            books = " ".join(sorted(os.listdir(os.path.dirname(copy))))
            # 前の Core が残っていると伝えるのは、入れ替えに失敗して、残っているときだけ
            told = "is still there" in output
            if ((r.returncode == 0) != (core_files is want if ok is None else ok) or got != core_files or others != rest
                    or books != book or told != (core_files is before and ok is None)
                    or (text or "") not in output or (not text and "error" in output)):
                raise Failure("%s: wrong result of make deploy (exit code %d, difference in the Core: %s, folders left: %s, "
                              "sketchbook: %s)\n%s" % (
                                  case, r.returncode, " ".join(sorted(got ^ core_files)) or "none", others or "none",
                                  books or "none", tail(output)))

        # IDE の設定がないときは、既定の場所。前の make deploy がスケッチブックに入れた Core は、残さない。
        # WSL の設定によっては、PATH に Windows のものがない。そのときは、Windows の決まった場所の powershell.exe を使う。
        # .env に前の変数（Z80CORE_SKETCHBOOK_DIR）が残っていれば、使わないことを知らせる
        powershell = os.path.join(drive, "Windows", "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        os.makedirs(os.path.dirname(powershell))
        for case, setting in (("powershell.exe is in PATH", ""), ("powershell.exe is not in PATH", default[1])):
            if setting:
                os.rename(os.path.join(commands, "powershell.exe"), powershell)
            shutil.rmtree(default[0], ignore_errors=True)
            os.makedirs(default[0])
            write(os.path.join(default[1], "hardware", "Z80Core", "z80", "old"))
            with open(os.path.join(source, ".env"), "w", encoding="utf-8") as f:
                f.write("Z80CORE_SKETCHBOOK_DIR=%s\n" % setting)
            r = subprocess.run(["make", "-s", "deploy"], cwd=source, env=dict(env, MV_FAIL="", RM_FAIL=""),
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            output = r.stdout.decode("utf-8", "replace")
            if (r.returncode != 0 or files(default[0]) != {"packages/Z80Core/hardware/z80/" + name for name in want}
                    or files(default[1]) or ("Z80CORE_SKETCHBOOK_DIR is not used" in output) != bool(setting)):
                raise Failure("no IDE settings, %s: wrong result of make deploy (%s)\n%s" % (
                    case, " ".join(sorted(files(user))), tail(output)))
        with open(config, "w", encoding="utf-8") as f:
            f.write("directories:\n  data: C:\\データ\n  user: C:\\スケッチ\n")
        for path in (os.path.dirname(core), os.path.dirname(copy)):
            os.makedirs(path)

        before, retry = want | {"1.1/old"}, "and run this again"
        deploying, old = os.path.join(out, "deploying"), os.path.join(core, "1.1", "old")
        deploy("first deploy, the new Core is in use", set(), mv=".z80.new", text=retry)
        write(os.path.join(copy, "old"))
        deploy("the Core in the sketchbook is in use", want, mv="z80", text=retry, ok=False, book="z80")
        deploy("the Core in the sketchbook cannot be deleted", want, ".z80.old", rm=".z80.old",
               text="the previous Core that was in the sketchbook", book=".z80.old")
        write(deploying, old)
        deploy("the previous Core is in use", before, mv="z80", text=retry, book=".z80.old")
        deploy("the new Core is in use and cannot be deleted", before, ".z80.new", mv=".z80.new", rm=".z80.new", text=retry,
               book=".z80.old")
        os.remove(deploying)
        deploy("the previous Core cannot be put back", set(), ".z80.old", mv=".z80.new .z80.old", text=retry, book=".z80.old")
        deploy("the previous Core is only in .z80.old, and the new Core is in use", before, mv=".z80.new", text=retry, book=".z80.old")
        write(deploying)
        deploy("the previous Core cannot be deleted", want, ".z80.old", rm=".z80.old", text="the Core was replaced", book=".z80.old")
        write(old)
        deploy("the previous Core exists", want)
        # リポジトリのクローンは、どこにあっても消さない
        write(old)
        for path, book in ((copy, "z80"), (core, ""), (os.path.join(core, "1.1"), "")):
            git = os.path.join(path, ".git")
            os.makedirs(git)
            deploy("a clone exists (%s)" % path, before, text="a clone of the repository", ok=False, book=book)
            os.rmdir(git)
            if path == copy:
                os.rmdir(copy)
        os.symlink(source, copy)
        deploy("the destination is the source folder", before, text="a clone of the repository", ok=False, book="z80")
        # WSL の設定で Windows のプログラムを実行できないときは、何も変えずに、フォルダを指定する方法を知らせる
        with open(powershell, "wb") as f:
            f.write(b"MZ\0\n")
        deploy("Windows programs cannot run", before, text="export Z80CORE_ARDUINO15_DIR=", ok=False, book="z80")

    def check_user_settings(self, sketch):
        """利用者の設定（platform.local.txt、boards.local.txt、GDB の設定、環境変数）があっても、このテストの結果は変わらず、
        設定のファイルも変わらない。利用者のファイルに触れないように、リポジトリの複製で、このテストを実行する"""
        top = os.path.join(self.work, "user settings")
        copy = os.path.join(top, "repository")
        work = os.path.join(copy, "build", "test-cpm")
        # 取得したツールは、複製せずにリンクにする。Windows では、テスト用の Core に取得したもの（install_core()）
        deps = os.path.join(work, "sketchbook", "hardware", "Z80Core", "z80", "tools", "deps") if WINDOWS \
            else os.path.join(copy, "tools", "deps")
        links = {deps: os.path.join(self.core, "tools", "deps")}
        for name in ("data", "sdcc"):
            links[os.path.join(work, name)] = os.path.join(self.work, name)
        for link in links:
            if os.path.lexists(link):       # リンクの先を削除しないように、先に外す
                (os.rmdir if WINDOWS else os.remove)(link)
        shutil.rmtree(top, ignore_errors=True)
        os.makedirs(copy)
        for name in build_package.CORE_FILES + ["extras", "tests", "Makefile", ".env.example"]:
            source, dest = os.path.join(ROOT, name), os.path.join(copy, name)
            if os.path.isdir(source):
                shutil.copytree(source, dest, ignore=shutil.ignore_patterns("deps", "build", "__pycache__"))
            else:
                shutil.copy2(source, dest)
        for link, source in links.items():
            os.makedirs(os.path.dirname(link), exist_ok=True)
            link_folder(source, link)
        config, bad = os.path.join(top, "config"), os.path.join(top, "bad")
        settings = {
            os.path.join(copy, "platform.local.txt"): "".join(
                "%s=%s\n" % (name, bad.replace("\\", "/")) for name in
                ("compiler.path", "tools.mame.mame", "tools.mame.rom_dir", "tools.mame.python",
                 "debug.cortex-debug.custom.gdbPath")),
            os.path.join(copy, "boards.local.txt"): "cpm.upload.maximum_size=1\n",
            # .gdbinit と同じように読まれる（macOS の GDB は、この場所を読まない）
            os.path.join(config, "gdb", "gdbinit"): "quit 1\n",
            os.path.join(bad, "stdlib.h"): "#error CPATH\n"}
        for path, text in settings.items():
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
        folders = [os.path.join(copy, name) for name in ("libraries", "tests")]
        before = [fetchcheck.files_in(f) for f in folders]
        env = {k: v for k, v in os.environ.items() if k.upper() != "NO_PROXY"}
        env.update(other_sdcc(os.path.join(top, "other sdcc")), XDG_CONFIG_HOME=config, Z80CORE_ROM_DIR=self.rom_dir(),
                   CPATH=bad, PYTHONVERBOSE="1", ARDUINO_SKETCH_ALWAYS_EXPORT_BINARIES="true",
                   http_proxy="http://127.0.0.1:1", MAKEFLAGS="n")       # n は、コマンドを表示するだけ
        # XDG_CONFIG_HOME を変えると、PATH の python3 が mise のものだと、版が決まらない
        env.setdefault("Z80CORE_PYTHON", sys.executable)
        items = ["export", "upload/CPM/examples/HelloWorld", "debug/Debug", "debug/command-line",
                 "debug/ide-exit", "fetch-error/rom"] + ([] if WINDOWS else ["settings/make"])
        with open(os.path.join(top, "stderr.log"), "wb") as log:    # PYTHONVERBOSE の出力が入る
            r = subprocess.run([sys.executable, os.path.join(copy, "extras", "test-cpm.py")] + items,
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=log, env=env, timeout=600)
        output = r.stdout.decode("utf-8", "replace")
        if r.returncode != 0 or output.count("] PASS: ") < len(items):
            raise Failure("the user settings changed the result of the test (%d, %s)\n%s" % (r.returncode, log.name, output))
        changed = [path for path, text in settings.items() if read_text(path) != text]
        if changed:
            raise Failure("the files of the user settings changed: %s" % " ".join(changed))
        if [fetchcheck.files_in(f) for f in folders] != before:
            raise Failure("unexpected files were created in the sketch folder: %s" % " ".join(folders))

    def check_run_cpm(self, sketch):
        """run-cpm.sh（Windows では run-cpm.bat）で .COM を直接実行する。MAME・ROM フォルダ・Python 3 は、
        環境変数か、オプションで指定する（オプションを優先する）。.COM より後の引数は MAME に渡る"""
        tools = os.path.join(self.core, "tools")
        command = ["cmd", "/d", "/c", "call", os.path.join(tools, "run-cpm.bat")] if WINDOWS \
            else ["sh", os.path.join(tools, "run-cpm.sh")]
        for case in ("option", "env"):
            out = os.path.join(sketch.out, "run-cpm-" + case)
            shutil.rmtree(out, ignore_errors=True)
            values, env = self.settings(out)
            names = {name: "Z80CORE_" + name.upper() for name in values}
            options = []
            if case == "option":
                env.update(dict.fromkeys(names.values(), os.path.join(out, "none")))
                options = ["--%s=%s" % (name.replace("_", "-"), value) for name, value in values.items()]
            else:
                env.update({names[name]: value for name, value in values.items()})
            log = os.path.join(out, "run.log")
            com = os.path.join(out, os.path.basename(sketch.file(".com")))
            shutil.copy(sketch.file(".com"), com)
            run_mame(command + options + [com, "-nothrottle", "-seconds_to_run", "15", "-snapshot_directory", "snap"],
                     out, env, log)
            check_screen(sketch, out, log)
            self.check_settings_used(out, values, "mkdisk.py")
        # MAME か Python 3 がなければ、「書き込み」でもデバッグでも、指定の方法を示して終わる
        conf = self.debug_info(sketch)
        server = [conf["serverpath"]] + debugcheck.server_arguments(conf, debugcheck.free_port(), out)
        none = os.path.join(out, "none")
        cases = [("mame", "no MAME", {"Z80CORE_MAME": none}), ("python", "no Python 3", {"Z80CORE_PYTHON": none})]
        if WINDOWS:
            store = os.path.join(out, "store")
            cases += [("python", "only python.exe of Microsoft Store", {"PATH": store_python(store), "Z80CORE_PYTHON": ""}),
                      # py で Python 3 を使えるので、足りないのは MAME だけ
                      ("mame", "py and no MAME", {"PATH": store_python(store, py=True), "Z80CORE_PYTHON": "", "Z80CORE_MAME": none})]
        for tool, case, missing, start in [(*case, start) for case in cases for start in (command + [com], server)]:
            r = subprocess.run(start, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               cwd=out, env=dict(env, **missing), timeout=120)
            output = r.stdout.decode("utf-8", "replace")
            # cortex-debug は、サーバーの終了コードを見ない
            if start is not server and r.returncode == 0 or "not found" not in output \
                    or "Z80CORE_" + tool.upper() not in output or "tools.mame." + tool not in output:
                raise Failure("%s, %s: should show how to specify %s and fail (%d)\n%s"
                              % ("debug server" if start is server else "run-cpm", case, tool, r.returncode, tail(output)))

    # --- デバッグ -------------------------------------------------------------

    def check_lines(self, sketch):
        problems = debugcheck.check_lines(self.gdb(sketch), sketch.build)
        if problems:
            raise Failure("%d differences\n%s" % (len(problems), "".join("  %s\n" % p for p in problems)))

    def check_debug(self, sketch, scenario, slow=0, launcher=()):
        """IDE の「デバッグの開始」と同じ形で始め、scenario の操作を行う。
        launcher は、IDE の代わりに、サーバーを起動するコマンド（既定は、このスクリプト）"""
        self.gdb(sketch)
        self.rom_dir()
        out = os.path.join(sketch.out, scenario.__name__)
        shutil.rmtree(out, ignore_errors=True)
        env = quiet_mame(self.mame(), out, self.env, slow)
        log = os.path.join(out, "debug.log")
        before = os.listdir(sketch.path)
        # サーバーのカレントフォルダは、IDE とは違い、テストのフォルダにする（MAME が作るファイルを残さない）
        s = debugcheck.DebugSession(self.debug_info(sketch), out, env, log, gdb_cwd=sketch.path, launcher=launcher)
        s.slow_env = quiet_mame(self.mame(), os.path.join(out, "slow"), self.env, SLOW_START)
        try:
            error = (s.start([(os.path.join(sketch.path, f), line)
                              for f, line in SCENARIO_BREAKPOINTS.get(scenario.__name__, [])])
                     or scenario(s, sketch.path))
        finally:
            s.close()
        if error:
            raise Failure("%s (%s)" % (error, log))
        check_files(out, MAME_FILES + ["slow"] + [f for f in os.listdir(out) if re.fullmatch(r"debug(-\d+)?\.log|debug-(steps|breaks)\.txt", f)])
        check_files(sketch.path, before)

    def check_command_line(self, sketch):
        """README.md の「コマンドラインでデバッグする」。「ツール → MAME debugger」の gdbstub で書き込み、
        .gdb の mame コマンドで接続する"""
        gdb = self.gdb(sketch)
        self.rom_dir()
        with socket.socket() as s:
            if os.name != "nt":      # 直前に使い終わったポートは、使える
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", GDBSTUB_PORT))
            except OSError as e:
                raise Failure("port %d is in use (quit the other MAME before running this): %s"
                              % (GDBSTUB_PORT, e))
        out = os.path.join(sketch.out, "command-line")
        shutil.rmtree(out, ignore_errors=True)
        env = quiet_mame(self.mame(), out, self.env)
        with open(os.path.join(out, "upload.log"), "w+b") as log:
            upload = subprocess.Popen([self.cli, "upload", "-b", FQBN + ":mamedebug=gdbstub",
                                       "--input-dir", sketch.build, sketch.path],
                                      stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                      cwd=out, env=env, **OWN_GROUP)
            try:
                r = subprocess.run([gdb, "-nh", "-q", "-batch", "-x", sketch.file(".gdb"),
                                    "-ex", "mame", "-ex", "break setup", "-ex", "continue", "-ex", "backtrace",
                                    "-ex", "break add", "-ex", "continue", "-ex", "next", "-ex", "print origin",
                                    "-ex", "disconnect", sketch.file(".elf")],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   cwd=out, timeout=150)
                output = r.stdout.decode("utf-8", "replace")
                if re.search("warning", output):
                    raise Failure("GDB showed a warning\n%s" % tail(output))
                check_patterns(output, [r"^Breakpoint \d+, setup \(\) at .*Debug\.ino:19", r"^19\t",
                                        r"^#1 .* in main \(\) at .*main\.c:14",
                                        r"^Breakpoint \d+, add \(\) at .*Debug\.ino:13", r"^13\t",
                                        r"^14\t", r"^\$1 = \{x = 3, y = 4\}"])
                code = upload.wait(timeout=30)
            except subprocess.TimeoutExpired as e:
                raise Failure("did not end: %s\n%s" % (e.cmd[0], tail(read_text(log.name))))
            finally:
                debugcheck.kill_tree(upload.pid)
                upload.wait()
            if code != 0:
                raise Failure("arduino-cli upload failed (%d)\n%s" % (code, tail(read_text(log.name))))
        # 書き込みとデバッグの MAME は、全画面ではなく、ウィンドウで開く
        args = read_text(os.path.join(out, "mame-args.txt"))
        if "-window" not in args.split():
            raise Failure("the option to open MAME in a window (-window) is missing: %s" % args)


def run_mame(command, out, env, log):
    """command を実行し、MAME が決めた時間だけ動いて、正しく終わることを確かめる"""
    with open(log, "wb") as f:
        p = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, cwd=out, env=env,
                             **OWN_GROUP)
        try:
            code = p.wait(timeout=120)
        except subprocess.TimeoutExpired:
            raise Failure("did not end: %s\n%s" % (" ".join(command), tail(read_text(log))))
        finally:
            debugcheck.kill_tree(p.pid)
            p.wait()
    if code != 0:
        raise Failure("failed (%d): %s\n%s" % (code, " ".join(command), tail(read_text(log))))


def check_screen(sketch, out, log):
    """MAME が終わるときに <out>/snap に保存した画面に、プログラムの出力があり、CP/M に戻っていることを確かめる"""
    shots = glob.glob(os.path.join(glob.escape(out), "snap", "**", "*.png"), recursive=True)
    if len(shots) != 1:
        raise Failure("the screen of MAME was not saved\n" + tail(read_text(log)))
    error = screencheck.check_screen(shots[0], os.path.basename(sketch.path), read_text(sketch.expected))
    if error:
        raise Failure("%s (%s)" % (error, shots[0]))


def link_folder(source, link):
    """link を、フォルダ source を指すリンクにする（Windows では、権限の要らないジャンクション）"""
    if WINDOWS:
        subprocess.run(["cmd", "/d", "/c", "mklink", "/J", link, source], check=True, stdout=subprocess.DEVNULL)
    else:
        os.symlink(source, link)


def remove_tree(folder):
    """フォルダを削除する。中のリンクの先は削除しない"""
    link = os.path.join(folder, "sketchbook", "hardware", "Z80Core", "z80", "tools", "deps")
    if os.path.lexists(link):
        (os.rmdir if WINDOWS else os.remove)(link)
    shutil.rmtree(folder, ignore_errors=True)


def check_patterns(output, patterns):
    """patterns の正規表現が、この順に output に現れることを確かめる"""
    pos = 0
    for pattern in filter(None, patterns):
        m = re.compile(pattern, re.MULTILINE).search(output, pos)
        if not m:
            raise Failure("an expected line is missing in the output of GDB: %s\n%s" % (pattern, tail(output)))
        pos = m.end()


def scenario_no_breakpoint(s, sketch):
    """ブレークポイントなし：止まらずに終わって CP/M に戻る。停止で MAME が終わる"""
    stop = s.wait_stop(10)
    if stop:
        return "stopped without a breakpoint: %s" % (stop,)
    stop = s.pause()
    if not stop or stop[3] is None or not 0xD000 <= stop[3] <= 0xFFFF:
        return "the program did not return to CP/M (paused at %s)" % (stop,)
    return s.stop(False)


def scenario_tail_call(s, sketch):
    """末尾呼び出しの行（16 行）に置いたブレークポイントで、その行として止まる"""
    stop = s.wait_stop(60)
    if not stop or stop[:3] != ("breakpoint-hit", "HelloWorld.ino", 16):
        return "did not stop at HelloWorld.ino:16: %s" % (stop,)
    # 止まった所が、16 行（関数の終わりで p_termcpm() を呼ぶ行）の命令であること：jp か call
    code = s.read_memory("$pc", 1)
    if code not in ("c3", "cd"):
        return "stopped at HelloWorld.ino:16, but not at the instruction that calls p_termcpm(): %s" % code
    return s.stop(False)


TAB_LINE = 11     # tab_calls += 2;


def scenario_tab(s, sketch):
    """スケッチの .ino 以外のファイルに置いたブレークポイントで止まる（名前に - を含む）。
    グローバル変数と static 変数も調べる"""
    stop = s.wait_stop(60)
    if not stop or stop[:3] != ("breakpoint-hit", "tab-2.c", TAB_LINE):
        return "did not stop at tab-2.c:%d: %s" % (TAB_LINE, stop)
    found = s.variables(os.path.join(sketch, "tab-2.c"))
    if found != ({"tab_count": "41 ')'"}, {"tab_calls": "0"}):
        return "wrong Global and Static variables: %s" % (found,)
    return s.stop(False)


def scenario_breakpoint13(s, sketch):
    stop = s.wait_stop(60)
    if not stop or stop[:3] != ("breakpoint-hit", "Debug.ino", 13):
        return "did not stop at Debug.ino:13: %s" % (stop,)
    return s.stop(False)


def scenario_operations(s, sketch):
    """tests/cpm/Debug/Debug.ino で、IDE のデバッグ画面の操作を順に行う"""
    ino = os.path.join(sketch, "Debug.ino")
    expect = [
        ("start", lambda: s.wait_stop(60), ("breakpoint-hit", "Debug.ino", 19)),
        ("step into", lambda: s.step("exec-step"), ("end-stepping-range", "Debug.ino", 13)),
        ("step over", lambda: s.step("exec-next"), ("end-stepping-range", "Debug.ino", 14)),
        ("step out", lambda: s.step("exec-finish"), ("function-finished", "Debug.ino", 19)),
    ]
    for name, action, want in expect:
        stop = action()
        if not stop or stop[:3] != want:
            return "%s: should stop at %s, but got %s" % (name, want, stop)
        if name == "start":
            frames = s.frames()
            if frames[:2] != [("Debug.ino", 19), ("main.c", 14)]:
                return "wrong call stack: %s" % frames
        if name == "step into":
            values = s.locals()
            if values.get("a") != "3" or values.get("b") != "4":
                return "wrong variables of add(): %s" % values
            # ウォッチ式、レジスタ（Registers）、メモリ
            watch = s.evaluate("a * 10 + b")
            if watch != "34":
                return "the watch expression a * 10 + b should be 34, but is %s" % watch
            registers = s.registers()
            if registers.get("pc") != stop[3]:
                return "the PC register is different from the address of the stop, 0x%x: %s" % (stop[3], registers)
            memory = s.read_memory("&origin", 4)
            if memory != "03000400":
                return "the memory of origin should be 03000400, but is %s" % memory
    # 停止中のブレークポイントの追加と削除、続行
    s.add_breakpoint(ino, 32)
    s.add_breakpoint(ino, 22)
    s.delete_breakpoint(ino, 19)
    s.cont()
    stop = s.wait_stop(30)
    if not stop or stop[:3] != ("breakpoint-hit", "Debug.ino", 32):
        return "continue: should stop at Debug.ino:32, but got %s" % (stop,)
    # 1 バイトの変数（d は A レジスタ）と、レジスタの組の変数（n は DE）
    values = s.locals()
    if values.get("d") != "67 'C'" or values.get("n") != "2":
        return "wrong variables of next(): %s" % values
    s.cont()
    stop = s.wait_stop(30)
    if not stop or stop[:3] != ("breakpoint-hit", "Debug.ino", 22):
        return "continue: should stop at Debug.ino:22, but got %s" % (stop,)
    # 変数の書き換え
    if s.evaluate("total") != "7":
        return "total should be 7, but is %s" % s.evaluate("total")
    s.assign("total", "300")
    if s.evaluate("total") != "300":
        return "total should be 300 after the change, but is %s" % s.evaluate("total")
    # プログラムを終わらせ、実行中にブレークポイントを置いて再起動する
    s.delete_breakpoint(ino, 32)
    s.delete_breakpoint(ino, 22)
    s.cont()
    if s.wait_stop(3):
        return "stopped without a breakpoint"
    s.add_breakpoint_running(ino, 13)
    s.restart(running=True)
    stop = s.wait_stop(60)
    if not stop or stop[:3] != ("breakpoint-hit", "Debug.ino", 13):
        return "restart (running): should stop at Debug.ino:13, but got %s" % (stop,)
    # 条件付きのブレークポイント：条件が合わない 14 行では止まらず、合う 31 行で止まる
    s.add_breakpoint(ino, 14, "sum == 8")
    s.add_breakpoint(ino, 31, "n == 2")
    s.cont()
    stop = s.wait_stop(30)
    if not stop or stop[:3] != ("breakpoint-hit", "Debug.ino", 31):
        return "continue: should stop at Debug.ino:31, but got %s" % (stop,)
    # 別のブレークポイントで止まっているときの再起動。起動し直す途中に、そこで止まらないこと
    s.restart(running=False)
    stop = s.wait_stop(60)
    if not stop or stop[:3] != ("breakpoint-hit", "Debug.ino", 13):
        return "restart (paused): should stop at Debug.ino:13, but got %s" % (stop,)
    values = s.locals()
    if values.get("a") != "3" or values.get("b") != "4":
        return "wrong variables of add() after the restart: %s" % values
    return s.stop(False)


def scenario_registers(s, sketch):
    """IDE の「Registers」に、すべてのレジスタの値が正しい名前で出る（tests/cpm/Registers/Registers.ino）"""
    stop = s.wait_stop(60)
    if not stop or stop[1] != "Registers.ino":
        return "did not stop at check(): %s" % (stop,)
    found = s.registers()
    want = {"af'": 0x1112, "bc'": 0x2122, "de'": 0x3132, "hl'": 0x4142, "af": 0x5152, "bc": 0x6162, "de": 0x7172,
            "hl": 0x8182, "ix": 0x9192, "iy": 0xA1A2, "pc": stop[3]}
    wrong = {name: hex(found.get(name, -1)) for name, value in want.items() if found.get(name) != value}
    if wrong:
        return "wrong register values: %s" % wrong
    # SP の指す所に、check() から戻る場所（pop ix、ret）のアドレスがある
    back = s.read_memory("*(unsigned int *)0x%x" % found["sp"], 3)
    if back != "dde1c9":
        return "wrong SP: 0x%x (code at the return address: %s)" % (found["sp"], back)
    return s.stop(False)


def step_line(text):
    """tests/cpm/Step/Step.ino の行の番号"""
    lines = read_text(os.path.join(ROOT, "tests", "cpm", "Step", "Step.ino")).splitlines()
    if lines.count(text) != 1:
        raise Failure("Step.ino should have exactly one such line, but has %d: %s" % (lines.count(text), text))
    return lines.index(text) + 1


STEP_LINE = step_line("    int32_t n = 0;")      # setup() の先頭


def step_values(s, frame):
    """コールスタックの frame 番目の関数の、変数の値（steps.txt の形）"""
    values = []
    for name, value in s.all_locals(frame):
        pointer = re.fullmatch(r"(?:\(.*\) )?0x[0-9a-f]+(?: <([^>]+)>)?(?: (\".*))?", value)
        if value == "<optimized out>":
            value = "-"
        elif pointer:                                   # アドレスは除き、指している値と、指している変数の名前にする
            place, value = pointer.group(1), pointer.group(2) or s.evaluate("*" + name, frame)
            if re.match(r"\{.*\(.*\)\} 0x", value):     # 関数
                value = "&" + place
            else:
                if value == "{...}":                    # 構造体
                    value = s.evaluate_all("*" + name, frame)
                value = "->" + value + (" <%s>" % place if place else "")
        values.append("%s=%s" % (name, value))
    return "; ".join(values)


STEP_HEADERS = ("inline.h",)       # スケッチに展開される関数のあるファイル
STEP_GLOBALS = ("result", "wide_result", "calls", "ticks", "buffer", "bytes", "grid", "halves")  # Step.ino の、変わる全体の変数


def step_state(s, depth, known):
    """止まった所の、コールスタック・変数の値（steps.txt の 1 行）と、コールスタックの深さ。
    depth は、前に止まった所の深さ。関数に入ったときは、呼び出した関数の変数の値も調べる。
    known は、前に止まった所の、全体の変数の値。変わった値だけを書き、known に入れる"""
    stack = s.stack()
    # 同じ名前のローカル変数がない、いちばん外側の関数（main）で調べる
    values = [(name, s.evaluate_all(name, len(stack) - 1)) for name in STEP_GLOBALS]
    changed = [(name, value) for name, value in values if value != known.get(name)]
    known.update(changed)
    frames = [0, 1] if len(stack) > max(depth, 2) else [0]    # 2 は、setup() と、それを呼び出す main()
    return " | ".join([" < ".join("%s:%s%d" % (func, "%s:" % name if name in STEP_HEADERS else "", line)
                                  for func, name, line in stack)]
                      + [step_values(s, frame) for frame in frames]
                      + (["globals " + "; ".join("%s=%s" % x for x in changed)] if changed else [])), len(stack)


def same_state(got, want):
    """want の「名前=?」（まだ値を入れていない変数）には、どんな値でも合う。「名前=値?」には、その値か - が合う"""
    parts = re.split(r"(?<==)([^=;]*)\?(?=;| \||$)", want)
    pattern = "".join(re.escape(part) if i % 2 == 0 else "(?:%s|-)" % re.escape(part) if part else ".*"
                      for i, part in enumerate(parts))
    return re.fullmatch(pattern, got) is not None


def only_hidden(got, want):
    """got が want と違うのは、値が見えない（-）か、見えるようになっているかだけか"""
    got, want = (re.split(r"; | \| ", state) for state in (got, want))
    return len(got) == len(want) and all(same_state(g, w) or "=" in w and g.split("=")[0] == w.split("=")[0]
                                         and "-" in (g.split("=", 1)[1], w.split("=", 1)[1])
                                         for g, w in zip(got, want))


def expected_steps(path):
    """steps.txt の、この OS での正解。Windows の SDCC は違う命令を作るので、止まる所が違う行には、印がある"""
    mine, other = ("<Windows> ", "<not Windows> ")[::1 if WINDOWS else -1]
    return [l[len(mine):] if l.startswith(mine) else l for l in read_text(path).splitlines() if not l.startswith(("#", other))]


def scenario_steps(s, sketch):
    """setup() の先頭から終わりまで、ステップインを繰り返し、止まった行・コールスタック・変数の値のすべてが
    steps.txt と同じであることを確かめる。別のファイルの関数（report）に入ったら、ステップアウトで戻る"""
    wants = expected_steps(os.path.join(sketch, "steps.txt"))
    types = {}
    source = read_text(os.path.join(sketch, "Step.ino")).splitlines()
    last = "setup:%d " % (source.index("    p_termcpm();") + 1)
    wrong, hidden, got, depth, known = [], [], [], 0, {}
    stop = s.wait_stop(60)
    try:
        while stop and stop[1] and len(got) < 5000:
            if stop[1] != "Step.ino" and stop[1] not in STEP_HEADERS:
                stop = s.step("exec-finish")
                if not stop or stop[0] != "function-finished":
                    return "after stop %d, step out does not return: %s" % (len(got), stop)
                continue
            state, depth = step_state(s, depth, known)
            got.append(state)
            found = types.setdefault(got[-1].split(":")[0], [])
            found += [t for t in s.types() if t not in found]
            if got[-1].startswith(last):
                # 名前のない構造体の番号（struct __00000001）は、ヘッダーの構造体の数で変わる
                got += [re.sub(r"\b__\d{8}\b", "__", "types %s | %s" % (func, "; ".join("%s=%s" % t for t in found)))
                        for func, found in types.items()]
                break
            stop = s.step("exec-step")
    finally:
        # 違ったときに、steps.txt と比べられるように残す
        with open(os.path.splitext(s.logf.name)[0] + "-steps.txt", "w", encoding="utf-8") as f:
            f.write("".join(l + "\n" for l in got))
    for i in range(max(len(wants), len(got))):
        want, have = (l[i] if i < len(l) else "(none)" for l in (wants, got))
        if not same_state(have, want):
            (hidden if only_hidden(have, want) else wrong).append("  stop %d: %s\n      (expected: %s)" % (i + 1, have, want))
    if wrong or hidden or not wants:
        return "wrong results of stepping: %d\n%s\nonly the visibility of a value is different: %d\n%s\n" % (
            len(wrong), "\n".join(wrong[:200]), len(hidden), "\n".join(hidden[:200]))
    return s.stop(False)


def scenario_every_line(s, sketch):
    """全部の行にブレークポイントを置いて続行を繰り返し、止まった関数と行（そこに置いた、ほかのブレークポイントの行も）の順番が
    breaks.txt と同じであることを確かめる"""
    ino = os.path.join(sketch, "Step.ino")
    wants = [l for l in read_text(os.path.join(sketch, "breaks.txt")).splitlines() if not l.startswith("#")]
    source = read_text(ino).splitlines()
    last, got = source.index("    p_termcpm();") + 1, []
    stop = s.wait_stop(60)
    s.delete_breakpoint(ino, STEP_LINE)
    # GDB は、止まるたびに全部のブレークポイントを外して、続行のたびに置き直す。数が多いと遅いので、置いたままにする
    s.do("gdb-set breakpoint always-inserted on")
    # 関数の宣言の最初の行（何行かに分けて書いた関数もある）
    heads = [next(n for n in range(i - 1, 0, -1) if re.match(r"\w", source[n - 1]))
             for i, l in enumerate(source, 1) if l == "{"]
    for line in range(1, len(source) + 1):
        try:
            placed = s.add_breakpoint(ino, line)
            if placed != line:  # 文のない行。GDB は、次の文の行に置く
                if any(line < first <= placed for first in heads):
                    return "the breakpoint at line %d, outside of a function, is set in the next function (line %d)" % (line, placed)
                s.delete_breakpoint(ino, line)
                del s.places[line]
        except debugcheck.DebugError as e:           # 次の文が、その行より後で始まる関数の中にあると、GDB は置かない
            if "No compiled code for line" not in str(e):
                raise
    try:
        while stop and stop[1] and len(got) < 5000:
            # 表示する行のほかに、そこに置いたブレークポイントの行（通っていない文なら、余計に止まったことになる）
            others = sorted(line for line, places in s.places.items() if stop[3] in places and line != stop[2])
            got.append("%s:%d%s" % (re.search(r'func="([^"]*)"', s.stopped).group(1), stop[2],
                                    "".join("+%d" % line for line in others)))
            if stop[2] == last:
                break
            s.cont()
            stop = s.wait_stop(30)
            if stop and stop[0] != "breakpoint-hit":
                return "after stop %d, does not stop at a breakpoint: %s" % (len(got), stop)
    finally:
        # 違ったときに、breaks.txt と比べられるように残す
        with open(os.path.splitext(s.logf.name)[0] + "-breaks.txt", "w", encoding="utf-8") as f:
            f.write("".join(l + "\n" for l in got))
    if got != wants or not wants:
        at = next((i for i, (a, b) in enumerate(zip(got, wants)) if a != b), min(len(got), len(wants)))
        return "wrong place of stop %d: %s\n      (expected: %s)" % (
            at + 1, " -> ".join(got[max(at - 3, 0):at + 5]), " -> ".join(wants[max(at - 3, 0):at + 5]))
    return s.stop(False)


def scenario_over_out(s, sketch):
    """setup() の各行をステップオーバーし、次の行で止まること。その後、関数の最後の文のブレークポイントで、呼び出すたびに
    （if の中と else の中のどちらを通っても）止まり、ステップアウトで、呼び出した行に戻ること"""
    ino = os.path.join(sketch, "Step.ino")
    source = read_text(ino).splitlines()
    lines = [i for i, l in enumerate(source, 1) if i > source.index("void setup(void)") and re.match(r"    \w", l)]
    stop = s.wait_stop(60)
    first = lines.index(stop[2]) if stop and stop[2] in lines else None
    if first is None:
        return "did not stop at setup(): %s" % (stop,)
    for line in lines[first + 1:]:
        stop = s.step("exec-next")
        if not stop or stop[:3] != ("end-stepping-range", "Step.ino", line):
            return "step over: should stop at Step.ino:%d, but got %s" % (line, stop)
    s.delete_breakpoint(ino, SCENARIO_BREAKPOINTS["scenario_over_out"][0][1])
    # 関数の最後の文にブレークポイントを置き、起動し直す
    calls, name = {}, None
    for i, l in enumerate(source, 1):
        m = re.match(r"(?:\w+ )+\*?(\w+)\(", l)
        name = m.group(1) if m else name
        if l.startswith("    return") and name:
            calls[name] = i
    # 計算の結果がもう戻り値の場所にあって、return に命令がなければ、GDB は、その次の } に置く
    ends = {i + 1 for line in calls.values() for i in (line - 1, line) if i < line or source[i] == "}"}
    # setup() から呼び出して、最後の文を通る回数（別の return から戻るときは通らない）。それより後は、ほかの関数から
    # 呼ばれたときに止まらないように、ブレークポイントを外す
    passed, last = set(), {}
    for m in re.finditer(r"^(\w+):(\d+) < setup:(\d+) ", "\n".join(expected_steps(os.path.join(sketch, "steps.txt"))), re.M):
        call, line = (m.group(1), m.group(3)), int(m.group(2))
        if line in ends and (line in calls.values() or not source[last.get(call, 1) - 1].strip().startswith("return")):
            passed.add(call)
        last[call] = line
    times = {name: n for name, n in ((name, sum(p[0] == name for p in passed)) for name in calls) if n}
    for name in times:
        s.add_breakpoint(ino, calls[name])
    begins = debugcheck.statement_lines(os.path.dirname(s.conf["executable"]), "Step.ino")
    s.restart(running=False)

    def leave(stop):
        """関数の最後の文から、ステップアウトする。その文が呼び出す関数の中のブレークポイントで止まれば、先に、その関数から戻る"""
        if not stop or stop[:2] != ("breakpoint-hit", "Step.ino") or stop[2] not in ends:
            return "did not stop at the last statement of a function (times left: %s): %s" % (times, stop)
        stack = s.stack()
        name, back = stack[0][0], s.addresses()[1]
        times[name] -= 1
        if not times[name]:
            del times[name]
            s.delete_breakpoint(ino, calls[name])
        stop = s.step("exec-finish")
        while stop and stop[0] == "breakpoint-hit" and s.stack()[-len(stack):] == stack != s.stack():
            error = leave(stop)
            if error:
                return error
            stop = s.step("exec-finish")
        called = s.stack() if stop and stop[0] == "breakpoint-hit" else []
        if called[1:] == stack[1:] and called[0][0] != name and called[0][0] + "(" in source[stack[0][2] - 1]:
            return leave(stop)          # 最後の文の呼び出しが jp なら、呼び出された関数が、同じ呼び出し元に戻る
        caller, _, line = stack[1]
        # 呼び出した所に戻ること。その文の命令がもうなければ、そこは、次の行の始まりになる。展開した関数（static inline）では、
        # GDB は、戻った所が文の途中なら、次の行まで進む（README.md の「制限」）。どちらも、止まった所が、SDCC の
        # リスト（.rst）でも、次の行の始まりであること。次の行が、展開した関数から始まるときは、その関数の行になっている
        expanded = any(re.match(r"static inline [\w ]+ \*?%s\(" % name, l) for l in source)
        if stop and stop[2] == line + 1 and (expanded or stop[3] == back):
            path, begin, call = begins.get(stop[3], (None, None, None))
            top = max(i for i in range(1, line) if re.match(r"\w", source[i - 1]))      # 呼び出し元の関数の始まり
            if call == line + 1 and (begin == call or path != "Step.ino" or not top < begin <= call):
                line += 1
        if not stop or stop[:3] != ("function-finished", "Step.ino", line):
            return "step out: should return from %s to Step.ino:%d, but got %s" % (name, line, stop)
        if not expanded and stop[3] != back:
            return "step out: should return from %s to 0x%x, but got %s" % (name, back, stop)
        # 戻った所の前に、呼び出しの命令（call nn・call cc,nn）があること。戻る所は、GDB が、この Core の表で求めている
        if not expanded and int(s.read_memory("0x%x" % (back - 3), 1), 16) not in [0xCD] + [0xC4 | n << 3 for n in range(8)]:
            return "step out: no call instruction before the return address from %s, 0x%x" % (name, back)
        if "return-value=" in s.stopped:
            return "step out: GDB shows a return value that it cannot know: %s" % s.stopped
        rest = [(caller, "Step.ino", line)] + stack[2:]
        if s.stack() != rest:
            return "call stack after step out: should be %s, but is %s" % (rest, s.stack())
        return None

    while times:
        error = leave(s.wait_stop(60))
        if error:
            return error
        s.cont()
    return s.stop(True)


# IDE の代わりに、サーバーを起動して待つプロセス
LAUNCHER = [sys.executable, "-c", "import subprocess, sys; sys.exit(subprocess.call(sys.argv[1:]))"]


def scenario_ide_exit(s, sketch):
    """IDE が急に終わると（デバッグを止めずに閉じたときや、異常終了）、MAME と、起動したスクリプトも終わる"""
    stop = s.wait_stop(60)
    if not stop or stop[:3] != ("breakpoint-hit", "Debug.ino", 19):
        return "should stop at Debug.ino:19, but got %s" % (stop,)
    return s.kill_ide()


def scenario_running(s, sketch):
    """loop() が回り続けるスケッチで、一時停止と、実行中のブレークポイントの追加・削除"""
    ino = os.path.join(sketch, "HelloWorld.ino")
    if s.wait_stop(5):
        return "stopped without a breakpoint"
    # 遅い PC では、CP/M がまだスケッチを読み込んでいることがあるので、loop に入るまで繰り返す
    for _ in range(10):
        stop = s.pause()
        if not stop or stop[1] in ("HelloWorld.ino", "main.c"):
            break
        s.cont()
        time.sleep(5)
    if not stop or stop[1] not in ("HelloWorld.ino", "main.c"):
        return "pause: should stop in loop, but got %s" % (stop,)
    s.cont()
    s.add_breakpoint_running(ino, 14)
    stop = s.wait_stop(20)
    if not stop or stop[:3] != ("breakpoint-hit", "HelloWorld.ino", 16):  # 中身が空なので、} の行になる
        return "breakpoint set while running: should stop at HelloWorld.ino:16, but got %s" % (stop,)
    s.delete_breakpoint(ino, 14)
    s.cont()
    stop = s.wait_stop(5)
    if stop:
        return "stopped after the breakpoint was deleted: %s" % (stop,)
    return s.stop(True)


def scenario_again(s, sketch):
    """「デバッグの開始」を続けて押したときと、デバッグ中にもう一度押したとき。
    IDE は、押すたびに新しいデバッグを始め、続けて押すと同じポートを渡すことがある"""
    ino = os.path.join(sketch, "Debug.ino")
    at19, at13 = ("breakpoint-hit", "Debug.ino", 19), ("end-stepping-range", "Debug.ino", 13)
    others = []

    def another(env=s.env):
        others.append(type(s)(s.conf, s.cwd, env, "%s-%d.log" % (os.path.splitext(s.logf.name)[0], len(others) + 2),
                              gdb_cwd=s.gdb_cwd))
        return others[-1]

    def start_together(sessions, gap=0.15):
        """同じポートで gap 秒ごとに始め、それぞれの最初の停止を返す"""
        port, results = debugcheck.free_port(), [None] * len(sessions)

        def run(i, x):
            results[i] = x.start([(ino, 19)], port) or x.wait_stop(60)
        threads = [threading.Thread(target=run, args=a) for a in enumerate(sessions)]
        for t in threads:
            t.start()
            time.sleep(gap)
        for t in threads:
            t.join()
        return [r[:3] if isinstance(r, tuple) else r for r in results]

    try:
        stop = s.wait_stop(60)
        if not stop or stop[:3] != at19:
            return "start: should stop at Debug.ino:19, but got %s" % (stop,)
        # デバッグ中の開始：新しいほうだけが正常に終わり、前のデバッグは続けられる
        ended = ("exited-normally", None, None)
        stops = start_together([another(), another()])
        if stops != [ended, ended]:
            return "start while debugging: the new sessions should end normally, but got %s" % stops
        stop = s.step("exec-step")
        if not stop or stop[:3] != at13:
            return "step into after the start while debugging: should stop at Debug.ino:13, but got %s" % (stop,)
        # 停止の直後の、続けて 3 回の開始：1 つだけが MAME につながる
        error = s.stop(False)
        if error:
            return error
        three = [another() for _ in range(3)]
        stops = start_together(three)
        if sorted(stops, key=str) != sorted([at19, ended, ended], key=str):
            return "3 starts in a row: only one should stop at Debug.ino:19, but got %s" % stops
        first = three[stops.index(at19)]
        # 起動の途中の、続けて 3 回の開始：最後のものだけが MAME につながる
        error = first.stop(False)
        if error:
            return error
        three = [another(s.slow_env) for _ in range(3)]
        stops = start_together(three, 2)
        if stops != [ended, ended, at19]:
            return "starts during the startup: only the last one should stop at Debug.ino:19, but got %s" % stops
        first = three[2]
        stop = first.step("exec-step")
        if not stop or stop[:3] != at13:
            return "step into after the starts during the startup: should stop at Debug.ino:13, but got %s" % (stop,)
        # プログラムが変わった後の開始：新しいプログラムで始まり、一時停止中の前のデバッグは自分で終わる
        com = next(f for f in s.conf["configFiles"] if f.endswith(".com"))
        with open(com, "rb") as f:
            program = f.read()
        try:
            with open(com, "wb") as f:
                f.write(program + b"\0")
            new = another()
            stops = start_together([new])
        finally:
            with open(com, "wb") as f:
                f.write(program)
        if stops != [at19]:
            return "start after the program changed: should stop at Debug.ino:19, but got %s" % stops
        stop = first.wait_stop(10)
        if not stop or stop[:3] != ended:
            return "start after the program changed: the previous session should end normally, but got %s" % (stop,)
        # MAME が終わると（ウィンドウを閉じるなど）、一時停止中でも実行中でも、デバッグも正常に終わる
        new.kill_mame()
        stop = new.wait_stop(10)
        if not stop or stop[:3] != ended:
            return "MAME ended while paused: the session should end normally, but got %s" % (stop,)
        running = another()
        error = running.start()
        if error:
            return error
        stop = running.wait_stop(8)
        if stop:
            return "stopped without a breakpoint: %s" % (stop,)
        running.kill_mame()
        stop = running.wait_stop(10)
        if not stop or stop[:3] != ended:
            return "MAME ended while running: the session should end normally, but got %s" % (stop,)
        return None
    finally:
        for x in others:
            x.close()


# 開始のときに置くブレークポイント
SCENARIO_BREAKPOINTS = {
    "scenario_tail_call": [("HelloWorld.ino", 16)],
    "scenario_tab": [("tab-2.c", TAB_LINE)],
    "scenario_breakpoint13": [("Debug.ino", 13)],
    "scenario_operations": [("Debug.ino", 19)],
    "scenario_steps": [("Step.ino", STEP_LINE)],
    "scenario_over_out": [("Step.ino", STEP_LINE)],
    "scenario_every_line": [("Step.ino", STEP_LINE)],
    "scenario_registers": [("Registers.ino", 15)],
    "scenario_again": [("Debug.ino", 19)],
    "scenario_ide_exit": [("Debug.ino", 19)],
}


def sketches(work):
    """tests/cpm/ のスケッチと、Core 同梱ライブラリのサンプル：{名前: Sketch}"""
    found = {}
    top = os.path.join(ROOT, "tests", "cpm")
    for name in sorted(os.listdir(top)):
        path = os.path.join(top, name)
        found[name] = Sketch(name, path, os.path.join(work, name), os.path.join(path, "expected.txt"))
    for path in sorted(glob.glob(os.path.join(ROOT, "libraries", "*", "examples", "*"))):
        lib, name = path.split(os.sep)[-3], os.path.basename(path)
        label = "%s/examples/%s" % (lib, name)
        found[label] = Sketch(label, path, os.path.join(work, "examples", lib, name),
                              os.path.join(ROOT, "tests", "examples", lib, name, "expected.txt"))
    return found


def all_items(t):
    """確かめる項目：(名前, 使うスケッチか None, 確かめる関数) の一覧"""
    s = sketches(t.work)
    run = [x for x in s.values() if LINUX or x.name in EVERY_OS]     # LINUX の項目は、OS によって変わらない
    items = [("build-error/" + os.path.basename(p), None, functools.partial(t.check_build_error, p))
             for p in sorted(glob.glob(os.path.join(ROOT, "tests", "compile-error", "*")))]
    items += [("build-options/warnings", None, t.check_warnings),
              ("build-options/flags", None, t.check_flags),
              ("build-options/variable-size", s["Memory"], t.check_memory),
              ("build-options/rebuild", s["Assembly"], t.check_rebuild),
              ("build-options/binary-constants", None, t.check_binary),
              ("build-options/library-for-assembly", None, t.check_assembly_library),
              ("build-options/precompiled-library", None, t.check_precompiled)]
    if LINUX:
        items.append(("standard-library", s["StdLib"], t.check_standard_library))
    items.append(("export", s["CPM/examples/HelloWorld"], t.check_export))
    items.append(("old-debug-files", s["CPM/examples/HelloWorld"], t.check_old_elf))
    items.append(("library-examples", None, t.check_library_examples))
    items.append(("rom-folder", None, t.check_rom_folder))
    items += [("run/" + x.name, x, t.check_run) for x in run]
    items += [("upload/" + x.name, x, t.check_upload) for x in s.values()
              if "/examples/" in x.name or x.name == "multi_file-1"]
    items.append(("upload/mame-debugger", s["CPM/examples/HelloWorld"],
                  functools.partial(t.check_upload, debugger=True)))
    items.append(("settings/platform.local.txt", s["CPM/examples/HelloWorld"], t.check_platform_local))
    items.append(("settings/run-cpm", s["CPM/examples/HelloWorld"], t.check_run_cpm))
    items.append(("settings/menu", s["CPM/examples/HelloWorld"], t.check_menu))
    items.append(("settings/user-settings", s["CPM/examples/HelloWorld"], t.check_user_settings))
    if not WINDOWS:     # README.md の Windows の手順では、make を使わない
        items.append(("settings/make", None, t.check_make))
        items.append(("settings/deploy", None, t.check_deploy))
    # Windows の SDCC は、Linux・macOS のものと違う命令を作るので、いちばん行の多いスケッチの行と変数も確かめる
    items += [("lines/" + x.name, x, t.check_lines) for x in s.values()
              if LINUX or x.name == "multi_file-1" or WINDOWS and x.name == "Step"]
    items += [("debug/" + x.name, x, t.check_gdb_commands) for x in s.values()
              if os.path.exists(os.path.join(x.path, "gdb.txt")) and (LINUX or x.name == "Debug")]
    items.append(("debug/command-line", s["Debug"], t.check_command_line))
    scenarios = [
        ("no-breakpoint", "CPM/examples/HelloWorld", scenario_no_breakpoint, 0),
        ("tail-call", "CPM/examples/HelloWorld", scenario_tail_call, 0),
        ("operations", "Debug", scenario_operations, 0),
        ("every-line", "Step", scenario_every_line, 0),
        ("step-over-and-out", "Step", scenario_over_out, 0),
        ("sketch-c-file", "multi_file-1", scenario_tab, 0),
        ("registers", "Registers", scenario_registers, 0),
    ] if LINUX else []
    if LINUX or WINDOWS:
        scenarios.append(("step-by-step", "Step", scenario_steps, 0))
    scenarios += [
        ("pause-and-running", "HelloWorld", scenario_running, 0),
        ("repeated-start", "Debug", scenario_again, 0),
        ("slow-mame", "Debug", scenario_breakpoint13, SLOW_START),
    ]
    for name, sketch, scenario, slow in scenarios:
        items.append(("debug/" + name, s[sketch], functools.partial(t.check_debug, scenario=scenario, slow=slow)))
    items.append(("debug/ide-exit", s["Debug"],
                  functools.partial(t.check_debug, scenario=scenario_ide_exit, launcher=LAUNCHER)))
    items.append(("fetch-error/tools", None, t.check_fetch_tools))
    items.append(("fetch-error/rom", None, t.check_fetch_rom))
    items.append(("fetch-error/build-and-upload", s["CPM/examples/HelloWorld"], t.check_fetch_build))
    used = [i[1] for i in items]
    return [("build/" + x.name, x, t.check_build) for x in s.values() if x in used] + items


def select(items, names):
    """名前か、名前の / より後が names にある項目と、それに使うスケッチのビルド"""
    unknown = [n for n in names if not any(n in (i[0], i[0].split("/", 1)[-1]) for i in items)]
    if unknown:
        raise Failure("no such item: %s\nitems:\n%s" % (" ".join(unknown), "".join("  %s\n" % i[0] for i in items)))
    chosen = [i for i in items if not names or i[0] in names or i[0].split("/", 1)[-1] in names]
    builds = ["build/" + i[1].name for i in chosen if i[1]]
    return [i for i in items if i in chosen or i[0] in builds]


def install_core(work):
    """リポジトリの Core を見せる、テスト専用のスケッチブックフォルダを作る。利用者の platform.local.txt と
    boards.local.txt は入れない（中身によって、テストの結果が変わったり、MAME の画面が開いたりするため）"""
    core = os.path.join(work, "sketchbook", "hardware", "Z80Core", "z80")
    names = build_package.CORE_FILES
    if not WINDOWS:
        # リポジトリのフォルダを移したり複製したりすると、前の場所の Core を指したままになるので、毎回作り直す。
        # このフォルダはリポジトリの中にあるので、ルートへのリンクにすると循環する
        if os.path.islink(core):
            os.remove(core)
        elif os.path.isdir(core):
            shutil.rmtree(core)
        os.makedirs(core)
        for name in names:
            os.symlink(os.path.join(ROOT, name), os.path.join(core, name))
        return
    # Windows ではシンボリックリンクの作成に権限が要るため、コピーする。前に取得した GDB は残す
    deps, kept = os.path.join(core, "tools", "deps"), os.path.join(work, "deps")
    if os.path.isdir(deps):
        shutil.rmtree(kept, ignore_errors=True)
        os.rename(deps, kept)
    if os.path.isdir(core):
        shutil.rmtree(core)
    os.makedirs(core)
    for name in names:
        source = os.path.join(ROOT, name)
        (shutil.copytree if os.path.isdir(source) else shutil.copy2)(source, os.path.join(core, name))
    if os.path.isdir(kept):
        shutil.rmtree(deps, ignore_errors=True)
        os.rename(kept, deps)


def run_items(items):
    """項目を順に確かめ、失敗した項目の名前を返す"""
    failed = []
    for i, (name, sketch, check) in enumerate(items, 1):
        started, error = time.monotonic(), None
        try:
            if sketch is None:
                check()
            elif sketch.error and not name.startswith("build/"):
                raise Failure(sketch.error)
            else:
                check(sketch)
        except (Failure, debugcheck.DebugError) as e:
            error = str(e)
        except Exception:
            error = traceback.format_exc()
        print("[%d/%d] %s: %s (%.1f s)%s" % (i, len(items), "FAIL" if error else "PASS", name,
                                            time.monotonic() - started,
                                            "\n" + error.rstrip() if error else ""), flush=True)
        if error:
            failed.append(name)
    return failed


def main(argv):
    # Windows の日本語以外のコードページでも表示できるようにする
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    drop_user_settings()
    work = os.path.join(ROOT, "build", "test-cpm")
    install_core(work)
    # Boards Manager でインストールした Core があると、Arduino CLI はそちらを使うため、
    # データフォルダ（Arduino15）もテスト専用にする。ビルドのキャッシュも、利用者のものを使わない
    data, cache = os.path.join(work, "data"), os.path.join(work, "cache")
    # 前のテストのキャッシュは使わない（Arduino CLI は、SDCC の版が変わっても、キャッシュを作り直さない）
    shutil.rmtree(cache, ignore_errors=True)
    env = dict(os.environ, ARDUINO_DIRECTORIES_USER=os.path.join(work, "sketchbook"),
               ARDUINO_DIRECTORIES_DATA=data, ARDUINO_DIRECTORIES_DOWNLOADS=os.path.join(data, "staging"),
               ARDUINO_BUILD_CACHE_PATH=cache)
    try:
        t = Tester(work, env)
        items = all_items(t)
        chosen = select(items, argv)
    except Failure as e:
        print("error: %s" % e, file=sys.stderr)
        return 1
    try:
        failed = run_items(chosen)
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130

    print()
    print("passed: %d, failed: %d" % (len(chosen) - len(failed), len(failed)))
    if len(chosen) < len(items):
        print("checked only the specified items (not checked: %d)" % (len(items) - len(chosen)))
    if failed:
        print("failed:\n" + "".join("  %s\n" % n for n in failed), end="")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

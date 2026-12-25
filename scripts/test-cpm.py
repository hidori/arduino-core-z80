#!/usr/bin/env python3
"""Generic CP/M 向けの E2E テスト。

tests/cpm/<名前>/ ごとに、スケッチを Arduino CLI でビルドし、
生成された .COM を MAME の RC2014 Pro（RC2014 公式の CP/M 2.2）で実行して、
シリアルコンソールの出力を検証する。

各テストディレクトリの内容：
  <名前>.ino    スケッチ
  expected.txt  出力に含まれるべき行の正規表現（1 行に 1 つ）。
                先頭が ! の行は、出力に含まれてはならないものの正規表現。
  input.txt     （任意）コンソールへの入力。プログラムが READY の行を出力したら、
                その内容を 1 文字ずつ送る（改行 LF は CR に変換する）。
  timeout       （任意）.COM の起動から打ち切りまでの秒数（既定 5）。
                main() から戻るスケッチは、CP/M のプロンプトに戻った時点で終わる。
                loop() が終わらないスケッチは、この秒数で打ち切る。
  gdb.txt       （任意）GDB のコマンド。MAME を gdbstub 付きで起動し、ビルドで作った
                .elf と .gdb を読んだ GDB を接続して、このコマンドを実行する
                （コンソールでの CP/M の起動・実行は通常のテストと同じ）。
                Z80 用の GDB が見つからないときは、GDB の確認だけ飛ばす。
  gdb-expected.txt  GDB の出力に含まれるべき行の正規表現（形式は expected.txt と同じ）。

あわせて、Core 同梱ライブラリのサンプル（z80/libraries/*/examples/）が
ビルドできることを確認する
（テスト名を指定したときは確認しない）。

使い方：
  scripts/test-cpm.py [<名前>...]

環境変数：
  Z80CORE_MAME       MAME のコマンド（既定 mame、PATH になければ /usr/games/mame）
  Z80CORE_ROM_DIR    MAME の ROM ディレクトリ（既定は z80/tools/fetch-rc2014.* と
                     同じ。rc2014pro/ に ROM と
                     CP/M のシステムトラックを置く。make tools で用意する）
  Z80CORE_GDB        Z80 用の GDB（既定は z80/tools/deps の GDB。なければ PATH の z80-unknown-elf-gdb、
                     gdb-multiarch）

必要なツール：arduino-cli、SDCC、MAME、Python 3
（Windows では make を使わず、python scripts\test-cpm.py で実行する）
"""

import glob
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

sys.path.insert(0, os.path.join(ROOT, "z80", "tools"))
import mkdisk  # noqa: E402  z80/tools/mkdisk.py
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import debugcheck  # noqa: E402  scripts/debugcheck.py
FQBN = "Z80Core:z80:cpm"
MACHINE = "rc2014pro"

# 起動から CP/M のプロンプトが出るまでの上限（秒）
BOOT_TIMEOUT = 60
DEFAULT_RUN_TIMEOUT = 5


def find_tool(env, name, fallbacks=()):
    value = os.environ.get(env)
    if value:
        return value
    path = shutil.which(name)
    if path:
        return path
    for f in fallbacks:
        if os.path.exists(f):
            return f
    return name


ARDUINO_CLI = shutil.which("arduino-cli") or "arduino-cli"
MAME = find_tool("Z80CORE_MAME", "mame", ["/usr/games/mame"])


def default_rom_dir():
    """ROM フォルダの既定の場所（z80/tools/fetch-rc2014.* と同じ）"""
    script = os.path.join(ROOT, "z80", "tools", "fetch-rc2014")
    if os.name == "nt":
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
               script + ".ps1", "-PrintDir"]
    else:
        cmd = ["sh", script + ".sh", "--print-dir"]
    return subprocess.run(cmd, stdout=subprocess.PIPE, check=True,
                          universal_newlines=True).stdout.strip()


ROM_DIR = os.environ.get("Z80CORE_ROM_DIR") or default_rom_dir()
SYSTRACK = os.path.join(ROM_DIR, "rc2014pro", "cpm22-systrack.bin")


def find_gdb():
    """Z80 に対応した GDB を探す。なければ None。"""
    core_gdb = os.path.join(ROOT, "z80", "tools", "deps", "bin",
                            "z80-unknown-elf-gdb" + (".exe" if os.name == "nt" else ""))
    candidates = ([os.environ["Z80CORE_GDB"]] if os.environ.get("Z80CORE_GDB")
                  else [core_gdb, "z80-unknown-elf-gdb", "gdb-multiarch"])
    for c in candidates:
        path = shutil.which(c) or (c if os.path.exists(c) else None)
        if not path:
            continue
        try:
            r = subprocess.run([path, "-batch", "-ex", "set architecture z80"],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if b"Undefined item" not in r.stdout and r.returncode == 0:
            return path
    return None


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def run(cmd, log, cwd=None, env=None):
    with open(log, "ab") as f:
        f.write(("$ " + " ".join(shlex.quote(c) for c in cmd) + "\n").encode())
        f.flush()
        return subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, cwd=cwd, env=env).returncode == 0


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
        if not data:
            return False
        self.buf += data
        return True

    def wait_for(self, text, timeout):
        """前回の位置以降に text が現れるまで待つ。"""
        deadline = time.monotonic() + timeout
        needle = text.encode()
        while time.monotonic() < deadline:
            i = self.buf.find(needle, self.mark)
            if i >= 0:
                self.mark = i + len(needle)
                return True
            if not self.poll():
                return False
        return False

    def send(self, text):
        # 1 文字ずつ、間をあけて送る（受信側の取りこぼしを防ぐ）。
        data = text if isinstance(text, bytes) else text.encode()
        for ch in data:
            self.conn.sendall(bytes([ch]))
            time.sleep(0.02)

    def text(self):
        return self.buf.decode("latin-1").replace("\r", "")


def make_disk(com, out, log):
    """.COM を TEST.COM として入れた CF カードのイメージを作る。"""
    img = os.path.join(out, "disk.hd")    # MAME は拡張子 .hd のイメージを受け付ける
    test_com = os.path.join(out, "TEST.COM")
    shutil.copy(com, test_com)
    try:
        with open(SYSTRACK, "rb") as f:
            image = mkdisk.make_image([test_com], f.read())
    except (OSError, ValueError) as e:
        with open(log, "a", encoding="utf-8") as f:
            f.write("mkdisk: %s\n" % e)
        return None
    with open(img, "wb") as f:
        f.write(image)
    return img


def run_mame(img, out, run_timeout, log, input_data=None, gdb=None):
    """MAME で CP/M を起動し、A:TEST を実行して、コンソール出力を返す。

    gdb を (GDB のコマンド, GDB の出力ファイル) で渡すと、MAME を gdbstub 付きで起動し、
    GDB をつないでから CP/M を起動する。GDB が終わるまで待つ。
    """
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]

    seconds = BOOT_TIMEOUT + run_timeout + 10
    cmd = [
        MAME, MACHINE,
        "-rompath", ROM_DIR,
        "-hard", img,
        "-bus:5:sio:rs232a", "null_modem",
        "-bitb", "socket.127.0.0.1:%d" % port,
        "-video", "none", "-sound", "none",
        "-skip_gameinfo", "-nothrottle",
        "-seconds_to_run", str(seconds),
    ]
    gdb_port = None
    if gdb:
        gdb_port = free_port()
        cmd += ["-debug", "-debugger", "gdbstub", "-debugger_port", str(gdb_port)]
    with open(log, "ab") as f:
        f.write(("$ " + " ".join(shlex.quote(c) for c in cmd) + "\n").encode())
    mame_log = open(log, "ab")
    proc = subprocess.Popen(cmd, stdout=mame_log, stderr=subprocess.STDOUT, cwd=out)
    gdb_proc = None
    try:
        if gdb:
            # MAME は GDB の接続を待ってから動き出す。
            # （メッセージは MAME の版で違う。0.289 では「listening on address localhost port N」。）
            if not wait_text(log, "gdbstub: listening on ", 30):
                return None, "MAME の gdbstub が起動しません"
            gdb_cmd, gdb_out = gdb
            gdb_cmd = gdb_cmd + ["-ex", "target extended-remote localhost:%d" % gdb_port]
            gdb_cmd += ["-x", gdb_out + ".cmd"]
            gdb_proc = subprocess.Popen(gdb_cmd, stdout=open(gdb_out, "wb"), stderr=subprocess.STDOUT, cwd=out)
        srv.settimeout(30)
        try:
            conn, _ = srv.accept()
        except socket.timeout:
            return None, "MAME がシリアルポートに接続しません"
        con = Console(conn)

        # ROM のモニタのプロンプト（*）で CPM を入力し、CF カードから CP/M 2.2 を起動する。
        # このとき A: は CF カードになる。
        if not con.wait_for("*", BOOT_TIMEOUT):
            return con.text(), "ROM のモニタのプロンプトが出ません"
        con.send("CPM\r")
        if not con.wait_for("\nA>", BOOT_TIMEOUT):
            return con.text(), "CP/M のプロンプトが出ません"

        con.send("TEST\r")
        if input_data is not None:
            if not con.wait_for("READY\r\n", run_timeout):
                return con.text(), "READY が出力されません"
            con.send(input_data)
        # プログラムが CP/M に戻るか、打ち切り時間になるまで出力を集める。
        if gdb_proc:
            # GDB がプログラムを止めている間は、実行の打ち切り時間に数えない。
            try:
                gdb_proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                return con.text(), "GDB が終わりません"
        con.wait_for("\nA>", run_timeout)
        return con.text(), None
    finally:
        if gdb_proc and gdb_proc.poll() is None:
            gdb_proc.kill()
        proc.kill()
        proc.wait()
        mame_log.close()
        srv.close()


def wait_text(path, text, timeout):
    """ファイル（MAME のログ）に text が現れるまで待つ。
    （gdbstub は接続を 1 つしか受け付けないので、ポートへの接続では確かめない。）"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with open(path, "rb") as f:
            if text.encode() in f.read():
                return True
        time.sleep(0.5)
    return False


def check(output, expected_file):
    errors = []
    with open(expected_file, encoding="utf-8") as f:
        for line in f:
            pattern = line.rstrip("\n")
            if not pattern:
                continue
            if pattern.startswith("!"):
                if re.search(pattern[1:], output, re.MULTILINE):
                    errors.append("unexpected: " + pattern[1:])
            elif not re.search(pattern, output, re.MULTILINE):
                errors.append("not found: " + pattern)
    return errors


def run_test(name, work, env, gdb_path):
    src = os.path.join(ROOT, "tests", "cpm", name)
    out = os.path.join(work, name)
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    log = os.path.join(out, "test.log")

    build = os.path.join(out, "build")
    if not run([ARDUINO_CLI, "compile", "-b", FQBN, "--build-path", build] + [src], log, env=env):
        return "ビルド失敗（%s）" % log
    com = os.path.join(build, name + ".ino.com")

    img = make_disk(com, out, log)
    if img is None:
        return "ディスクイメージの作成に失敗（%s）" % log

    run_timeout = DEFAULT_RUN_TIMEOUT
    tf = os.path.join(src, "timeout")
    if os.path.exists(tf):
        with open(tf) as f:
            run_timeout = int(f.read().strip())

    input_data = None
    inf = os.path.join(src, "input.txt")
    if os.path.exists(inf):
        with open(inf, "rb") as f:
            input_data = f.read().replace(b"\r\n", b"\r").replace(b"\n", b"\r")

    gdb = None
    gdb_out = os.path.join(out, "gdb.txt")
    gdb_note = None
    if os.path.exists(os.path.join(src, "gdb.txt")):
        if gdb_path is None:
            gdb_note = "Z80 用の GDB がないため、GDB の確認は飛ばしました"
        else:
            # 実行の終わりに切り離せるよう、gdb.txt の後ろには何も足さない
            shutil.copy(os.path.join(src, "gdb.txt"), gdb_out + ".cmd")
            elf = os.path.join(build, name + ".ino.elf")
            gdb = ([gdb_path, "-q", "-batch", "-x", elf[:-4] + ".gdb", elf], gdb_out)

    output, error = run_mame(img, out, run_timeout, log, input_data, gdb)
    if output is not None:
        with open(os.path.join(out, "output.txt"), "w", encoding="utf-8") as f:
            f.write(output)
    if error:
        return "%s（%s）" % (error, log)

    missing = check(output, os.path.join(src, "expected.txt"))
    if missing:
        detail = "".join("  %s\n" % m for m in missing)
        detail += "  --- output ---\n" + "".join("  | %s\n" % l for l in output.splitlines()[-20:])
        return "出力が一致しません\n" + detail
    if gdb:
        with open(gdb_out, encoding="utf-8", errors="replace") as f:
            gdb_text = f.read()
        missing = check(gdb_text, os.path.join(src, "gdb-expected.txt"))
        if missing:
            detail = "".join("  %s\n" % m for m in missing)
            detail += "  --- gdb ---\n" + "".join("  | %s\n" % l for l in gdb_text.splitlines()[-30:])
            return "GDB の出力が一致しません\n" + detail
    if gdb_note:
        print("note: %s: %s" % (name, gdb_note), flush=True)
    return None


def debug_tests(work, env, gdb_path):
    """デバッグの確認（scripts/debugcheck.py）。(名前, エラーか None) を順に返す。

    - 行の対応：全テストと全サンプルのビルドで、.cdb の行の記録と GDB の行表を突き合わせる。
    - デバッグの流れ：arduino-cli debug --info の設定で、cortex-debug と同じ引数でサーバーを起動し、
      同じ順の MI で GDB を動かす。ブレークポイントがなければ止まらずに CP/M に戻ること、
      置いた行でその行として止まること、切断で MAME が終わることを確かめる。
    - Windows と同じ引数：pwsh があれば、powershell.exe と同じ引数（platform.txt の
      tools.gdbserver.search_dir.windows）でサーバーを起動する。MAME の出力を捨て、
      Windows 版 MAME の出力が届かない状態にする。
    """
    builds = sorted(glob.glob(os.path.join(work, "*", "build")) +
                    glob.glob(os.path.join(work, "examples", "*", "*", "build")))
    for build in builds:
        label = "行の対応/" + os.path.relpath(os.path.dirname(build), work).replace(os.sep, "/")
        print("=== %s" % label, flush=True)
        if gdb_path is None:
            yield label, "skip:Z80 用の GDB がないため、飛ばしました"
            continue
        problems = debugcheck.check_lines(gdb_path, build)
        yield label, ("%d 件のずれ\n" % len(problems) + "".join("  %s\n" % p for p in problems)
                      if problems else None)

    examples_hello = (os.path.join(ROOT, "z80", "libraries", "BDOS", "examples", "HelloWorld"),
                      os.path.join(work, "examples", "BDOS", "HelloWorld"))
    debug = (os.path.join(ROOT, "tests", "cpm", "Debug"), os.path.join(work, "Debug"))
    loop = (os.path.join(ROOT, "tests", "cpm", "HelloWorld"), os.path.join(work, "HelloWorld"))
    multi = (os.path.join(ROOT, "tests", "cpm", "multi_file-1"), os.path.join(work, "multi_file-1"))
    flows = [
        ("デバッグ/ブレークポイントなし（BDOS/examples/HelloWorld）", examples_hello,
         scenario_no_breakpoint, None),
        ("デバッグ/ブレークポイント（BDOS/examples/HelloWorld:16）", examples_hello,
         scenario_tail_call, None),
        ("デバッグ/ステップ・変数・続行・再起動・停止（Debug）", debug, scenario_operations, None),
        ("デバッグ/スケッチの .c のブレークポイント（multi_file-1/tab-2.c）", multi,
         scenario_tab, None),
        ("デバッグ/一時停止・実行中のブレークポイント（HelloWorld の loop）", loop,
         scenario_running, None),
        ("デバッグ/「デバッグを開始」の連打・デバッグ中の開始（Debug）", debug, scenario_again, None),
        ("デバッグ/「デバッグを開始」の連打・デバッグ中の開始（Windows と同じ引数、pwsh）", debug,
         scenario_again, "windows"),
        ("デバッグ/Windows と同じ引数（pwsh、MAME の出力なし）", debug, scenario_breakpoint13,
         "windows"),
        ("デバッグ/MAME の起動が %d 秒遅い（初回の起動）" % SLOW_START, debug,
         scenario_breakpoint13, "slow"),
        ("デバッグ/MAME の起動が %d 秒遅い（Windows と同じ引数、pwsh）" % SLOW_START, debug,
         scenario_breakpoint13, "windows-slow"),
    ]
    for label, (sketch, out), scenario, mode in flows:
        print("=== %s" % label, flush=True)
        if gdb_path is None:
            yield label, "skip:Z80 用の GDB がないため、飛ばしました"
            continue
        if os.name == "nt":
            yield label, "skip:Windows では飛ばします（MAME の起動とプロセスの確認が POSIX 用のため）"
            continue
        server_path = search_dir = None
        if mode in ("windows", "windows-slow"):
            server_path = shutil.which("pwsh")
            if not server_path:
                yield label, "skip:pwsh がないため、飛ばしました"
                continue
            search_dir = [windows_search_dir()]
        yield label, debug_flow(work, env, sketch, out, scenario, server_path, search_dir,
                                mode in ("windows", "windows-slow"),
                                SLOW_START if mode in ("slow", "windows-slow") else 0)


def scenario_no_breakpoint(s, sketch):
    """ブレークポイントなし：止まらずに終わって CP/M に戻る。停止で MAME が終わる"""
    stop = s.wait_stop(10)
    if stop:
        return "ブレークポイントがないのに止まりました：%s" % (stop,)
    stop = s.pause()
    if not stop or stop[3] is None or stop[3] < 0xD000:
        return "プログラムが CP/M に戻っていません（一時停止した所 %s）" % (stop,)
    return check_stop(s, False)


def scenario_tail_call(s, sketch):
    """末尾呼び出しの行（16 行）に置いたブレークポイントで、その行として止まる"""
    stop = s.wait_stop(60)
    if not stop or stop[:3] != ("breakpoint-hit", "HelloWorld.ino", 16):
        return "HelloWorld.ino:16 で止まりません：%s" % (stop,)
    return check_stop(s, False)


TAB_LINE = 11     # tab_calls += 2;


def scenario_tab(s, sketch):
    """スケッチの .ino 以外のファイルに置いたブレークポイントで止まる（名前に - を含む）。
    グローバル変数と static 変数も調べる"""
    stop = s.wait_stop(60)
    if not stop or stop[:3] != ("breakpoint-hit", "tab-2.c", TAB_LINE):
        return "tab-2.c:%d で止まりません：%s" % (TAB_LINE, stop)
    found = s.variables(os.path.join(sketch, "tab-2.c"))
    if found != ({"tab_count": "41 ')'"}, {"tab_calls": "0"}):
        return "Global と Static の変数が違います：%s" % (found,)
    return check_stop(s, False)


def scenario_breakpoint13(s, sketch):
    stop = s.wait_stop(60)
    if not stop or stop[:3] != ("breakpoint-hit", "Debug.ino", 13):
        return "Debug.ino:13 で止まりません：%s" % (stop,)
    return check_stop(s, False)


def scenario_operations(s, sketch):
    """tests/cpm/Debug/Debug.ino で、IDE のデバッグ画面の操作を順に行う"""
    ino = os.path.join(sketch, "Debug.ino")
    expect = [
        ("開始", lambda: s.wait_stop(60), ("breakpoint-hit", "Debug.ino", 19)),
        ("ステップイン", lambda: s.step("exec-step"), ("end-stepping-range", "Debug.ino", 13)),
        ("ステップオーバー", lambda: s.step("exec-next"), ("end-stepping-range", "Debug.ino", 14)),
        ("ステップアウト", lambda: s.step("exec-finish"), ("function-finished", "Debug.ino", 19)),
    ]
    for name, action, want in expect:
        stop = action()
        if not stop or stop[:3] != want:
            return "%s：%s で止まるべきが %s" % (name, want, stop)
        if name == "開始":
            frames = s.frames()
            if frames[:2] != [("Debug.ino", 19), ("main.c", 14)]:
                return "コールスタックが違います：%s" % frames
        if name == "ステップイン":
            values = s.locals()
            if values.get("a") != "3" or values.get("b") != "4":
                return "add() の変数が違います：%s" % values
    # 停止中のブレークポイントの追加と削除、続行
    s.add_breakpoint(ino, 32)
    s.add_breakpoint(ino, 22)
    s.delete_breakpoint(ino, 19)
    s.cont()
    stop = s.wait_stop(30)
    if not stop or stop[:3] != ("breakpoint-hit", "Debug.ino", 32):
        return "続行：Debug.ino:32 で止まるべきが %s" % (stop,)
    # 1 バイトの変数（d は A レジスタ）と、レジスタの組の変数（n は DE）
    values = s.locals()
    if values.get("d") != "67 'C'" or values.get("n") != "2":
        return "next() の変数が違います：%s" % values
    s.cont()
    stop = s.wait_stop(30)
    if not stop or stop[:3] != ("breakpoint-hit", "Debug.ino", 22):
        return "続行：Debug.ino:22 で止まるべきが %s" % (stop,)
    # プログラムを終わらせ、実行中にブレークポイントを置いて再起動する
    s.delete_breakpoint(ino, 32)
    s.delete_breakpoint(ino, 22)
    s.cont()
    if s.wait_stop(3):
        return "ブレークポイントがないのに止まりました"
    s.add_breakpoint_running(ino, 13)
    s.restart(running=True)
    stop = s.wait_stop(60)
    if not stop or stop[:3] != ("breakpoint-hit", "Debug.ino", 13):
        return "再起動（実行中）：Debug.ino:13 で止まるべきが %s" % (stop,)
    # 別のブレークポイントで止まっているときの再起動。起動し直す途中に、そこで止まらないこと
    s.add_breakpoint(ino, 31)
    s.cont()
    stop = s.wait_stop(30)
    if not stop or stop[:3] != ("breakpoint-hit", "Debug.ino", 31):
        return "続行：Debug.ino:31 で止まるべきが %s" % (stop,)
    s.restart(running=False)
    stop = s.wait_stop(60)
    if not stop or stop[:3] != ("breakpoint-hit", "Debug.ino", 13):
        return "再起動（停止中）：Debug.ino:13 で止まるべきが %s" % (stop,)
    values = s.locals()
    if values.get("a") != "3" or values.get("b") != "4":
        return "再起動後の add() の変数が違います：%s" % values
    return check_stop(s, False)


def scenario_running(s, sketch):
    """loop() が回り続けるスケッチで、一時停止と、実行中のブレークポイントの追加・削除"""
    ino = os.path.join(sketch, "HelloWorld.ino")
    if s.wait_stop(5):
        return "ブレークポイントがないのに止まりました"
    # 遅い PC では、CP/M がまだスケッチを読み込んでいることがあるので、loop に入るまで繰り返す
    for _ in range(10):
        stop = s.pause()
        if not stop or stop[1] in ("HelloWorld.ino", "main.c"):
            break
        s.cont()
        time.sleep(5)
    if not stop or stop[1] not in ("HelloWorld.ino", "main.c"):
        return "一時停止：loop の中で止まるべきが %s" % (stop,)
    s.cont()
    s.add_breakpoint_running(ino, 14)
    stop = s.wait_stop(20)
    if not stop or stop[:3] != ("breakpoint-hit", "HelloWorld.ino", 14):
        return "実行中に置いたブレークポイント：HelloWorld.ino:14 で止まるべきが %s" % (stop,)
    s.delete_breakpoint(ino, 14)
    s.cont()
    stop = s.wait_stop(5)
    if stop:
        return "ブレークポイントを消したのに止まりました：%s" % (stop,)
    return check_stop(s, True)


def scenario_again(s, sketch):
    """「デバッグを開始」を続けて押したときと、デバッグ中にもう一度押したとき。
    IDE は、押すたびに新しいデバッグを始め、続けて押すと同じポートを渡すことがある"""
    ino = os.path.join(sketch, "Debug.ino")
    at19, at13 = ("breakpoint-hit", "Debug.ino", 19), ("end-stepping-range", "Debug.ino", 13)
    others = []

    def another():
        others.append(type(s)(s.conf, s.cwd, s.env, "%s-%d.log" % (os.path.splitext(s.logf.name)[0], len(others) + 2),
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
            return "開始：Debug.ino:19 で止まるべきが %s" % (stop,)
        # デバッグ中の開始：新しいほうだけが正常に終わり、前のデバッグは続けられる
        ended = ("exited-normally", None, None)
        stops = start_together([another(), another()])
        if stops != [ended, ended]:
            return "デバッグ中の開始：新しいデバッグが正常に終わるべきが %s" % stops
        stop = s.step("exec-step")
        if not stop or stop[:3] != at13:
            return "デバッグ中の開始の後のステップイン：Debug.ino:13 で止まるべきが %s" % (stop,)
        # 停止の直後の、続けて 3 回の開始：1 つだけが MAME につながる
        error = check_stop(s, False)
        if error:
            return error
        three = [another() for _ in range(3)]
        stops = start_together(three)
        if sorted(stops, key=str) != sorted([at19, ended, ended], key=str):
            return "続けて 3 回の開始：1 つだけが Debug.ino:19 で止まるべきが %s" % stops
        first = three[stops.index(at19)]
        # 起動の途中の、続けて 3 回の開始：最後のものだけが MAME につながる
        error = check_stop(first, False)
        if error:
            return error
        three = [another() for _ in range(3)]
        stops = start_together(three, 2)
        if stops != [ended, ended, at19]:
            return "起動の途中の開始：最後のものだけが Debug.ino:19 で止まるべきが %s" % stops
        first = three[2]
        stop = first.step("exec-step")
        if not stop or stop[:3] != at13:
            return "起動の途中の開始の後のステップイン：Debug.ino:13 で止まるべきが %s" % (stop,)
        # プログラムが変わった後の開始：新しいプログラムで始まり、前のデバッグは続行すると終わる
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
            return "プログラムが変わった後の開始：Debug.ino:19 で止まるべきが %s" % stops
        first.cont()
        stop = first.wait_stop(10)
        if not stop or stop[:3] != ended:
            return "プログラムが変わった後の開始：前のデバッグが正常に終わるべきが %s" % (stop,)
        # 実行中に MAME が終わると（ウィンドウを閉じるなど）、デバッグも正常に終わる
        if new.kill_mame():
            new.delete_breakpoint(ino, 19)
            new.cont()
            stop = new.wait_stop(10)
            if not stop or stop[:3] != ended:
                return "MAME が終わった後の続行：デバッグが正常に終わるべきが %s" % (stop,)
            running = another()
            running.start()
            time.sleep(8)
            running.kill_mame()
            stop = running.wait_stop(10)
            if not stop or stop[:3] != ended:
                return "実行中に MAME が終わったとき：デバッグが正常に終わるべきが %s" % (stop,)
            return None
        return check_stop(new, False)
    finally:
        for x in others:
            x.close()


def check_stop(s, running):
    if s.stop(running) is False:
        return "停止しても MAME が終わりません"
    return None


def windows_search_dir():
    """platform.txt の tools.gdbserver.search_dir.windows を、この Core の場所で展開する"""
    core = os.path.join(ROOT, "z80")
    with open(os.path.join(core, "platform.txt"), encoding="utf-8") as f:
        for line in f:
            if line.startswith("tools.gdbserver.search_dir.windows="):
                value = line.rstrip("\n").split("=", 1)[1]
                return value.replace("{runtime.platform.path}", os.path.join(
                    work_sketchbook_core()))
    raise RuntimeError("platform.txt に tools.gdbserver.search_dir.windows がありません")


def work_sketchbook_core():
    return os.path.join(ROOT, "build", "test-cpm", "sketchbook", "hardware", "Z80Core", "z80")


# MAME の起動を遅らせる秒数（cortex-debug がサーバーの起動を待つ 10 秒より長く）
SLOW_START = 12


def debug_flow(work, env, sketch, out, scenario, server_path, search_dir, quiet, slow=0):
    build = os.path.join(out, "build")
    if not glob.glob(os.path.join(build, "*.ino.elf")):
        return "ビルドがありません: %s" % build
    log = os.path.join(out, "debug.log")
    if os.path.exists(log):
        os.remove(log)
    # MAME は画面と音なしで起動する（quiet なら出力も捨てる）。run-cpm には Z80CORE_MAME で渡す。
    # slow なら、MAME の起動を遅らせる（Windows の初回の起動の遅さの代わり）。
    wrapper = os.path.join(work, "mame-debug%s%s.sh" % ("-quiet" if quiet else "",
                                                      "-slow" if slow else ""))
    with open(wrapper, "w") as f:
        f.write('#!/bin/sh\n%sexec %s "$@" -video none -sound none%s\n'
                % ("sleep %d\n" % slow if slow else "", shlex.quote(MAME),
                   " >/dev/null 2>&1" if quiet else ""))
    os.chmod(wrapper, 0o755)
    denv = dict(env, Z80CORE_MAME=wrapper)
    conf = debugcheck.debug_info(ARDUINO_CLI, FQBN, build, sketch, env)
    s = debugcheck.DebugSession(conf, build, denv, log, server_path, search_dir, gdb_cwd=sketch)
    try:
        error = s.start([(os.path.join(sketch, f), l)
                         for f, l in SCENARIO_BREAKPOINTS.get(scenario.__name__, [])])
        if error is None:
            error = scenario(s, sketch)
    finally:
        s.close()
    return None if error is None else "%s（%s）" % (error, log)


# 開始のときに置くブレークポイント
SCENARIO_BREAKPOINTS = {
    "scenario_tail_call": [("HelloWorld.ino", 16)],
    "scenario_tab": [("tab-2.c", TAB_LINE)],
    "scenario_breakpoint13": [("Debug.ino", 13)],
    "scenario_operations": [("Debug.ino", 19)],
    "scenario_again": [("Debug.ino", 19)],
}


def main(argv):
    work = os.path.join(ROOT, "build", "test-cpm")
    os.makedirs(work, exist_ok=True)

    # MAME の既定のレイアウト（ROM と CP/M のシステムトラックは rc2014pro/ に置く）
    for f in (os.path.join(ROM_DIR, MACHINE, "24886009.bin"), SYSTRACK):
        if not os.path.exists(f):
            print("error: ファイルがありません: %s（make tools で取得する）" % f, file=sys.stderr)
            return 1

    # リポジトリの z80/ を Core として見せる、テスト専用のスケッチブックフォルダ。
    # 利用者のスケッチブックフォルダには手を加えない。
    sketchbook = os.path.join(work, "sketchbook")
    hw = os.path.join(sketchbook, "hardware", "Z80Core")
    os.makedirs(hw, exist_ok=True)
    core = os.path.join(hw, "z80")
    if os.path.islink(core):
        os.remove(core)
    elif os.path.isdir(core):
        shutil.rmtree(core)
    if os.name == "nt":
        # Windows ではシンボリックリンクの作成に権限が要るため、コピーする。
        shutil.copytree(os.path.join(ROOT, "z80"), core)
    else:
        os.symlink(os.path.join(ROOT, "z80"), core)
    # Boards Manager でインストールした Core があると、Arduino CLI はそちらを使うため、
    # データフォルダ（Arduino15）もテスト専用にする。
    env = dict(os.environ, ARDUINO_DIRECTORIES_USER=sketchbook,
               ARDUINO_DIRECTORIES_DATA=os.path.join(work, "data"))

    names = argv or sorted(os.listdir(os.path.join(ROOT, "tests", "cpm")))
    gdb_path = find_gdb()
    failed = []
    for name in names:
        print("=== %s" % name, flush=True)
        error = run_test(name, work, env, gdb_path)
        if error:
            print("FAIL: %s: %s" % (name, error), flush=True)
            failed.append(name)
        else:
            print("PASS: %s" % name, flush=True)

    if not argv:
        libraries = os.path.join(ROOT, "z80", "libraries")
        for lib, name in sorted(
            (lib, name)
            for lib in os.listdir(libraries)
            if os.path.isdir(os.path.join(libraries, lib, "examples"))
            for name in os.listdir(os.path.join(libraries, lib, "examples"))
        ):
            examples = os.path.join(libraries, lib, "examples")
            label = "%s/examples/%s" % (lib, name)
            names.append(label)
            print("=== %s（ビルドのみ）" % label, flush=True)
            out = os.path.join(work, "examples", lib, name)
            shutil.rmtree(out, ignore_errors=True)
            os.makedirs(out)
            log = os.path.join(out, "test.log")
            cmd = [ARDUINO_CLI, "compile", "-b", FQBN, "--build-path", os.path.join(out, "build")]
            if run(cmd + [os.path.join(examples, name)], log, env=env):
                print("PASS: %s" % label, flush=True)
            else:
                print("FAIL: %s: ビルド失敗（%s）" % (label, log), flush=True)
                failed.append(label)

    if not argv:
        for label, error in debug_tests(work, env, gdb_path):
            names.append(label)
            if error is None:
                print("PASS: %s" % label, flush=True)
            elif error.startswith("skip:"):
                print("note: %s: %s" % (label, error[5:]), flush=True)
            else:
                print("FAIL: %s: %s" % (label, error), flush=True)
                failed.append(label)

    print()
    print("passed: %d, failed: %d" % (len(names) - len(failed), len(failed)))
    if failed:
        print("failed: " + " ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

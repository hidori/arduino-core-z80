#!/usr/bin/env python3
"""Generic CP/M 向けの E2E テスト。

tests/cpm/<名前>/ ごとに、スケッチを Arduino CLI でビルドし、
生成された .COM を MAME の RC2014 Zed Pro（RomWBW の CP/M 2.2）で実行して、
シリアルコンソールの出力を検証する。

各テストディレクトリの内容：
  <名前>.ino    スケッチ
  expected.txt  出力に含まれるべき行の正規表現（1 行に 1 つ）
  timeout       （任意）.COM の起動から打ち切りまでの秒数（既定 5）。
                main() から戻るスケッチは、CP/M のプロンプトに戻った時点で終わる。
                loop() が終わらないスケッチは、この秒数で打ち切る。

使い方：
  scripts/test-cpm.py [<名前>...]

環境変数：
  ARDUINO_CLI        Arduino CLI のコマンド（既定 arduino-cli）
  ARDUINO_CLI_FLAGS  arduino-cli compile に追加で渡すオプション（空白区切り）
  MAME               MAME のコマンド（既定 mame、PATH になければ /usr/games/mame）
  CHDMAN             chdman のコマンド（既定 chdman）
  MAME_ROM_DIR       MAME の ROM ディレクトリ（既定 .tools/roms。make tools で用意する）

必要なツール：arduino-cli、SDCC、MAME、chdman、cpmtools（mkfs.cpm、cpmcp）
"""

import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FQBN = "Z80Core:z80:cpm"
MACHINE = "rc2014zedp"

# RomWBW のハードディスク・スライス 1 つ分（scripts/diskdefs の wbw_hd0）
DISK_FORMAT = "wbw_hd0"
DISK_SIZE = 8519680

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


ARDUINO_CLI = find_tool("ARDUINO_CLI", "arduino-cli")
ARDUINO_CLI_FLAGS = shlex.split(os.environ.get("ARDUINO_CLI_FLAGS", ""))
MAME = find_tool("MAME", "mame", ["/usr/games/mame"])
CHDMAN = find_tool("CHDMAN", "chdman")
MAME_ROM_DIR = os.environ.get("MAME_ROM_DIR") or os.path.join(ROOT, ".tools", "roms")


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
        for ch in text.encode():
            self.conn.sendall(bytes([ch]))
            time.sleep(0.02)

    def text(self):
        return self.buf.decode("latin-1").replace("\r", "")


def make_disk(com, out, log):
    """.COM を TEST.COM として入れた CF カードのイメージ（CHD）を作る。"""
    img = os.path.join(out, "disk.img")
    chd = os.path.join(out, "disk.chd")
    env = dict(os.environ)
    # cpmtools はカレントディレクトリの diskdefs を読む。
    shutil.copy(os.path.join(ROOT, "scripts", "diskdefs"), os.path.join(out, "diskdefs"))
    shutil.copy(com, os.path.join(out, "TEST.COM"))
    if not run(["mkfs.cpm", "-f", DISK_FORMAT, img], log, cwd=out, env=env):
        return None
    with open(img, "r+b") as f:
        f.truncate(DISK_SIZE)
    if not run(["cpmcp", "-f", DISK_FORMAT, img, "TEST.COM", "0:"], log, cwd=out, env=env):
        return None
    if not run([CHDMAN, "createhd", "-i", img, "-o", chd, "-c", "none", "-f"], log, cwd=out):
        return None
    return chd


def run_mame(chd, out, run_timeout, log):
    """MAME で CP/M を起動し、C:TEST を実行して、コンソール出力を返す。"""
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]

    seconds = BOOT_TIMEOUT + run_timeout + 10
    cmd = [
        MAME, MACHINE,
        "-rompath", MAME_ROM_DIR,
        "-bus:5", "cf", "-hard", chd,
        "-bus:4:sio:rs232a", "null_modem",
        "-bitb", "socket.127.0.0.1:%d" % port,
        "-video", "none", "-sound", "none",
        "-skip_gameinfo", "-nothrottle",
        "-seconds_to_run", str(seconds),
    ]
    with open(log, "ab") as f:
        f.write(("$ " + " ".join(shlex.quote(c) for c in cmd) + "\n").encode())
    mame_log = open(log, "ab")
    proc = subprocess.Popen(cmd, stdout=mame_log, stderr=subprocess.STDOUT, cwd=out)
    try:
        srv.settimeout(30)
        try:
            conn, _ = srv.accept()
        except socket.timeout:
            return None, "MAME がシリアルポートに接続しません"
        con = Console(conn)

        # RomWBW のブートローダーで ROM の CP/M 2.2 を選ぶ。
        # このとき A: は RAM ディスク、B: は ROM ディスク、C: は CF カードになる。
        if not con.wait_for("Boot Selection?", BOOT_TIMEOUT):
            return con.text(), "ブートローダーのプロンプトが出ません"
        con.send("C")
        if not con.wait_for("\nB>", BOOT_TIMEOUT):
            return con.text(), "CP/M のプロンプトが出ません"

        con.send("C:TEST\r")
        # プログラムが CP/M に戻るか、打ち切り時間になるまで出力を集める。
        con.wait_for("\nB>", run_timeout)
        return con.text(), None
    finally:
        proc.kill()
        proc.wait()
        mame_log.close()
        srv.close()


def check(output, expected_file):
    missing = []
    with open(expected_file, encoding="utf-8") as f:
        for line in f:
            pattern = line.rstrip("\n")
            if not pattern:
                continue
            if not re.search(pattern, output, re.MULTILINE):
                missing.append(pattern)
    return missing


def run_test(name, work, env):
    src = os.path.join(ROOT, "tests", "cpm", name)
    out = os.path.join(work, name)
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    log = os.path.join(out, "test.log")

    build = os.path.join(out, "build")
    if not run([ARDUINO_CLI, "compile", "-b", FQBN, "--build-path", build] + ARDUINO_CLI_FLAGS + [src], log, env=env):
        return "ビルド失敗（%s）" % log
    com = os.path.join(build, name + ".ino.com")

    chd = make_disk(com, out, log)
    if chd is None:
        return "ディスクイメージの作成に失敗（%s）" % log

    run_timeout = DEFAULT_RUN_TIMEOUT
    tf = os.path.join(src, "timeout")
    if os.path.exists(tf):
        with open(tf) as f:
            run_timeout = int(f.read().strip())

    output, error = run_mame(chd, out, run_timeout, log)
    if output is not None:
        with open(os.path.join(out, "output.txt"), "w", encoding="utf-8") as f:
            f.write(output)
    if error:
        return "%s（%s）" % (error, log)

    missing = check(output, os.path.join(src, "expected.txt"))
    if missing:
        detail = "".join("  not found: %s\n" % m for m in missing)
        detail += "  --- output ---\n" + "".join("  | %s\n" % l for l in output.splitlines()[-20:])
        return "出力が一致しません\n" + detail
    return None


def main(argv):
    work = os.path.join(ROOT, "build", "test-cpm")
    os.makedirs(work, exist_ok=True)

    rom = os.path.join(MAME_ROM_DIR, MACHINE, "rcz80_std_3_0_1.rom")
    if not os.path.exists(rom):
        print("error: ROM がありません: %s（make tools で取得する）" % rom, file=sys.stderr)
        return 1

    # リポジトリの z80/ を Core として見せる、テスト専用のスケッチブックフォルダ。
    # 利用者のスケッチブックフォルダには手を加えない。
    sketchbook = os.path.join(work, "sketchbook")
    hw = os.path.join(sketchbook, "hardware", "Z80Core")
    os.makedirs(hw, exist_ok=True)
    link = os.path.join(hw, "z80")
    if os.path.islink(link):
        os.remove(link)
    os.symlink(os.path.join(ROOT, "z80"), link)
    env = dict(os.environ, ARDUINO_DIRECTORIES_USER=sketchbook)

    names = argv or sorted(os.listdir(os.path.join(ROOT, "tests", "cpm")))
    failed = []
    for name in names:
        print("=== %s" % name, flush=True)
        error = run_test(name, work, env)
        if error:
            print("FAIL: %s: %s" % (name, error), flush=True)
            failed.append(name)
        else:
            print("PASS: %s" % name, flush=True)

    print()
    print("passed: %d, failed: %d" % (len(names) - len(failed), len(failed)))
    if failed:
        print("failed: " + " ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

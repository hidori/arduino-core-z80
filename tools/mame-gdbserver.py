"""IDE の「デバッグの開始」で、MAME を gdbstub 付きで起動し、GDB とつなぐ。

mame-gdbserver.sh（Linux・macOS）と mame-gdbserver.ps1（Windows）から呼ばれる。

使い方：
  mame-gdbserver.py --parent=<PID> <ポート> <.COM ファイル> <run-cpm を実行するコマンド...>
  mame-gdbserver.py --relay <ポート>

2 つ目は、コマンドラインでデバッグするとき（.gdb の mame コマンド）に GDB が起動する。<ポート> で
待っている MAME の gdbstub と、標準入出力でつながった GDB の間で中継する（Relay）。

Arduino IDE は、「デバッグの開始」を押すたびに新しいデバッグを始める。前のデバッグの起動中や
デバッグ中でも止めず、続けて押すと、いくつものデバッグに同じポートを渡す。そのまま MAME を
起動すると、MAME がいくつも動き、GDB がほかのデバッグの MAME につながって、操作できなくなる。
そこで、MAME を起動するのは、1 つのスケッチにつき 1 つのデバッグだけにする：

- 同じプログラムをデバッグ中なら、MAME を起動せず、新しいほうのデバッグを終わらせる。
- 前のデバッグが起動の途中なら、前のほうを終わらせてから起動する。起動の途中で「停止」を
  押すと、IDE が前のデバッグを終わらせるまでに 5 秒以上かかる。その間に始めた新しいほうを
  終わらせると、何も残らなくなるため。
- デバッグ中のものとプログラムが違えば（検証し直したとき）、前のデバッグを終わらせてから起動する。

GDB と MAME は直接つながず、このスクリプトが間に入って中継する：

- <ポート> で待ち受けてから、起動の印（mame-gdbserver: started）を出す。GDB の接続を 1 つ
  受け付けたら、待ち受けをやめる。同じポートを渡されたデバッグは、空くまで待ってから印を出すので、
  GDB は必ず自分のデバッグにつながる。
- GDB が、次に実行する命令を取り違えるのを補う（Relay）。
- MAME が接続を待ち始めるのを待って、つなぐ。それまで GDB は最初の応答を待つ
  （.gdb の set remotetimeout）。

GDB が切断したとき、IDE がこのスクリプトを終わらせたとき（起動の途中の「停止」など）、
IDE が終了したときは、MAME を終了させる。MAME が先に終わったとき（ウィンドウを閉じたときなど）は、
デバッグも終わらせる（Link.finish、Link.notify）。
"""

import hashlib
import os
import queue
import random
import re
import select
import signal
import socket
import subprocess
import sys
import threading
import time

PORT_TIMEOUT = 9.0       # ポートが空くのを待つ秒数（cortex-debug は、起動の印を 10 秒しか待たない）
GDB_TIMEOUT = 120.0      # GDB の接続を待つ秒数
SAME_TIME = 2.0          # 同じプログラムのデバッグが、これだけ続いていれば、デバッグ中とみなす（秒）
WAIT_TIME = 0.5          # ほかのデバッグが交代を待っていれば、これだけ待ってからあきらめる（秒）
QUIET_TIME = 0.5         # GDB がこれだけ何も要求しなければ、IDE の操作が済んだとみなす（秒）
CONNECT_TIMEOUT = 60.0   # コマンドラインでデバッグするとき、MAME が接続を待ち始めるのを待つ秒数
NOTICE_TIME = 3.0        # そのとき、待っていることを知らせるまでの秒数
EXIT_TIME = 1.0          # GDB が切断した後、MAME が自分で終わるのを待つ秒数
TICK = 0.05              # 状態を調べる間隔（秒）


def say(text):
    try:
        print("mame-gdbserver: " + text, flush=True)
    except OSError:
        pass                         # IDE が先に終了して、出力先がない


# ---------------------------------------------------------------------------
# OS ごとの処理

if os.name == "nt":
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    kernel32.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID,
                                                   wintypes.DWORD, wintypes.LPVOID]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    ntdll.NtQueryInformationProcess.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID,
                                                wintypes.ULONG, wintypes.LPVOID]

    SYNCHRONIZE = 0x00100000
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    WAIT_TIMEOUT = 0x102

    class BasicLimits(ctypes.Structure):       # JOBOBJECT_BASIC_LIMIT_INFORMATION
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class ExtendedLimits(ctypes.Structure):    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [("BasicLimitInformation", BasicLimits), ("IoInfo", ctypes.c_uint64 * 6),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    class Accounting(ctypes.Structure):        # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION
        _fields_ = [("Times", ctypes.c_int64 * 4), ("TotalPageFaultCount", wintypes.DWORD),
                    ("TotalProcesses", wintypes.DWORD), ("ActiveProcesses", wintypes.DWORD),
                    ("TotalTerminatedProcesses", wintypes.DWORD)]

    class Parent:
        """このスクリプトを起動した PowerShell と、その親（cmd.exe）と、その親（cortex-debug）が動いているか"""

        def __init__(self, pid):
            self.handles = []
            for _ in range(3):
                handle = kernel32.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
                if not handle:
                    break
                self.handles.append(handle)
                info = (ctypes.c_size_t * 6)()     # PROCESS_BASIC_INFORMATION（最後が親の PID）
                if ntdll.NtQueryInformationProcess(handle, 0, info, ctypes.sizeof(info), None) != 0:
                    break
                pid = info[5]

        def alive(self):
            return all(kernel32.WaitForSingleObject(h, 0) == WAIT_TIMEOUT for h in self.handles)

    class Machine:
        """run-cpm と、そこから起動される MAME。ジョブに入れて、まとめて終わらせる"""

        def __init__(self, command):
            self.job = kernel32.CreateJobObjectW(None, None)
            limits = ExtendedLimits()
            limits.BasicLimitInformation.LimitFlags = 0x2000   # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            kernel32.SetInformationJobObject(self.job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            self.proc = subprocess.Popen(command, stdin=subprocess.DEVNULL)
            kernel32.AssignProcessToJobObject(self.job, int(self.proc._handle))

        def running(self):
            return self.proc.poll() is None

        def kill(self):
            kernel32.TerminateJobObject(self.job, 1)
            count = Accounting()
            for _ in range(100):
                kernel32.QueryInformationJobObject(self.job, 1, ctypes.byref(count), ctypes.sizeof(count), None)
                if count.ActiveProcesses == 0:
                    break
                time.sleep(TICK)

    def data_dir():
        return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Z80Core")

    def lock_byte(fd, offset):
        os.lseek(fd, offset, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)

    def unlock_byte(fd, offset):
        os.lseek(fd, offset, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    class Parent:
        """このスクリプトを起動したプロセス（cortex-debug）が動いているか"""

        def __init__(self, pid):
            self.pid = pid

        def alive(self):
            return os.getppid() == self.pid

    class Machine:
        """run-cpm と、そこから起動される MAME。プロセスグループを分けて、まとめて終わらせる"""

        def __init__(self, command):
            self.proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, start_new_session=True)

        def running(self):
            return self.proc.poll() is None

        def kill(self):
            # MAME は SIGTERM では終わらない
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except OSError:
                pass
            self.proc.wait()

    def data_dir():
        if sys.platform == "darwin":
            return os.path.expanduser("~/Library/Application Support/Z80Core")
        return os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "Z80Core")

    def lock_byte(fd, offset):
        fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, 1, offset, os.SEEK_SET)

    def unlock_byte(fd, offset):
        fcntl.lockf(fd, fcntl.LOCK_UN, 1, offset, os.SEEK_SET)


# ---------------------------------------------------------------------------
# 1 つのスケッチにつき 1 つだけにする


class Locks:
    """名前の付いたロック。1 つのファイルの、名前から決まる位置の 1 バイトをロックする。

    プロセスが終わると、強制終了でも OS がロックを外すため、古い状態が残らない。"""

    def __init__(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)

    @staticmethod
    def _offset(name):
        return int(hashlib.sha256(name.encode("utf-8", "surrogateescape")).hexdigest()[:8], 16) & 0x7FFFFFFF

    def take(self, name):
        try:
            lock_byte(self.fd, self._offset(name))
            return True
        except OSError:
            return False

    def drop(self, name):
        try:
            unlock_byte(self.fd, self._offset(name))
        except OSError:
            pass

    def held(self, name):
        """ほかのプロセスがロックしているか"""
        if self.take(name):
            self.drop(name)
            return False
        return True


class Turn:
    """このデバッグが MAME を起動してよいかを決める。

    MAME を起動するデバッグは「スケッチ」を、そのうち起動が終わってデバッグ中のものは「プログラム」も
    ロックする。前のデバッグに終わってもらうときは、新しいデバッグが「交代」と、自分のプログラムの
    「交代待ち」をロックする。"""

    def __init__(self, com):
        with open(com, "rb") as f:
            program = hashlib.sha256(f.read()).hexdigest()
        sketch = os.path.normcase(os.path.realpath(com))
        self.sketch, self.program = sketch, sketch + "\n" + program
        self.change, self.waiting = sketch + "\nchange", self.program + "\nwaiting"
        self.locks = Locks(os.path.join(data_dir(), "debug.lock"))
        self.since = {}
        self.mine = self.asking = False

    def _lasts(self, state):
        """状態 state が続いている秒数"""
        if state not in self.since:
            self.since = {state: time.monotonic()}
        return time.monotonic() - self.since[state]

    def _take(self, name):
        """必ず取れるロックを取る（ほかのデバッグが held で調べている間だけ失敗する）"""
        while not self.locks.take(name):
            time.sleep(0.01)

    def _ask(self, asking):
        """前のデバッグに、終わることを求める（やめる）"""
        if asking and not self.asking and self.locks.take(self.change):
            self._take(self.waiting)
            self.asking = True
        elif self.asking and not asking:
            self.locks.drop(self.waiting)
            self.locks.drop(self.change)
            self.asking = False

    def decide(self):
        """MAME を起動してよければ True、このデバッグを終わらせるなら False、まだ分からなければ None"""
        if self.locks.take(self.sketch):
            self._ask(False)
            self.mine = True
            return True
        if self.locks.held(self.program):
            self._ask(False)
            # 「停止」の直後は、前のデバッグが終わるのを待つ
            return False if self._lasts("same") > SAME_TIME else None
        self._ask(True)
        if not self.asking and self.locks.held(self.waiting):
            # 連打：同じプログラムの、ほかのデバッグに任せる
            return False if self._lasts("waiting") > WAIT_TIME else None
        self._lasts("other")
        return None

    def ready(self):
        """起動が終わったことを知らせる"""
        self._take(self.program)

    def asked_to_end(self):
        """交代を求められているか"""
        return self.mine and self.locks.held(self.change)

    def ending(self):
        """デバッグが終わることを知らせる。次のデバッグは、MAME が終わって end になるまで起動を待つ"""
        if self.mine:
            self.locks.drop(self.program)

    def end(self):
        """MAME が終わったことを知らせる（このスクリプトが終わるときは、呼ばなくてもロックが外れる）"""
        self.ending()
        self.locks.drop(self.sketch)
        self.mine = False


# ---------------------------------------------------------------------------
# GDB と MAME の接続


class Listener:
    """GDB の待ち受け。IDE は localhost に接続するので、IPv4 と IPv6 の両方で待つ。
    （IPv4 だけだと、Windows の GDB は、IPv6 で接続できないと分かるまでに 2 秒かかる。）"""

    def __init__(self, port):
        self.sockets = []
        self._listen(socket.AF_INET, ("127.0.0.1", port))
        try:
            self._listen(socket.AF_INET6, ("::1", port))
        except OSError:
            pass                     # IPv6 が使えない環境

    def _listen(self, family, address):
        s = socket.socket(family)
        try:
            if os.name != "nt":      # 待ち受けをやめたポートを、その接続が残っていても使えるようにする
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(address)
            s.listen(1)
        except OSError:
            s.close()
            raise
        self.sockets.insert(0, s)

    def accept(self):
        """GDB の接続。TICK 秒の間に接続がなければ None。1 つ受け付けたら、待ち受けをやめる"""
        ready = select.select(self.sockets, [], [], TICK)[0]
        if not ready:
            return None
        gdb = ready[0].accept()[0]
        for s in self.sockets:       # 次のデバッグは IPv4 が空くのを待つので、IPv4 を最後に閉じる
            s.close()
        return gdb


def listen(port, wanted):
    """GDB を待ち受ける。同じポートを渡されたほかのデバッグが待ち受けていれば、空くまで待つ。
    wanted() が偽になれば（このデバッグが終わるとき）、待つのをやめて None を返す"""
    end = time.monotonic() + PORT_TIMEOUT
    while wanted():
        try:
            return Listener(port)
        except OSError:
            if time.monotonic() > end:
                raise
        time.sleep(TICK)
    return None


def free_port():
    """MAME が使う空きポート。OS が接続元に使う範囲（Linux では 32768 以降）を避ける：
    待ち受けのないその範囲のポートに接続を繰り返すと、自分自身につながることがある"""
    while True:
        port = random.randrange(20000, 32000)
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", port))
            return port
        except OSError:
            pass
        finally:
            s.close()


def connect(port, connected, running):
    """MAME が待ち始めるまで接続を繰り返し、つながったら connected に入れる（スレッドで動かす）。
    running() が偽になれば（MAME が終わったとき）、やめる。

    MAME は接続を 1 つしか受け付けない。接続を時間で打ち切ると、打ち切るのと同時に MAME が
    受け付けることがあり、その後は接続できなくなる。（Windows では、待ち受けのないポートへの接続を
    OS が 2 秒間繰り返すので、起こりやすい。）そのため、時間の制限を付けない。"""
    while running():
        try:
            connected.append(socket.create_connection(("127.0.0.1", port)))
            return
        except OSError:
            time.sleep(TICK)


PACKET = re.compile(rb"\$([^#]*)#[0-9a-fA-F]{2}")


def packet(body):
    return b"$%s#%02x" % (body, sum(body) & 0xFF)


class Relay:
    """GDB と MAME の gdbstub の間でデータを渡す。

    GDB は、1 命令だけ実行するとき、今の命令を読んで、次に実行する命令にブレークポイントを置き、続行（c）を
    要求する。次の命令では、続行の代わりに、別の方法で実行する：

    - djnz（ループやシフトに使われる）。GDB 18.1 は、飛ぶときと飛ばないときを取り違え（gdb/z80-tdep.c の
      z80_software_single_step）、実行しない命令にブレークポイントを置く。そのままでは、ステップ実行が、
      ループの終わりまで進んだり、止まらなくなったりする。1 命令の実行（s）を MAME に要求する。
    - reti（割り込みの関数の最後）。GDB 18.1 は、戻る命令とみなさず、次の番地にブレークポイントを置く。djnz と同じにする。
    - 関数の最後の、ソースのない関数（標準ライブラリの掛け算など）への jp（条件付きのものもある）。SDCC は、
      return a * b; などの、call の後に ret が続くところを jp にする。そのままでは、ステップ実行が、ソースのない所で止まる。
      その関数が、呼び出し元に戻るまで実行する。
    - ソースのある関数への jp（条件付きのものと、関数へのポインタの jp (hl) などもある）。call で入ったときと違い、GDB は、スタックを用意する命令
      （見出しの行）で止まる。最初の文まで実行する。
    - 関数へのポインタでの呼び出し。SDCC は、jp (hl) などだけの関数（___sdcc_call_hl など）を呼ぶ。GDB は、
      ソースのないその関数から戻るまで実行するので、ステップインで、呼んだ関数の中に入れない。
      ポインタの指す関数の先頭まで実行する。"""

    DJNZ, RETI, JP, CALL = b"10", b"ed4d", b"c3", b"cd"
    JUMPS = re.compile(rb"c3|[c-f][2a]")   # jp と、条件付きの jp
    SHORT_JUMPS = re.compile(rb"18|[23][08]")  # jr と、条件付きの jr
    POINTERS = {b"e9": 3, b"dde9": 8, b"fde9": 9}  # jp (hl)・jp (ix)・jp (iy) → g の答えでの、レジスタの順番
    SP, PC = 10, 11
    # .gdb が接続の直後に送る要求。cdb2elf.py が調べた、ソースのない関数への jp のアドレス、ソースのある範囲、関数の先頭と
    # 最初の文のアドレス
    TAILS, SOURCES, BODIES = b"qz80core.tails:", b"qz80core.sources:", b"qz80core.bodies:"
    # GDB に渡すレジスタ定義（.gdb が MAME に使うものと同じ）。MAME の定義は、名前が違うので GDB が受け付けず、
    # デバッグを始めるたびに警告を表示する。MAME は、定義を要求されるまでレジスタの要求に答えないので、
    # 要求は MAME に渡し、答えだけを差し替える
    DEFINITION = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mame-z80.xml")
    READ_DEFINITION = b"qXfer:features:read:target.xml:"

    def __init__(self, gdb, mame):
        self.gdb, self.mame = gdb, mame
        with open(self.DEFINITION, "rb") as f:
            self.definition = f.read()
        self.closed = False          # GDB が切断したか、プログラムの終了を求めた
        self.request = None          # GDB が答えを待っている要求
        self.received = b""          # GDB から届いて、まだ渡していないもの
        self.reply = b""             # MAME から届いて、まだ渡していないもの
        self.insn = None             # GDB が、1 命令だけ実行するために読んだ命令：(アドレス, 内容)
        self.points = set()          # GDB が置いているブレークポイント
        self.before = set()          # そのうち、insn を読む前に置いたもの
        self.tails = set()           # ソースのない関数への jp のアドレス
        self.sources = []            # ソースのある範囲：(先頭, 末尾の次)
        self.bodies = {}             # スタックを用意する命令のある関数の先頭 → 最初の文のアドレス
        self.work = None             # 続行の代わりに、MAME に順に要求しているもの（_run_call）
        self.lock = threading.Lock()
        for s in (gdb, mame):
            if s:
                s.settimeout(None)
                s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        threading.Thread(target=self._read_gdb, daemon=True).start()
        if mame:
            threading.Thread(target=self._read_mame, args=(mame,), daemon=True).start()

    @staticmethod
    def _runs(request):
        """プログラムを動かす要求か"""
        return bool(request) and (request[:1] in (b"c", b"C", b"s", b"S") or request.startswith(b"vCont;"))

    def _asked(self, request):
        """GDB の要求が届いた"""
        point = re.match(rb"([Zz])0,([0-9a-f]+),", request)
        if point:
            (self.points.add if point.group(1) == b"Z" else self.points.discard)(int(point.group(2), 16))
        # 命令を読んだ後、ブレークポイントを置いて続行するまでの間に送る要求でなければ
        if not re.match(rb"Z0,|H|m[0-9a-f]+,1$|c$", request):
            self.insn = None

    def _replied(self, data):
        """MAME の答えが届いた"""
        read = re.fullmatch(rb"m([0-9a-f]+),8", self.request or b"")  # z80_software_single_step は 8 バイト読む
        if read:
            self.insn, self.before = (int(read.group(1), 16), data), set(self.points)

    def _to_mame(self, request):
        """GDB の要求の代わりに、MAME に送る要求"""
        if request == b"c" and self.insn:
            addr, code = self.insn
            if code.startswith((self.DJNZ, self.RETI)):
                return b"s"
            if code.startswith(self.CALL) or addr in self.tails:
                target = self._word(code[2:])
                if target not in self.before:        # 利用者がブレークポイントを置いていれば、そこで止まる
                    self.work = self._run_call(target, addr in self.tails, not code.startswith((self.CALL, self.JP)))
                    return next(self.work)
            elif self.JUMPS.match(code) or self.SHORT_JUMPS.match(code):
                target = self._word(code[2:])
                if self.SHORT_JUMPS.match(code):         # 最後に自分を呼ぶ関数の、先頭への jr
                    target = addr + 2 + (int(code[2:4], 16) ^ 0x80) - 0x80
                if target in self.bodies and target not in self.before:
                    self.work = self._run_jump(target, self.bodies[target])
                    return next(self.work)
            elif code.startswith(tuple(self.POINTERS)):  # return f(x); で、ポインタの指す関数への jp
                self.work = self._run_pointer(next(i for jump, i in self.POINTERS.items() if code.startswith(jump)))
                return next(self.work)
        return request

    @staticmethod
    def _word(data, index=0):
        """data の index 番目の 2 バイト"""
        return int(data[index * 4 + 2:index * 4 + 4] + data[index * 4:index * 4 + 2], 16)

    def _run_call(self, target, tail, conditional):
        """target への call か、呼び出し元に戻るときの jp（tail。conditional は、条件付きかどうか）を実行する。

        MAME に送る要求を順に返し、答えを受け取る。最後に、GDB に渡す答え（止まった理由）を返す"""
        if conditional:
            stop = yield b"c"
            if self._word((yield b"g"), self.PC) != target:
                return stop                          # 条件が成り立たず、進まなかった
        code = yield b"m%x,2" % target
        pointer = next((i for jump, i in self.POINTERS.items() if code.startswith(jump)), None)
        if pointer is None and not tail:
            return (yield b"c")
        registers = yield b"g"
        goal = None if pointer is None else self._word(registers, pointer)
        if tail and not any(start <= (goal or 0) < end for start, end in self.sources):
            goal = self._word((yield b"m%x,2" % self._word(registers, self.SP)))     # 呼び出し元
        elif tail and goal not in self.points:
            goal = self.bodies.get(goal, goal)
        yield b"z0,%x,8" % target                    # GDB が 1 命令だけ実行するために置いたもの
        if goal not in self.points:
            yield b"Z0,%x,8" % goal
        stop = yield b"c"
        if goal not in self.points:
            yield b"z0,%x,8" % goal
        yield b"Z0,%x,8" % target                    # GDB が、この後で消す
        return stop

    def _run_jump(self, target, goal):
        """ソースのある関数 target への jp と jr を、最初の文 goal まで実行する。使い方は _run_call と同じ"""
        stop = yield b"c"
        if self._word((yield b"g"), self.PC) != target:
            return stop                              # 条件付きの jp で、進まなかった
        yield b"z0,%x,8" % target                    # GDB が 1 命令だけ実行するために置いたもの
        if goal not in self.points:
            yield b"Z0,%x,8" % goal
        stop = yield b"c"
        if goal not in self.points:
            yield b"z0,%x,8" % goal
        yield b"Z0,%x,8" % target                    # GDB が、この後で消す
        return stop

    def _run_pointer(self, register):
        """jp (hl) などを実行する。飛ぶ先がソースのある関数なら、最初の文まで。使い方は _run_call と同じ"""
        target = self._word((yield b"g"), register)
        if target not in self.bodies or target in self.before:
            return (yield b"c")
        return (yield from self._run_jump(target, self.bodies[target]))

    def _mine(self, request):
        """MAME に渡さずに答える要求か"""
        return request.startswith((self.TAILS, self.SOURCES, self.BODIES))

    def _read_gdb(self):
        try:
            while not self.closed:
                data = self.gdb.recv(65536)
                if not data:
                    break
                with self.lock:
                    self.received += data
                    data = b""           # MAME に渡すもの
                    while True:
                        m = PACKET.search(self.received)
                        if not m:
                            break
                        self.request = m.group(1)
                        self._asked(self.request)
                        data += self.received[:m.start()]
                        self.received = self.received[m.end():]
                        if self._mine(self.request):
                            self._answer(self.request)
                        else:
                            data += packet(self._to_mame(self.request))
                            if self.work:            # GDB には、最後の答えだけを渡す
                                self.gdb.sendall(b"+")
                    rest = self.received.find(b"$")      # 途中まで届いた要求は、残りを待つ
                    if rest < 0:
                        rest = len(self.received)
                    data += self.received[:rest]
                    self.received = self.received[rest:]
                    if self.mame:
                        try:
                            self.mame.sendall(data)
                        except OSError:
                            pass         # MAME が終わった
        except OSError:
            pass
        self.closed = True

    def _read_mame(self, mame):
        try:
            while True:
                data = mame.recv(65536)
                if not data:
                    break
                with self.lock:
                    self.reply += data
                    data = b""           # GDB に渡すもの
                    while True:
                        m = PACKET.search(self.reply)
                        if not m:
                            break
                        reply, rest = m.group(1), self.reply[m.end():]
                        if self.work:
                            try:
                                mame.sendall(b"+" + packet(self.work.send(reply)))
                            except StopIteration as last:
                                self.work = None
                                data += packet(last.value)
                        elif (self.request or b"").startswith(self.READ_DEFINITION):
                            data += self.reply[:m.start()] + packet(self._definition(self.request))
                        else:
                            data += self.reply[:m.end()]
                        self.reply = rest
                        if not self.work:
                            self._replied(reply)
                            self.request = None
                    if not self.work and b"$" not in self.reply:
                        data += self.reply
                        self.reply = b""
                    if data:
                        self.gdb.sendall(data)
        except OSError:
            pass
        self._mame_ended()

    def _mame_ended(self):
        """MAME が切断した"""
        self.closed = True

    def _definition(self, request):
        """レジスタ定義の要求（READ_DEFINITION）への答え"""
        offset, length = (int(x, 16) for x in request.split(b":")[-1].split(b","))
        part = self.definition[offset:offset + length // 2]
        part = re.sub(rb"[#$}*]", lambda m: b"}" + bytes([m.group()[0] ^ 0x20]), part)
        return (b"m" if offset + length // 2 < len(self.definition) else b"l") + part

    def _reply(self, request):
        """MAME の代わりに出す答え"""
        if request.startswith(self.TAILS):
            self.tails.update(int(addr, 16) for addr in request[len(self.TAILS):].split(b","))
            return b"OK"
        if request.startswith(self.SOURCES):
            self.sources += [tuple(int(addr, 16) for addr in part.split(b"-"))
                             for part in request[len(self.SOURCES):].split(b",")]
            return b"OK"
        if request.startswith(self.BODIES):
            self.bodies.update((int(addr, 16) for addr in part.split(b"-"))
                               for part in request[len(self.BODIES):].split(b","))
            return b"OK"
        return b""

    def _answer(self, request):
        self.request = None
        if request.startswith(b"k"):
            self.closed = True
            return
        try:
            self.gdb.sendall(b"+" + packet(self._reply(request)))
        except OSError:
            self.closed = True       # GDB が切断した


class Link(Relay):
    """「デバッグの開始」の GDB との接続。GDB と MAME の間でデータを渡すか、MAME の代わりに GDB に答える。

    MAME の代わりに答えるときは、正常終了したプログラムに見せる。cortex-debug は、プログラムが
    正常終了すると、エラーを出さずにデバッグを終える。接続を切ったり、このスクリプトが先に終わったり
    すると、終わったデバッグが IDE の一覧に残り、「停止」でも消せなくなる（IDE 2.3.11）。"""

    # レジスタ定義の順で、PC だけが D000h（.gdb が CP/M の起動を待つアドレス）。MAME と同じ、
    # PC までの 12 個にする（途中で MAME の代わりに答えるとき、GDB は長さが違うとエラーにする）
    REGISTERS = b"0000" * 11 + b"00d0"
    # .gdb の z80core-connected が送る要求。終わることを知らせる接続のポートを答える
    WATCH = b"qz80core.end"

    def __init__(self, gdb, mame=None):
        """mame は MAME との接続。None なら、始めてすぐ終わるプログラムに見せる"""
        self.boot = True             # CP/M の起動待ち（.gdb の最初の続行）が終わっていない
        self.launched = False        # その後、IDE がプログラムの実行を始めた
        self.asked = time.monotonic()    # GDB が最後に要求した時刻
        self.notice = socket.socket()    # 終わることを GDB に知らせる接続（.gdb の z80core-connected）
        self.notice.bind(("127.0.0.1", 0))
        self.notice.listen(1)
        self.notice.setblocking(False)
        self.noticed = None
        super().__init__(gdb, mame)

    def finish(self):
        """MAME が終わったので、代わりに答える。

        起動の途中とプログラムの実行中なら、ここでデバッグが終わる。止まっていれば、GDB は何かを要求するまで
        答えを受け取らないので、notify で続行させる。"""
        with self.lock:
            self.mame = self.work = None
            if self.request is not None:
                self._answer(self.request)

    def notify(self):
        """finish の後、GDB が止まったままなら、続行させる。GDB は、この知らせを受け取ると続行し、
        プログラムの正常終了の答えを受け取る。IDE が始める前と、IDE の操作の途中では、知らせない"""
        if self.noticed or not self.launched or time.monotonic() - self.asked < QUIET_TIME:
            return
        try:
            self.noticed = self.notice.accept()[0]
            self.noticed.sendall(b"!")
        except OSError:
            pass                     # Python が使えない GDB は、接続していない

    def _asked(self, request):
        super()._asked(request)
        self.asked = time.monotonic()
        if self._runs(request) and not self.boot:
            self.launched = True

    def _replied(self, data):
        super()._replied(data)
        if self._runs(self.request):
            self.boot = False

    def _mame_ended(self):
        pass                         # main が finish で伝える

    def _mine(self, request):
        return not self.mame or request == self.WATCH or super()._mine(request)

    def _reply(self, request):
        command = request[:1]
        if request == self.WATCH:
            return b"%d" % self.notice.getsockname()[1]
        if self._runs(request):
            if self.boot:
                self.boot = False
                return b"S05"
            return b"W00"
        if command == b"?":
            return b"S05"
        if command == b"g":
            return self.REGISTERS
        if command == b"m":
            return b"00" * int(request.split(b",")[1], 16)
        if request.startswith(b"qSupported"):
            return b"PacketSize=1000;qXfer:features:read+"
        if request.startswith(self.READ_DEFINITION):
            return self._definition(request)
        if command in (b"!", b"D", b"G", b"H", b"M", b"P", b"T", b"X", b"Z", b"z") or \
                request.startswith((b"qRcmd,", b"qSymbol:")):
            return b"OK"
        return super()._reply(request)


class Pipe:
    """標準入出力でつながった GDB。ソケットと同じように使う"""

    def __init__(self):
        self.received = queue.Queue()
        self.closed = False
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        """GDB が終わったことが、MAME を待っている間も分かるように、常に読む"""
        data = b"-"
        while data:
            try:
                data = os.read(0, 65536)
            except OSError:
                data = b""
            self.received.put(data)
        self.closed = True

    def recv(self, _):
        return self.received.get()

    def sendall(self, data):
        while data:
            data = data[os.write(1, data):]

    def settimeout(self, _):
        pass

    def setsockopt(self, *_):
        pass


def relay(port):
    signal.signal(signal.SIGINT, signal.SIG_IGN)     # 端末の Ctrl+C は、GDB だけが受け取る
    gdb, connected, notified, start = Pipe(), [], [], time.monotonic()

    def waiting():
        waited = time.monotonic() - start
        if not notified and waited > NOTICE_TIME:
            notified.append(True)
            sys.stderr.write("mame-gdbserver: waiting for MAME to listen on port %d\n" % port)
            sys.stderr.flush()
        return waited < CONNECT_TIMEOUT and not gdb.closed

    connect(port, connected, waiting)
    if not connected:
        if not gdb.closed:
            sys.stderr.write("mame-gdbserver: error: MAME is not listening on port %d\n" % port)
        return 1
    link = Relay(gdb, connected[0])
    while not link.closed:
        time.sleep(TICK)
    return 0


# ---------------------------------------------------------------------------


def main(argv):
    if argv[0] == "--relay":
        return relay(int(argv[1]))
    parent = Parent(int(argv[0].split("=", 1)[1]))
    port, com, command = int(argv[1]), argv[2], argv[3:]
    stopped = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stopped.set())

    def wanted():
        return not stopped.is_set() and parent.alive()

    try:
        listener = listen(port, wanted)
    except OSError as e:
        say("error: cannot listen for GDB on port %d (%s)" % (port, e))
        return 1
    if not listener:
        return 0
    # cortex-debug に、GDB を接続してよいことを知らせる（platform.txt の overrideGDBServerStartedRegex）
    say("started on port %d" % port)

    turn = Turn(com)
    begin = time.monotonic()
    gdb = machine = link = role = mame = None
    ready = ended = False
    try:
        while wanted() and not (link and link.closed):
            if gdb:
                time.sleep(TICK)
            else:
                gdb = listener.accept()
                if not gdb and time.monotonic() - begin > GDB_TIMEOUT:
                    say("error: GDB did not connect")
                    return 1

            if role is None:
                role = turn.decide()
                if role:
                    mame_port = free_port()
                    machine = Machine(command + ["-debug", "-debugger", "gdbstub", "-debugger_port", str(mame_port)])
                elif role is False:
                    say("This sketch is already being debugged. The new debug session ends.")
            if machine:
                if gdb and mame is None:
                    mame = []
                    threading.Thread(target=connect, args=(mame_port, mame, machine.running), daemon=True).start()
                if mame and not link:
                    link = Link(gdb, mame[0])
                if link and not link.boot and not ready:
                    ready = True
                    turn.ready()
                asked = turn.asked_to_end()
                if asked:
                    say("A new debug session has started. This one ends.")
                    machine.kill()
                if not machine.running():
                    if not link and not asked:
                        return machine.proc.returncode or 1
                    # 新しいデバッグが始まったときと、MAME のウィンドウを閉じたとき。
                    # 新しいデバッグが MAME を起動できるようにして、GDB の相手を続ける
                    machine.kill()
                    machine, role = None, False
                    turn.end()
                    if link:
                        link.finish()
                        ended = True
            if role is False and gdb and not link:
                link = Link(gdb)
            if ended:
                link.notify()
    finally:
        turn.ending()
        if machine:
            end = time.monotonic() + EXIT_TIME
            while link and link.closed and machine.running() and time.monotonic() < end:
                time.sleep(TICK)
            machine.kill()
    return 0


if __name__ == "__main__":
    os._exit(main(sys.argv[1:]))     # 受信を待っているスレッドを待たない

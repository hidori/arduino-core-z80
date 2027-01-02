#!/usr/bin/env python3
"""ツールと ROM の取得（tools/fetch-tools.* と fetch-rc2014.*）に失敗したときの動作を確かめる。

Core の複製の取得先を、手元のサーバーに変えて実行する。サーバーは、要求されたファイルについて、
決めたとおりに失敗する（Server.mode）。確かめることは次のとおり：

- 終了コードが 0 以外になり、理由を表示する
- 途中のファイルや、中身の違うファイルを残さない。前に取得したツールは、そのまま使える
- サーバーが混んでいるとき（503）は、やり直す
- 次に実行したときに、足りないものだけを取得する
- 取得に使うコマンド（curl、unzip、tar）がなければ、何も取得せずに、その名前と入れ方を表示する。使わないときは、
  なくても成功する（macOS・Linux だけ。Windows のスクリプトは、どれも使わない）

test-cpm.py から使う。エラーは文字列で返す（None なら合格）。
"""

import hashlib
import http.server
import io
import os
import re
import shutil
import subprocess
import sys
import threading
import zipfile

WINDOWS = os.name == "nt"
ROM, SYSTRACK = "24886009.bin", "cpm22-systrack.bin"
# 取得の失敗のときに表示する内容（正規表現）：サーバーの動作 → (ツール, ROM)
MESSAGES = {
    "missing": ("cannot download: ", r"404"),
    "wrong": ("SHA256 does not match: ", "SHA1 mismatch: "),
    "short": ("cannot download: |SHA256 does not match: ", r"error: |curl: "),
}


class Server(http.server.ThreadingHTTPServer):
    """手元のサーバー。mode は、files にないファイルを要求されたときの動作：
    missing（404）、wrong（違う中身を返す）、short（途中で切る）。busy は、503 を返す残りの回数"""

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.mode, self.files, self.busy, self.requests = "missing", {}, 0, []
        self.url = "http://127.0.0.1:%d" % self.server_port
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def close(self):
        self.shutdown()
        self.server_close()


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        name = self.path.rsplit("/", 1)[-1]
        self.server.requests.append(name)
        data, size = self.server.files.get(name), None
        if self.server.busy > 0:
            self.server.busy -= 1
            return self.send_error(503)
        if data is None:
            if self.server.mode == "missing":
                return self.send_error(404)
            data = b"wrong" * 100
            if self.server.mode == "short":
                size = 100000
        self.send_response(200)
        self.send_header("Content-Length", str(size or len(data)))
        self.end_headers()
        self.wfile.write(data)
        self.close_connection = True
        return None

    def log_message(self, *_):
        pass


def copy_core(source, dest, url):
    """Core（source）を dest に複製し、取得先を url にする。取得済みのツールは入れない"""
    shutil.copytree(source, dest, ignore=shutil.ignore_patterns("deps", "tmp-*", "__pycache__"))
    tools = os.path.join(dest, "tools")
    for name in ("tools.txt", "fetch-rc2014.sh", "fetch-rc2014.ps1"):
        path = os.path.join(tools, name)
        with open(path, encoding="utf-8", newline="") as f:
            text, n = re.subn(r"https://[^\s\"'/]+", url, f.read())
        if not n:
            raise RuntimeError("no download URL in the file: %s" % path)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
    return tools


def run(tools, name, args, env, timeout=120):
    """取得のスクリプトを実行し、(終了コード, 出力) を返す"""
    script = os.path.join(tools, name)
    if WINDOWS:
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script + ".ps1"]
    else:
        cmd = ["sh", script + ".sh"]
    r = subprocess.run(cmd + args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       env=env, timeout=timeout)
    return r.returncode, r.stdout.decode("utf-8", "replace")


def without(env, work, *names):
    """names のコマンドだけがない PATH にした環境変数を返す。
    それがあるフォルダの代わりに、ほかのコマンドへのリンクだけを置いたフォルダ（work に作る）を使う"""
    paths = env["PATH"].split(os.pathsep)
    for i, path in enumerate(paths):
        if any(os.path.lexists(os.path.join(path, name)) for name in names):
            paths[i] = os.path.join(work, "without-" + "-".join(names), str(i))
            if not os.path.isdir(paths[i]):
                os.makedirs(paths[i])
                for name in set(os.listdir(path)) - set(names):
                    os.symlink(os.path.join(os.path.abspath(path), name), os.path.join(paths[i], name))
    return dict(env, PATH=os.pathsep.join(paths))


def not_found(*names):
    """names のコマンドがないときに表示する内容（正規表現）。ほかの表示（download: など）より前に出す"""
    return r"\Aerror: command not found: %s \(.*apt install %s\b" % ((" ".join(names),) * 2)


def files_in(folder):
    return sorted(os.path.relpath(os.path.join(d, f), folder) for d, _, fs in os.walk(folder) for f in fs)


def check_tools(source, work, env):
    """ツールの取得。GDB だけを取得する（リポジトリの Core が、最初のビルドで取得するもの）"""
    server = Server()
    try:
        tools = copy_core(source, os.path.join(work, "core"), server.url)
        before = sorted(os.listdir(tools))
        old = {"tools": "python\n", "packages": "old\n", "bin/old": "old\n"}  # 前に取得したもの
        for deps in (False, True):
            if deps:
                before.append("deps")
                for name, text in old.items():
                    path = os.path.join(tools, "deps", *name.split("/"))
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, "w", newline="") as f:
                        f.write(text)
            cases = [(mode, mode, message, env) for mode, (message, _) in MESSAGES.items()]
            if not WINDOWS:
                cases += [("without " + name, "missing", not_found(name), without(env, work, name)) for name in ("curl", "tar")]
            for what, server.mode, message, settings in cases:
                code, output = run(tools, "fetch-tools", ["gdb"], settings)
                if code == 0 or not re.search(message, output):
                    return "%s: should show the reason and fail, but the exit code is %d:\n%s" % (what, code, output)
                if sorted(os.listdir(tools)) != sorted(before):
                    return "%s: partial files are left: %s" % (what, set(os.listdir(tools)) ^ set(before))
                if deps and files_in(os.path.join(tools, "deps")) != sorted(os.path.normpath(n) for n in old):
                    return "%s: the tools downloaded before have changed: %s" % (
                        what, files_in(os.path.join(tools, "deps")))
        if not WINDOWS:
            # 取得済みなら、コマンドがなくても成功する
            platform = "macos-arm64" if sys.platform == "darwin" else "linux-x86_64"
            with open(os.path.join(tools, "tools.txt"), encoding="utf-8") as f:
                rows = [line for line in f if line.startswith(platform + " ") and "gdb" in line.split()[1].split(",")]
            for name, text in (("tools", "gdb\n"), ("packages", "".join(rows))):
                with open(os.path.join(tools, "deps", name), "w") as f:
                    f.write(text)
            code, output = run(tools, "fetch-tools", ["gdb"], without(env, work, "curl", "tar"))
            if code != 0 or output:
                return "already downloaded, without curl and tar: the exit code is %d:\n%s" % (code, output)
        return None
    finally:
        server.close()


def check_rom(source, work, env, rom_dir):
    """ROM と CP/M のシステムトラックの取得。rom_dir は、本物を取得済みのフォルダ"""
    real = {}
    for name in (ROM, SYSTRACK):
        with open(os.path.join(rom_dir, "rc2014pro", name), "rb") as f:
            real[name] = f.read()
    # 公式の CF イメージの代わりに、先頭のシステムトラックだけが同じもの
    image = io.BytesIO()
    with zipfile.ZipFile(image, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("test.img", real[SYSTRACK] + b"\xe5" * 100000)
    image = image.getvalue()

    server = Server()
    try:
        tools = copy_core(source, os.path.join(work, "core"), server.url)
        for name in ("fetch-rc2014.sh", "fetch-rc2014.ps1"):
            path = os.path.join(tools, name)
            with open(path, encoding="utf-8", newline="") as f:
                text, n = re.subn(r"(?i)(img_?zip_?sha1 ?= ?'?)[0-9a-f]{40}",
                                  lambda m: m.group(1) + hashlib.sha1(image).hexdigest(), f.read())
            if n != 1:
                return "no line with the SHA1 of the CF image: %s" % path
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(text)
        dest, tmp = os.path.join(work, "roms"), os.path.join(work, "tmp")
        os.makedirs(tmp)
        env = dict(env, TMPDIR=tmp, TEMP=tmp, TMP=tmp)
        if sys.platform == "darwin":
            # macOS の mktemp は、TMPDIR を使わない
            programs = os.path.join(work, "bin")
            os.mkdir(programs)
            with open(os.path.join(programs, "mktemp"), "w") as f:
                f.write('#!/bin/sh\nexec /usr/bin/mktemp "$@" "$TMPDIR/tmp.XXXXXX"\n')
            os.chmod(f.name, 0o755)
            env["PATH"] = programs + os.pathsep + env["PATH"]

        def fetch(want, settings=env):
            code, output = run(tools, "fetch-rc2014", [dest], settings)
            found = files_in(dest)
            if found != sorted(os.path.join("rc2014pro", name) for name in want):
                return code, output, "wrong files: %s\n%s" % (found, output)
            for name in want:
                with open(os.path.join(dest, "rc2014pro", name), "rb") as f:
                    if f.read() != real[name]:
                        return code, output, "wrong contents: %s\n%s" % (name, output)
            if os.listdir(tmp):
                return code, output, "partial files are left: %s" % os.listdir(tmp)
            return code, output, None

        zip_name = "CPM%20Inc%20Transient%20Apps%20SIO2.img.zip"
        for files, want in (({}, []), ({"24886009.BIN": real[ROM]}, [ROM])):
            server.files = files
            for server.mode, (_, message) in MESSAGES.items():
                code, output, error = fetch(want)
                if error:
                    return "%s: %s" % (server.mode, error)
                if code == 0 or not re.search(message, output):
                    return "%s: should show the reason and fail, but the exit code is %d:\n%s" % (server.mode, code, output)
            # サーバーには、すべてのファイルがある
            server.files = {"24886009.BIN": real[ROM], zip_name: image}
            for names in () if WINDOWS else (("unzip",), ("curl",), ("curl", "unzip")):
                code, output, error = fetch(want, without(env, work, *names))
                if error:
                    return "without %s: %s" % (" ".join(names), error)
                if code == 0 or not re.search(not_found(*names), output):
                    return "without %s: should show the reason and fail, but the exit code is %d:\n%s" % (
                        " ".join(names), code, output)
        # 残りの 1 つだけを取得する。サーバーが混んでいれば、やり直す
        server.busy, server.requests = 1, []
        code, output, error = fetch([ROM, SYSTRACK])
        if error or code != 0 or server.requests != [zip_name] * 2:
            return "retry: %s (exit code %d, requests %s)\n%s" % (error, code, server.requests, output)
        # 取得済みなら、何も要求しない。コマンドがなくても成功する
        server.requests = []
        code, output, error = fetch([ROM, SYSTRACK], env if WINDOWS else without(env, work, "curl", "unzip"))
        if error or code != 0 or server.requests:
            return "already downloaded: %s (exit code %d, requests %s)\n%s" % (error, code, server.requests, output)
        if not WINDOWS:
            # ROM だけを取得するときは、unzip がなくても成功する
            os.remove(os.path.join(dest, "rc2014pro", ROM))
            code, output, error = fetch([ROM, SYSTRACK], without(env, work, "unzip"))
            if error or code != 0:
                return "only the ROM, without unzip: %s (exit code %d)\n%s" % (error, code, output)
        return None
    finally:
        server.close()

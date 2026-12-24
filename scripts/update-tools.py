#!/usr/bin/env python3
"""Core が使うツールの一覧 z80/tools/tools.txt を、配布元の今の版で作り直す。

使い方：
  scripts/update-tools.py [--version <版>]

  --version  一覧の版（既定は今日の日付。例：2026.12.25）。Boards Manager では、ツールの版になる。
             公開した一覧を変えるときは、必ず新しい版にする

配布元（どの OS でも、fetch-tools.sh / fetch-tools.ps1 が一覧のとおりにダウンロードする）：
  - Windows：MSYS2 のパッケージ（SDCC、GDB、Python 3）と、MAME の公式の配布物。
    展開に使う 7-Zip も、公式の配布物を使う
  - macOS・Linux：Homebrew のパッケージ（bottle）

必要なもの：curl、zstd

一覧の 1 行：<プラットフォーム> <使うツール（, 区切り）> <パッケージ>/<版> <SHA256> <URL>
"""

import argparse
import concurrent.futures
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "z80", "tools", "tools.txt")

TOOLS = ("sdcc", "mame", "gdb", "python")

# ---------------------------------------------------------------------------
# Homebrew

HOMEBREW_FORMULA = "https://raw.githubusercontent.com/Homebrew/homebrew-core/HEAD/Formula/%s/%s.rb"
HOMEBREW_IMAGE = "https://ghcr.io/v2/homebrew/core/%s"

# プラットフォーム → bottle の種類（対応する最も古い OS のもの。新しい OS でも動く）
HOMEBREW = {
    "macos-arm64": "arm64_sequoia",
    "linux-x86_64": "x86_64_linux",
}

# binutils：IDE のデバッグ画面が、グローバル変数の一覧を objdump と nm で調べる
HOMEBREW_TOOLS = {
    "sdcc": ["sdcc"],
    "mame": ["mame"],
    "gdb": ["gdb", "binutils"],
    "python": ["python@3.15"],
}

# 使わないので入れないもの（これらだけが使うパッケージも入らない）
HOMEBREW_EXCLUDE = {
    # SDCC の PIC 用のアセンブラと、GDB の OpenSSL の証明書
    "gputils", "ca-certificates",
    # 描画のドライバー（libGL など）は、画面に合ったものが要るので OS のものを使う
    "mesa", "mesa-glu",
    # SDL と Qt のうち、MAME では使わない機能
    "systemd", "gtk+3", "at-spi2-core", "cairo", "pango", "gdk-pixbuf", "libdecor",
    "gsettings-desktop-schemas", "hicolor-icon-theme", "util-linux", "cups", "krb5", "libdrm",
    # キーボードの配列。画面と同じく OS のものを使う
    "xkeyboard-config",
    # パッケージを作るときだけに使うもの
    "pkgconf", "gperf", "m4", "libtool", "xorgproto", "wayland-protocols", "python", "perl",
}

# ---------------------------------------------------------------------------
# MSYS2

MSYS2 = "https://repo.msys2.org/mingw/ucrt64/"
MSYS2_PREFIX = "mingw-w64-ucrt-x86_64-"

# gdb-multiarch は、Python のスクリプトなどを gdb のパッケージのものと共有する
MSYS2_TOOLS = {
    "sdcc": ["sdcc"],
    "gdb": ["gdb-multiarch", "gdb", "binutils"],
    "python": ["python"],
}

MSYS2_EXCLUDE = {
    "gputils", "ca-certificates", "openssl", "p11-kit", "libtasn1",
    # Python の、使わないモジュール（GUI、データベースなど）が使うもの
    "tcl", "tk", "sqlite3", "tzdata", "wineditline",
}

# ---------------------------------------------------------------------------
# そのほか（プラットフォーム, 使うツール, パッケージ/版, URL）

MAME_VERSION = "0.289"
SEVEN_ZIP_VERSION = "26.06"
SEVEN_ZIP = "https://github.com/ip7z/7zip/releases/download/%s/" % SEVEN_ZIP_VERSION
OTHERS = [
    ("windows-x86_64", "7zip", "7zr/" + SEVEN_ZIP_VERSION, SEVEN_ZIP + "7zr.exe"),
    ("windows-x86_64", "7zip", "7zip/" + SEVEN_ZIP_VERSION,
     SEVEN_ZIP + "7z%s-x64.exe" % SEVEN_ZIP_VERSION.replace(".", "")),
    ("windows-x86_64", "mame", "mame/" + MAME_VERSION,
     "https://github.com/mamedev/mame/releases/download/mame{0}/mame{0}b_x64.exe".format(
         MAME_VERSION.replace(".", ""))),
]


def download(url, *headers, output=None):
    command = ["curl", "-fsSL", "--retry", "3"]
    for h in headers:
        command += ["-H", h]
    if output:
        command += ["-o", output]
    return subprocess.run(command + [url], stdout=subprocess.PIPE, check=True).stdout


def closure(roots, exclude, dependencies):
    """roots と、それが使うものの名前（exclude のものは、たどらない）"""
    found, todo = set(), list(roots)
    while todo:
        name = todo.pop()
        if name in found or name in exclude:
            continue
        found.add(name)
        todo += dependencies(name)
    return found


def users(wanted):
    """{ツール: 名前の集合} を {名前: "ツール,ツール"} にする"""
    names = sorted(set().union(*wanted.values()))
    return {n: ",".join(t for t in TOOLS if n in wanted.get(t, ())) for n in names}


class Homebrew:
    def __init__(self):
        self.formulae = {}

    def formula(self, name):
        if name not in self.formulae:
            folder = "lib" if name.startswith("lib") else name[0]
            self.formulae[name] = download(HOMEBREW_FORMULA % (folder, name)).decode()
        return self.formulae[name]

    def dependencies(self, name, platform):
        """実行に必要なパッケージ（formula の depends_on と uses_from_macos）"""
        other = "on_linux" if platform.startswith("macos") else "on_macos"
        found, blocks = [], []
        for line in self.formula(name).splitlines():
            indent = len(line) - len(line.lstrip())
            if blocks and line.strip() == "end" and indent == blocks[-1][0]:
                blocks.pop()
                continue
            m = re.match(r"\s*(on_\w+|resource|head|test|patch)\b.*\bdo\b", line)
            if m:
                blocks.append((indent, m.group(1)))
                continue
            skip = {other, "resource", "head", "test", "on_intel" if "arm" in platform else "on_arm"}
            if any(b in skip for _, b in blocks):
                continue
            m = re.match(r'\s*(depends_on|uses_from_macos) "([^"]+)"(.*)', line)
            if not m or re.match(r"\s*=>\s*\[?:(build|test)\b(?!.*:(?!build|test)\w)", m.group(3)):
                continue
            if m.group(1) == "uses_from_macos" and platform.startswith("macos"):
                continue
            found.append(m.group(2))
        return found

    def bottle(self, name, tag):
        """(版, SHA256, URL)"""
        image = HOMEBREW_IMAGE % name.replace("@", "/").replace("+", "x")
        manifest = re.search(r'manifest_sha256 "(\w+)"', self.formula(name)).group(1)
        index = json.loads(download(image + "/manifests/sha256:" + manifest,
                                    "Authorization: Bearer QQ==",
                                    "Accept: application/vnd.oci.image.index.v1+json"))
        for m in index["manifests"]:
            a = m["annotations"]
            found = re.fullmatch(r"(.+?)\.(%s|all)(\.\d+)?" % tag,
                                 a["org.opencontainers.image.ref.name"])
            if found:
                sha256 = a["sh.brew.bottle.digest"]
                return found.group(1), sha256, "%s/blobs/sha256:%s" % (image, sha256)
        raise SystemExit("error: %s の bottle（%s）がありません" % (name, tag))

    def rows(self, platform):
        wanted = {t: closure(roots, HOMEBREW_EXCLUDE, lambda n: self.dependencies(n, platform))
                  for t, roots in HOMEBREW_TOOLS.items()}
        used = users(wanted)
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            bottles = pool.map(lambda n: self.bottle(n, HOMEBREW[platform]), used)
            for name, (version, sha256, url) in zip(used, bottles):
                yield platform, used[name], "%s/%s" % (name, version), sha256, url


def msys2_rows():
    packages = {}
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "db")
        download(MSYS2 + "ucrt64.db", output=db + ".zst")
        subprocess.run(["zstd", "-q", "-d", db + ".zst", "-o", db], check=True)
        with tarfile.open(db) as tar:
            for info in tar:
                if not info.name.endswith("/desc"):
                    continue
                text = tar.extractfile(info).read().decode()
                fields = {k: v.split("\n") for k, v in
                          re.findall(r"%(\w+)%\n(.*?)(?=\n\n|\n*\Z)", text, re.S)}
                packages[fields["NAME"][0]] = fields
    providers = {}
    for name, fields in packages.items():
        for p in fields.get("PROVIDES", []):
            providers.setdefault(re.split("[<>=]", p)[0], name)

    def dependencies(name):
        for d in packages[MSYS2_PREFIX + name].get("DEPENDS", []):
            d = re.split("[<>=]", d)[0]
            yield (d if d in packages else providers[d])[len(MSYS2_PREFIX):]

    used = users({t: closure(roots, MSYS2_EXCLUDE, dependencies) for t, roots in MSYS2_TOOLS.items()})
    for name, tools in used.items():
        fields = packages[MSYS2_PREFIX + name]
        yield ("windows-x86_64", tools, "%s/%s" % (name, fields["VERSION"][0]),
               fields["SHA256SUM"][0], MSYS2 + fields["FILENAME"][0])


def other_rows():
    for platform, tools, package, url in OTHERS:
        yield platform, tools, package, hashlib.sha256(download(url)).hexdigest(), url


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", default=datetime.date.today().strftime("%Y.%-m.%-d"))
    args = parser.parse_args()
    homebrew = Homebrew()
    rows = [r for p in HOMEBREW for r in homebrew.rows(p)] + list(other_rows()) + list(msys2_rows())
    with open(OUT, "w", encoding="ascii", newline="\n") as f:
        f.write("# Tools downloaded by fetch-tools.sh / fetch-tools.ps1.\n"
                "# Generated by scripts/update-tools.py. Do not edit.\n"
                "# <platform> <used by> <package>/<version> <SHA256> <URL>\n"
                "version %s\n" % args.version)
        for row in rows:
            f.write(" ".join(row) + "\n")
    print("%s: %d" % (os.path.relpath(OUT, ROOT), len(rows)))
    return 0


if __name__ == "__main__":
    sys.exit(main())

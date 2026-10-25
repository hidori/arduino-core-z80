#!/usr/bin/env python3
"""Boards Manager で配布する Core のアーカイブと、パッケージインデックスを作る。

使い方：
  scripts/build-package.py --tools <ディレクトリ> --out <ディレクトリ> [--base-index <ファイル>]

  --tools       ツールのアーカイブを置いたディレクトリ
                （<リリース>-<プラットフォーム>.tar.gz / .zip。scripts/build-sdcc.sh などで作ったものを
                .github/workflows/ がまとめる）
  --out         出力先。次のものを作る
                  z80core-<版>.tar.bz2             Core（ルートは z80core-<版>/）
                  python3-<版>-linux.tar.gz        Linux 用の空の Python 3（下を参照）
                  package_z80core_index.json       パッケージインデックス
  --base-index  公開済みのインデックス。ここにある Core とツールの版は、そのまま残す

Core の版は z80/platform.txt の version。Core に入れるのは、git で管理しているファイルだけ
（取得した ROM や GDB、platform.local.txt は入らない）。

リポジトリの platform.txt は、ツールを PATH や Core の tools/ から探す。配布する Core では、
一緒にインストールされるツール（{runtime.tools.<名前>.path}）を使うように書き換える。

Python 3 は、Windows と macOS では python-build-standalone の配布物をそのまま使う。Linux では OS の
Python 3 を使うが、Arduino CLI は、依存するツールにその OS 用のアーカイブがないとインストールを
やめるため、説明だけを入れたアーカイブを使う。
"""

import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPOSITORY = "https://github.com/hidori/arduino-core-z80"
DOWNLOAD = REPOSITORY + "/releases/download"
PACKAGER = "Z80Core"
INDEX = "package_z80core_index.json"

# プラットフォーム（アーカイブの名前に使う） → Arduino CLI のホストの名前
HOSTS = {
    "linux-x86_64": "x86_64-linux-gnu",
    "windows-x86_64": "x86_64-mingw32",
    "macos-arm64": "arm64-apple-darwin",
}

# scripts/build-*.sh で作るツール（名前、リリースの名前を書いているスクリプト）
TOOLS = [
    ("sdcc", "build-sdcc.sh"),
    ("mame-rc2014", "build-mame.sh"),
    ("z80-gdb", "build-gdb.sh"),
]

# python-build-standalone（https://github.com/astral-sh/python-build-standalone）の配布物
PYTHON_VERSION = "3.13.18"
PYTHON_RELEASE = "20261215"
PYTHON = {
    # プラットフォーム → (python-build-standalone の名前, 大きさ, SHA256)
    "windows-x86_64": ("x86_64-pc-windows-msvc", 22419587,
                       "8eeb270d51cc9cd544cb6c314719f170b251859b61016ec7915494d016ef5932"),
    "macos-arm64": ("aarch64-apple-darwin", 22986874,
                    "d48c41b0e03bb060c3a87e18b00e4b1947671fb0286fa6c9066e1637f40c82c8"),
}

# platform.txt の書き換え（元の行 → 配布する Core の行）。元の行がちょうど 1 つないときはエラーにする
PLATFORM_TXT = [
    ("compiler.path=",
     ["compiler.path={runtime.tools.sdcc.path}/bin/"]),
    ("tools.mame.default_mame=",
     ["tools.mame.default_mame={runtime.tools.mame-rc2014.path}/mame",
      "tools.mame.default_mame.windows={runtime.tools.mame-rc2014.path}/mame.exe"]),
    ("tools.mame.default_python=",
     ["tools.mame.default_python=",
      "tools.mame.default_python.windows={runtime.tools.python3.path}/python.exe",
      "tools.mame.default_python.macosx={runtime.tools.python3.path}/bin/python3"]),
    ("debug.toolchain.path={runtime.platform.path}/tools/gdb/bin/",
     ["debug.toolchain.path={runtime.tools.z80-gdb.path}/bin/"]),
]


def read(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.read()


def git(*args):
    return subprocess.run(["git", "-C", ROOT] + list(args), stdout=subprocess.PIPE,
                          check=True).stdout


def find_one(pattern, text, what):
    found = re.findall(pattern, text, re.MULTILINE)
    if len(found) != 1:
        raise SystemExit("error: %s が %d 個見つかりました" % (what, len(found)))
    return found[0]


def release_of(script):
    return find_one(r"^RELEASE=(\S+)$", read("scripts", script), script + " の RELEASE")


def file_entry(path, url):
    """インデックスの、ダウンロードするファイルの項目"""
    with open(path, "rb") as f:
        data = f.read()
    return {
        "url": url,
        "archiveFileName": os.path.basename(path),
        "checksum": "SHA-256:" + hashlib.sha256(data).hexdigest(),
        "size": str(len(data)),
    }


def distribution_platform_txt(text):
    lines = text.split("\n")
    for old, new in PLATFORM_TXT:
        if lines.count(old) != 1:
            raise SystemExit("error: platform.txt に「%s」の行がちょうど 1 つありません" % old)
        i = lines.index(old)
        lines[i:i + 1] = new
    return "\n".join(lines)


def add_file(tar, name, data, mtime, mode=0o644):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mtime = mtime
    info.mode = mode
    tar.addfile(info, io.BytesIO(data))


def build_core(version, out):
    """git で管理している z80/ のファイルと LICENSE から、Core のアーカイブを作る"""
    mtime = int(git("log", "-1", "--format=%ct"))
    root = "z80core-" + version
    path = os.path.join(out, root + ".tar.bz2")
    with tarfile.open(path, "w:bz2") as tar:
        for entry in git("ls-files", "-s", "-z", "LICENSE", "z80").decode().split("\0"):
            if not entry:
                continue
            attributes, name = entry.split("\t", 1)
            with open(os.path.join(ROOT, name), "rb") as f:
                data = f.read()
            if name == "z80/platform.txt":
                data = distribution_platform_txt(data.decode("utf-8")).encode("utf-8")
            mode = 0o755 if attributes.startswith("100755") else 0o644
            add_file(tar, "%s/%s" % (root, re.sub("^z80/", "", name)), data, mtime, mode)
    return path


def build_python_for_linux(out):
    path = os.path.join(out, "python3-%s-%s-linux.tar.gz" % (PYTHON_VERSION, PYTHON_RELEASE))
    text = ("Arduino Core for Z80 PCs uses the Python 3 of the operating system on Linux.\n"
            "This archive is empty because Arduino CLI requires an archive for every\n"
            "operating system. (On Windows and macOS, Python 3 is installed here.)\n")
    with tarfile.open(path, "w:gz") as tar:
        add_file(tar, "python3/README.txt", text.encode(), 0)
    return path


def tool_entry(name, release, tools):
    systems = []
    for platform, host in HOSTS.items():
        suffix = ".zip" if platform.startswith("windows") else ".tar.gz"
        file = "%s-%s%s" % (release, platform, suffix)
        systems.append(dict(host=host, **file_entry(os.path.join(tools, file),
                                                    "%s/%s/%s" % (DOWNLOAD, release, file))))
    return {"name": name, "version": release[len(name) + 1:], "systems": systems}


def python_entry(core_tag, out):
    systems = []
    path = build_python_for_linux(out)
    systems.append(dict(host=HOSTS["linux-x86_64"], **file_entry(
        path, "%s/%s/%s" % (DOWNLOAD, core_tag, os.path.basename(path)))))
    for platform, (triple, size, sha256) in PYTHON.items():
        file = "cpython-%s+%s-%s-install_only_stripped.tar.gz" % (
            PYTHON_VERSION, PYTHON_RELEASE, triple)
        systems.append({
            "host": HOSTS[platform],
            "url": "https://github.com/astral-sh/python-build-standalone/releases/download/%s/%s"
                   % (PYTHON_RELEASE, file.replace("+", "%2B")),
            "archiveFileName": file,
            "checksum": "SHA-256:" + sha256,
            "size": str(size),
        })
    return {"name": "python3", "version": "%s-%s" % (PYTHON_VERSION, PYTHON_RELEASE),
            "systems": systems}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tools", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--base-index")
    args = parser.parse_args()
    os.makedirs(args.out, exist_ok=True)

    platform_txt = read("z80", "platform.txt")
    version = find_one(r"^version=(\S+)$", platform_txt, "platform.txt の version")
    core_tag = "z80core-" + version

    # リポジトリの Core が取得する GDB も、同じリリースにする
    gdb_release = release_of("build-gdb.sh")
    for script, pattern in (("fetch-gdb.sh", r"^release=(\S+)$"),
                            ("fetch-gdb.ps1", r"^\$release = '(\S+)'\s*$")):
        found = find_one(pattern, read("z80", "tools", script), script + " の release")
        if found != gdb_release:
            raise SystemExit("error: %s の release（%s）が build-gdb.sh（%s）と違います"
                             % (script, found, gdb_release))

    tools = [tool_entry(name, release_of(script), args.tools) for name, script in TOOLS]
    tools.append(python_entry(core_tag, args.out))
    core = build_core(version, args.out)
    platform = {
        "name": find_one(r"^name=(.+)$", platform_txt, "platform.txt の name"),
        "architecture": "z80",
        "version": version,
        "category": "Contributed",
        "help": {"online": REPOSITORY},
    }
    platform.update(file_entry(core, "%s/%s/%s" % (DOWNLOAD, core_tag, os.path.basename(core))))
    platform["boards"] = [
        {"name": n} for n in re.findall(r"^\w+\.name=(.+)$", read("z80", "boards.txt"), re.MULTILINE)]
    platform["toolsDependencies"] = [
        {"packager": PACKAGER, "name": t["name"], "version": t["version"]} for t in tools]

    package = {
        "name": PACKAGER,
        "maintainer": "Arduino Core for Z80 PCs",
        "websiteURL": REPOSITORY,
        "email": "",
        "help": {"online": REPOSITORY + "/issues"},
        "platforms": [],
        "tools": [],
    }
    if args.base_index:
        with open(args.base_index, encoding="utf-8") as f:
            base = json.load(f)["packages"][0]
        package["platforms"] = base["platforms"]
        package["tools"] = base["tools"]
    if version not in [p["version"] for p in package["platforms"]]:
        package["platforms"].append(platform)
    published = [(t["name"], t["version"]) for t in package["tools"]]
    package["tools"] += [t for t in tools if (t["name"], t["version"]) not in published]

    with open(os.path.join(args.out, INDEX), "w", encoding="utf-8") as f:
        json.dump({"packages": [package]}, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("built: %s, %s" % (os.path.basename(core), INDEX))
    return 0


if __name__ == "__main__":
    sys.exit(main())

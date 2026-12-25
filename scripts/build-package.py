#!/usr/bin/env python3
"""Boards Manager で配布する Core のアーカイブと、パッケージインデックスを作る。

使い方：
  scripts/build-package.py --out <ディレクトリ> [--base-index <ファイル>]

  --out         出力先。次のものを作る
                  z80core-<版>.tar.bz2         Core（ルートは z80core-<版>/）
                  z80-tools-<版>.tar.bz2       ツールをダウンロードするスクリプトと一覧（下を参照）
                  package_z80core_index.json   パッケージインデックス
  --base-index  公開済みのインデックス。ここにある Core とツールの版は、そのまま残す。ただし、
                Core の版がすでにあるとき（公開せず、テストだけをするとき）は、その版の Core と
                ツールを、手元の内容にする

Core の版は z80/platform.txt の version。Core に入れるのは、git で管理しているファイルだけ
（取得した ROM やツール、platform.local.txt は入らない）。

SDCC・MAME・GDB・Python 3 は、利用者の PC が、それぞれの配布元からダウンロードする。そのための
z80-tools を、Core が依存するツールとして一緒にインストールする。入っているのは、z80/tools/ の一覧
（tools.txt）とスクリプトだけで、ツールの実行ファイルは入っていない。インストールの後に IDE / CLI が
post_install.sh / .bat を実行し、それがツールを z80-tools の deps/ に置く。Core だけを更新しても、
z80-tools の版が同じなら、ツールはダウンロードし直さない。

リポジトリの platform.txt は、ツールを PATH や Core の tools/ から探す。配布する Core では、
z80-tools の deps/（{runtime.tools.z80-tools.path}/deps）を使うように書き換える。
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

# 対応する OS（Arduino CLI のホストの名前）
HOSTS = ["x86_64-linux-gnu", "x86_64-mingw32", "arm64-apple-darwin"]

TOOLS = "z80-tools"
# z80-tools に入れるファイル（z80/tools/ のもの）
TOOLS_FILES = ["tools.txt", "fetch-tools.sh", "fetch-tools.ps1", "fetch-tools.bat",
               "post_install.sh", "post_install.bat"]

# 公開をやめた版。公開済みのインデックスにあっても、載せない
WITHDRAWN = ["0.0.1", "0.0.2"]

# platform.txt の書き換え（元の行 → 配布する Core の行）。元の行がちょうど 1 つないときはエラーにする
DEPS_BIN = "{runtime.tools.%s.path}/deps/bin/" % TOOLS
PLATFORM_TXT = [
    ("compiler.path=",
     ["compiler.path=" + DEPS_BIN]),
    ("tools.mame.default_mame=",
     ["tools.mame.default_mame=" + DEPS_BIN + "mame",
      "tools.mame.default_mame.windows=" + DEPS_BIN + "mame.exe"]),
    ("tools.mame.default_python=",
     ["tools.mame.default_python=" + DEPS_BIN + "python3",
      "tools.mame.default_python.windows=" + DEPS_BIN + "python3.exe"]),
    ("debug.toolchain.path={runtime.platform.path}/tools/deps/bin/",
     ["debug.toolchain.path=" + DEPS_BIN]),
]

# tools/gdb.sh の書き換え。z80-tools は packages/<PACKAGER>/tools/、Core は packages/<PACKAGER>/hardware/z80/<版>/ に入る
GDB_SH = ('bin=$(dirname "$0")/deps/bin', 'bin=$(dirname "$0")/../../../../tools/%s/%s/deps/bin')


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


def rewrite_lines(name, text, rewrites):
    lines = text.split("\n")
    for old, new in rewrites:
        if lines.count(old) != 1:
            raise SystemExit("error: %s に「%s」の行がちょうど 1 つありません" % (name, old))
        i = lines.index(old)
        lines[i:i + 1] = new
    return "\n".join(lines)


def add_file(tar, name, data, mtime, mode=0o644):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mtime = mtime
    info.mode = mode
    tar.addfile(info, io.BytesIO(data))


def build_core(version, tools_version, out):
    """git で管理している z80/ のファイルと LICENSE から、Core のアーカイブを作る"""
    rewrites = {"z80/platform.txt": PLATFORM_TXT,
                "z80/tools/gdb.sh": [(GDB_SH[0], [GDB_SH[1] % (TOOLS, tools_version)])]}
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
            if name in rewrites:
                data = rewrite_lines(name, data.decode("utf-8"), rewrites.pop(name)).encode("utf-8")
            mode = 0o755 if attributes.startswith("100755") else 0o644
            add_file(tar, "%s/%s" % (root, re.sub("^z80/", "", name)), data, mtime, mode)
    if rewrites:
        raise SystemExit("error: 書き換えるファイルがありません：%s" % ", ".join(rewrites))
    return path


def build_tools(out):
    """z80-tools のアーカイブを作り、インデックスの項目（URL を除く）を返す"""
    version = find_one(r"^version (\S+)$", read("z80", "tools", "tools.txt"), "tools.txt の version")
    root = "%s-%s" % (TOOLS, version)
    path = os.path.join(out, root + ".tar.bz2")
    with tarfile.open(path, "w:bz2") as tar:
        for name in TOOLS_FILES:
            with open(os.path.join(ROOT, "z80", "tools", name), "rb") as f:
                data = f.read()
            # 時刻を決めておき、中身が同じなら同じアーカイブになるようにする
            add_file(tar, "%s/%s" % (root, name), data, 0, 0o755 if name.endswith(".sh") else 0o644)
    return version, path


def tools_entry(version, path, core_tag):
    # 中身はどの OS でも同じ（スクリプトが OS を見分ける）
    entry = file_entry(path, "%s/%s/%s" % (DOWNLOAD, core_tag, os.path.basename(path)))
    return {"name": TOOLS, "version": version,
            "systems": [dict(host=host, **entry) for host in HOSTS]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--base-index")
    args = parser.parse_args()
    os.makedirs(args.out, exist_ok=True)

    platform_txt = read("z80", "platform.txt")
    version = find_one(r"^version=(\S+)$", platform_txt, "platform.txt の version")
    core_tag = "z80core-" + version

    tools = tools_entry(*build_tools(args.out), core_tag)
    core = build_core(version, tools["version"], args.out)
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
        {"packager": PACKAGER, "name": TOOLS, "version": tools["version"]}]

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
        package["platforms"] = [p for p in base["platforms"] if p["version"] not in WITHDRAWN]
        package["tools"] = base["tools"]
    if version in [p["version"] for p in package["platforms"]]:
        # 公開しないので、手元の内容をテストできるようにする
        package["platforms"] = [p for p in package["platforms"] if p["version"] != version]
        package["tools"] = [t for t in package["tools"]
                            if (t["name"], t["version"]) != (TOOLS, tools["version"])]
    package["platforms"].append(platform)
    published = [t for t in package["tools"] if (t["name"], t["version"]) == (TOOLS, tools["version"])]
    if not published:
        package["tools"].append(tools)
    elif published[0]["systems"][0]["checksum"] != tools["systems"][0]["checksum"]:
        raise SystemExit("error: z80-tools %s は公開済みで、中身が違います。tools.txt の version を上げてください"
                         % tools["version"])
    # どの版の Core も使わないツールは載せない
    used = [(d["name"], d["version"]) for p in package["platforms"] for d in p["toolsDependencies"]]
    package["tools"] = [t for t in package["tools"] if (t["name"], t["version"]) in used]

    with open(os.path.join(args.out, INDEX), "w", encoding="utf-8") as f:
        json.dump({"packages": [package]}, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("built: %s, %s %s, %s" % (os.path.basename(core), TOOLS, tools["version"], INDEX))
    return 0


if __name__ == "__main__":
    sys.exit(main())

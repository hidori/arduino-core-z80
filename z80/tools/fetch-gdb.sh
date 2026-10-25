#!/bin/sh
# Z80 用の GDB（z80-unknown-elf-gdb）を取得し、Core の tools/gdb に置く。
#
# IDE の「デバッグを開始」は、Core の tools/gdb/bin/z80-unknown-elf-gdb を使う（platform.txt）。
# GDB は GPL-3.0。このリポジトリの GitHub Releases に、scripts/build-gdb.sh でビルドした
# 実行ファイルと、そのソースを置いている（.github/workflows/package.yml で作る）。
# リリースの SHA256SUMS で、取得したファイルを確かめる。
#
# 使い方：
#   fetch-gdb.sh [<tools ディレクトリ>]
#
# 既定の <tools ディレクトリ> は、このスクリプトのある場所（Core の tools。<tools>/gdb に置く。
# リポジトリでは .gitignore 済み）。ビルドのとき（sdcc.sh elf）に
# GDB がなければ、このスクリプトを呼ぶ。
# 取得できるのは Linux（x86_64）と macOS（arm64）用。ほかの環境では、リポジトリの
# scripts/build-gdb.sh native でビルドする。

set -eu

tools=${1:-$(cd "$(dirname "$0")" && pwd)}

release=z80-gdb-18.1-2
base=https://github.com/hidori/arduino-core-z80/releases/download/$release

case "$(uname -s)-$(uname -m)" in
Linux-x86_64)
	asset=$release-linux-x86_64.tar.gz
	;;
Darwin-arm64)
	asset=$release-macos-arm64.tar.gz
	;;
*)
	echo "error: この環境用の GDB は配布していません: $(uname -s) $(uname -m)" >&2
	echo "       リポジトリの scripts/build-gdb.sh native \"$tools/gdb\" でビルドしてください。" >&2
	exit 1
	;;
esac

dest=$tools/gdb
# 取得済みの印に加えて、この OS 用の GDB があることを確かめる（別の OS 用の GDB が
# コピーされて残っていることがあるため）
if [ -f "$dest/release" ] && [ "$(cat "$dest/release")" = "$release" ] &&
	[ -f "$dest/bin/z80-unknown-elf-gdb" ]; then
	echo "GDB は取得済み: $dest"
	exit 0
fi

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

echo "download: $base/$asset"
curl -fsSL --retry 3 -o "$tmp/$asset" "$base/$asset"
curl -fsSL --retry 3 -o "$tmp/SHA256SUMS" "$base/SHA256SUMS"
sha256=$(awk -v f="$asset" '$2 == f { print $1 }' "$tmp/SHA256SUMS")
if command -v sha256sum >/dev/null 2>&1; then
	sum=$(sha256sum "$tmp/$asset" | cut -d' ' -f1)
else
	sum=$(shasum -a 256 "$tmp/$asset" | cut -d' ' -f1)
fi
[ -n "$sha256" ] && [ "$sum" = "$sha256" ] || {
	echo "error: SHA256 が SHA256SUMS と一致しません: $asset" >&2
	exit 1
}

# アーカイブの中は z80-gdb/ の 1 つのディレクトリ（Boards Manager のツールと同じ形）
tar -xzf "$tmp/$asset" -C "$tmp"
rm -rf "$dest"
mkdir -p "$tools"
mv "$tmp/z80-gdb" "$dest"
echo "$release" >"$dest/release"
echo "GDB を配置: $dest/bin/z80-unknown-elf-gdb"

#!/bin/sh
# RomWBW の公式リリースから RC2014 用 ROM を取得し、MAME の ROM ディレクトリに置く。
#
# RomWBW（https://github.com/wwarthen/RomWBW）は AGPL-3.0。
# ROM には CP/M 2.2 が含まれる。
#
# 使い方：
#   scripts/fetch-romwbw.sh <ROM ディレクトリ>
#
# <ROM ディレクトリ>/rc2014zedp/rcz80_std_3_0_1.rom を作る。
# ファイル名と SHA1 は MAME の rc2014 ドライバの定義に合わせる。

set -eu

[ $# -eq 1 ] || {
	echo "usage: $0 <ROM ディレクトリ>" >&2
	exit 1
}

version=3.0.1
url=https://github.com/wwarthen/RomWBW/releases/download/v$version/RomWBW-v$version-Package.zip
member=Binary/RCZ80_std.rom
sha1=5c642cb3113bc0a51562dc92c8b46bde414adb6c

dest_dir=$1/rc2014zedp
dest=$dest_dir/rcz80_std_3_0_1.rom

if [ -f "$dest" ] && echo "$sha1  $dest" | sha1sum -c --status; then
	echo "RomWBW ROM は取得済み: $dest"
	exit 0
fi

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

echo "download: $url"
curl -fsSL --retry 3 -o "$tmp/romwbw.zip" "$url"

# パッケージ内の位置（$member）が変わっても見つかるよう、ファイル名で探す。
unzip -q "$tmp/romwbw.zip" -d "$tmp/x"
rom=$(find "$tmp/x" -type f -name RCZ80_std.rom | head -n 1)
[ -n "$rom" ] || {
	echo "error: パッケージに RCZ80_std.rom がありません（想定：$member）" >&2
	exit 1
}

echo "$sha1  $rom" | sha1sum -c --status || {
	echo "error: RCZ80_std.rom の SHA1 が一致しません" >&2
	exit 1
}

mkdir -p "$dest_dir"
cp "$rom" "$dest"
echo "RomWBW ROM を配置: $dest"

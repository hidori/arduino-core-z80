#!/bin/sh
# RC2014 の公式リポジトリ（https://github.com/RC2014Z80/RC2014）から、
# MAME の rc2014pro（RC2014 Pro）で CP/M 2.2 を動かすためのファイルを取得する。
#
#   - ROM：ROMs/Factory/24886009.BIN（RC2014 Pro の工場出荷時の ROM）
#   - CP/M 2.2 のシステムトラック：CPM/SIO2/CPM Inc Transient Apps SIO2.img.zip の
#     CF イメージの先頭 1 トラック（16384 バイト。CP/M 2.2 と Grant Searle 氏の CBIOS）
#
# どちらもライセンスが明確でない（CBIOS は非商用に限る）ため、リポジトリには入れない。
#
# 使い方：
#   fetch-rc2014.sh [<ROM ディレクトリ>]
#   fetch-rc2014.sh --print-dir     （取得せず、<ROM ディレクトリ> を省いたときの場所を表示する）
#
# <ROM ディレクトリ> を省くと、環境変数 Z80CORE_ROM_DIR、なければ次の場所に取得する。
#   macOS：~/Library/Application Support/Z80Core/roms
#   Linux：~/.local/share/Z80Core/roms（環境変数 XDG_DATA_HOME があれば、その下の Z80Core/roms）
# Core のフォルダは、Boards Manager で更新すると削除されるため、Core の外に置く。
# run-cpm.sh と sdcc.sh は、ROM がないときにこのスクリプトを呼ぶ。
#
# <ROM ディレクトリ>/rc2014pro/24886009.bin と cpm22-systrack.bin を作る
# （ROM は MAME の既定のレイアウト。ファイル名と SHA1 は MAME の rc2014 ドライバの定義に合わせる）。
# 取得するファイルは、公式リポジトリのコミットを固定し、SHA1 で確かめる。
#
# 必要なもの：curl、unzip

set -eu

[ $# -le 1 ] || {
	echo "usage: $0 [<ROM directory> | --print-dir]" >&2
	exit 1
}

if [ "$(uname -s)" = Darwin ]; then
	default_dir="$HOME/Library/Application Support/Z80Core/roms"
else
	default_dir=${XDG_DATA_HOME:-$HOME/.local/share}/Z80Core/roms
fi
default_dir=${Z80CORE_ROM_DIR:-$default_dir}
if [ "${1:-}" = --print-dir ]; then
	echo "$default_dir"
	exit 0
fi

commit=6eea4589b1b88b1505a2f532d8e87abc9504bf35
base=https://raw.githubusercontent.com/RC2014Z80/RC2014/$commit
rom_url=$base/ROMs/Factory/24886009.BIN
rom_sha1=e9ac663cb85de4e3e041bce444712c00f46b6eb2
img_url="$base/CPM/SIO2/CPM%20Inc%20Transient%20Apps%20SIO2.img.zip"
img_zip_sha1=92802767275100cf7e5064112eee589f5ff76290
systrack_size=16384
systrack_sha1=cc3a05b39cf0abec6f390b06d3f5a41dcaf5f4a7

rom_dir=${1:-$default_dir}
dest_dir=$rom_dir/rc2014pro
rom=$dest_dir/24886009.bin
systrack=$dest_dir/cpm22-systrack.bin

# macOS 14 以前には sha1sum がないため、shasum を使う
sha1() {
	if command -v sha1sum >/dev/null 2>&1; then
		sha1sum <"$1" | cut -d' ' -f1
	else
		shasum -a 1 <"$1" | cut -d' ' -f1
	fi
}

download() {
	echo "download: $2"
	# サーバーが混んでいるときなどは、やり直す（1 分ほどまで）。途中の失敗は表示しない
	curl -fsSL --retry 6 -o "$1" "$2" 2>"$tmp/curl.log" || {
		tail -n 1 "$tmp/curl.log" >&2
		exit 1
	}
}

check() {
	[ -f "$2" ] && [ "$(sha1 "$2")" = "$1" ]
}

if check $rom_sha1 "$rom" && check $systrack_sha1 "$systrack"; then
	echo "The RC2014 ROM and the CP/M system track already exist: $dest_dir"
	exit 0
fi

# 足りないコマンドは、取得を始める前に知らせる。unzip は、システムトラックを取り出すときだけ使う
missing=
command -v curl >/dev/null 2>&1 || missing=" curl"
check $systrack_sha1 "$systrack" || command -v unzip >/dev/null 2>&1 || missing="$missing unzip"
[ -z "$missing" ] || {
	echo "error: command not found:$missing (install with the package manager of your OS, and try again; on Ubuntu and Debian: sudo apt update && sudo apt install$missing)" >&2
	exit 1
}

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$dest_dir"

if ! check $rom_sha1 "$rom"; then
	download "$tmp/rom.bin" "$rom_url"
	check $rom_sha1 "$tmp/rom.bin" || {
		echo "error: SHA1 mismatch: 24886009.BIN" >&2
		exit 1
	}
	cp "$tmp/rom.bin" "$rom"
	echo "ROM installed: $rom"
fi

if ! check $systrack_sha1 "$systrack"; then
	download "$tmp/img.zip" "$img_url"
	check $img_zip_sha1 "$tmp/img.zip" || {
		echo "error: SHA1 mismatch: CPM Inc Transient Apps SIO2.img.zip" >&2
		exit 1
	}
	# CF イメージ（約 124 MB）は展開せず、先頭のシステムトラックだけを取り出す。
	# head が先に終わると unzip は失敗するので、unzip の終了コードは使わず、中身を SHA1 で確かめる。
	{ unzip -p "$tmp/img.zip" || :; } | head -c $systrack_size >"$tmp/systrack.bin"
	check $systrack_sha1 "$tmp/systrack.bin" || {
		echo "error: SHA1 mismatch: CP/M system track" >&2
		exit 1
	}
	cp "$tmp/systrack.bin" "$systrack"
	echo "CP/M system track installed: $systrack"
fi

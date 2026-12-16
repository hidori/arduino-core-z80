#!/bin/sh
# .COM ファイルを MAME の RC2014 Zed Pro（RomWBW の CP/M 2.2）で実行する。
#
# .COM を入れた CF カードのイメージを作り、シリアル端末付きで MAME を起動する。
# 端末に "Boot Selection?" と表示されたら C を押すと CP/M が起動する。
# CF カードは C: ドライブになるので、C:<名前> で実行する。
#
# 使い方：
#   scripts/run-cpm.sh <.COM ファイル> [MAME のオプション...]
#
# 例（デバッガ付きで起動する）：
#   scripts/run-cpm.sh HelloWorld.ino.com -debug
#
# CP/M 上のファイル名は、.COM ファイル名の先頭 8 文字（拡張子を除く）を大文字にしたもの。
# 例：HelloWorld.ino.com → HELLOWOR.COM
#
# 環境変数：
#   MAME          MAME のコマンド（既定 mame、PATH になければ /usr/games/mame）
#   CHDMAN        chdman のコマンド（既定 chdman）
#   MAME_ROM_DIR  MAME の ROM ディレクトリ（既定 .tools/roms。make tools で用意する）

set -eu

[ $# -ge 1 ] || {
	echo "usage: $0 <.COM ファイル> [MAME のオプション...]" >&2
	exit 1
}
com=$1
shift
[ -f "$com" ] || {
	echo "error: ファイルがありません: $com" >&2
	exit 1
}

root=$(cd "$(dirname "$0")/.." && pwd)

if [ -z "${MAME:-}" ]; then
	if command -v mame >/dev/null 2>&1; then
		MAME=mame
	else
		MAME=/usr/games/mame
	fi
fi
CHDMAN=${CHDMAN:-chdman}
MAME_ROM_DIR=${MAME_ROM_DIR:-$root/.tools/roms}

# CP/M のファイル名（8.3 形式）
base=$(basename "$com")
name=$(echo "${base%%.*}" | cut -c1-8 | tr '[:lower:]' '[:upper:]')

work=$root/build/run-cpm
rm -rf "$work"
mkdir -p "$work"
cp "$root/scripts/diskdefs" "$work/diskdefs"
cp "$com" "$work/$name.COM"

# RomWBW のハードディスク・スライス 1 つ分（scripts/diskdefs の wbw_hd0）
(
	cd "$work"
	mkfs.cpm -f wbw_hd0 disk.img
	truncate -s 8519680 disk.img
	cpmcp -f wbw_hd0 disk.img "$name.COM" 0:
	"$CHDMAN" createhd -i disk.img -o disk.chd -c none >/dev/null
)

echo "CP/M 上のファイル：C:$name.COM"
exec "$MAME" rc2014zedp \
	-rompath "$MAME_ROM_DIR" \
	-bus:5 cf -hard "$work/disk.chd" \
	-bus:4:sio:rs232a terminal \
	-skip_gameinfo \
	"$@"

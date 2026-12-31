#!/bin/sh
# .COM ファイルを MAME の RC2014 Pro（RC2014 公式の CP/M 2.2）で実行する。
#
# .COM を入れた CF カードのイメージを作り、シリアル端末付きで MAME を起動する。
# MAME の自動入力（-autoboot_command）で、ROM のモニタのプロンプト（*）に CPM を入力して
# CP/M を起動し、CF カード（A: ドライブ）の .COM を実行する。
#
# Arduino IDE / CLI の「書き込み」（platform.txt の tools.mame）からも呼ばれる。
#
# 使い方：
#   run-cpm.sh [--mame=<コマンド>] [--rom-dir=<ROM フォルダ>] [--python=<コマンド>]
#              [--default-mame=<コマンド>] [--default-python=<コマンド>]
#              <.COM ファイル> [MAME のオプション...]
#
# --mame= 等は、値が空なら指定なしとして扱う（platform.txt の tools.mame.* から渡される）。
# --default-mame= と --default-python= は、Boards Manager で Core と一緒にインストールされたツール。
# --mame= / --python= と環境変数の指定がないときに使う。
#
# 例（デバッガ付きで起動する）：
#   run-cpm.sh HelloWorld.ino.com -debug
#
# CP/M 上のファイル名は、.COM ファイル名（拡張子を除く）から _ を除き、先頭 8 文字を大文字にしたもの。
# 例：HelloWorld.ino.com → HELLOWOR.COM
# 実行するときは、CCP の組み込みコマンド（DIR、TYPE など）と同じ名前でも動くよう、A: を付ける。
#
# 必要なツール：MAME、Python 3（ROM の取得には curl、unzip）
#
# 環境変数（Z80 Core 独自。オプションのほうが優先）：
#   Z80CORE_MAME     MAME のコマンド（既定は --default-mame=、なければ PATH の mame、
#                    なければ /usr/games/mame）
#   Z80CORE_ROM_DIR  MAME の ROM フォルダ（既定は fetch-rc2014.sh を参照。
#                    rc2014pro/ に ROM と CP/M のシステムトラックを置く。
#                    なければ fetch-rc2014.sh で取得する）
#   Z80CORE_PYTHON   Python 3 のコマンド（既定は --default-python=、なければ python3）
#
# 作業ファイル（ディスクイメージ）は、.COM ファイルと同じ場所の run-cpm/ に作る。

set -eu

opt_mame=
opt_rom_dir=
opt_python=
default_mame=
default_python=
while [ $# -ge 1 ]; do
	case "$1" in
	--mame=*) opt_mame=${1#--mame=} ;;
	--rom-dir=*) opt_rom_dir=${1#--rom-dir=} ;;
	--python=*) opt_python=${1#--python=} ;;
	--default-mame=*) default_mame=${1#--default-mame=} ;;
	--default-python=*) default_python=${1#--default-python=} ;;
	*) break ;;
	esac
	shift
done

[ $# -ge 1 ] || {
	echo "usage: $0 [--mame=...] [--rom-dir=...] [--python=...] <.COM file> [MAME options...]" >&2
	exit 1
}
com=$1
shift
[ -f "$com" ] || {
	echo "run-cpm: file not found: $com" >&2
	exit 1
}

tools=$(cd "$(dirname "$0")" && pwd)

mame_cmd=${opt_mame:-${Z80CORE_MAME:-$default_mame}}
if [ -z "$mame_cmd" ]; then
	if command -v mame >/dev/null 2>&1; then
		mame_cmd=mame
	else
		mame_cmd=/usr/games/mame
	fi
fi
if [ -n "$opt_rom_dir" ]; then
	rom_dir=$opt_rom_dir
	rom_dir_from="--rom-dir / tools.mame.rom_dir"
elif [ -n "${Z80CORE_ROM_DIR:-}" ]; then
	rom_dir=$Z80CORE_ROM_DIR
	rom_dir_from="environment variable Z80CORE_ROM_DIR"
else
	rom_dir=$(sh "$tools/fetch-rc2014.sh" --print-dir)
	rom_dir_from=default
fi
python=${opt_python:-${Z80CORE_PYTHON:-${default_python:-python3}}}
command -v "$mame_cmd" >/dev/null 2>&1 || {
	echo "run-cpm: MAME not found: $mame_cmd (install MAME and add it to PATH, or set tools.mame.mame in platform.local.txt or the environment variable Z80CORE_MAME)" >&2
	exit 1
}
command -v "$python" >/dev/null 2>&1 || {
	echo "run-cpm: Python 3 not found: $python (install Python 3 and add it to PATH, or set tools.mame.python in platform.local.txt or the environment variable Z80CORE_PYTHON)" >&2
	exit 1
}

# ROM は MAME の既定のレイアウトで置く。MAME は rc2014pro の ROM を
# <ROM ディレクトリ>/{rc2014pro,rc2014}/ と、同名の .zip から探す
# （ROM ディレクトリの直下に置いたファイルは見つけない）。
# CP/M のシステムトラック（cpm22-systrack.bin）は、ROM と同じ rc2014pro/ に置く。
# ROM かシステムトラックがなければ、fetch-rc2014.sh で ROM フォルダに取得する。
systrack=$rom_dir/rc2014pro/cpm22-systrack.bin
if { [ ! -f "$rom_dir/rc2014pro/24886009.bin" ] && [ ! -f "$rom_dir/rc2014pro.zip" ]; } || [ ! -f "$systrack" ]; then
	echo "Downloading the RC2014 ROM and the CP/M system track to the ROM folder ($rom_dir_from): $rom_dir"
	sh "$tools/fetch-rc2014.sh" "$rom_dir" || {
		echo "run-cpm: failed to download to the ROM folder ($rom_dir_from): $rom_dir (see the message above)" >&2
		exit 1
	}
fi

# MAME の設定（ウィンドウの位置など）の置き場所。指定しないと、MAME は作業フォルダ
# （IDE から起動したときは IDE の作業フォルダ）に cfg/ を作る。
if [ "$(uname -s)" = Darwin ]; then
	cfg_dir="$HOME/Library/Application Support/Z80Core/cfg"
else
	cfg_dir=${XDG_DATA_HOME:-$HOME/.local/share}/Z80Core/cfg
fi
mkdir -p "$cfg_dir"

# Linux で一緒にインストールされる MAME は、音の設定（ALSA）を OS のものとは別の場所で探し、
# 見つからないとエラーを表示する。OS の設定を使わせる。
if [ -z "${ALSA_CONFIG_DIR:-}" ] && [ -f /usr/share/alsa/alsa.conf ]; then
	export ALSA_CONFIG_DIR=/usr/share/alsa
fi
# OS の音の設定が PulseAudio 用のときは、MIDI の準備で、OS の設定にある部品が見つからないというエラーを表示する。
# MIDI は使わないので、準備させない。
if [ "$(uname -s)" = Linux ]; then
	set -- -midiprovider none "$@"
fi

# CP/M のファイル名（8.3 形式）
base=$(basename "$com")
# _ は、CP/M の CCP がコマンド名の区切りとして扱うため除く（sketch_dec24a → SKETCHDE）
name=$(echo "${base%%.*}" | tr -d _ | cut -c1-8 | tr '[:lower:]' '[:upper:]')
[ -n "$name" ] || name=SKETCH # _ だけの名前

work=$(cd "$(dirname "$com")" && pwd)/run-cpm
rm -rf "$work"
mkdir -p "$work"
cp "$com" "$work/$name.COM"

# CF カードの A: ドライブのイメージを作る（MAME は拡張子 .hd のイメージを受け付ける）。
"$python" "$tools/mkdisk.py" --system="$systrack" "$work/disk.hd" "$work/$name.COM"

echo "File on CP/M: A:$name.COM"
exec "$mame_cmd" rc2014pro \
	-rompath "$rom_dir" \
	-cfg_directory "$cfg_dir" \
	-hard "$work/disk.hd" \
	-bus:5:sio:rs232a terminal \
	-skip_gameinfo \
	-window \
	-autoboot_delay 3 \
	-autoboot_command "CPM\\nA:$name\\n" \
	"$@"

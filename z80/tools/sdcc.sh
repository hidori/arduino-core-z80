#!/bin/sh
# Arduino CLI のレシピから SDCC を呼び出すためのラッパー。
#
# Arduino CLI はスケッチを .cpp として、オブジェクトを .o、アーカイブを .a として扱う。
# SDCC は .cpp を受け付けず、リンク時は .rel / .lib の拡張子を要求するため、
# その差異をここで吸収する。
#
# 使い方：
#   sdcc.sh cc   --bin=<DIR> <sdcc オプション...> <ソース> -o <オブジェクト>
#   sdcc.sh pp   --bin=<DIR> <sdcc オプション...> <ソース> -o <出力>
#   sdcc.sh as   --bin=<DIR> <ソース> <オブジェクト>
#   sdcc.sh link --bin=<DIR> <sdcc オプション...> <入力...> -o <出力 .ihx>
#   sdcc.sh com  --bin=<DIR> <入力 .ihx> <出力 .com>
#   sdcc.sh hex  <入力 .ihx> <出力 .hex>
#   sdcc.sh size <ファイル>
#   sdcc.sh elf  [--python=<コマンド>] [--default-python=<コマンド>] [--rom-dir=<ROM フォルダ>]
#                [--gdb-dir=<GDB のフォルダ>] <入力 .ihx> <出力 .elf> [cdb2elf.py のオプション...]
#
# elf は、GDB でデバッグするための ELF を cdb2elf.py で作る（Python 3 が必要）。
#   Python 3 のコマンドは --python=、環境変数 Z80CORE_PYTHON、--default-python=
#   （Boards Manager で Core と一緒にインストールされたもの）、python3 の順に決める。
# Python 3 がないときや変換に失敗したときは、警告を出して終わる（ビルドは失敗させない）。
#   あわせて、IDE の「デバッグを開始」で使うものがなければ取得する（失敗しても警告だけ）：
#   - GDB：--gdb-dir= のフォルダになければ、fetch-tools.sh で取得する。
#   - MAME の ROM と CP/M のシステムトラック：--rom-dir=、環境変数 Z80CORE_ROM_DIR、
#     既定の場所の順に決めたフォルダ（fetch-rc2014.sh）
#   （「デバッグを開始」は MAME の起動を 10 秒しか待たず、GDB がないと MAME を起動する前に失敗するため、
#   ビルドのときに取得しておく。）
#
# <DIR> は SDCC の実行ファイルがあるディレクトリ（末尾の / を含む）。
# 空なら PATH から探す。
# Boards Manager でインストールした Core では z80-tools の deps/bin/ で、SDCC がなければ
# （インストールのときにダウンロードできなかったとき）、z80-tools の fetch-tools.sh ですべてのツールを取得する。
# （Arduino CLI はレシピ中の空の引数 "" を取り除くため、オプションの形で受け取る。）

set -eu

die() {
	echo "sdcc.sh: $*" >&2
	exit 1
}

[ $# -ge 1 ] || die "サブコマンドがありません"
cmd=$1
shift

bin=
if [ $# -ge 1 ]; then
	case "$1" in
	--bin=*)
		bin=${1#--bin=}
		shift
		;;
	esac
fi

# <DIR> が、fetch-tools.sh がツールを置く deps/bin/ のとき。deps/ がまだないことがあるので、../ ではたどらない
fetch=${bin%deps/bin/}fetch-tools.sh
if [ "$fetch" != "${bin}fetch-tools.sh" ] && [ ! -f "${bin}sdcc" ] && [ -f "$fetch" ]; then
	echo "Core が使うツールをダウンロードします（初回だけ）" >&2
	sh "$fetch" >&2 || die "ツールをダウンロードできませんでした（内容は上のメッセージを参照）"
fi

case "$cmd" in
cc | pp)
	# 引数を走査し、.cpp のソースを .c にコピーしたものへ差し替える。
	# 位置引数を保ったまま差し替えるため、set -- で組み立て直す。
	out=
	skip=
	tmpdir=
	trap 'if [ -n "$tmpdir" ]; then rm -rf "$tmpdir"; fi' EXIT
	n=$#
	i=0
	prev=
	while [ $i -lt $n ]; do
		a=$1
		shift
		i=$((i + 1))
		if [ "$prev" = "-o" ]; then
			out=$a
			prev=
			continue
		fi
		if [ "$prev" = "-MF" ]; then
			prev=
			continue
		fi
		if [ "$a" = "-o" ] || [ "$a" = "-MF" ]; then
			prev=$a
			continue
		fi
		# Arduino CLI がライブラリ検出時に付ける依存ファイル出力（-MMD -MF <file>）は、
		# SDCC ではカレントディレクトリに .d を作ってしまうため、渡さない。
		if [ "$a" = "-MMD" ]; then
			continue
		fi
		case "$a" in
		-*) ;;
		*.cpp | *.cpp.merged)
			# スケッチ（.ino から生成された .cpp、またはプロトタイプ生成用に
			# 連結されたもの）。SDCC は拡張子 .c しか受け付けないため、
			# 一時ディレクトリに .c としてコピーする。
			# （ビルドディレクトリに置くと、Arduino CLI がスケッチのソースとして拾ってしまう。）
			[ -n "$tmpdir" ] || tmpdir=$(mktemp -d)
			base=$(basename "$a")
			tmpc="$tmpdir/${base%%.cpp*}.c"
			cp "$a" "$tmpc"
			# コピー元のフォルダにあるヘッダーを #include "..." で読めるようにする
			set -- "$@" "-I$(dirname "$a")"
			a=$tmpc
			;;
		*.S)
			# ライブラリの検出のとき（pp）。.S はプリプロセスしないため、出力は空でよい
			skip=1
			;;
		esac
		set -- "$@" "$a"
	done
	[ -n "$out" ] || die "-o がありません"
	if [ -n "$skip" ]; then
		: >"$out"
	elif [ "$cmd" = cc ]; then
		"${bin}sdcc" -c "$@" -o "$out"
	else
		"${bin}sdcc" -E "$@" >"$out"
	fi
	;;
as)
	[ $# -eq 2 ] || die "as の引数が不正です"
	# Arduino CLI は、スケッチの .S をビルドフォルダにコピーするときに #line の行を先頭に加える。
	# sdasz80 はこれを読めないため、除いたものを渡す。
	tmpdir=$(mktemp -d)
	trap 'rm -rf "$tmpdir"' EXIT
	sed '/^#line /d' "$1" >"$tmpdir/$(basename "$1")"
	"${bin}sdasz80" -plosgff -o "$2" "$tmpdir/$(basename "$1")"
	;;
link)
	# SDCC のリンカは拡張子でファイルの種類を判断するため、
	# .o を .rel、.a を .lib としてコピーして渡す。
	n=$#
	i=0
	while [ $i -lt $n ]; do
		a=$1
		shift
		i=$((i + 1))
		case "$a" in
		*.o)
			cp "$a" "${a%.o}.rel"
			a="${a%.o}.rel"
			;;
		*.a)
			cp "$a" "${a%.a}.lib"
			a="${a%.a}.lib"
			;;
		esac
		set -- "$@" "$a"
	done
	# Homebrew の SDCC は、自分の標準ライブラリのほかに、Homebrew でインストールした同じ版の SDCC の標準ライブラリも
	# 探す。両方あると、リンカが重複の警告を出すので、探すフォルダのうち、最初に見つかるものだけを渡す。
	lib=$("${bin}sdcc" -mz80 --print-search-dirs | sed -n '/^libdir:/,/^libpath:/p' | while IFS= read -r dir; do
		if [ -f "$dir/z80.lib" ]; then
			echo "$dir"
			break
		fi
	done)
	[ -n "$lib" ] || die "SDCC の標準ライブラリ（z80.lib）がありません"
	"${bin}sdcc" "$@" --nostdlib -L "$lib" -l z80
	;;
com)
	[ $# -eq 2 ] || die "com の引数が不正です"
	# 0100h 以降を切り出す（CP/M の .COM は TPA の先頭 0100h にロードされる）。
	"${bin}makebin" -s 65536 -p -o 0x100 "$1" "$2"
	;;
hex)
	[ $# -eq 2 ] || die "hex の引数が不正です"
	cp "$1" "$2"
	;;
size)
	[ $# -eq 1 ] || die "size の引数が不正です"
	echo "Program size: $(wc -c <"$1" | tr -d ' ') bytes"
	;;
elf)
	opt_python=
	opt_rom_dir=
	default_python=
	gdb_dir=
	while [ $# -ge 1 ]; do
		case $1 in
		--python=*) opt_python=${1#--python=} ;;
		--rom-dir=*) opt_rom_dir=${1#--rom-dir=} ;;
		--default-python=*) default_python=${1#--default-python=} ;;
		--gdb-dir=*) gdb_dir=${1#--gdb-dir=} ;;
		*) break ;;
		esac
		shift
	done
	[ $# -ge 2 ] || die "elf の引数が不正です"
	tools=$(cd "$(dirname "$0")" && pwd)
	if [ ! -f "${gdb_dir:-$tools/deps/bin}/z80-unknown-elf-gdb" ]; then
		echo "デバッグ用の GDB を取得します"
		sh "$tools/fetch-tools.sh" gdb ||
			echo "sdcc.sh: 警告: GDB の取得に失敗しました（「デバッグを開始」は GDB がないため失敗します）" >&2
	fi
	rom_dir=${opt_rom_dir:-$(sh "$tools/fetch-rc2014.sh" --print-dir)}
	if { [ ! -f "$rom_dir/rc2014pro/24886009.bin" ] && [ ! -f "$rom_dir/rc2014pro.zip" ]; } ||
		[ ! -f "$rom_dir/rc2014pro/cpm22-systrack.bin" ]; then
		echo "RC2014 の ROM と CP/M のシステムトラックを取得します: $rom_dir"
		sh "$tools/fetch-rc2014.sh" "$rom_dir" ||
			echo "sdcc.sh: 警告: ROM の取得に失敗しました: ${rom_dir}（書き込みのときに、もう一度取得します）" >&2
	fi
	python=${opt_python:-${Z80CORE_PYTHON:-${default_python:-python3}}}
	if ! python=$(command -v "$python"); then
		echo "sdcc.sh: 警告: Python 3 がないため、デバッグ用の ELF を作りません" >&2
		exit 0
	fi
	"$python" "$(dirname "$0")/cdb2elf.py" --python "$python" "$@" ||
		echo "sdcc.sh: 警告: デバッグ用の ELF を作れませんでした" >&2
	;;
*)
	die "不明なサブコマンド: $cmd"
	;;
esac

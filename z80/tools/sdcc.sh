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
#
# <DIR> は SDCC の実行ファイルがあるディレクトリ（末尾の / を含む）。
# 空なら PATH から探す。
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

case "$cmd" in
cc | pp)
	# 引数を走査し、.cpp のソースを .c にコピーしたものへ差し替える。
	# 位置引数を保ったまま差し替えるため、set -- で組み立て直す。
	out=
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
			a=$tmpc
			;;
		esac
		set -- "$@" "$a"
	done
	[ -n "$out" ] || die "-o がありません"
	if [ "$cmd" = cc ]; then
		"${bin}sdcc" -c "$@" -o "$out"
	else
		"${bin}sdcc" -E "$@" >"$out"
	fi
	;;
as)
	[ $# -eq 2 ] || die "as の引数が不正です"
	"${bin}sdasz80" -plosgff -o "$2" "$1"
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
	"${bin}sdcc" "$@"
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
*)
	die "不明なサブコマンド: $cmd"
	;;
esac

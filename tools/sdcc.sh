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
#   sdcc.sh as   --bin=<DIR> <オプション...> <ソース> -o <オブジェクト>
#   sdcc.sh link --bin=<DIR> <sdcc オプション...> <入力...> -o <出力 .ihx>
#   sdcc.sh com  --bin=<DIR> <入力 .ihx> <出力 .com>
#   sdcc.sh hex  <入力 .ihx> <出力 .hex>
#   sdcc.sh size [--max=<上限> --max-memory=<上限>] <ファイル .com> <リンクの結果 .noi>
#   sdcc.sh elf  [--python=<コマンド>] [--default-python=<コマンド>] [--rom-dir=<ROM フォルダ>]
#                [--gdb-dir=<GDB のフォルダ>] <入力 .ihx> <出力 .elf> [cdb2elf.py のオプション...]
#   sdcc.sh export <ビルドした .elf> <エクスポート先（スケッチのフォルダの build）> <FQBN>
#
# cc・pp・as のオプションのうち、SDCC にない次のものは、ここで処理する（意味は GCC と同じ）。
#   -w          警告を出さない
#   -MMD        インクルードしたファイルの一覧（.d）を出す。Arduino CLI は、これを見て、変わっていないファイルの
#               コンパイルを省く
#   -MF <名前>  .d の名前（既定は、-o の拡張子を .d にしたもの）
# as は、拡張子が .S のソースをプリプロセスしてから（.s はそのまま）アセンブルする。
# link は、-l<名前> のライブラリ lib<名前>.a を、-L のフォルダから探す（コンパイル済みのライブラリ）。
# size は、上限を指定すると、プログラムと変数の大きさを、recipe.advanced_size の JSON で出力する。
#
# elf は、GDB でデバッグするための ELF を cdb2elf.py で作る（Python 3 が必要）。
#   Python 3 のコマンドは --python=、環境変数 Z80CORE_PYTHON、--default-python=
#   （Boards Manager で Core と一緒にインストールされたもの）、python3 の順に決める。
# Python 3 がないときや変換に失敗したときは、警告を出して終わる（ビルドは失敗させない）。前のビルドの .elf と
#   .gdb は残さない（残すと、新しいプログラムを、前のプログラムの行と変数でデバッグすることになる）。
#   あわせて、IDE の「デバッグの開始」で使うものがなければ取得する（失敗しても警告だけ）：
#   - GDB：--gdb-dir= のフォルダになければ、fetch-tools.sh で取得する。
#   - MAME の ROM と CP/M のシステムトラック：--rom-dir=、環境変数 Z80CORE_ROM_DIR、
#     既定の場所の順に決めたフォルダ（fetch-rc2014.sh）
#   （「デバッグの開始」は MAME の起動を 10 秒しか待たず、GDB がないと MAME を起動する前に失敗するため、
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

[ $# -ge 1 ] || die "missing command"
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

# <DIR> が、fetch-tools.sh がツールを置く deps/bin/ のとき（Core と一緒にインストールした SDCC）。
# deps/ がまだないことがあるので、../ ではたどらない
fetch=${bin%deps/bin/}fetch-tools.sh
if [ "$fetch" != "${bin}fetch-tools.sh" ] && [ -f "$fetch" ]; then
	# SDCC は、これらの環境変数のフォルダにあるプリプロセッサ・ヘッダー・ライブラリを、自分のものより先に使う
	# （SDCC 4.6.0 の src/SDCCmain.c）。利用者が別の SDCC のために設定していると、ビルドが失敗するので使わない。
	# compiler.path や PATH の SDCC では、その SDCC のための設定かもしれないので、変えない
	unset SDCC_HOME SDCC_INCLUDE SDCC_LIB
	if [ ! -f "${bin}sdcc" ]; then
		echo "Downloading the tools used by the Core (only the first time)" >&2
		sh "$fetch" >&2 || die "cannot download the tools (see the message above)"
	fi
fi

# 値 $2 を持つ .d を $1 に書く。$2 はオブジェクト、$3 はソース、$4 は sdcc か sdcpp の -MM の出力。
# 出力にあるオブジェクトとソース（一時ファイルのことがある）を、$2 と $3 に置き換える。
write_deps() {
	printf '%s\n' "$4" | LC_ALL=C DEPS_OBJECT=$2 DEPS_SOURCE=$3 awk '
		function quote(s, i, c, r) {
			for (i = 1; i <= length(s); i++) {
				c = substr(s, i, 1)
				r = r (c == "\\" || c == " " || c == "#" ? "\\" c : c == "$" ? "$$" : c)
			}
			return r
		}
		{
			sub(/ *\\$/, "")
			sub(/^ */, "")
			deps = deps " " $0
		}
		END {
			sub(/^[^:]*: */, "", deps)
			sub(/^([^\\ ]|\\.)*/, "", deps)
			print quote(ENVIRON["DEPS_OBJECT"]) ": " quote(ENVIRON["DEPS_SOURCE"]) deps
		}' >"$1"
}

# アセンブリのソースを、プリプロセスする（$1 が pp のとき）か、オブジェクトにする（as のとき）
assembly() {
	mode=$1
	shift
	out=
	src=
	deps=
	mmd=
	prev=
	n=$#
	while [ $n -gt 0 ]; do
		a=$1
		shift
		n=$((n - 1))
		case "$prev" in
		-o) out=$a ;;
		-MF) deps=$a ;;
		-D | -U | -I) set -- "$@" "$a" ;;
		*)
			case "$a" in
			-o | -MF) ;;
			-MMD) mmd=1 ;;
			-D* | -U* | -I* | -w) set -- "$@" "$a" ;;
			-*) ;;  # SDCC のコンパイラのオプション
			*) src=$a ;;
			esac
			prev=$a
			continue
			;;
		esac
		prev=
	done
	[ -n "$src" ] && [ -n "$out" ] || die "invalid arguments for $mode"
	tmpdir=$(mktemp -d)
	trap 'rm -rf "$tmpdir"' EXIT
	code="$tmpdir/$(basename "$src")"
	case "$src" in
	*.S)
		# sdcc は .S を受け付けないので、プリプロセッサ（sdcpp）を直接使う。sdcpp は、拡張子でアセンブリと判断する
		"${bin}sdcc" -mz80 --print-search-dirs | sed -n '/^includedir:/,/^libdir:/{/^[a-z]*:/!p;}' >"$tmpdir/include"
		while IFS= read -r dir; do
			set -- "$@" -isystem "$dir"
		done <"$tmpdir/include"
		set -- -nostdinc -D__SDCC -D__SDCC_z80 "$@" "$src"
		"${bin}sdcpp" "$@" >"$tmpdir/pp"
		if [ "$mode" = pp ]; then
			cat "$tmpdir/pp" >"$out"
		else
			# sdasz80 が読めない #line の行を除く。元のファイルと行は、エラーの表示に使う
			: >"$code"
			: >"$tmpdir/lines"
			LC_ALL=C CODE=$code LINES=$tmpdir/lines awk '
				BEGIN {
					code = ENVIRON["CODE"]
					lines = ENVIRON["LINES"]
				}
				/^#(line)? *[0-9]+ "/ {
					line = $0
					sub(/^[^0-9]*/, "", line)
					line += 0
					sub(/^[^"]*"/, "")
					sub(/"[^"]*$/, "")
					file = $0
					next
				}
				{
					print >code
					print (file ":" line++) >lines
				}' "$tmpdir/pp"
		fi
		if [ -n "$deps" ] || { [ "$mode" = as ] && [ -n "$mmd" ]; }; then
			text=$("${bin}sdcpp" -MM -w "$@") && write_deps "${deps:-${out%.*}.d}" "$out" "$src" "$text"
		fi
		[ "$mode" = as ] || return 0
		;;
	*) cp "$src" "$code" ;;
	esac
	result=0
	"${bin}sdasz80" -plosgff -o "$out" "$code" 2>"$tmpdir/errors" || result=$?
	# エラーの場所を、一時ファイルから元のソースに直す
	LC_ALL=C CODE=$code LINES=$tmpdir/lines SOURCE=$src awk '
		BEGIN {
			map = ENVIRON["LINES"]
			while ((getline text <map) > 0) lines[++n] = text
			prefix = ENVIRON["CODE"] ":"
		}
		index($0, prefix) == 1 {
			rest = substr($0, length(prefix) + 1)
			line = rest + 0
			sub(/^[0-9]+/, "", rest)
			$0 = (line in lines ? lines[line] : ENVIRON["SOURCE"] ":" line) rest
		}
		{ print }' "$tmpdir/errors" >&2
	return $result
}

# リンクの結果（.noi と .cdb）から、0100h から変数の終わりまでの大きさを求める。
# SDCC は、1 つで 64 KB 以上の変数の大きさを 16 ビットに切り捨てて .noi に出すので、切り捨てた分を .cdb で補う
memory_size() {
	set -- "$1" "${1%.noi}.cdb"
	[ -f "$2" ] || set -- "$1"
	LC_ALL=C awk '
		function hex(s, i, v) {
			for (i = 3; i <= length(s); i++) v = v * 16 + index("0123456789ABCDEF", toupper(substr(s, i, 1))) - 1
			return v
		}
		$1 == "DEF" && $2 ~ /^s__/ { start[substr($2, 4)] = hex($3) }
		$1 == "DEF" && $2 ~ /^l__/ { size[substr($2, 4)] = hex($3) }
		/^S:/ {
			i = index($0, "({")
			bytes = substr($0, i + 2) + 0
			if (i > 0 && bytes > 65535) lost[substr($0, 1, i)] = bytes - bytes % 65536
		}
		END {
			for (area in size) {
				if (size[area] > 0 && start[area] + size[area] > last) last = start[area] + size[area]
			}
			for (name in lost) last += lost[name]
			print last - 256
		}' "$@"
}

case "$cmd" in
cc | pp)
	for a in "$@"; do
		case "$a" in
		-*) ;;
		*.S)    # ライブラリの検出のとき（pp）
			assembly pp "$@"
			exit
			;;
		esac
	done
	# 引数を走査し、.cpp のソースを .c にコピーしたものへ差し替える。
	# 位置引数を保ったまま差し替えるため、set -- で組み立て直す。
	out=
	src=
	deps=
	mmd=
	tmpdir=
	trap 'if [ -n "$tmpdir" ]; then rm -rf "$tmpdir"; fi' EXIT
	n=$#
	prev=
	while [ $n -gt 0 ]; do
		a=$1
		shift
		n=$((n - 1))
		case "$prev" in
		-o) out=$a ;;
		-MF) deps=$a ;;
		esac
		case "$prev" in
		-o | -MF)
			prev=
			continue
			;;
		esac
		case "$a" in
		-o | -MF)
			prev=$a
			continue
			;;
		-MMD)
			mmd=1
			continue
			;;
		-w)
			set -- "$@" -Wp,-w
			if [ "$cmd" = cc ]; then
				# SDCC の警告を、番号ですべて止める（警告でない番号と、ない番号は無視される）
				i=1
				while [ $i -lt 400 ]; do
					set -- "$@" --disable-warning $i
					i=$((i + 1))
				done
			fi
			continue
			;;
		-*) ;;
		*.cpp | *.cpp.merged)
			# スケッチ（.ino から生成された .cpp、またはプロトタイプ生成用に
			# 連結されたもの）。SDCC は拡張子 .c しか受け付けないため、
			# 一時ディレクトリに .c としてコピーする。
			# （ビルドディレクトリに置くと、Arduino CLI がスケッチのソースとして拾ってしまう。）
			[ -n "$tmpdir" ] || tmpdir=$(mktemp -d)
			base=$(basename "$a")
			src=$a
			tmpc="$tmpdir/${base%%.cpp*}.c"
			cp "$a" "$tmpc"
			# コピー元のフォルダにあるヘッダーを #include "..." で読めるようにする
			set -- "$@" "-I$(dirname "$a")"
			a=$tmpc
			;;
		*.c) src=$a ;;
		esac
		set -- "$@" "$a"
	done
	[ -n "$out" ] || die "missing -o"
	if [ "$cmd" = cc ]; then
		# --dump-ast の構文木は標準出力に出る。ほかの中間ファイル（.dump*）と同じ所に置く
		"${bin}sdcc" -c "$@" -o "$out" >"${out%.*}.dumpast"
	else
		"${bin}sdcc" -E "$@" >"$out"
	fi
	if [ -n "$deps" ] || { [ "$cmd" = cc ] && [ -n "$mmd" ]; }; then
		# デバッグ情報のオプションは除く（sdcc -MM が、カレントディレクトリに .adb を作ってしまう）
		n=$#
		while [ $n -gt 0 ]; do
			a=$1
			shift
			n=$((n - 1))
			case "$a" in
			--debug | --dump-* | --i-code-in-asm) ;;
			*) set -- "$@" "$a" ;;
			esac
		done
		text=$("${bin}sdcc" -MM -Wp,-w "$@") && write_deps "${deps:-${out%.*}.d}" "$out" "$src" "$text"
	fi
	;;
as)
	assembly as "$@"
	;;
link)
	# SDCC のリンカは拡張子でファイルの種類を判断するため、
	# .o を .rel、.a を .lib としてコピーして渡す。
	outdir=
	prev=
	for a in "$@"; do
		[ "$prev" != "-o" ] || outdir=$(dirname "$a")
		prev=$a
	done
	[ -n "$outdir" ] || die "missing -o"
	libs=
	n=$#
	i=0
	while [ $i -lt $n ]; do
		a=$1
		shift
		i=$((i + 1))
		case "$a" in
		-l?*)
			# コンパイル済みのライブラリ。Arduino CLI は、同じ名前を 2 回渡すことがある
			name="lib${a#-l}"
			case " $libs " in
			*" $name "*) continue ;;
			esac
			for dir in "$@"; do
				case "$dir" in
				-L?*) ;;
				*) continue ;;
				esac
				if [ -f "${dir#-L}/$name.a" ]; then
					cp "${dir#-L}/$name.a" "$outdir/$name.lib"
					a="$outdir/$name.lib"
					libs="$libs $name"
					break
				fi
			done
			;;
		-*) ;;
		*.o)
			cp "$a" "${a%.o}.rel"
			a="${a%.o}.rel"
			;;
		*.a)
			case "$a" in
			"$outdir"/* | */core.a) lib="${a%.a}.lib" ;;
			*) lib="$outdir/$(basename "$a" .a).lib" ;;   # コンパイル済みのライブラリ。元のフォルダには書かない
			esac
			cp "$a" "$lib"
			a=$lib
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
	[ -n "$lib" ] || die "the standard library of SDCC (z80.lib) is missing"
	"${bin}sdcc" "$@" --nostdlib -L "$lib" -l z80
	;;
com)
	[ $# -eq 2 ] || die "invalid arguments for com"
	# 0100h 以降を切り出す（CP/M の .COM は TPA の先頭 0100h にロードされる）。
	"${bin}makebin" -s 65536 -p -o 0x100 "$1" "$2"
	;;
hex)
	[ $# -eq 2 ] || die "invalid arguments for hex"
	cp "$1" "$2"
	;;
size)
	max=
	max_memory=
	while [ $# -ge 1 ]; do
		case $1 in
		--max=*) max=${1#--max=} ;;
		--max-memory=*) max_memory=${1#--max-memory=} ;;
		*) break ;;
		esac
		shift
	done
	[ $# -eq 2 ] || die "invalid arguments for size"
	text=$(wc -c <"$1" | tr -d ' ')
	data=$(($(memory_size "$2") - text))
	[ $data -ge 0 ] || data=0
	if [ -z "$max" ]; then
		echo "Program size: $text bytes"
		echo "Data size: $data bytes"
		exit 0
	fi
	# 表示は、recipe.size のときの Arduino CLI と同じ文にする。変数とスタックは、プログラムの残りのメモリーを使う
	room=$((max_memory - text))
	left=$((room - data))
	[ $room -gt 0 ] || room=1
	see="see https://support.arduino.cc/hc/en-us/articles/360013825179 for tips on reducing"
	output="Sketch uses $text bytes ($((text * 100 / max))%) of program storage space. Maximum is $max bytes."
	output="$output\\nGlobal variables use $data bytes ($((data * 100 / room))%) of dynamic memory, leaving $left bytes for local variables. Maximum is $room bytes."
	severity=info
	error=
	if [ $text -gt $max ]; then
		severity=error
		output="$output\\nSketch too big; $see it."
		error="text section exceeds available space in board"
	elif [ $left -lt 0 ]; then
		severity=error
		output="$output\\nNot enough memory; $see your footprint."
		error="data section exceeds available space in board"
	elif [ $left -lt 512 ]; then
		severity=warning
		output="$output\\nLow memory available, stability problems may occur."
	fi
	printf '{"output": "%s", "severity": "%s", "error": "%s", "sections": [%s, %s]}\n' "$output" $severity "$error" \
		"{\"name\": \"text\", \"size\": $text, \"max_size\": $max}" "{\"name\": \"data\", \"size\": $data, \"max_size\": $room}"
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
	[ $# -ge 2 ] || die "invalid arguments for elf"
	rm -f "$2" "${2%.elf}.gdb"
	tools=$(cd "$(dirname "$0")" && pwd)
	if [ ! -f "${gdb_dir:-$tools/deps/bin}/z80-unknown-elf-gdb" ]; then
		echo "Downloading the GDB for debugging"
		sh "$tools/fetch-tools.sh" gdb ||
			echo "sdcc.sh: warning: failed to download the GDB (Start Debugging fails unless you specify another GDB)" >&2
	fi
	rom_dir=${opt_rom_dir:-$(sh "$tools/fetch-rc2014.sh" --print-dir)}
	if { [ ! -f "$rom_dir/rc2014pro/24886009.bin" ] && [ ! -f "$rom_dir/rc2014pro.zip" ]; } ||
		[ ! -f "$rom_dir/rc2014pro/cpm22-systrack.bin" ]; then
		echo "Downloading the RC2014 ROM and the CP/M system track: $rom_dir"
		sh "$tools/fetch-rc2014.sh" "$rom_dir" ||
			echo "sdcc.sh: warning: failed to download the ROM: $rom_dir (upload downloads it again)" >&2
	fi
	python=${opt_python:-${Z80CORE_PYTHON:-${default_python:-python3}}}
	if ! python=$(command -v "$python"); then
		echo "sdcc.sh: warning: Python 3 not found; the ELF file for debugging is not created" >&2
		exit 0
	fi
	# 64 KB を超えるアドレスは、ELF にできない。この後のサイズの検査（size）で、ビルドは失敗する
	[ "$(memory_size "${1%.ihx}.noi")" -le 65280 ] || exit 0
	"$python" "$(dirname "$0")/cdb2elf.py" --python "$python" "$@" ||
		echo "sdcc.sh: warning: failed to create the ELF file for debugging" >&2
	;;
export)
	# エクスポートの前に、.elf を作れなかったビルドなら、エクスポート先に残っている、前の .elf と .gdb を消す
	# （Arduino CLI は、できたファイルを上書きするだけ）。FQBN の 4 つめ（メニューの選択）は、フォルダの名前に入らない
	[ $# -eq 3 ] || die "invalid arguments for export"
	old="$2/$(printf '%s' "$3" | cut -d : -f 1-3 | tr : .)/$(basename "$1")"
	[ -s "$1" ] || rm -f "$old" "${old%.elf}.gdb"
	;;
*)
	die "unknown command: $cmd"
	;;
esac

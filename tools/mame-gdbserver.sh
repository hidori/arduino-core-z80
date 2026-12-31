#!/bin/sh
# IDE の「デバッグの開始」で、MAME を gdbstub 付きで起動する（Linux・macOS 用）。
#
# cortex-debug が OpenOCD の代わりにこのスクリプトを起動する（platform.txt の debug.server）。
# 引数は OpenOCD 用のもので、次の形になる：
#   -c "gdb_port <ポート>" -c "tcl_port ..." -c "telnet_port ..." -s <フォルダ>
#   -f <cortex-debug のファイル> -f <.COM ファイル> -f --mame=... -f --rom-dir=... -f --python=...
#   -f --default-mame=... -f --default-python=...
# このうち、ポートと -f の .COM ファイル・run-cpm.sh のオプションだけを使い、
# mame-gdbserver.py で run-cpm.sh を起動する。デバッグの開始が重なったときの扱いや、
# MAME の終了は mame-gdbserver.py を参照。

port=
com=
prev=
opts=
opt_python=
default_python=
for a in "$@"; do
	case $a in
	"gdb_port "*) port=${a#gdb_port } ;;
	esac
	if [ "$prev" = -f ]; then
		case $a in
		*.com | *.COM) com=$a ;;
		--mame=* | --rom-dir=* | --python=* | --default-mame=* | --default-python=*) opts="$opts$a
" ;;
		esac
		case $a in
		--python=*) opt_python=${a#--python=} ;;
		--default-python=*) default_python=${a#--default-python=} ;;
		esac
	fi
	prev=$a
done
if [ -z "$port" ] || [ -z "$com" ]; then
	echo "mame-gdbserver: the port or the .COM file is not in the arguments" >&2
	exit 1
fi

tools=$(cd "$(dirname "$0")" && pwd)

# run-cpm.sh のオプション（改行区切り）を位置引数にする
set --
old_ifs=$IFS
IFS='
'
for o in $opts; do
	set -- "$@" "$o"
done
IFS=$old_ifs

python=${opt_python:-${Z80CORE_PYTHON:-${default_python:-python3}}}
command -v "$python" >/dev/null 2>&1 || {
	echo "mame-gdbserver: Python 3 not found: $python (install Python 3 and add it to PATH, or set tools.mame.python in platform.local.txt or the environment variable Z80CORE_PYTHON)" >&2
	exit 1
}
exec "$python" "$tools/mame-gdbserver.py" \
	"--parent=$PPID" "$port" "$com" sh "$tools/run-cpm.sh" "$@" "$com"

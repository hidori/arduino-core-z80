#!/bin/sh
# IDE の「デバッグを開始」で、MAME を gdbstub 付きで起動する（Linux・macOS 用）。
#
# cortex-debug が OpenOCD の代わりにこのスクリプトを起動する（platform.txt の debug.server）。
# 引数は OpenOCD 用のもので、次の形になる：
#   -c "gdb_port <ポート>" -c "tcl_port ..." -c "telnet_port ..." -s <フォルダ>
#   -f <cortex-debug のファイル> -f <.COM ファイル> -f --mame=... -f --rom-dir=... -f --python=...
#   -f --default-mame=... -f --default-python=...
# このうち、ポートと -f の .COM ファイル・run-cpm.sh のオプションだけを使い、
# run-cpm.sh を gdbstub 付きで起動する。
#
# MAME は SIGTERM では終わらないため、終了を求められたら強制終了する。
# （通常は、GDB が切断のときに MAME を終了させる。）

port=
com=
prev=
opts=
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
	fi
	prev=$a
done
if [ -z "$port" ] || [ -z "$com" ]; then
	echo "mame-gdbserver.sh: ポートか .COM ファイルが引数にありません" >&2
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

sh "$tools/run-cpm.sh" "$@" "$com" -debug -debugger gdbstub -debugger_port "$port" &
pid=$!
# MAME を起動したことを cortex-debug に知らせる（platform.txt の overrideGDBServerStartedRegex）。
# cortex-debug は、これが 10 秒以内に出ないと起動を打ち切る。MAME が接続を待ち始めるまでの時間は
# 環境によって 10 秒を超えることがあるため、MAME の出力を待たずに出す。
# MAME が待ち始めるまでは、GDB が接続を再試行する（.gdb の set tcp connect-timeout）。
echo "mame-gdbserver: started on port $port"
trap 'pkill -KILL -P "$pid" 2>/dev/null; kill -KILL "$pid" 2>/dev/null; exit 0' TERM INT
wait "$pid"

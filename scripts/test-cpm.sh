#!/bin/sh
# Generic CP/M 向けの E2E テスト。
#
# tests/cpm/<名前>/ ごとに、スケッチを Arduino CLI でビルドし、
# 生成された .COM を CP/M エミュレータ cpmulator で実行して、出力を検証する。
#
# 各テストディレクトリの内容：
#   <名前>.ino    スケッチ
#   expected.txt  出力に含まれるべき行の正規表現（grep -E、1 行に 1 つ）
#   input.txt     （任意）キー入力として与える内容
#   timeout       （任意）実行を打ち切るまでの秒数（既定 2）。
#                 loop() が終わらないスケッチは、この秒数で打ち切られる。
#
# 使い方：
#   scripts/test-cpm.sh [<名前>...]
#
# 環境変数：
#   ARDUINO_CLI        Arduino CLI のコマンド（既定 arduino-cli）
#   ARDUINO_CLI_FLAGS  arduino-cli compile に追加で渡すオプション
#   CPMULATOR          cpmulator のコマンド（既定 .tools/bin/cpmulator、なければ PATH から）

set -eu

root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"

ARDUINO_CLI=${ARDUINO_CLI:-arduino-cli}
ARDUINO_CLI_FLAGS=${ARDUINO_CLI_FLAGS:-}
if [ -z "${CPMULATOR:-}" ]; then
	if [ -x "$root/.tools/bin/cpmulator" ]; then
		CPMULATOR=$root/.tools/bin/cpmulator
	else
		CPMULATOR=cpmulator
	fi
fi

fqbn=Z80Core:z80:cpm
work=$root/build/test-cpm

# リポジトリの z80/ を Core として見せる、テスト専用のスケッチブックフォルダ。
# 利用者のスケッチブックフォルダには手を加えない。
mkdir -p "$work/sketchbook/hardware/Z80Core"
ln -sfn "$root/z80" "$work/sketchbook/hardware/Z80Core/z80"
ARDUINO_DIRECTORIES_USER=$work/sketchbook
export ARDUINO_DIRECTORIES_USER

if [ $# -eq 0 ]; then
	set -- $(ls tests/cpm)
fi

pass=0
fail=0
failed=

for name in "$@"; do
	dir=tests/cpm/$name
	out=$work/$name
	rm -rf "$out"
	mkdir -p "$out"

	echo "=== $name"

	# shellcheck disable=SC2086
	if ! "$ARDUINO_CLI" compile -b "$fqbn" --build-path "$out/build" $ARDUINO_CLI_FLAGS "$dir" >"$out/compile.log" 2>&1; then
		cat "$out/compile.log"
		echo "FAIL: $name（ビルド失敗）"
		fail=$((fail + 1))
		failed="$failed $name"
		continue
	fi

	com=$out/build/$name.ino.com
	input=/dev/null
	[ -f "$dir/input.txt" ] && input=$root/$dir/input.txt
	timeout=2
	[ -f "$dir/timeout" ] && timeout=$(cat "$dir/timeout")

	# cpmulator はホストのカレントディレクトリを A: とするため、出力先で実行する。
	(cd "$out" && INPUT_FILE=$input "$CPMULATOR" -input file -timeout "$timeout" "$com") 2>&1 \
		| tr -d '\r' >"$out/output.txt" || true

	ok=1
	while IFS= read -r pattern || [ -n "$pattern" ]; do
		[ -n "$pattern" ] || continue
		if ! grep -Eq -- "$pattern" "$out/output.txt"; then
			echo "  not found: $pattern"
			ok=0
		fi
	done <"$dir/expected.txt"

	if [ $ok -eq 1 ]; then
		echo "PASS: $name"
		pass=$((pass + 1))
	else
		echo "  --- output ---"
		sed 's/^/  | /' "$out/output.txt"
		echo "FAIL: $name"
		fail=$((fail + 1))
		failed="$failed $name"
	fi
done

echo
echo "passed: $pass, failed: $fail"
if [ $fail -ne 0 ]; then
	echo "failed:$failed"
	exit 1
fi

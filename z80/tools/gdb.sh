#!/bin/sh
# IDE の「デバッグを開始」で使う GDB を、文字コードを UTF-8 にして起動する（Linux・macOS 用）。
#
# cortex-debug がこのスクリプトを GDB として起動する（platform.txt の tools.gdb.path）。引数は GDB にそのまま渡す。
#
# Linux の GDB（Homebrew のビルド）は、文字コードが UTF-8 でなく、GDB のフォルダの名前に英語以外の文字があると、
# 起動の途中で異常終了する。Arduino IDE は、環境変数 LC_ALL があるとその値を C に変えて、GDB にも引き継ぐ。

# scripts/build-package.py が、配布する Core では z80-tools の deps/bin に書き換える
bin=$(dirname "$0")/deps/bin

if [ "$(uname -s)" = Linux ]; then
	export LC_ALL=C.UTF-8
fi
exec "$bin/z80-unknown-elf-gdb" "$@"

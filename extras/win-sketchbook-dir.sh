#!/bin/sh
# Windows 版 Arduino IDE のスケッチブックフォルダを WSL のパスで出力する。
#
# 1. Arduino IDE 2.x の設定（%USERPROFILE%\.arduinoIDE\arduino-cli.yaml）の
#    directories.user を使う。
# 2. 設定がなければ「ドキュメント」フォルダ配下の Arduino を使う。
#
# 失敗したときは、理由と、自動で探さずに済ませる方法（環境変数か .env の Z80CORE_SKETCHBOOK_DIR）を出す。

set -eu

# スケッチブックフォルダを指定する方法（環境変数と .env の 2 つ）
manual() {
	echo "       $1、Z80CORE_SKETCHBOOK_DIR にスケッチブックフォルダ（例：/mnt/c/Users/<ユーザー名>/Documents/Arduino）を指定してください。" >&2
	echo "       - 環境変数：export Z80CORE_SKETCHBOOK_DIR=<フォルダ>" >&2
	echo "       - .env（リポジトリ直下。.env.example をコピーして作る）：Z80CORE_SKETCHBOOK_DIR=<フォルダ>" >&2
}

# WSL でなければ、Windows 側のフォルダは探せない
if ! grep -qi microsoft /proc/version 2>/dev/null && [ -z "${WSL_DISTRO_NAME:-}" ]; then
	echo "error: make deploy は、WSL から Windows 版の Arduino IDE に Core をコピーするためのものです（この環境は WSL ではありません）。" >&2
	manual "コピー先を指定するときは"
	exit 1
fi

# Windows のコマンドを実行して、標準出力を返す。使えないときは、理由を出して終わる。
run_windows() {
	cmd=$1
	shift
	if ! command -v "$cmd" >/dev/null 2>&1; then
		echo "error: スケッチブックフォルダを自動で探せません: Windows の $cmd が PATH にありません。" >&2
		echo "       WSL の設定（/etc/wsl.conf の [interop] appendWindowsPath）で、Windows の PATH を引き継がない設定になっている可能性があります。" >&2
		manual "自動で探さずに済ませるには"
		exit 1
	fi
	err=$(mktemp)
	out=$("$cmd" "$@" 2>"$err" | tr -d '\r') || true
	if [ -z "$out" ]; then
		echo "error: スケッチブックフォルダを自動で探せません: Windows の $cmd を実行できませんでした。" >&2
		if [ -s "$err" ]; then
			echo "       （$cmd のエラー：$(tr -d '\r' <"$err" | tr '\n' ' ' | sed 's/ *$//')）" >&2
		fi
		echo "       WSL で Windows のプログラムを実行する機能（interop）が無効になっている可能性があります。" >&2
		manual "自動で探さずに済ませるには"
		rm -f "$err"
		exit 1
	fi
	rm -f "$err"
	printf '%s\n' "$out"
}

# 出力の文字コードを UTF-8 にする（既定は Windows の言語によって違い、日本語版では、日本語のフォルダ名が化ける）
utf8='[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false;'

userprofile=$(run_windows powershell.exe -NoProfile -Command "$utf8 \$env:USERPROFILE")

config="$(wslpath -u "$userprofile")/.arduinoIDE/arduino-cli.yaml"
dir=

if [ -f "$config" ]; then
	dir=$(sed -n '/^directories:/,/^[^[:space:]]/s/^[[:space:]]\{1,\}user:[[:space:]]*//p' "$config" \
		| tr -d "\r\"'" | head -n 1)
fi

if [ -z "$dir" ]; then
	docs=$(run_windows powershell.exe -NoProfile -Command "$utf8 [Environment]::GetFolderPath('MyDocuments')")
	dir="$docs\\Arduino"
fi

wslpath -u "$dir"

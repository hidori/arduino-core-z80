#!/bin/sh
# Windows 版 Arduino IDE の Arduino15 フォルダ（data）か、スケッチブックフォルダ（user）を WSL のパスで出力する。
#
#   win-arduino-dir.sh data|user
#
# 1. Arduino IDE 2.x の設定（%USERPROFILE%\.arduinoIDE\arduino-cli.yaml）の
#    directories.data か directories.user を使う。
# 2. 設定がなければ、%LOCALAPPDATA%\Arduino15 か、「ドキュメント」フォルダ配下の Arduino を使う。
#
# 失敗したときは、理由と、自動で探さずに済ませる方法（環境変数か .env の Z80CORE_ARDUINO15_DIR）を出す。

set -eu

case $1 in
data) folder=LocalApplicationData name=Arduino15 ;;
user) folder=MyDocuments name=Arduino ;;
esac

# Arduino15 フォルダを指定する方法（環境変数と .env の 2 つ）
manual() {
	echo "       $1, set Z80CORE_ARDUINO15_DIR to the Arduino15 folder (example: /mnt/c/Users/<user name>/AppData/Local/Arduino15)." >&2
	echo "       - environment variable: export Z80CORE_ARDUINO15_DIR=<folder>" >&2
	echo "       - .env (in the root of the repository; copy .env.example to create it): Z80CORE_ARDUINO15_DIR=<folder>" >&2
}

# WSL でなければ、Windows 側のフォルダは探せない
if ! grep -qi microsoft /proc/version 2>/dev/null && [ -z "${WSL_DISTRO_NAME:-}" ]; then
	echo "error: make deploy copies the Core from WSL to Arduino IDE for Windows (this is not WSL)." >&2
	manual "To specify the destination"
	exit 1
fi

# Windows の PATH を引き継がない設定（/etc/wsl.conf の [interop] appendWindowsPath=false）の WSL では、PATH に
# powershell.exe がないので、Windows の決まった場所のものを使う
powershell=$(command -v powershell.exe) \
	|| powershell=$(wslpath -u 'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe' 2>/dev/null) \
	|| powershell=powershell.exe

# 出力の文字コードを UTF-8 にする（既定は Windows の言語によって違い、日本語版では、日本語のフォルダ名が化ける）
utf8='[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false;'

# Windows の PowerShell で式を実行して、標準出力を返す。使えないときは、理由を出して終わる。
run_windows() {
	err=$(mktemp)
	out=$("$powershell" -NoProfile -Command "$utf8 $1" 2>"$err" | tr -d '\r') || true
	if [ -z "$out" ]; then
		echo "error: cannot find the folder of Arduino IDE: failed to run PowerShell of Windows: $powershell" >&2
		if [ -s "$err" ]; then
			echo "       ($(tr -d '\r' <"$err" | tr '\n' ' ' | sed 's/ *$//'))" >&2
		fi
		echo "       WSL may not be able to run Windows programs (interop is disabled), or drive C may not be mounted in WSL." >&2
		manual "To skip the search"
		rm -f "$err"
		exit 1
	fi
	rm -f "$err"
	printf '%s\n' "$out"
}

userprofile=$(run_windows "\$env:USERPROFILE")

config="$(wslpath -u "$userprofile")/.arduinoIDE/arduino-cli.yaml"
dir=

if [ -f "$config" ]; then
	dir=$(sed -n "/^directories:/,/^[^[:space:]]/s/^[[:space:]]\{1,\}$1:[[:space:]]*//p" "$config" \
		| tr -d "\r\"'" | head -n 1)
fi

if [ -z "$dir" ]; then
	dir="$(run_windows "[Environment]::GetFolderPath('$folder')")\\$name"
fi

wslpath -u "$dir"

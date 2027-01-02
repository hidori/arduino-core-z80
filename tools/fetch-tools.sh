#!/bin/sh
# Core が使うツールを、一覧（tools.txt）のとおりに配布元からダウンロードし、
# このスクリプトと同じ場所の deps/ に置く（macOS・Linux 用。Windows 用は fetch-tools.ps1）。
#
# 使い方：
#   fetch-tools.sh [sdcc] [mame] [gdb] [python]
#
# 引数がなければ、すべてのツールを置く。すでにあるときは何もしない。
#
#   deps/bin/sdcc、sdar、sdasz80、makebin            SDCC
#   deps/bin/mame                                    MAME
#   deps/bin/z80-unknown-elf-gdb（objdump、nm も）   GDB
#   deps/bin/python3                                 Python 3
#
# 配布元は Homebrew のパッケージ。Homebrew がインストールされている必要はなく、あっても使わない。
# パッケージの実行ファイルは、ライブラリを Homebrew のフォルダから探すので、deps/bin/ には、
# 代わりに deps/lib/ から探すようにして起動するスクリプトを置く。
#
# 呼び出し元：
#   - Boards Manager でのインストール（post_install.sh）
#   - sdcc.sh：上の処理ができなかったとき。リポジトリの Core では GDB だけ
#     （SDCC・MAME・Python 3 は PATH から探す）
#   - make tools（GDB だけ）
#
# 必要なもの：curl、tar

set -eu

die() {
	echo "error: $*" >&2
	exit 1
}

dir=$(cd "$(dirname "$0")" && pwd)
deps=$dir/deps
list=$dir/tools.txt

case "$(uname -s)-$(uname -m)" in
Darwin-arm64)
	platform=macos-arm64
	sha256() { shasum -a 256 "$1" | cut -d' ' -f1; }
	;;
Linux-x86_64)
	platform=linux-x86_64
	sha256() { sha256sum "$1" | cut -d' ' -f1; }
	;;
*) die "unsupported platform: $(uname -s) $(uname -m)" ;;
esac

[ $# -ge 1 ] || set -- sdcc mame gdb python
for tool in "$@"; do
	case $tool in
	sdcc | mame | gdb | python) ;;
	*) die "unknown tool: $tool" ;;
	esac
done

# 必要なパッケージの行。すでにあるツールも合わせて、deps/ を丸ごと作り直す
installed=
[ ! -f "$deps/tools" ] || installed=$(cat "$deps/tools")
tools=$(for tool in $installed "$@"; do echo "$tool"; done | sort -u | tr '\n' ' ')
tools=${tools% }
rows=$(awk -v platform="$platform" -v tools="$tools" '
	BEGIN { n = split(tools, t, " ") }
	$1 == platform {
		for (i = 1; i <= n; i++) if (index("," $2 ",", "," t[i] ",")) { print; next }
	}' "$list")
if [ "$tools" = "$installed" ] && [ "$rows" = "$(cat "$deps/packages" 2>/dev/null)" ]; then
	exit 0
fi

# 足りないコマンドは、ダウンロードを始める前に知らせる
missing=
for command in curl tar; do
	command -v "$command" >/dev/null 2>&1 || missing="$missing $command"
done
[ -z "$missing" ] || die "command not found:$missing (install with the package manager of your OS, and try again; on Ubuntu and Debian: sudo apt update && sudo apt install$missing)"

tmp=$(mktemp -d "$dir/tmp-XXXXXX")
trap 'chmod -R u+w "$tmp"; rm -rf "$tmp"' EXIT
trap 'exit 1' HUP INT TERM
new=$tmp/deps
mkdir -p "$tmp/dl" "$new/Cellar" "$new/bin" "$new/lib"
printf '%s\n' "$rows" >"$new/packages"
echo "$tools" >"$new/tools"

# ---------------------------------------------------------------------------
# ダウンロードと展開

while read -r _ _ package hash url; do
	name=${package%/*}
	echo "download: $package"
	# Authorization：Homebrew の配布元（GitHub Packages）が求める、だれでも同じ値
	curl -fsSL --retry 3 --connect-timeout 30 -H "Authorization: Bearer QQ==" \
		-o "$tmp/dl/$name" "$url" || die "cannot download: $package ($url)"
	[ "$(sha256 "$tmp/dl/$name")" = "$hash" ] || die "SHA256 does not match: $package ($url)"
	tar -xzf "$tmp/dl/$name" -C "$new/Cellar"
	rm "$tmp/dl/$name"
	[ -d "$new/Cellar/$package" ] || die "the extracted folder is missing: $package"
done <"$new/packages"

# ---------------------------------------------------------------------------
# Homebrew のフォルダ以外で動くようにする

cd "$new"
chmod -R u+w Cellar
# 使わない、開発用のファイルと説明書
rm -rf Cellar/*/*/include Cellar/*/*/share/doc Cellar/*/*/share/man Cellar/*/*/share/info
find Cellar -name '*.a' -exec rm -f {} +
if [ "$platform" = linux-x86_64 ]; then
	# 実行ファイルに書かれた動的リンカのパス（Homebrew のフォルダの中）を、OS のものに変える
	find Cellar -type f -perm -100 -exec grep -lF '@@HOMEBREW_PREFIX@@/lib/ld.so' {} + |
		while read -r f; do
			LC_ALL=C sed -i \
				's|@@HOMEBREW_PREFIX@@/lib/ld\.so\x00|/lib64/ld-linux-x86-64.so.2\x00\x00\x00|g' "$f"
		done
fi

# ライブラリを deps/lib/ に集める（Python のモジュールは、Python が自分のフォルダから探す）
for f in Cellar/*/*/lib/*.dylib Cellar/*/*/lib/*.so Cellar/*/*/lib/*.so.* Cellar/*/*/lib/pulseaudio/*.so; do
	[ ! -f "$f" ] || ln -sf "../$f" lib/
done

# launcher <deps からのパス> <起動するもの（deps からのパス）> <引数> [設定する行...]
launcher() {
	_file=$1 _target=$2 _args=$3
	shift 3
	# deps/ までの相対パス
	_up=$(dirname "$_file" | sed 's|[^/][^/]*|..|g')
	{
		echo '#!/bin/sh'
		echo "deps=\$(cd \"\$(dirname \"\$0\")/$_up\" && pwd)"
		if [ "$platform" = macos-arm64 ]; then
			# shellcheck disable=SC2016
			echo 'export DYLD_LIBRARY_PATH="$deps/lib"'
		else
			# shellcheck disable=SC2016
			echo 'export LD_LIBRARY_PATH="$deps/lib"'
		fi
		for _line in "$@"; do echo "$_line"; done
		echo "exec \"\$deps/$_target\" $_args\"\$@\""
	} >"$_file"
	chmod 755 "$_file"
}

# formula <パッケージ>：Cellar/<パッケージ>/<版>
formula() {
	echo "Cellar/$(cut -d' ' -f3 packages | grep "^$1/")"
}

if grep -q ' python@' packages; then
	python=$(formula 'python@[0-9.]*')
	version=${python#Cellar/python@}
	version=${version%%/*}
	if [ "$platform" = macos-arm64 ]; then
		python_home=$python/Frameworks/Python.framework/Versions/$version
		framework="export DYLD_FRAMEWORK_PATH=\"\$deps/$python/Frameworks\""
	else
		python_home=$python
		framework=:
	fi
	python_env="export PYTHONHOME=\"\$deps/$python_home\""
fi

for tool in $tools; do
	case $tool in
	sdcc)
		sdcc=$(formula sdcc)
		for name in sdcc sdcpp sdar sdasz80 makebin; do
			launcher "bin/$name" "$sdcc/bin/$name" ""
		done
		# sdcc は /bin/sh を通してプリプロセッサを起動する。macOS では、そのときに
		# DYLD_LIBRARY_PATH が消えるため、プリプロセッサの本体（cc1）もスクリプトから起動する
		for cc1 in "$sdcc"/libexec/sdcc/*/*/cc1; do
			mv "$cc1" "$cc1.bin"
			launcher "$cc1" "$cc1.bin" ""
		done
		;;
	mame)
		if [ "$platform" = macos-arm64 ]; then
			launcher bin/mame "$(formula mame)/bin/mame" ""
		else
			# Homebrew のフォルダにある設定の代わりに、OS のものを使う
			# shellcheck disable=SC2016
			launcher bin/mame "$(formula mame)/bin/mame" "" \
				"export QT_PLUGIN_PATH=\"\$deps/$(formula qtbase)/share/qt/plugins\"" \
				'export FONTCONFIG_FILE="${FONTCONFIG_FILE:-/etc/fonts/fonts.conf}"' \
				'export XKB_CONFIG_ROOT="${XKB_CONFIG_ROOT:-/usr/share/X11/xkb}"' \
				'export XLOCALEDIR="${XLOCALEDIR:-/usr/share/X11/locale}"'
		fi
		;;
	gdb)
		gdb=$(formula gdb)
		guile=:
		if grep -q ' guile/' packages; then
			g=$(formula guile)
			# GDB は、自分の Guile のモジュールのフォルダを Latin-1 の名前とみなすので、英語以外の文字があると見つけられず、
			# 起動のたびに「Exception caught while booting Guile.」と警告する。Guile の検索先にも入れておく
			guile="export GUILE_SYSTEM_PATH=\"\$deps/$g/share/guile/3.0:\$deps/$gdb/share/gdb/guile\""
			guile="$guile GUILE_SYSTEM_COMPILED_PATH=\"\$deps/$g/lib/guile/3.0/ccache:\$deps/$gdb/share/gdb/guile\""
		fi
		launcher bin/z80-unknown-elf-gdb "$gdb/bin/gdb" "\"--data-directory=\$deps/$gdb/share/gdb\" " \
			"$python_env" "$framework" "$guile"
		for name in objdump nm; do
			launcher "bin/z80-unknown-elf-$name" "$(formula binutils)/bin/$name" ""
		done
		;;
	python)
		launcher bin/python3 "$python_home/bin/python$version" "" "$python_env" "$framework"
		;;
	esac
done

# ---------------------------------------------------------------------------

cd "$dir"
if [ -e "$deps" ]; then
	mv "$deps" "$tmp/old"
fi
mv "$new" "$deps"
echo "installed: $deps ($tools)"

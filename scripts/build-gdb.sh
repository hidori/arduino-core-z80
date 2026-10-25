#!/bin/sh
# Z80 用の GDB（z80-unknown-elf-gdb）をソースからビルドし、Core の tools/gdb や
# Boards Manager のツールとして置ける形にまとめる。
#
# MAME の gdbstub に接続してデバッグするための GDB。Python などを必要としないよう、
# GMP・MPFR・Expat を静的にリンクし、Python・TUI は外す。
# リポジトリの GitHub Releases にある z80-gdb-* は、このスクリプトで作ったもの。
#
# 使い方：
#   scripts/build-gdb.sh <native|windows> <出力ディレクトリ> [<ソースのアーカイブのディレクトリ>]
#
#   native   このスクリプトを動かしている OS 用（Linux・macOS）
#   windows  Windows（x86_64）用。Linux 上で mingw-w64 でクロスビルドする
#
#   <出力ディレクトリ>に bin/z80-unknown-elf-gdb（Windows は .exe と実行に要る DLL）、
#   NOTICE.txt（構成・ライセンス・ソースの場所）、licenses/（許諾文）を置く。
#   ソースのアーカイブ（下の SOURCES）は、指定したディレクトリになければダウンロードする
#   （既定は一時ディレクトリ）。どちらの場合も SHA256 を確かめる。
#
# 必要なもの：gcc / g++、make、m4、curl、xz
#             macOS では Xcode のコマンドラインツール
#             （windows では g++-mingw-w64-x86-64。スレッドモデルが posix のもの。
#             DLL の由来を調べるため、Debian / Ubuntu の dpkg も使う）

set -eu

# リリースの名前（z80/tools/fetch-gdb.* と合わせる。scripts/build-package.py と .github/workflows/ は、
# ここから読む）
RELEASE=z80-gdb-18.1-2

# ファイル名、URL、SHA256
SOURCES="
gdb-18.1.tar.xz https://ftp.gnu.org/gnu/gdb/gdb-18.1.tar.xz cd9fc3fe2b47743840e42c1592d3d87f8302eb18639c0b8b4ba0898002e2348f
gmp-6.3.0.tar.xz https://ftp.gnu.org/gnu/gmp/gmp-6.3.0.tar.xz a3c2b80201b89e68616f4ad30bc66aee4927c3ce50e33929ca819d5c43538898
mpfr-4.2.2.tar.xz https://ftp.gnu.org/gnu/mpfr/mpfr-4.2.2.tar.xz b67ba0383ef7e8a8563734e2e889ef5ec3c3b898a01d00fa0a6869ad81c6ce01
expat-2.11.0.tar.xz https://github.com/libexpat/libexpat/releases/download/R_2_11_0/expat-2.11.0.tar.xz 61e7614b602201c28a189dafee78f5bceaee192bbde46a930752ff09cf5542fa
"

if [ $# -lt 2 ] || [ $# -gt 3 ]; then
	echo "usage: $0 <native|windows> <出力ディレクトリ> [<ソースのアーカイブのディレクトリ>]" >&2
	exit 1
fi
kind=$1
mkdir -p "$2"
out=$(cd "$2" && pwd)

host=
exe=
case "$kind" in
native)
	# macOS で動かせる最も古い版
	[ "$(uname -s)" != Darwin ] || export MACOSX_DEPLOYMENT_TARGET=11.0
	;;
windows)
	host=x86_64-w64-mingw32
	exe=.exe
	# GDB は std::thread などを使うため、スレッドモデルが posix のコンパイラーを使う
	# （Debian / Ubuntu の mingw-w64 は win32 版が既定）。
	if command -v $host-g++-posix >/dev/null 2>&1; then
		export CC=$host-gcc-posix CXX=$host-g++-posix
	else
		export CC=$host-gcc CXX=$host-g++
	fi
	;;
*)
	echo "error: native か windows を指定する: $kind" >&2
	exit 1
	;;
esac

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
archives=${3:-$work/archives}
mkdir -p "$archives"

sha256() {
	if command -v sha256sum >/dev/null 2>&1; then
		sha256sum "$1" | cut -d' ' -f1
	else
		shasum -a 256 "$1" | cut -d' ' -f1
	fi
}

echo "$SOURCES" | while read -r name url sum; do
	[ -n "$name" ] || continue
	if [ ! -f "$archives/$name" ]; then
		echo "download: $url"
		curl -fsSL --retry 3 -o "$archives/$name" "$url"
	fi
	if [ "$(sha256 "$archives/$name")" != "$sum" ]; then
		echo "error: SHA256 が一致しません: $archives/$name" >&2
		exit 1
	fi
	tar -xJf "$archives/$name" -C "$work"
done

jobs=$(nproc 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 2)
hostopt=${host:+--host=$host}
deps=$work/deps

# 依存ライブラリ（静的ライブラリだけを作る。macOS では位置独立コードでないとリンクできない）
mkdir -p "$work/b-gmp" "$work/b-mpfr" "$work/b-expat" "$work/b-gdb"
echo "build: gmp"
(cd "$work/b-gmp" && "$work"/gmp-*/configure $hostopt --prefix="$deps" --disable-shared --enable-static --with-pic \
	>/dev/null && make -j"$jobs" >/dev/null && make install >/dev/null)
echo "build: mpfr"
(cd "$work/b-mpfr" && "$work"/mpfr-*/configure $hostopt --prefix="$deps" --disable-shared --enable-static --with-pic \
	--with-gmp="$deps" >/dev/null && make -j"$jobs" >/dev/null && make install >/dev/null)
echo "build: expat"
(cd "$work/b-expat" && "$work"/expat-*/configure $hostopt --prefix="$deps" --disable-shared --enable-static --with-pic \
	--without-docbook --without-examples --without-tests >/dev/null && make -j"$jobs" >/dev/null &&
	make install >/dev/null)

# GDB（Windows では -static がないと、gdb.exe が libtool のラッパーになる）
echo "build: gdb"
ldflags=
[ "$kind" = windows ] && ldflags=-static
(cd "$work/b-gdb" && "$work"/gdb-*/configure $hostopt --target=z80-unknown-elf --prefix=/ \
	--with-gmp="$deps" --with-mpfr="$deps" --with-libexpat-prefix="$deps" --with-expat \
	--without-python --without-guile --without-babeltrace --without-debuginfod --without-lzma \
	--without-zstd --without-xxhash --disable-tui --disable-source-highlight --disable-sim \
	--disable-gdbserver --disable-nls --disable-werror LDFLAGS="$ldflags" >/dev/null &&
	make -j"$jobs" all-gdb >/dev/null 2>"$work/gdb-build.log") || {
	for f in "$work/gdb-build.log" "$work/b-gdb/config.log"; do
		[ ! -f "$f" ] || tail -n 40 "$f" >&2
	done
	exit 1
}

mkdir -p "$out/bin" "$out/licenses/gdb" "$out/licenses/gmp" "$out/licenses/mpfr" "$out/licenses/expat"
gdb_exe=$out/bin/z80-unknown-elf-gdb$exe
cp "$work/b-gdb/gdb/gdb$exe" "$gdb_exe"
dll_notice=
if [ -n "$host" ]; then
	"$host-strip" "$gdb_exe"
	# mingw-w64 の実行時ライブラリ（GCC・libstdc++・winpthreads）の DLL を同じ場所に置く
	for dll in libstdc++-6.dll libgcc_s_seh-1.dll libwinpthread-1.dll; do
		cp "$($CXX -print-file-name=$dll)" "$out/bin/"
		"$host-strip" --strip-unneeded "$out/bin/$dll"
	done
	# DLL の由来（Debian / Ubuntu のパッケージ）と、その許諾文
	mkdir -p "$out/licenses/mingw-w64"
	dll_notice="
The DLL files in bin/ are the runtime libraries of the mingw-w64 cross compiler,
copied from the following Debian / Ubuntu packages (stripped of debug symbols):
"
	for f in libstdc++-6.dll libgcc_s_seh-1.dll libwinpthread-1.dll; do
		path=$(readlink -f "$($CXX -print-file-name=$f)")
		pkg=$(dpkg -S "$path" 2>/dev/null | head -n 1 | cut -d: -f1)
		ver=$(dpkg-query -W -f='${Version}' "$pkg" 2>/dev/null || true)
		dll_notice="$dll_notice
  - $f: $pkg $ver"
		[ -f "/usr/share/doc/$pkg/copyright" ] && cp "/usr/share/doc/$pkg/copyright" "$out/licenses/mingw-w64/$pkg.copyright.txt"
	done
	dll_notice="$dll_notice

  - libstdc++-6.dll and libgcc_s_seh-1.dll (GCC runtime libraries) are licensed under
    GPL-3.0-or-later with the GCC Runtime Library Exception 3.1.
  - libwinpthread-1.dll (mingw-w64 winpthreads) is licensed under the MIT (Expat) license
    and BSD-style licenses.
  See licenses/mingw-w64/ for the full texts.
"
else
	strip "$gdb_exe"
fi
if [ "$(uname -s)" = Darwin ]; then
	# 書き換えた実行ファイルに署名し直さないと起動できない（arm64）
	codesign -f -s - "$gdb_exe"
	# OS に入っていないライブラリ（Homebrew のものなど）を必要としないことを確かめる
	if otool -L "$gdb_exe" | tail -n +2 | awk '{ print $1 }' | grep -Ev '^(/usr/lib/|/System/Library/)'; then
		echo "error: 上の、OS に入っていないライブラリを必要とします" >&2
		exit 1
	fi
fi

# 許諾文
cp "$work"/gdb-*/COPYING* "$out/licenses/gdb/"
cp "$work"/gmp-*/COPYING* "$out/licenses/gmp/"
cp "$work"/mpfr-*/COPYING* "$out/licenses/mpfr/"
cp "$work"/expat-*/COPYING "$out/licenses/expat/"
gdb_ver=$(basename "$work"/gdb-*/ | sed 's/^gdb-//')
gmp_ver=$(basename "$work"/gmp-*/ | sed 's/^gmp-//')
mpfr_ver=$(basename "$work"/mpfr-*/ | sed 's/^mpfr-//')
expat_ver=$(basename "$work"/expat-*/ | sed 's/^expat-//')
cat >"$out/NOTICE.txt" <<NOTICE
z80-unknown-elf-gdb ($RELEASE)

GDB $gdb_ver configured for the Z80 (--target=z80-unknown-elf), built for use with
Arduino Core for Z80 PCs (https://github.com/hidori/arduino-core-z80).

Components
  - GDB $gdb_ver: GPL-3.0-or-later (licenses/gdb/)
  - GMP $gmp_ver: LGPL-3.0-or-later or GPL-2.0-or-later (licenses/gmp/)
  - MPFR $mpfr_ver: LGPL-3.0-or-later (licenses/mpfr/)
  - Expat $expat_ver: MIT (licenses/expat/)

GMP, MPFR and Expat are statically linked into the GDB executable.
No source file was modified.
$dll_notice
Corresponding source
  The source archives of GDB, GMP, MPFR and Expat, and the build script
  (scripts/build-gdb.sh), are published with the binaries at:
  https://github.com/hidori/arduino-core-z80/releases/tag/$RELEASE
  To rebuild:  scripts/build-gdb.sh <native|windows> <output directory>
NOTICE
echo "built: $gdb_exe"

#!/bin/sh
# Boards Manager で Core と一緒にインストールする SDCC を、Z80 用だけにまとめる。
#
# SDCC の公式の配布物（Linux・Windows の x86_64 用）から、Z80 用のファイルだけを取り出す。
# macOS の arm64 用は公式の配布物がないため、ソースからビルドする（native）。
# リポジトリの GitHub Releases にある sdcc-* は、このスクリプトで作ったもの。
#
# 使い方：
#   scripts/build-sdcc.sh <種類> <出力ディレクトリ> [<アーカイブのディレクトリ>]
#
#   <種類>：
#     linux-x86_64・windows-x86_64   公式の配布物から取り出す（どの OS でも実行できる）
#     native   このスクリプトを動かしている OS 用（Linux・macOS）に、ソースからビルドする
#
#   <出力ディレクトリ>に bin/（sdcc、sdasz80 など）、ヘッダー、Z80 用のライブラリ、
#   NOTICE.txt（構成・ライセンス・ソースの場所）、licenses/（許諾文）を置く。
#   アーカイブ（下の ARCHIVES）は、指定したディレクトリになければダウンロードする
#   （既定は一時ディレクトリ）。どちらの場合も SHA256 を確かめる。
#
# 必要なもの：curl、tar、bzip2（windows-x86_64 では 7z、
#             native では gcc / g++ か clang、make、bison 3、flex、Boost のヘッダー）

set -eu

# リリースの名前（scripts/build-package.py と .github/workflows/ は、ここから読む）
RELEASE=sdcc-4.6.0-2

base=https://sourceforge.net/projects/sdcc/files
# 種類、ファイル名、URL、SHA256
ARCHIVES="
source sdcc-src-4.6.0.tar.bz2 $base/sdcc/4.6.0/sdcc-src-4.6.0.tar.bz2/download 5fd6a93e5997ce01756868fe35e441095cfb637894a80c262514a634094973b6
linux-x86_64 sdcc-4.6.0-amd64-unknown-linux2.5.tar.bz2 $base/sdcc-linux-amd64/4.6.0/sdcc-4.6.0-amd64-unknown-linux2.5.tar.bz2/download f6b929c62ed3082a26087885e0f1f9bf41878602ef1f57e40b11b4a01bf4f366
windows-x86_64 sdcc-4.6.0-x64-setup.exe $base/sdcc-win64/4.6.0/sdcc-4.6.0-x64-setup.exe/download 0a165e155a052fcf7c29ea703ee77d5a8eb578eba58279e79e885618dc4b2e1a
mingw-w64 mingw-w64-v9.0.0.tar.bz2 https://sourceforge.net/projects/mingw-w64/files/mingw-w64/mingw-w64-release/mingw-w64-v9.0.0.tar.bz2/download 1929b94b402f5ff4d7d37a9fe88daa9cc55515a6134805c104d1794ae22a4181
"

if [ $# -lt 2 ] || [ $# -gt 3 ]; then
	echo "usage: $0 <linux-x86_64|windows-x86_64|native> <出力ディレクトリ> [<アーカイブのディレクトリ>]" >&2
	exit 1
fi
kind=$1
case "$kind" in
linux-x86_64 | windows-x86_64 | native) ;;
*)
	echo "error: 不明な種類: $kind" >&2
	exit 1
	;;
esac
mkdir -p "$2"
root=$(cd "$(dirname "$0")/.." && pwd)
out=$(cd "$2" && pwd)

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
archives=${3:-$work/archives}
mkdir -p "$archives"
archives=$(cd "$archives" && pwd)

sha256() {
	if command -v sha256sum >/dev/null 2>&1; then
		sha256sum "$1" | cut -d' ' -f1
	else
		shasum -a 256 "$1" | cut -d' ' -f1
	fi
}

# ソース（許諾文と native のビルドに使う）と、この種類の公式の配布物を用意する
echo "$ARCHIVES" | while read -r k name url sum; do
	# mingw-w64 は、公式の Windows 用の配布物に静的にリンクされている版。許諾文だけを使う
	[ "$k" = source ] || [ "$k" = "$kind" ] || [ "$k-$kind" = mingw-w64-windows-x86_64 ] || continue
	if [ ! -f "$archives/$name" ]; then
		echo "download: $url"
		curl -fsSL --retry 3 -o "$archives/$name" "$url"
	fi
	if [ "$(sha256 "$archives/$name")" != "$sum" ]; then
		echo "error: SHA256 が一致しません: $archives/$name" >&2
		exit 1
	fi
done
# ソースの冒頭のコメント（著作権表示と許諾文）を取り出す
header() {
	sed '/\*\//q' "$1"
}
archive_of() {
	echo "$archives/$(echo "$ARCHIVES" | awk -v k="$1" '$1 == k { print $2 }')"
}

mkdir -p "$work/src" "$work/bin-dist"
tar -xjf "$(archive_of source)" -C "$work/src"
src=$(echo "$work"/src/sdcc-*)

# inst：公式の配布物か、ビルドしたものの一式。data：ヘッダーとライブラリのフォルダ（inst からの相対パス）
exe=
data=share/sdcc
case "$kind" in
linux-x86_64)
	tar -xjf "$(archive_of "$kind")" -C "$work/bin-dist"
	inst=$(echo "$work"/bin-dist/sdcc-*)
	built="the official SDCC binary distribution
  (https://sourceforge.net/projects/sdcc/), without the files for other CPUs"
	;;
windows-x86_64)
	7z x -y -o"$work/bin-dist" "$(archive_of "$kind")" >/dev/null
	inst=$work/bin-dist
	exe=.exe
	data=.
	built="the official SDCC binary distribution
  (https://sourceforge.net/projects/sdcc/), without the files for other CPUs"
	;;
native)
	# macOS で動かせる最も古い版
	[ "$(uname -s)" != Darwin ] || export MACOSX_DEPLOYMENT_TARGET=11.0
	jobs=$(nproc 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 2)
	inst=$work/inst
	ports=
	for p in mcs51 z180 r2k r2ka r3ka r4k r5k r6k sm83 tlcs90 ez80 z80n r800 ds390 ds400 pic14 pic16 \
		hc08 s08 stm8 pdk13 pdk14 pdk15 mos6502 mos65c02 f8 f8l; do
		ports="$ports --disable-$p-port"
	done
	echo "build: sdcc"
	# shellcheck disable=SC2086
	(cd "$src" && ./configure --prefix="$inst" $ports --disable-ucsim --disable-sdcdb \
		--disable-non-free --without-ccache --without-zstd && make -j"$jobs" && make install) >"$work/build.log" 2>&1 || {
		tail -n 60 "$work/build.log" >&2
		exit 1
	}
	built="the unmodified source of SDCC, configured for the Z80 only"
	# デバッグ情報を除く（macOS では、書き換えた実行ファイルに署名し直さないと起動できない）
	for f in "$inst"/bin/* "$inst"/libexec/sdcc/*/*/cc1; do
		strip "$f" 2>/dev/null || continue
		[ "$(uname -s)" = Darwin ] || continue
		codesign -f -s - "$f"
		# OS に入っていないライブラリ（Homebrew のものなど）を必要としないことを確かめる
		if otool -L "$f" | tail -n +2 | awk '{ print $1 }' | grep -Ev '^(/usr/lib/|/System/Library/)'; then
			echo "error: $f は、上の、OS に入っていないライブラリを必要とします" >&2
			exit 1
		fi
	done
	;;
esac

# 実行ファイル（Z80 用のコンパイラ・プリプロセッサ・アセンブラ・リンカ・ライブラリ管理・変換）
mkdir -p "$out/bin"
for t in sdcc sdcpp sdasz80 sdldz80 sdar sdranlib sdnm sdobjcopy makebin packihx; do
	cp "$inst/bin/$t$exe" "$out/bin/"
done
if [ "$kind" = windows-x86_64 ]; then
	# プリプロセッサの本体（cc1）
	cp "$inst/bin/cc1" "$out/bin/"
	# 公式の配布物にある GCC などの DLL は、どの実行ファイルも使わないため入れない
	# （DLL を配ると、DLL のソースも配る必要がある）。使わないことを確かめる
	for f in "$out"/bin/*; do
		if objdump -p "$f" | awk '$1 == "DLL" && $2 == "Name:" { print $3 }' | grep -i '^lib'; then
			echo "error: $f は、上の DLL を必要とします" >&2
			exit 1
		fi
	done
else
	cp -R "$inst/libexec" "$out/"
fi

# ヘッダーとライブラリ
mkdir -p "$out/$data/include/asm" "$out/$data/lib"
cp "$src"/device/include/*.h "$out/$data/include/"
rm -f "$out/$data/include/ds80c390.h"
for d in default z80; do
	cp -R "$inst/$data/include/asm/$d" "$out/$data/include/asm/"
done
cp -R "$inst/$data/lib/z80" "$out/$data/lib/"

# 許諾文
mkdir -p "$out/licenses/sdcc" "$out/licenses/sdbinutils"
cp "$src/COPYING" "$src/doc/README.txt" "$out/licenses/sdcc/"
cp "$src"/support/sdbinutils/COPYING* "$out/licenses/sdbinutils/"
mkdir -p "$out/licenses/sdas" "$out/licenses/makebin" "$out/licenses/libbacktrace"
cp "$src/sdas/COPYING3" "$out/licenses/sdas/"
header "$src/support/makebin/makebin.c" >"$out/licenses/makebin/LICENSE.txt"
header "$src/support/cpp/libbacktrace/backtrace.c" >"$out/licenses/libbacktrace/LICENSE.txt"
runtime_notice=
if [ "$kind" = windows-x86_64 ]; then
	mkdir -p "$work/mingw-w64" "$out/licenses/mingw-w64" "$out/licenses/gcc"
	tar -xjf "$(archive_of mingw-w64)" -C "$work/mingw-w64" --strip-components 1
	cp "$work"/mingw-w64/COPYING.MinGW-w64-runtime/COPYING.MinGW-w64-runtime.txt "$out/licenses/mingw-w64/"
	cp "$work"/mingw-w64/mingw-w64-libraries/winpthreads/COPYING "$out/licenses/mingw-w64/winpthreads.txt"
	cp "$root/licenses/GPL-3.0.txt" "$root/licenses/GCC-exception-3.1.txt" "$out/licenses/gcc/"
	runtime_notice="  - GCC runtime libraries (libgcc, libstdc++; statically linked): GPL-3.0-or-later with
    the GCC Runtime Library Exception 3.1 (licenses/gcc/)
  - mingw-w64 runtime libraries (statically linked): ZPL-2.1, MIT and others (licenses/mingw-w64/)
"
fi
cat >"$out/NOTICE.txt" <<NOTICE
SDCC for the Z80 ($RELEASE)

SDCC (Small Device C Compiler) 4.6.0 for use with
Arduino Core for Z80 PCs (https://github.com/hidori/arduino-core-z80).
Made from $built.

Components
  - sdcc: GPL-2.0-or-later (licenses/sdcc/)
  - sdasz80, sdldz80 (derived from ASxxxx): GPL-3.0-or-later (licenses/sdas/)
  - makebin: Zlib (licenses/makebin/)
  - packihx: public domain
  - sdcpp and cc1 (derived from GCC): GPL-3.0-or-later (licenses/sdbinutils/COPYING3)
  - libbacktrace (part of sdcpp and cc1): BSD-3-Clause (licenses/libbacktrace/)
  - sdar, sdranlib, sdnm, sdobjcopy (derived from GNU Binutils): GPL-3.0-or-later (licenses/sdbinutils/COPYING3)
  - the header files and the library for the Z80: GPL-2.0-or-later with a linking exception
    (see the header of each file and licenses/sdcc/README.txt)
$runtime_notice
Corresponding source
  The source archive of SDCC (unmodified) and the script to make this package
  (scripts/build-sdcc.sh) are published with the binaries at:
  https://github.com/hidori/arduino-core-z80/releases/tag/$RELEASE
  To rebuild:  scripts/build-sdcc.sh <kind> <output directory>
NOTICE
echo "built: $out/bin/sdcc$exe"

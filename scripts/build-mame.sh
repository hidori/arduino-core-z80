#!/bin/sh
# Boards Manager で Core と一緒にインストールする MAME（RC2014 だけ）をソースからビルドする。
#
# SDL などは静的にリンクし、MAME の実行ファイルだけで動くようにする
# （Linux では、デスクトップ環境に標準で入っている OpenGL・X11・Fontconfig のライブラリを使う）。
# リポジトリの GitHub Releases にある mame-rc2014-* は、このスクリプトで作ったもの。
#
# 使い方：
#   scripts/build-mame.sh <出力ディレクトリ> [<ソースのアーカイブのディレクトリ>]
#
#   このスクリプトを動かしている OS 用（Linux・macOS・Windows の MSYS2 UCRT64）にビルドする。
#   <出力ディレクトリ>に mame（Windows は mame.exe）、NOTICE.txt（構成・ライセンス・ソースの場所）、
#   licenses/（許諾文）を置く。
#   ソースのアーカイブ（下の SOURCES）は、指定したディレクトリになければダウンロードする
#   （既定は一時ディレクトリ）。どちらの場合も SHA256 を確かめる。
#
# 必要なもの：gcc / g++ か clang、make、Python 3、curl、tar
#   Linux：cmake、pkg-config と、OpenGL・X11・Fontconfig・SDL 2 が使うライブラリの開発用ファイル
#          （.github/workflows/mame.yml を参照）
#   macOS：cmake、pkg-config、Xcode のコマンドラインツール

set -eu

# リリースの名前（scripts/build-package.py と .github/workflows/ は、ここから読む）
RELEASE=mame-rc2014-0.289-2

# macOS で動かせる最も古い版
MACOS_MIN=13.3

# 使う OS（all はすべて）、ファイル名、URL、SHA256
SOURCES="
all mame0289.tar.gz https://github.com/mamedev/mame/archive/refs/tags/mame0289.tar.gz 0929cc749afabcef892900e10dd90bd8b05f94a7dde8f367ac6a5d2082589f84
linux SDL2-2.32.10.tar.gz https://github.com/libsdl-org/SDL/releases/download/release-2.32.10/SDL2-2.32.10.tar.gz 5f5993c530f084535c65a6879e9b26ad441169b3e25d789d83287040a9ca5165
linux SDL2_ttf-2.24.0.tar.gz https://github.com/libsdl-org/SDL_ttf/releases/download/release-2.24.0/SDL2_ttf-2.24.0.tar.gz 0b2bf1e7b6568adbdbc9bb924643f79d9dedafe061fa1ed687d1d9ac4e453bfd
macos SDL3-3.4.22.tar.gz https://github.com/libsdl-org/SDL/releases/download/release-3.4.22/SDL3-3.4.22.tar.gz 60311d7eb782ba4db8dcf29c01c25e04071973a464a31dd96016dcdbe3ec9427
"

if [ $# -lt 1 ] || [ $# -gt 2 ]; then
	echo "usage: $0 <出力ディレクトリ> [<ソースのアーカイブのディレクトリ>]" >&2
	exit 1
fi
mkdir -p "$1"
root=$(cd "$(dirname "$0")/.." && pwd)
out=$(cd "$1" && pwd)

exe=
case "$(uname -s)" in
Linux) os=linux ;;
Darwin) os=macos ;;
MINGW* | UCRT* | MSYS*)
	os=windows
	exe=.exe
	;;
*)
	echo "error: この OS ではビルドできません: $(uname -s)" >&2
	exit 1
	;;
esac

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
archives=${2:-$work/archives}
mkdir -p "$archives"
archives=$(cd "$archives" && pwd)

sha256() {
	if command -v sha256sum >/dev/null 2>&1; then
		sha256sum "$1" | cut -d' ' -f1
	else
		shasum -a 256 "$1" | cut -d' ' -f1
	fi
}

echo "$SOURCES" | while read -r for_os name url sum; do
	[ "$for_os" = all ] || [ "$for_os" = "$os" ] || continue
	if [ ! -f "$archives/$name" ]; then
		echo "download: $url"
		curl -fsSL --retry 3 -o "$archives/$name" "$url"
	fi
	if [ "$(sha256 "$archives/$name")" != "$sum" ]; then
		echo "error: SHA256 が一致しません: $archives/$name" >&2
		exit 1
	fi
	# MAME のソースにある zstd のテストは、Windows で作れないシンボリックリンクを含むため除く
	tar -xzf "$archives/$name" -C "$work" --exclude '*/3rdparty/zstd/tests'
done

# ソースの冒頭のコメント（著作権表示と許諾文）を取り出す
header() {
	sed '/\*\//q' "$1"
}

jobs=$(nproc 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 2)
deps=$work/deps
log=$work/build.log

# <名前> <コマンド...>：出力をログに書き、失敗したときだけエラーの行と終わりの部分を表示する
step() {
	echo "build: $1"
	shift
	"$@" >"$log" 2>&1 || {
		grep -nE -A 5 'error:|Error [0-9]|undefined reference' "$log" | head -n 100 >&2 || :
		echo ---- >&2
		tail -n 60 "$log" >&2
		exit 1
	}
}

cmake_install() { # <ソース> <cmake のオプション...>
	s=$1
	shift
	cmake -S "$s" -B "$s/b" -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$deps" \
		-DCMAKE_INSTALL_LIBDIR=lib -DCMAKE_PREFIX_PATH="$deps" "$@" &&
		cmake --build "$s/b" -j "$jobs" &&
		cmake --install "$s/b"
}

# MAME のビルドの指定（使わない機能のライブラリを外す）
set -- SUBTARGET=rc2014 SOURCES=src/mame/homebrew/rc2014.cpp USE_QTDEBUG=0 NOWERROR=1 REGENIE=1

sdl_notice=
case $os in
linux)
	step SDL2 cmake_install "$work"/SDL2-[0-9]* -DSDL_SHARED=OFF -DSDL_STATIC=ON -DSDL_TEST=OFF \
		-DSDL_STATIC_PIC=ON
	step SDL2_ttf cmake_install "$work"/SDL2_ttf-* -DBUILD_SHARED_LIBS=OFF -DSDL2TTF_VENDORED=ON \
		-DSDL2TTF_HARFBUZZ=OFF -DSDL2TTF_SAMPLES=OFF -DCMAKE_POSITION_INDEPENDENT_CODE=ON
	# SDL2_ttf が使う FreeType と SDL2 も一緒にリンクするよう、リンカスクリプトに置き換える
	# （MAME は SDL2、SDL2_ttf の順にリンクし、FreeType はリンクしない）
	freetype=$(find "$work"/SDL2_ttf-*/b -name 'libfreetype*.a' | head -n 1)
	mv "$deps/lib/libSDL2_ttf.a" "$deps/lib/ttf.a"
	echo "GROUP ( $deps/lib/ttf.a $freetype $deps/lib/libSDL2.a )" >"$deps/lib/libSDL2_ttf.a"
	# MAME は <SDL2/SDL.h> で読み込むが、SDL_INSTALL_ROOT の指定では include/SDL2 しか探さない
	set -- "$@" SDL_INSTALL_ROOT="$deps" ARCHOPTS="-I$deps/include" NO_USE_PORTAUDIO=1 NO_USE_PULSEAUDIO=1 \
		NO_USE_PIPEWIRE=1 NO_USE_MIDI=1
	sdl_notice="  - SDL 2.32.10: Zlib (licenses/sdl/)
  - SDL_ttf 2.24.0: Zlib (licenses/sdl_ttf/)
  - yuv2rgb (in the source of SDL): BSD-3-Clause (licenses/sdl/)
  - X11 keyboard and EDID code, and the Wayland protocols (in the source of SDL): MIT (licenses/sdl/)
  - FreeType (in the source of SDL_ttf): used under GPL-2.0-or-later (licenses/freetype/);
    its BDF and PCF drivers: MIT (licenses/freetype/)
"
	;;
macos)
	export MACOSX_DEPLOYMENT_TARGET=$MACOS_MIN
	step SDL3 cmake_install "$work"/SDL3-[0-9]* -DSDL_SHARED=OFF -DSDL_STATIC=ON -DSDL_TEST_LIBRARY=OFF
	export PKG_CONFIG_PATH="$deps/lib/pkgconfig"
	set -- "$@" USE_LIBSDL=1
	sdl_notice="  - SDL 3.4.22: Zlib (licenses/sdl/)
  - yuv2rgb (in the source of SDL): BSD-3-Clause (licenses/sdl/)
  - HIDAPI (in the source of SDL): the original HIDAPI license (licenses/sdl/)
"
	;;
esac

mame=$(echo "$work"/mame-mame*)
step MAME make -C "$mame" "$@" -j"$jobs"

cp "$mame/rc2014$exe" "$out/mame$exe"
strip "$out/mame$exe"
# macOS では、書き換えた実行ファイルに署名し直さないと起動できない（arm64）
[ $os != macos ] || codesign -f -s - "$out/mame"

# OS に標準で入っていないライブラリを必要としないことを確かめる
case $os in
linux) needed=$(objdump -p "$out/mame" | awk '$1 == "NEEDED" { print $2 }' |
	grep -Ev '^(libc|libm|libgcc_s|libstdc\+\+|ld-linux.*|libGL|libX11|libXext|libXi|libXinerama|libfontconfig)\.so\.[0-9]+$' || :) ;;
macos) needed=$(otool -L "$out/mame" | tail -n +2 | awk '{ print $1 }' |
	grep -Ev '^(/usr/lib/|/System/Library/)' || :) ;;
windows) needed=$(objdump -p "$out/mame.exe" | awk '$1 == "DLL" && $2 == "Name:" { print $3 }' |
	grep -Ei '^(lib|SDL|zlib)' || :) ;;
esac
[ -z "$needed" ] || {
	echo "error: OS に標準で入っていないライブラリを必要とします：" >&2
	echo "$needed" >&2
	exit 1
}

# 許諾文
mkdir -p "$out/licenses/mame"
cp "$mame/COPYING" "$mame"/docs/legal/* "$out/licenses/mame/"
cp "$root/licenses/GPL-3.0.txt" "$out/licenses/"
# MAME の COPYING に書かれていない部品
third=$out/licenses/third-party
mkdir -p "$third/fonts"
cp "$mame/3rdparty/bimg/3rdparty/astc-encoder/LICENSE.txt" "$third/astc-encoder.txt"
cp "$mame/3rdparty/bgfx/3rdparty/dear-imgui/LICENSE.txt" "$third/dear-imgui.txt"
cp "$mame/3rdparty/ymfm/LICENSE" "$third/ymfm.txt"
sed -n '/^\/\*/,/End of OpenEXR license/p' "$mame/3rdparty/bimg/3rdparty/tinyexr/tinyexr.h" >"$third/tinyexr.txt"
header "$mame/3rdparty/bgfx/3rdparty/khronos/gl/glext.h" >"$third/khronos-gl.txt"
cp "$third/astc-encoder.txt" "$third/fonts/Apache-2.0.txt"
cp "$root/licenses/OFL-1.1.txt" "$third/fonts/"
cat >"$third/fonts/README.txt" <<FONTS
Fonts embedded in the MAME executable (in the source of bgfx, examples/common/imgui)

Roboto Regular: Font data copyright Google 2012. Apache-2.0 (Apache-2.0.txt)
Roboto Mono Regular: Copyright 2015 Google Inc. All Rights Reserved. Apache-2.0 (Apache-2.0.txt)
Font Awesome 4.7.0: Copyright Dave Gandy 2016. All rights reserved. OFL-1.1 (OFL-1.1.txt)
Kenney Icon Font: Kenney.nl and SamBrishes. CC0 (../../mame/CC0)
FONTS
runtime_notice=
case $os in
linux)
	mkdir -p "$out/licenses/sdl" "$out/licenses/sdl_ttf" "$out/licenses/freetype"
	cp "$work"/SDL2-[0-9]*/LICENSE.txt "$out/licenses/sdl/"
	cp "$work"/SDL2_ttf-*/LICENSE.txt "$out/licenses/sdl_ttf/"
	cp "$work"/SDL2_ttf-*/external/freetype/LICENSE.TXT \
		"$work"/SDL2_ttf-*/external/freetype/docs/GPLv2.TXT "$out/licenses/freetype/"
	for d in bdf pcf; do
		cp "$(echo "$work"/SDL2_ttf-*/external/freetype/src/$d/README)" "$out/licenses/freetype/$d.txt"
	done
	sdl=$(echo "$work"/SDL2-[0-9]*)
	cp "$sdl/src/video/yuv2rgb/LICENSE" "$out/licenses/sdl/yuv2rgb.txt"
	header "$sdl/src/events/imKStoUCS.c" >"$out/licenses/sdl/imKStoUCS.txt"
	header "$sdl/src/video/x11/edid-parse.c" >"$out/licenses/sdl/edid-parse.txt"
	for f in "$sdl"/wayland-protocols/*.xml; do
		echo "$(basename "$f")"
		sed -n '/<copyright>/,/<\/copyright>/p' "$f"
	done >"$out/licenses/sdl/wayland-protocols.txt"
	;;
macos)
	mkdir -p "$out/licenses/sdl"
	sdl=$(echo "$work"/SDL3-[0-9]*)
	cp "$sdl/LICENSE.txt" "$out/licenses/sdl/"
	cp "$sdl/src/video/yuv2rgb/LICENSE" "$out/licenses/sdl/yuv2rgb.txt"
	cp "$sdl/src/hidapi/LICENSE-orig.txt" "$out/licenses/sdl/hidapi.txt"
	;;
windows)
	# 静的にリンクした実行時ライブラリ（MSYS2 のパッケージに入っている許諾文を使う）
	mkdir -p "$out/licenses/mingw-w64" "$out/licenses/gcc"
	cp "$MINGW_PREFIX/share/licenses/crt/COPYING.MinGW-w64-runtime.txt" "$out/licenses/mingw-w64/"
	cp "$MINGW_PREFIX/share/licenses/winpthreads/COPYING" "$out/licenses/mingw-w64/winpthreads.txt"
	cp "$root/licenses/GPL-3.0.txt" "$root/licenses/GCC-exception-3.1.txt" "$out/licenses/gcc/"
	runtime_notice="  - GCC runtime libraries (libgcc, libstdc++): GPL-3.0-or-later with the GCC Runtime Library
    Exception 3.1 (licenses/gcc/)
  - mingw-w64 runtime libraries and winpthreads: ZPL-2.1, MIT and others (licenses/mingw-w64/)
"
	;;
esac
cat >"$out/NOTICE.txt" <<NOTICE
MAME for the RC2014 ($RELEASE)

MAME 0.289, built only with the drivers of the RC2014 (src/mame/homebrew/rc2014.cpp),
for use with Arduino Core for Z80 PCs (https://github.com/hidori/arduino-core-z80).
MAME is a registered trademark of Gregory Ember. This is not an official build of MAME.
No ROM image is included.

Components
  - MAME 0.289: GPL-2.0-or-later as a whole; see licenses/mame/COPYING for the licenses
    of the individual parts and the third-party libraries
  - Parts of MAME not listed in that file:
      astc-encoder: Apache-2.0 (licenses/third-party/astc-encoder.txt)
      Dear ImGui, OpenGL headers: MIT (licenses/third-party/)
      ymfm, tinyexr: BSD-3-Clause (licenses/third-party/)
      fonts: Apache-2.0, OFL-1.1, CC0 (licenses/third-party/fonts/)
$sdl_notice$runtime_notice
Because Apache-2.0 is compatible with GPL-3.0 but not with GPL-2.0, this executable
as a whole is distributed under GPL-3.0 (licenses/GPL-3.0.txt), as the
"or later" of the license of MAME allows.

No source file was modified.

Corresponding source
  The source archives and the build script (scripts/build-mame.sh) are published
  with the binaries at:
  https://github.com/hidori/arduino-core-z80/releases/tag/$RELEASE
  To rebuild:  scripts/build-mame.sh <output directory>
NOTICE
echo "built: $out/mame$exe"

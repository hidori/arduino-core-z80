# 0.0.1 と一緒に配布したツールの、許諾文とソース

2026-12-20 から 2026-12-24 に GitHub Releases で配布した次のものには、許諾文、著作権表示、ソースの一部が足りなかった。
配布は取りやめた。すでに取得した人のために、ここで補う。

- `z80core-0.0.1`
- `sdcc-4.6.0-1`
- `mame-rc2014-0.289-1`
- `z80-gdb-18.1-1`、`z80-gdb-18.1-2`

## 訂正

- MAME：`NOTICE.txt` に全体を GPL-2.0 と書いたが、Apache-2.0 の部品を含むため、全体は
  [GPL-3.0](../GPL-3.0.txt) で配布する（MAME のライセンスは GPL-2.0-or-later なので、GPL-3.0 を選べる）。
  Linux 用に入っている FreeType も GPL-2.0 と書いたが、それ以降の版を選べるので、GPL-3.0 で配布する。
- SDCC：`NOTICE.txt` に全部を GPL-2.0-or-later と書いた 5 つのうち、`sdasz80` と `sdldz80` は GPL-3.0-or-later、
  `makebin` は zlib、`packihx` はパブリックドメインである。
- Core 0.0.1 の `variants/cpm/crt0.s`：SDCC の `crt0.s`（Copyright (C) 2000, Michael Hope、
  GPL-2.0-or-later とリンク例外）と同じ処理を含む。
  表示は [crt0.s](../../z80/variants/cpm/crt0.s) の冒頭、GPL-2.0 の本文は [COPYING](../../z80/variants/cpm/COPYING) にある。

## 足りなかった許諾文

| 配布物 | 部品 | ライセンス | 許諾文 |
|---|---|---|---|
| MAME | astc-encoder | Apache-2.0 | [表示](mame/astc-encoder.txt)、[本文](mame/Apache-2.0.txt) |
| MAME | フォント Roboto（Font data copyright Google 2012）、Roboto Mono（Copyright 2015 Google Inc.） | Apache-2.0 | [本文](mame/Apache-2.0.txt) |
| MAME | フォント Font Awesome 4.7.0（Copyright Dave Gandy 2016） | OFL-1.1 | [本文](../OFL-1.1.txt) |
| MAME | Dear ImGui | MIT | [許諾文](mame/dear-imgui.txt) |
| MAME | OpenGL のヘッダー | MIT | [許諾文](mame/khronos-gl.txt) |
| MAME | ymfm | BSD-3-Clause | [許諾文](mame/ymfm.txt) |
| MAME | tinyexr | BSD-3-Clause | [許諾文](mame/tinyexr.txt) |
| MAME（Linux・macOS 用） | SDL の yuv2rgb | BSD-3-Clause | [許諾文](sdl/yuv2rgb.txt) |
| MAME（macOS 用） | SDL の HIDAPI | HIDAPI のライセンス | [許諾文](sdl/hidapi.txt) |
| MAME（Linux 用） | SDL の X11 のキー変換、EDID、Wayland のプロトコル | MIT など | [キー変換](sdl/imKStoUCS.txt)、[EDID](sdl/edid-parse.txt)、[Wayland](sdl/wayland-protocols.txt) |
| MAME（Linux 用） | FreeType の BDF・PCF | MIT など | [BDF](freetype/bdf.txt)、[PCF](freetype/pcf.txt) |
| SDCC | `sdasz80`、`sdldz80` | GPL-3.0-or-later | [表示](sdcc/sdas.txt)、[本文](../GPL-3.0.txt) |
| SDCC | `makebin` | zlib | [許諾文](sdcc/makebin.txt) |
| SDCC、GDB | libbacktrace | BSD-3-Clause | [SDCC](libbacktrace/sdcc.txt)、[GDB](libbacktrace/gdb.txt) |
| GDB | libiberty の `bsearch_r` | BSD-3-Clause | [許諾文](libiberty/bsearch_r.txt) |
| MAME、SDCC（Windows 用） | GCC の実行時ライブラリ | GPL-3.0-or-later と GCC Runtime Library Exception 3.1 | [GPL-3.0](../GPL-3.0.txt)、[例外条項](../GCC-exception-3.1.txt) |
| MAME、SDCC（Windows 用） | mingw-w64 の実行時ライブラリ | ZPL-2.1、MIT など | [MAME](mingw-w64/runtime-msys2.txt)、[SDCC](mingw-w64/runtime-9.0.0.txt) |
| MAME、SDCC（Windows 用） | winpthreads | MIT など | [許諾文](mingw-w64/winpthreads.txt) |

## Windows 用に入れた GCC の DLL のソース

| DLL | ソース |
|---|---|
| GDB の `libstdc++-6.dll`、`libgcc_s_seh-1.dll` | Ubuntu の gcc-13 13.2.0-6ubuntu1（下の表の 3 つ）と、ビルドの手順の gcc-mingw-w64 26.1 |
| SDCC の `libstdc++-6.dll`、`libgcc_s_seh-1.dll` | GCC 6.3.0。`libgcc_s_seh-1.dll` には Fedora の mingw-gcc 6.3.0-1.fc24 でビルドした記録がある。Fedora のソースパッケージの所在は確かめていない。`libstdc++-6.dll` も同じものと推定している |
| SDCC の `libgcc_s_sjlj-1.dll` | 版を特定できない。SDCC 4.6.0 の公式の配布物に入っていたもの |

| ファイル | SHA-256 |
|---|---|
| [gcc-13_13.2.0-6ubuntu1.dsc](https://snapshot.ubuntu.com/ubuntu/20240101T000000Z/pool/main/g/gcc-13/gcc-13_13.2.0-6ubuntu1.dsc) | `49a7446a379bfa3efeafcbf7fd6fd812d7319f516aceba1806777d9c53bf4472` |
| [gcc-13_13.2.0.orig.tar.gz](https://snapshot.ubuntu.com/ubuntu/20240101T000000Z/pool/main/g/gcc-13/gcc-13_13.2.0.orig.tar.gz) | `84d4bbded73e549b2af0411691cbd7bea6a86e15796881a92518fb741cdaad2f` |
| [gcc-13_13.2.0-6ubuntu1.debian.tar.xz](https://snapshot.ubuntu.com/ubuntu/20240101T000000Z/pool/main/g/gcc-13/gcc-13_13.2.0-6ubuntu1.debian.tar.xz) | `03d3cd0699bf75c3629af27e17b0799b933a9031e14863a08e7f31a5897634bf` |
| [gcc-mingw-w64_26.1.tar.xz](http://archive.ubuntu.com/ubuntu/pool/universe/g/gcc-mingw-w64/gcc-mingw-w64_26.1.tar.xz) | `57ad0cef766683b97b37de82a16a5b69f81a28c1469512832f557bca2506c8ef` |
| [gcc-6.3.0.tar.bz2](https://sourceware.org/pub/gcc/releases/gcc-6.3.0/gcc-6.3.0.tar.bz2) | `f06ae7f3f790fbf0f018f6d40e844451e6bc3b7bc96e128e63b09825c1f8b29f` |

## そのほかのソース

どれも変更せずに使った。ビルドの手順は
[scripts/](https://github.com/hidori/arduino-core-z80/tree/c7a0c2cee55115e00e8d939aa8f274e91c4f9ee8/scripts) の
`build-sdcc.sh`、`build-mame.sh`、`build-gdb.sh`。

| 配布物 | ソース | SHA-256 |
|---|---|---|
| SDCC | [sdcc-src-4.6.0.tar.bz2](https://sourceforge.net/projects/sdcc/files/sdcc/4.6.0/sdcc-src-4.6.0.tar.bz2/download) | `5fd6a93e5997ce01756868fe35e441095cfb637894a80c262514a634094973b6` |
| MAME | [mame0289.tar.gz](https://github.com/mamedev/mame/archive/refs/tags/mame0289.tar.gz) | `0929cc749afabcef892900e10dd90bd8b05f94a7dde8f367ac6a5d2082589f84` |
| MAME（Linux 用） | [SDL2-2.32.10.tar.gz](https://github.com/libsdl-org/SDL/releases/download/release-2.32.10/SDL2-2.32.10.tar.gz) | `5f5993c530f084535c65a6879e9b26ad441169b3e25d789d83287040a9ca5165` |
| MAME（Linux 用） | [SDL2_ttf-2.24.0.tar.gz](https://github.com/libsdl-org/SDL_ttf/releases/download/release-2.24.0/SDL2_ttf-2.24.0.tar.gz) | `0b2bf1e7b6568adbdbc9bb924643f79d9dedafe061fa1ed687d1d9ac4e453bfd` |
| MAME（macOS 用） | [SDL3-3.4.22.tar.gz](https://github.com/libsdl-org/SDL/releases/download/release-3.4.22/SDL3-3.4.22.tar.gz) | `60311d7eb782ba4db8dcf29c01c25e04071973a464a31dd96016dcdbe3ec9427` |
| GDB | [gdb-18.1.tar.xz](https://ftp.gnu.org/gnu/gdb/gdb-18.1.tar.xz) | `cd9fc3fe2b47743840e42c1592d3d87f8302eb18639c0b8b4ba0898002e2348f` |
| GDB | [gmp-6.3.0.tar.xz](https://ftp.gnu.org/gnu/gmp/gmp-6.3.0.tar.xz) | `a3c2b80201b89e68616f4ad30bc66aee4927c3ce50e33929ca819d5c43538898` |
| GDB | [mpfr-4.2.2.tar.xz](https://ftp.gnu.org/gnu/mpfr/mpfr-4.2.2.tar.xz) | `b67ba0383ef7e8a8563734e2e889ef5ec3c3b898a01d00fa0a6869ad81c6ce01` |
| GDB | [expat-2.11.0.tar.xz](https://github.com/libexpat/libexpat/releases/download/R_2_11_0/expat-2.11.0.tar.xz) | `61e7614b602201c28a189dafee78f5bceaee192bbde46a930752ff09cf5542fa` |

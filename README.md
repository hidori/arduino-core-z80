# Arduino Core for Z80 PCs

Arduino IDE / Arduino CLI を使用して、Z80 搭載レトロ PC 向けの
アプリケーションを C 言語および Z80 アセンブリ言語で開発するための
Arduino Core。

最初のターゲットは **Generic CP/M**（CP/M 2.2 互換の Z80 機）。
その後、NEC PC-8001・MSX・PC-8801 などへの対応も目指す。

## 概要

本プロジェクトは、Arduino IDE / Arduino CLI の開発環境を
Z80 搭載レトロ PC で利用できるようにすることを目的とする。

Arduino の API や C++ ライブラリとの完全互換は目指さず、
Z80 の低レベル操作と、機種ごとのシステムの機能
（CP/M の BDOS など）をそのまま使うための API を提供する。

主な特徴：

- Arduino IDE 2.x / Arduino CLI に対応
- SDCC による C 言語開発
- Z80 アセンブリ言語との混在開発
- Arduino 風の `setup()` / `loop()` に対応
- ユーザー定義の `main()` にも対応
- メモリ・I/O ポートの直接操作
- レジスタを指定した ROM ルーチンの呼び出し
- 機種ごとのシステムの機能を呼ぶヘッダー（Generic CP/M では `bdos.h`）
- 機種別 Variant によるハードウェア対応

## 開発状況

**Status: Early Development**

Generic CP/M 向けに、Arduino CLI で `setup()` / `loop()` のスケッチを
.COM ファイルにビルドし、MAME 上の CP/M で実行できるところまで実装済み。
CP/M の BDOS を呼ぶ `bdos.h`（コンソール入出力など）を実装済み。
`z80.h` の API と時間管理は未実装。

## 対応機種

| 機種 | 状態 |
|---|---|
| Generic CP/M | 初期開発対象（FQBN：`Z80Core:z80:cpm`） |
| NEC PC-8001 | 将来対応候補 |
| MSX1 | 将来対応候補 |
| NEC PC-8801 | 将来対応候補 |
| SHARP X1 | 後回し |
| SHARP MZ シリーズ | 後回し |

Generic CP/M の次は、BASIC ROM を搭載した機種を優先する。

## 開発環境

| 用途 | ツール |
|---|---|
| IDE | Arduino IDE 2.x |
| ビルド | Arduino CLI |
| C コンパイラ | SDCC |
| アセンブラ | sdasz80 |
| アーカイバ | sdar |
| リンカ | SDCC / sdldz80 |
| エミュレータ | MAME（RC2014 Zed Pro ＋ RomWBW の CP/M 2.2） |

## 使用方法

リポジトリの `z80/` を Arduino IDE のスケッチブックフォルダへ手動でコピーして使う。
以下のコマンド例は、特に断りがない限り、リポジトリのルート
（`Makefile` や `README.md` があるフォルダ。`git clone` で作られたフォルダ）で実行する。

```sh
git clone https://github.com/hidori/arduino-core-z80.git
cd arduino-core-z80   # 以降、このフォルダで実行する
```

動作を確認しているのは Linux のみ（Arduino CLI 1.6.0、SDCC 4.2.0、MAME 0.264）。
Windows は試験対応（`.bat` と PowerShell のスクリプトを用意したが、Windows 上では未確認）。
macOS は未確認。

Windows では、シェルスクリプト（`xxx.sh`）の代わりに同名の `xxx.bat` を使う。
`.bat` の処理は同名の PowerShell スクリプト（`xxx.ps1`）に書いてあり、
Windows に標準で入っている PowerShell で動く。

### 1. SDCC をインストールする

SDCC（`sdcc`、`sdasz80`、`sdar`、`makebin`）をインストールし、PATH を通す。

```sh
sudo apt install sdcc   # Ubuntu / Debian の例（実行場所はどこでもよい）
```

Windows では、[SDCC](https://sdcc.sourceforge.net/) の Windows 版をインストールし、
インストーラーで PATH に追加する。

PATH を通さない場合は、コピー先の Core の `platform.local.txt`
（`hardware/Z80Core/z80/platform.local.txt`）に SDCC の場所を書く（末尾の区切り文字が必要）。

```
compiler.path=/opt/sdcc/bin/
```

Windows の例：

```
compiler.path=C:/Program Files/SDCC/bin/
```

### 2. Core をコピーする

スケッチブックフォルダ（Arduino IDE の「ファイル → 基本設定」の「スケッチブックの場所」）の
`hardware/Z80Core/z80/` に、リポジトリの `z80/` の中身をコピーする。
スケッチブックフォルダが `~/Arduino` の場合の例（リポジトリのルートで実行する）：

```sh
mkdir -p ~/Arduino/hardware/Z80Core/z80
cp -r z80/. ~/Arduino/hardware/Z80Core/z80/
```

Windows（コマンドプロンプト）で、スケッチブックフォルダが `%USERPROFILE%\Documents\Arduino` の場合の例：

```bat
xcopy /E /I /Y z80 "%USERPROFILE%\Documents\Arduino\hardware\Z80Core\z80"
```

OneDrive でドキュメントを同期している場合、スケッチブックフォルダは
`%USERPROFILE%\OneDrive\Documents\Arduino` のようになる。
Arduino IDE の「スケッチブックの場所」に表示されるフォルダを使う。

コピー後、Arduino IDE を再起動する。

### 3. ボードを選んでビルドする

1. 「ツール → ボード → Z80 Core」から「Generic CP/M」を選ぶ。
2. 「スケッチ → コンパイル済みバイナリをエクスポート」を実行する。
3. スケッチフォルダの `build/Z80Core.z80.cpm/<スケッチ名>.ino.com` に .COM ファイルができる。

Arduino CLI の場合（実行場所はどこでもよい。`<スケッチのフォルダ>` は `.ino` ファイルがあるフォルダ）：

```sh
arduino-cli compile -b Z80Core:z80:cpm --export-binaries <スケッチのフォルダ>
```

### 4. MAME で実行する

MAME と Python 3 をインストールし、ROM（RomWBW、AGPL-3.0）を取得してから、
`scripts/run-cpm.sh` で .COM ファイルを実行する（リポジトリのルートで実行する）。

```sh
sudo apt install mame python3 curl unzip   # Ubuntu / Debian の例
make tools                                 # ROM をリポジトリの .tools/roms に取得する
scripts/run-cpm.sh <スケッチのフォルダ>/build/Z80Core.z80.cpm/HelloWorld.ino.com
```

Windows では、[MAME](https://www.mamedev.org/) と [Python 3](https://www.python.org/) をインストールし、
`mame` と `python` を PATH に追加しておく（PATH に追加しない場合は、環境変数 `MAME` / `PYTHON` でコマンドを指定する）。

```bat
scripts\fetch-romwbw.bat
scripts\run-cpm.bat <スケッチのフォルダ>\build\Z80Core.z80.cpm\HelloWorld.ino.com
```

MAME のシリアル端末に `Boot Selection?` と表示されたら `C` を押す（ROM の CP/M 2.2 が起動する）。
.COM ファイルは C: ドライブに、ファイル名の先頭 8 文字を大文字にした名前で入っている。

```
B>C:HELLOWOR
HELLO, CP/M!
```

`scripts/run-cpm.sh`（`scripts\run-cpm.bat`）の 2 番目以降の引数は MAME にそのまま渡す。
たとえば `-debug` を付けると MAME のデバッガ付きで起動する。

## テスト

`tests/cpm/` のスケッチを Arduino CLI でビルドし、MAME で実行して、
シリアルコンソールの出力を確かめる（Python 3 が必要）。
あわせて、Core 同梱ライブラリのサンプル（`z80/libraries/*/examples/`）がビルドできることも確かめる。
ROM はリポジトリ・CI に置かず、`make tools` で .gitignore 済みの `.tools/roms` に取得する。

リポジトリのルートで実行する。

```sh
make tools   # ROM をリポジトリの .tools/roms に取得する（初回のみ）
make test    # E2E テスト
```

Windows では make を使わず、次のように実行する（Arduino CLI・MAME・Python 3 を PATH に追加しておく）。

```bat
scripts\fetch-romwbw.bat
python scripts\test-cpm.py
```

## 構成

Arduino CLI の Platform Specification に従い、
以下の要素で Arduino Core を構成する予定。

ベンダー名は `Z80Core`、アーキテクチャ名は `z80` とする
（FQBN：`Z80Core:z80:<ボード名>`）。
リポジトリでは `z80/` 以下に Core 一式を置く。

```
Z80Core/z80/
├── platform.txt        ビルド・アップロードのレシピ定義
├── boards.txt          ボード定義
├── programmers.txt     書き込み手段の定義（任意）
├── keywords.txt        IDE のシンタックスハイライト（任意）
├── cores/z80/          Core（スタートアップ、デフォルト main()、z80.h 等）
├── tools/              SDCC を Arduino CLI から呼ぶためのラッパー
├── variants/cpm/       Generic CP/M Variant（.COM 用スタートアップ）
└── libraries/          同梱ライブラリ（BDOS：CP/M の BDOS を呼ぶ bdos.h とサンプル）
```

主な構成要素：

| 要素 | 内容 |
|---|---|
| `platform.txt` | SDCC によるコンパイル・アセンブル・アーカイブ・リンク、プリプロセス、実行形式変換、サイズ表示、アップロードのレシピ |
| `boards.txt` | ボード名、Core / Variant の指定、ロードアドレス等のビルドパラメータ、最大サイズ |
| `cores/z80/` | `Arduino.h`（スケッチに自動インクルードされる）、スタートアップコード、デフォルト `main()`、`z80.h` の実装 |
| `variants/<機種>/` | スタートアップコード、時間管理の機種依存部分、メモリマップ定義 |
| `libraries/` | 機種のシステムの機能を呼ぶライブラリ（Generic CP/M では `BDOS`）とそのサンプル |
| 変換ツール | SDCC の出力（Intel HEX）から `.hex` / `.bin` を生成（初期目標） |
| パッケージインデックス | Boards Manager 用の `package_<vendor>_index.json` と SDCC 等のツール配布 |

Arduino CLI はスケッチを C++ として扱う前提で設計されているため、
`.ino` の C 言語としてのコンパイルやオブジェクト形式の違いなど、
SDCC との差異を `platform.txt` とツールで吸収する必要がある。

## サンプル

サンプルスケッチは、Core 同梱ライブラリの `examples/` にある。
Arduino IDE では、Z80 Core のボードを選んでいるときに「ファイル → スケッチ例」から開ける。

| スケッチ | 内容 |
|---|---|
| [`BDOS/HelloWorld`](z80/libraries/BDOS/examples/HelloWorld/HelloWorld.ino) | Generic CP/M で文字列を表示して、CP/M に戻る |

```c
#include <bdos.h>

void setup(void)
{
    c_writestr("HELLO, CP/M!\r\n$");
    p_termcpm();
}

void loop(void)
{
}
```

### BDOS ライブラリ（bdos.h、Generic CP/M）

CP/M 2.2 の BDOS を呼ぶ関数。関数名は BDOS の機能の略称を小文字にしたもの。
詳しくは [`z80/libraries/BDOS/src/bdos.h`](z80/libraries/BDOS/src/bdos.h) のコメントを参照。
Core に同梱しているので、インストールは不要（`#include <bdos.h>` で使える）。
スケッチで使わない関数は .COM に含まれない。

| 関数 | BDOS 機能 | 内容 |
|---|---|---|
| `unsigned int bdos(unsigned char func, unsigned int de)` | 任意 | 機能 func を DE = de で呼び、HL を返す |
| `void p_termcpm(void)` | 0 | プログラムを終了して CP/M に戻る |
| `char c_read(void)` | 1 | コンソールから 1 文字入力（エコーあり） |
| `void c_write(char c)` | 2 | コンソールに 1 文字出力 |
| `char c_rawio(unsigned char e)` | 6 | 直接入出力（e = 0xFF で入力。入力がなければ 0） |
| `void c_writestr(const char *s)` | 9 | `$` で終わる文字列を出力 |
| `void c_readstr(unsigned char *buf)` | 10 | 1 行入力（buf[0] に最大文字数、buf[1] に入力文字数） |
| `unsigned char c_stat(void)` | 11 | 入力があれば 0 以外 |
| `unsigned int s_bdosver(void)` | 12 | バージョン番号（CP/M 2.2 は 0x0022） |

`main()` や `loop()` から戻らずに CP/M に戻るときは `p_termcpm()` を呼ぶ。
コマンド行の引数（0080h 以降）は、`z80.h`（未実装）の `peek` で読む想定。
それまではポインタで直接読む（例：`*(unsigned char *)0x80` が文字数、0081h 以降が文字列）。

## 参考資料

- [Arduino CLI Platform Specification](https://docs.arduino.cc/arduino-cli/platform-specification/)
- [Arduino CLI Sketch Build Process](https://docs.arduino.cc/arduino-cli/sketch-build-process/)
- [Arduino CLI Sketch Specification](https://docs.arduino.cc/arduino-cli/sketch-specification/)
- [Arduino Language Reference](https://docs.arduino.cc/language-reference/)
- [SDCC](https://sdcc.sourceforge.net/)
- [Sduino](https://github.com/tenbaht/sduino/)

## ライセンス

[Apache License 2.0 with LLVM Exception](LICENSE)
（SPDX: `Apache-2.0 WITH LLVM-exception`）

Copyright 2026 Hiroaki SHIBUKI

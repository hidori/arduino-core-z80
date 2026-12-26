# Arduino Core for Z80 PCs

Arduino IDE / Arduino CLI を使用して、Z80 搭載レトロ PC 向けの
アプリケーションを C 言語および Z80 アセンブリ言語で開発するための
Arduino Core です。

## 概要

Arduino の API や C++ ライブラリとの完全互換は目指さず、
Z80 の低レベル操作と、機種ごとのシステムの機能
（CP/M の BDOS や BASIC ROM など）をそのまま使うための API を提供する。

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

### 実装状況（Generic CP/M）

- 実装済み
  - Arduino CLI / IDE で、`setup()` / `loop()` のスケッチを .COM ファイルにビルド
  - MAME 上の CP/M で実行
  - MAME 上のプログラムを GDB で C のソース行単位でデバッグ（IDE の「デバッグを開始」にも対応）
  - CP/M の BDOS を呼ぶ `bdos.h`（コンソール入出力など）
- 未実装
  - `z80.h` の API
  - 時間管理

### 動作確認の状況

| | Linux | Windows | macOS（Apple Silicon） |
|---|---|---|---|
| ボードマネージャの URL からのインストールと、Core の更新 | 確認済み | 確認済み | 確認済み |
| ビルド（.COM の出力） | 確認済み | 確認済み | 確認済み |
| MAME での実行 | 確認済み | 確認済み | 確認済み |
| GDB でのデバッグ | 確認済み | 確認済み | 確認済み |
| 確認した環境 | Ubuntu 24.04・26.04 | Windows Server 2022・2025 | macOS 15・26・27 |

- Arduino CLI 1.6.0 を使い、GitHub Actions で確認した（SDCC 4.6.0、MAME 0.289、GDB 18.1）。デバッグは、「デバッグを開始」と同じ引数で MAME と GDB を起動して確認した。
- Debian 13、Fedora 45、Arch Linux、openSUSE Tumbleweed でも、Core の更新以外を確認した。
- Arduino IDE 2.3.11 の画面操作も、Ubuntu 24.04・26.04、Windows Server 2025、macOS 15・26・27 で確認した。
  - ボードマネージャでのインストール、「検証」、「書き込み」
  - デバッグ画面の開始、ブレークポイント、変数の表示、ステップ実行、続行、一時停止、再起動、停止

## 対応機種

| 機種 | FQBN | 状態 |
|---|---|---|
| Generic CP/M | `Z80Core:z80:cpm` | 初期開発対象 |
| NEC PC-8001 | － | 将来対応候補 |
| NEC PC-8801 | － | 将来対応候補 |

## 使用方法

### 1. Core をインストールする

1. Arduino IDE の「ファイル → 基本設定」の「追加のボードマネージャの URL」に、次の URL を追加する。

   ```
   https://github.com/hidori/arduino-core-z80/releases/download/boards-manager/package_z80core_index.json
   ```

2. 「ツール → ボード → ボードマネージャ」で「Z80 Core」を検索し、インストールする。

Arduino CLI の場合：

```sh
arduino-cli config add board_manager.additional_urls https://github.com/hidori/arduino-core-z80/releases/download/boards-manager/package_z80core_index.json
arduino-cli core update-index
arduino-cli core install Z80Core:z80
```

Core が使うツール（SDCC、MAME、GDB、Python 3）は、インストールのときに、次の配布元から自動でダウンロードされる。
Homebrew や MSYS2 をインストールする必要はなく、管理者の権限も使わない。

| | Windows | macOS | Linux |
|---|---|---|---|
| 対応する環境 | x86_64 | Apple Silicon、macOS 15 以降 | x86_64、Ubuntu 24.04 以降（glibc 2.39 以降） |
| SDCC 4.6.0、GDB 18.1、Python 3 の配布元 | [MSYS2](https://www.msys2.org/) | [Homebrew](https://brew.sh/) | [Homebrew](https://brew.sh/) |
| MAME 0.289 の配布元 | [MAME 公式](https://www.mamedev.org/release.html) | [Homebrew](https://brew.sh/) | [Homebrew](https://brew.sh/) |
| ダウンロードする大きさ | 約 180 MB | 約 220 MB | 約 450 MB |

- ダウンロードするファイルの一覧は [`z80/tools/tools.txt`](z80/tools/tools.txt) にある。ファイルは SHA-256 で確かめてから使う。
- インストールのときにダウンロードできなかった場合と、端末以外から Arduino CLI を実行した場合は、最初のビルドのときにダウンロードする。
- Core を更新しても、ツールの版が同じならダウンロードし直さない。
- Linux では、`curl` と `unzip` コマンド、OpenGL と libgomp のライブラリが必要（Ubuntu・Debian では `sudo apt install curl unzip libgl1 libegl1 libgomp1`）。

#### 手動でコピーした Core がある場合

スケッチブックフォルダに `hardware/Z80Core/z80` があると、ボードマネージャでインストールした Core より優先して使われる。
ボードマネージャの Core を使うときは、このフォルダを削除する。

### 2. ROM の取得

MAME での実行に使う次の 2 つは、最初のビルドのときに自動で取得する（インターネット接続が必要）。

| 取得するもの | 用途 |
|---|---|
| RC2014 Pro の ROM（`24886009.bin`） | MAME での実行 |
| CP/M 2.2 のシステムトラック（`cpm22-systrack.bin`） | MAME での実行（CF カードのイメージの作成） |

置き場所は次のとおり。Core を更新しても残る。

| OS | ROM フォルダ |
|---|---|
| Windows | `%LOCALAPPDATA%\Z80Core\roms` |
| macOS | `~/Library/Application Support/Z80Core/roms` |
| Linux | `~/.local/share/Z80Core/roms`（`XDG_DATA_HOME` があれば、その下の `Z80Core/roms`） |

どちらも RC2014 の公式リポジトリ（[RC2014Z80/RC2014](https://github.com/RC2014Z80/RC2014)）から取得する。
システムトラックは、公式の CP/M 2.2 の CF イメージ（`CPM/SIO2/CPM Inc Transient Apps SIO2.img.zip`）の先頭 1 トラック（CP/M 2.2 と Grant Searle 氏の CBIOS）である。
ライセンスが明確でない（CBIOS は非商用に限る）ため、このリポジトリにも、配布する Core にも入れていない。

### 3. ボードを選んでビルドする

1. 「ツール → ボード → Z80 Core」から「Generic CP/M」を選ぶ。
2. 「スケッチ → コンパイル済みバイナリをエクスポート」を実行する。
3. スケッチフォルダの `build/Z80Core.z80.cpm/<スケッチ名>.ino.com` に .COM ファイルができる。

Arduino CLI の場合（実行場所はどこでもよい。`<スケッチのフォルダ>` は `.ino` ファイルがあるフォルダ）：

```sh
arduino-cli compile -b Z80Core:z80:cpm --export-binaries <スケッチのフォルダ>
```

### 4. MAME で実行する

Arduino IDE で「スケッチ → 書き込み」を実行すると、MAME が起動する（ポートの選択は不要）。
Arduino CLI の場合（実行場所はどこでもよい）：

```sh
arduino-cli upload -b Z80Core:z80:cpm <スケッチのフォルダ>
```

MAME の自動入力で、ROM のモニタから CF カードの CP/M 2.2 が起動し、プログラムが実行される。
.COM ファイルは A: ドライブに、ファイル名の先頭 8 文字を大文字にした名前で入っている。

```
A>HELLOWOR
HELLO, CP/M!
```

「ツール → MAME デバッガ」で、MAME の起動方法を選べる。

| 選択肢 | 内容 |
|---|---|
| なし | 通常どおり起動する |
| MAME 内蔵デバッガ | MAME のデバッガ画面付きで起動する（`-debug`） |
| gdbstub（ポート 23946） | GDB の接続を待ってから動き出す（「5. GDB でデバッグする」の「コマンドラインでデバッグする」を参照） |

「書き込み」を使わずに .COM ファイルを実行するときは、Core の `tools/run-cpm.sh`
（Windows では `tools\run-cpm.bat`）に .COM ファイルを渡す。

- .COM ファイルより後の引数は、MAME にそのまま渡す。
- .COM ファイルより前に `--mame=<コマンド>`、`--rom-dir=<ROM フォルダ>`、`--python=<コマンド>` を書くと、MAME のコマンド、ROM フォルダ、Python を指定できる（環境変数より優先する）。

### 5. GDB でデバッグする

MAME の gdbstub に GDB を接続して、C のソース行単位でデバッグする
（ブレークポイント、ステップ実行、バックトレース、変数・レジスタ・メモリの表示）。
SDCC は Z80 の ELF を出力できないため、ビルド時に SDCC のデバッグ情報から
GDB 用の ELF（`<スケッチ名>.ino.elf`）を作る（Python 3 が必要。標準ライブラリだけを使う）。

#### GDB

Core と一緒にインストールされた GDB を使う。
別の GDB を使うときは、「[設定](#設定)」の方法で指定する。
GDB 15.1 にはバックトレースで内部エラーになる不具合があるため、18.1 以降を使う。

#### Arduino IDE でデバッグする

1. 「スケッチ → 検証・コンパイル」を実行する。ソースを直したときも、もう一度実行する（「デバッグを開始」はビルドしない）。
2. ブレークポイントを置く。
3. 「デバッグを開始」を実行する。MAME が起動し、プログラムが実行されて、置いたブレークポイントで止まる（置かなければ止まらない）。
4. 「デバッグを停止」を実行すると、MAME も終了する。

デバッグ中に、同じスケッチで「デバッグを開始」をもう一度実行しても、MAME は 1 つしか起動しない。

- プログラムが同じなら、デバッグ中のものをそのまま続ける（新しいほうは、何もせずに終わる）。
- 前のデバッグが起動の途中なら、前の MAME を終了し、始めからやり直す。
- ソースを直して「検証・コンパイル」した後なら、前の MAME を終了し、新しいプログラムで始める。

MAME のウィンドウを閉じると、デバッグも終わる。

「書き込み」と「ツール → MAME デバッガ」の設定は使わない。

#### コマンドラインでデバッグする

ビルドフォルダの `.gdb` ファイル（MAME に接続するための設定）を読み込んで GDB を起動し、
`mame` コマンドで接続する。

```sh
z80-unknown-elf-gdb -x <ビルドフォルダ>/<スケッチ名>.ino.gdb <ビルドフォルダ>/<スケッチ名>.ino.elf
(gdb) mame
(gdb) break setup
(gdb) continue
```

#### ビルドで出力するファイル

ほかのデバッガやツールで使えるよう、SDCC が出力できる情報はすべてビルドフォルダに残す。
「コンパイル済みバイナリをエクスポート」では、ビルドフォルダ直下の `<スケッチ名>.ino.*` がスケッチフォルダにコピーされる。

| ファイル | 内容 |
|---|---|
| `<スケッチ名>.ino.com` | 実行形式（CP/M の .COM） |
| `<スケッチ名>.ino.ihx` / `.hex` | Intel HEX |
| `<スケッチ名>.ino.map` / `.noi` | リンクマップ、シンボルとアドレスの一覧 |
| `<スケッチ名>.ino.cdb` | SDCC のデバッグ情報（C のソース行・関数・変数の型とアドレス） |
| `<スケッチ名>.ino.elf` | GDB 用の ELF（`.cdb` などから変換したもの） |
| `<スケッチ名>.ino.gdb` | MAME の gdbstub に接続するための GDB の設定 |
| サブフォルダの `.rst` / `.lst` / `.adb` / `.asm` | アドレスを確定させたリスト（スケッチと crt0 の分）、ソースごとのリスト・デバッグ情報・アセンブリ |
| サブフォルダの `.dump*` | SDCC の中間コード（最適化の段階ごと） |

#### 制限

- MAME 0.289 以前の gdbstub は、レジスタの定義が GDB の期待と合わない。`.gdb` ファイルが、接続の直後に定義を差し替える。
- 接続の直後は、ROM のモニタが 0000h〜7FFFh で動いている。`.gdb` ファイルは、CP/M の CCP（D000h）に来るまで実行してから止まる。そのため、CP/M の起動後に接続し直した場合は、プログラムが終わって CCP に戻るまで止まらない。
- 最適化で値が残っていない変数は、`<optimized out>` と表示する。使い終わった変数や、まだ値を入れていない変数に多い。
- `return f(x);` のように、最後に関数を呼んで戻る行では、ステップオーバーでも `f` の中に入ることがある（SDCC が、呼び出しを `jp` に変えるため）。ステップアウトで、呼び出し元に戻る。
- `while` などの後が、引数のない関数の呼び出し 1 つか、関数の終わりの `}` だけのとき、その行では止まらずに先へ進むことがある（SDCC が、ループの条件と合わせて条件付きの命令 1 つにするため）。
- `if` などの後が、計算のない `return` か、関数の終わりの `}` だけのとき、その行では止まらずに呼び出し元に戻ることがある（SDCC が、そこへのジャンプを `ret` に変えるため）。
- ステップアウトしたときに、関数の戻り値は表示しない。
- 引数とローカル変数を区別しない（SDCC のデバッグ情報に区別がないため）。

## サンプル

サンプルスケッチは、Core 同梱ライブラリの `examples/` にある。
Arduino IDE では、Z80 Core のボードを選んでいるときに「ファイル → スケッチ例」から開ける。

| スケッチ | 内容 |
|---|---|
| [`BDOS/HelloWorld`](z80/libraries/BDOS/examples/HelloWorld/HelloWorld.ino) | Generic CP/M で文字列を表示して、CP/M に戻る |
| [`BDOS/UserMain`](z80/libraries/BDOS/examples/UserMain/UserMain.ino) | Generic CP/M で、`setup()` / `loop()` の代わりに `main()` から始まり、文字列を表示して、CP/M に戻る |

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

## ライブラリ

### BDOS（bdos.h、Generic CP/M）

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

## 設定

ボードマネージャでインストールした場合、設定は不要。
別のツールやフォルダを使うときは、環境変数か、Core のフォルダの `platform.local.txt` で指定する。

- ボードマネージャで Core を更新すると、`platform.local.txt` は Core の古いフォルダごと削除される。更新後も残したい設定は、環境変数で指定する。
- どれも Z80 Core 独自の設定で、MAME などのツールの設定や環境変数ではない（MAME の `mame.ini` の `rompath` は使わない）。
- 両方を指定した場合は、platform.local.txt を優先する。
- make では、環境変数をリポジトリの `.env` にも書ける（`.env.example` を参照）。

| 指定するもの | platform.local.txt | 環境変数 | 指定しない場合 | 使う場面 |
|---|---|---|---|---|
| SDCC のフォルダ（末尾の区切り文字が必要） | `compiler.path` | － | 一緒にインストールされた SDCC、なければ PATH から探す | ビルド |
| MAME のコマンド | `tools.mame.mame` | `Z80CORE_MAME` | 一緒にインストールされた MAME、なければ PATH の `mame`（Linux / macOS では、なければ `/usr/games/mame`） | MAME での実行、テスト |
| MAME の ROM フォルダ | `tools.mame.rom_dir` | `Z80CORE_ROM_DIR` | 「2. ROM の取得」の場所 | MAME での実行、テスト、ROM の取得 |
| Python 3 のコマンド | `tools.mame.python` | `Z80CORE_PYTHON` | 一緒にインストールされた Python 3、なければ Linux / macOS では `python3`、Windows では `python`、なければ `py -3` | MAME での実行、GDB 用の ELF の作成 |
| GDB（IDE のデバッグ） | `debug.cortex-debug.custom.gdbPath` | － | 一緒にインストールされた GDB、なければ Core の `tools/deps/bin/z80-unknown-elf-gdb` | IDE でのデバッグ |
| GDB（テスト） | － | `Z80CORE_GDB` | IDE のデバッグと同じ GDB | テスト |
| `make deploy`（WSL から Windows 側のスケッチブックへ Core をコピー）の配置先（WSL のパス） | － | `Z80CORE_SKETCHBOOK_DIR` | Arduino IDE の設定から自動検出 | `make deploy` |

ROM フォルダには、MAME の既定のレイアウト（`<ROM フォルダ>/rc2014pro/24886009.bin`）で ROM を置く。CP/M 2.2 のシステムトラックも同じ場所（`<ROM フォルダ>/rc2014pro/cpm22-systrack.bin`）に置く。

### Linux / macOS

platform.local.txt の例：

```
compiler.path=/opt/sdcc/bin/
tools.mame.mame=/opt/mame/mame
tools.mame.rom_dir=/opt/mame/roms
tools.mame.python=/usr/local/bin/python3
debug.cortex-debug.custom.gdbPath=/opt/gdb/bin/z80-unknown-elf-gdb
```

### Windows

platform.local.txt の例：

```
compiler.path=C:/Program Files/SDCC/bin/
tools.mame.mame=C:/MAME/mame.exe
tools.mame.rom_dir=C:/MAME/roms
tools.mame.python=C:/Python313/python.exe
debug.cortex-debug.custom.gdbPath=C:/gdb/bin/z80-unknown-elf-gdb.exe
```

## リポジトリの Core を使う

Core を開発するときは、リポジトリの `z80/` を Arduino IDE のスケッチブックフォルダへコピーして使う。
コマンドは、リポジトリのルート（`Makefile` や `README.md` があるフォルダ）で実行する。

SDCC、MAME、Python 3 をインストールし、PATH に追加しておく。PATH に追加しない場合は、「[設定](#設定)」の方法で場所を指定する。
GDB は、最初のビルドのときに Core の `tools/deps` に取得する。

### Linux / macOS

スケッチブックフォルダが `~/Arduino` の場合の例：

```sh
make tools
mkdir -p ~/Arduino/hardware/Z80Core/z80
cp -R z80/. ~/Arduino/hardware/Z80Core/z80/
```

### Windows

スケッチブックフォルダが `%USERPROFILE%\Documents\Arduino` の場合の例：

```bat
z80\tools\fetch-rc2014.bat
z80\tools\fetch-tools.bat gdb
xcopy /E /I /Y z80 "%USERPROFILE%\Documents\Arduino\hardware\Z80Core\z80"
```

## テスト

リポジトリの Core で、次のことを確かめる。

- `tests/cpm/` のスケッチと、Core 同梱ライブラリのサンプル（`z80/libraries/*/examples/`）を、警告なしでビルドできる。
- MAME の CP/M で実行した出力が、`expected.txt` と完全に同じになる（サンプルの分は `tests/examples/`）。
- 「書き込み」で MAME が起動し、プログラムの出力が画面に出る。
- GDB が表示する行が、C のソースの行と合う。
- 「デバッグを開始」と同じ方法で MAME と GDB を起動し、デバッグ画面の操作ができる。
- 「[設定](#設定)」の値が使われる。
- ツールや ROM を取得できないときは、理由を示して失敗する。

確かめられなかった項目は、飛ばさずに失敗にする（MAME・ROM・GDB がないときも）。

テストの間、MAME の画面と音は使わない。
作るファイルは `build/test-cpm/` に置き、スケッチブックや、Arduino と MAME の設定は変えない（ビルドが取得する GDB と ROM、デバッグ中であることを示す `debug.lock` は、通常と同じ場所に置く）。

Arduino CLI と、「[リポジトリの Core を使う](#リポジトリの-core-を使う)」のツールを使う。ROM と GDB は、最初のビルドのときに取得する。
1 行ずつ実行する項目では、SDCC の版で結果が変わるため、Boards Manager でインストールされる版の SDCC を `build/test-cpm/` に取得して使う。

### Linux / macOS

make で実行する。

```sh
make test
```

一部の項目だけを確かめるときは、項目の名前か、名前の `/` より後を指定する。

```sh
make test TESTS="実行/HelloWorld 操作"
```

### Windows

スクリプトで実行する（make は使わない）。

```bat
python scripts\test-cpm.py
```

一部の項目だけを確かめるときは、項目の名前か、名前の `/` より後を指定する。

```bat
python scripts\test-cpm.py 実行/HelloWorld 操作
```

### 自動テスト

main に push すると、GitHub Actions（`.github/workflows/package.yml`）が、Windows・macOS・Linux で次のことを確かめる。

- リポジトリの Core（上と同じテスト）と、「[リポジトリの Core を使う](#リポジトリの-core-を使う)」の手順
- ボードマネージャでのインストール、ビルド、書き込み、デバッグ、Core の更新（`scripts/test-package.py`）
- Arduino IDE の画面でのインストール、検証、書き込み、デバッグ（`scripts/test-ide.js`）

## 構成

Arduino CLI の Platform Specification に従って Arduino Core を構成する。
ベンダー名は `Z80Core`、アーキテクチャ名は `z80`（FQBN は `Z80Core:z80:<ボード名>`）。
リポジトリでは `z80/` 以下に Core 一式を置く。

```
Z80Core/z80/
├── platform.txt        ビルド・書き込み・デバッグのレシピ定義
├── boards.txt          ボード定義
├── cores/z80/          Core（Arduino.h、デフォルト main()）
├── variants/cpm/       Generic CP/M Variant（.COM 用スタートアップ）
├── libraries/          同梱ライブラリ（BDOS：CP/M の BDOS を呼ぶ bdos.h とサンプル）
└── tools/              SDCC のラッパー、ELF の変換ツール、MAME の起動スクリプト、ツールと ROM の取得スクリプト（deps/ にツールを置く）
```

| 要素 | 内容 |
|---|---|
| `platform.txt` | SDCC によるコンパイル・アセンブル・アーカイブ・リンク、プリプロセス、実行形式変換、サイズ表示、書き込み（MAME の起動）、デバッグのレシピ |
| `boards.txt` | ボード名、Core / Variant の指定、ロードアドレス等のビルドパラメータ、最大サイズ、MAME デバッガのメニュー |
| `cores/z80/` | `Arduino.h`（スケッチに自動インクルードされる）、デフォルト `main()` |
| `variants/<機種>/` | スタートアップコード（今後、時間管理の機種依存部分、メモリマップ定義） |
| `libraries/` | 機種のシステムの機能を呼ぶライブラリ（Generic CP/M では `BDOS`）とそのサンプル |
| `tools/` | SDCC のラッパー（`sdcc.sh` / `sdcc.bat`）、GDB 用 ELF の変換ツール、MAME の起動スクリプト（`run-cpm.sh` / `run-cpm.bat`、デバッグ用の `mame-gdbserver.sh` / `mame-gdbserver.ps1` / `mame-gdbserver.py`）、ROM の取得スクリプト（`fetch-rc2014.sh` / `fetch-rc2014.bat`）、ツールの取得スクリプト（`fetch-tools.sh` / `fetch-tools.bat`）とその一覧（`tools.txt`）、取得したツール（`deps/`） |

今後追加する予定のもの。

- `cores/z80/` の `z80.h`

Arduino CLI はスケッチを C++ として扱う前提で設計されているため、
`.ino` の C 言語としてのコンパイルやオブジェクト形式の違いなど、
SDCC との差異を `platform.txt` とツールで吸収している。

使うツール。

| 用途 | ツール |
|---|---|
| IDE | Arduino IDE 2.x |
| ビルド | Arduino CLI |
| C コンパイラ | SDCC |
| アセンブラ | sdasz80 |
| アーカイバ | sdar |
| リンカ | SDCC / sdldz80 |
| エミュレータ | MAME（RC2014 Pro ＋ RC2014 公式の CP/M 2.2） |
| デバッガ | GDB（Z80 対応） |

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

次のものは、ライセンスが異なる。

| 対象 | ライセンス |
|---|---|
| [`z80/variants/cpm/crt0.s`](z80/variants/cpm/crt0.s)（SDCC の `crt0.s` と同じ処理を含む） | GPL-2.0-or-later とリンク例外 |
| インストールのときにダウンロードされるツール | それぞれのツールのライセンス |

`crt0.s` と SDCC のライブラリはリンク例外付きなので、この Core で作ったプログラムに GPL は及ばない。

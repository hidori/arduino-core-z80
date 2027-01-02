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
- 機種ごとのシステムの機能を呼ぶヘッダー（CP/M では `bdos.h`）
- 機種別 Variant によるハードウェア対応

## 開発状況

**Status: Early Development**

### 実装状況（CP/M）

- 実装済み
  - Arduino CLI / IDE で、`setup()` / `loop()` のスケッチを .COM ファイルにビルド
  - MAME 上の CP/M で実行
  - MAME 上のプログラムを GDB で C のソース行単位でデバッグ（IDE の「デバッグの開始」にも対応）
  - CP/M の BDOS を呼ぶ `bdos.h`（コンソール入出力など）
  - `Arduino.h` の型・定数・関数のうち、機種に依存しないもの（`byte`、`min()`、`map()`、`random()` など）
- 未実装
  - `z80.h` の API
  - 時間管理

### 動作確認の状況

| | Linux | Windows | macOS（Apple Silicon） |
|---|---|---|---|
| ボードマネージャでのインストールと、Core の更新（公開前のパッケージ） | 確認済み | 確認済み | 確認済み |
| ビルド（.COM の出力） | 確認済み | 確認済み | 確認済み |
| MAME での実行 | 確認済み | 確認済み | 確認済み |
| GDB でのデバッグ | 確認済み | 確認済み | 確認済み |
| 確認した環境 | Ubuntu 24.04・26.04 | Windows Server 2022・2025 | macOS 15・26・27 |

- Arduino CLI 1.6.0 を使い、GitHub Actions で確認した（SDCC 4.6.0、MAME 0.289、GDB 18.1）。デバッグは、「デバッグの開始」と同じ引数で MAME と GDB を起動して確認した。
- ボードマネージャの項目は、リポジトリから作ったパッケージを、テストする PC の中で配って確認した（まだ公開していないため）。
- Debian 13、Fedora 45、Arch Linux、openSUSE Tumbleweed でも、Core の更新以外を確認した。
- Arduino IDE 2.3.11 の画面操作も、Ubuntu 24.04・26.04、Windows Server 2025、macOS 15・26・27 で確認した。
  - ボードマネージャでのインストール、「検証」、「書き込み」
  - デバッグ画面の開始、ブレークポイント、変数の表示、ステップ実行、続行、一時停止、再起動、停止

## 対応機種

| 機種 | FQBN | 状態 |
|---|---|---|
| CP/M | `Z80Core:z80:cpm` | 初期開発対象 |
| PC-8001 | － | 将来対応候補 |
| PC-8801 | － | 将来対応候補 |

## 使用方法

### 1. Core をインストールする

ボードマネージャからは、まだインストールできない（公式のボードマネージャに登録していないため）。
今は、「[リポジトリの Core を使う](#リポジトリの-core-を使う)」の手順でインストールする。

#### ボードマネージャからのインストール（公式のボードマネージャに登録した後）

「ツール → ボード → ボードマネージャ」で「Z80 Core」を検索し、インストールする。

Arduino CLI の場合：

```sh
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

- ダウンロードするファイルの一覧は [`tools/tools.txt`](tools/tools.txt) にある。ファイルは SHA-256 で確かめてから使う。
- インストールのときにダウンロードできなかった場合と、端末以外から Arduino CLI を実行した場合は、最初のビルドのときにダウンロードする。
- Core を更新しても、ツールの版が同じならダウンロードし直さない。
- Linux では、`curl` と `unzip` コマンド、OpenGL と libgomp のライブラリが必要（Ubuntu・Debian では `sudo apt update && sudo apt install curl unzip libgl1 libegl1 libgomp1`）。

#### 手動で入れた Core がある場合

次のフォルダに、手動で入れた Core（`make deploy` でコピーしたものも含む）があるときは、ボードマネージャでインストールする前に削除する。

- スケッチブックフォルダの `hardware/Z80Core/z80`：残っていると、`arduino-cli core install` は「Platform 'Z80Core:z80' not found」と表示して失敗する。
- Arduino15 フォルダの `packages/Z80Core/hardware/z80`：同じ版が残っていると、「already installed」と表示して、何もインストールしない。

両方に Core があるときは、Arduino15 フォルダの Core が使われる。ただし、版が同じときは、スケッチブックフォルダの Core が使われる。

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

1. 「ツール → ボード → Z80 Core」から「CP/M」を選ぶ。
2. 「スケッチ → コンパイル済みバイナリをエクスポート」を実行する。
3. スケッチフォルダの `build/Z80Core.z80.cpm/<スケッチ名>.ino.com` に .COM ファイルができる。

Arduino CLI の場合（実行場所はどこでもよい。`<スケッチのフォルダ>` は `.ino` ファイルがあるフォルダ）：

```sh
arduino-cli compile -b Z80Core:z80:cpm --export-binaries <スケッチのフォルダ>
```

プログラム・変数・スタックは、同じメモリー（0100h から CP/M の BDOS の手前まで、55,046 バイト）に入る。
プログラムだけの上限は、CP/M が .COM ファイルを読み込める 52,864 バイト。
プログラムか、プログラムと変数の合計が上限を超えると、ビルドは失敗する。

SDCC だけの書き方のうち、次のものは、`.ino` にそのまま書くとビルドエラーになる（Arduino CLI が関数の宣言を作るときに、正しく読めないため）。

- `_Noreturn` の関数は、関数より前に、その関数の宣言を書く。
- `__preserves_regs(…)` を付けた関数は、`.h` か `.c` のファイルに書く。

### 4. MAME で実行する

Arduino IDE で「スケッチ → 書き込み」を実行すると、MAME が起動する（ポートの選択は不要）。
Arduino CLI の場合（実行場所はどこでもよい）：

```sh
arduino-cli upload -b Z80Core:z80:cpm <スケッチのフォルダ>
```

MAME の自動入力で、ROM のモニタから CF カードの CP/M 2.2 が起動し、プログラムが実行される。
.COM ファイルは A: ドライブに、ファイル名（`_` を除く）の先頭 8 文字を大文字にした名前で入っている。

```
A>A:HELLOWOR
HELLO, CP/M!
```

「ツール → MAME debugger」で、MAME の起動方法を選べる。

| 選択肢 | 内容 |
|---|---|
| None | 通常どおり起動する |
| MAME built-in debugger | MAME のデバッガ画面付きで起動する（`-debug`） |
| gdbstub (port 23946) | GDB の接続を待ってから動き出す（「5. GDB でデバッグする」の「コマンドラインでデバッグする」を参照） |

「書き込み」を使わずに .COM ファイルを実行するときは、Core の `tools/run-cpm.sh`
（Windows では `tools\run-cpm.bat`）に .COM ファイルを渡す。

- .COM ファイルより後の引数は、MAME にそのまま渡す。
- .COM ファイルより前に `--mame=<コマンド>`、`--rom-dir=<ROM フォルダ>`、`--python=<コマンド>` を書くと、MAME のコマンド、ROM フォルダ、Python を指定できる（環境変数より優先する）。

### 5. GDB でデバッグする

MAME の gdbstub に GDB を接続して、C のソース行単位でデバッグする
（ブレークポイント、ステップ実行、バックトレース、変数・レジスタ・メモリの表示）。
SDCC は Z80 の ELF を出力できないため、ビルド時に SDCC のデバッグ情報から
GDB 用の ELF（`<スケッチ名>.ino.elf`）を作る（Python 3 が必要。標準ライブラリだけを使う）。
作れなかったときは、警告を表示し、前のビルドの `.elf` と `.gdb` を消す（ビルドは失敗しない）。

#### GDB

Core と一緒にインストールされた GDB を使う（場所は、Arduino15 フォルダの `packages/Z80Core/tools/z80-tools/<版>/deps/bin/`。
リポジトリの Core では、最初のビルドのときに取得した `tools/deps/bin/`）。
別の GDB を使うときは、「[設定](#設定)」の方法で指定する。
GDB 15.1 にはバックトレースで内部エラーになる不具合があるため、18.1 以降を使う。

#### Arduino IDE でデバッグする

1. 「スケッチ → 検証・コンパイル」を実行する。ソースを直したときも、もう一度実行する（「デバッグの開始」はビルドしない）。
2. ブレークポイントを置く。
3. 「デバッグの開始」を実行する。MAME が起動し、プログラムが実行されて、置いたブレークポイントで止まる（置かなければ止まらない）。
4. デバッグ画面の「停止」を実行すると、MAME も終了する。

デバッグ中に、同じスケッチで「デバッグの開始」をもう一度実行しても、MAME は 1 つしか起動しない。

- プログラムが同じなら、デバッグ中のものをそのまま続ける（新しいほうは、何もせずに終わる）。
- 前のデバッグが起動の途中なら、前の MAME を終了し、始めからやり直す。
- ソースを直して「検証・コンパイル」した後なら、前の MAME を終了し、新しいプログラムで始める。

MAME のウィンドウを閉じると、デバッグも終わる。

「書き込み」と「ツール → MAME debugger」の設定は使わない。

「デバッグの開始」で「Error getting Debug info: Unknown FQBN: unknown package Z80Core」と表示されるときは、次のどちらかを確かめる。

- 「検証・コンパイル」も失敗する：Core が入っていない。入れ直して、IDE を起動し直す。
- 「検証・コンパイル」は成功する：Core を、既定と違う場所のスケッチブックフォルダに入れている。
  Arduino IDE 2.3.11 は、デバッグを始めるときに、IDE の「スケッチブックの場所」の設定を使わない。
  「[スケッチブックの場所を変えている場合](#スケッチブックの場所を変えている場合)」のとおり、Core を Arduino15 フォルダに移す。IDE の設定は変えなくてよい。

#### コマンドラインでデバッグする

先に、「ツール → MAME debugger」で「gdbstub (port 23946)」を選んで「書き込み」を実行し、MAME を起動する。
Arduino CLI の場合：

```sh
arduino-cli upload -b Z80Core:z80:cpm:mamedebug=gdbstub <スケッチのフォルダ>
```

次に、別の端末で、ビルドフォルダの `.gdb` ファイル（MAME に接続するための設定）を読み込んで GDB を起動し、
`mame` コマンドで接続する。「コンパイル済みバイナリをエクスポート」でスケッチフォルダにコピーしたファイルも使える。

```sh
<GDB のフォルダ>/z80-unknown-elf-gdb -x <ビルドフォルダ>/<スケッチ名>.ino.gdb <ビルドフォルダ>/<スケッチ名>.ino.elf
(gdb) mame
(gdb) break setup
(gdb) continue
```

#### ビルドで出力するファイル

ほかのデバッガやツールで使えるよう、SDCC が出力できる情報はすべてビルドフォルダに残す。
「コンパイル済みバイナリをエクスポート」では、ビルドフォルダ直下の `<スケッチ名>.ino.*` がスケッチフォルダにコピーされる。
`.elf` を作れなかったときは、前にコピーした `.elf` と `.gdb` も消す（Arduino CLI の `--output-dir` で指定したフォルダのものは残る）。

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
- `return f(x);` のように、最後に関数を呼んで戻る行では、ステップオーバーでも `f` の中に入ることがある（SDCC が、呼び出しを `jp` に変えるため）。ステップアウトで、呼び出し元に戻る。関数の終わりの `}` や、その後の `return` の行では止まらない。
- `while` などの後が、引数のない関数の呼び出し 1 つか、関数の終わりの `}` だけのとき、その行では止まらずに先へ進むことがある（SDCC が、ループの条件と合わせて条件付きの命令 1 つにするため）。
- `if` などの後が、計算のない `return` か、関数の終わりの `}` だけのとき、その行では止まらずに、呼び出し元に戻るか、関数の終わりの `}` に進むことがある（SDCC が、そこに来る道ごとに、`ret` やジャンプに変えるため）。`break` のときも、止まらずに行き先に進むことがある。
- 最適化で命令がなくなった文では止まらない。値が使われない代入、条件がいつも同じ `if`、戻り値を使わず、ほかに何もしない関数の呼び出しなど。
- 前の文とまとめて 1 つの命令になった代入（`k = f(); a = k;` の `a = k;` など）は、前の文の行を表示する。前の文の命令の間に移った文や、`if` の前に移った文でも、止まらない。
- 1 つの文を複数の行に書いた所は、文の最初の行を表示する。ブレークポイントは、どの行に置いても、その文の始めで止まる。
- 構造体を値で受け取る `static inline` の関数を、ローカル変数の宣言の初期値で呼び出すと、その関数の中の行ではなく、呼び出しの行を表示する（SDCC が、展開した命令に、呼び出しの行を付けるため）。
- `static inline` の関数のうち、ヘッダーに書いたものや、最初の文で別の `static inline` の関数を呼び出すものは、展開された所で、最初の文で止まらないことがある。代わりに、呼び出しの行で止まる。
- `enum` の値は、名前ではなく数で表示する。
- 関数が使わない引数や、下位のバイトだけを使う引数は、`<optimized out>` と表示することがある（SDCC が、呼び出すときに値を渡さないため）。
- どの関数でも使わない `const` の変数は表示しない（SDCC が、デバッグ情報に書かないため）。使わないブロックの中の `static` の変数と、`__addressmod` で名前を付けたメモリーの変数も、表示しない。
- 上書きされるだけのグローバル変数への代入は、SDCC が消すので、代入した行の後でも、前の値を表示する。`volatile` を付けた変数では、消えない。
- 関数の中で定義した構造体と共用体は、メンバーを表示できない（SDCC が、デバッグ情報に書かないため）。関数の外で定義すれば、表示できる。
- `__sfr` の変数（I/O ポート）の値は、`<optimized out>` と表示する。
- ウォッチ式で使える型の名前は、C の基本の型と、`uint8_t` などの標準の整数の型、`bool`、`size_t`、Arduino の `byte`、`word`、`boolean`。スケッチで `typedef` した名前は使えない。
- `longjmp` と、`_Noreturn` の関数は、SDCC が `jp` で呼び出す。`longjmp` の行からは、ステップインで、ソースのない場所に止まる。`_Noreturn` の関数の中では、呼び出し元の一覧が正しくない。
- ステップアウトしたときに、関数の戻り値は表示しない。
- `static inline` の関数からステップアウトすると、呼び出した文の残りも実行して、次の行で止まることがある（SDCC が、関数を呼び出さずに、その場に展開するため）。
- 引数とローカル変数を区別しない（SDCC のデバッグ情報に区別がないため）。

## サンプル

サンプルスケッチは、Core 同梱ライブラリの `examples/` にある。
Arduino IDE では、Z80 Core のボードを選んでいるときに「ファイル → スケッチ例」から開ける。

| スケッチ | 内容 |
|---|---|
| [`CPM/HelloWorld`](libraries/CPM/examples/HelloWorld/HelloWorld.ino) | CP/M で文字列を表示して、CP/M に戻る |
| [`CPM/UserMain`](libraries/CPM/examples/UserMain/UserMain.ino) | CP/M で、`setup()` / `loop()` の代わりに `main()` から始まり、文字列を表示して、CP/M に戻る |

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

## Arduino.h

公式の Core と同じく、スケッチに自動でインクルードされる。
公式の Core の `Arduino.h` にあるもののうち、機種に依存せず、C で書けるものを使える。意味は [Arduino Language Reference](https://docs.arduino.cc/language-reference/) と同じ。

| 種類 | 名前 |
|---|---|
| 型 | `byte`、`word`、`boolean`、`bool`、`uint8_t` など |
| 定数 | `HIGH`、`LOW`、`true`、`false`、`PI`、`HALF_PI`、`TWO_PI`、`DEG_TO_RAD`、`RAD_TO_DEG`、`EULER`、`LSBFIRST`、`MSBFIRST`、`B0`〜`B11111111`、`F_CPU` |
| 計算 | `min`、`max`、`abs`、`constrain`、`map`、`round`、`sq`、`radians`、`degrees`、`random`、`randomSeed` |
| ビットとバイト | `bit`、`bitRead`、`bitSet`、`bitClear`、`bitToggle`、`bitWrite`、`lowByte`、`highByte`、`word()` |
| 文字と文字列 | `isAlpha`、`isDigit`、`isSpace` などの文字の判定、`toUpperCase`、`toLowerCase`、`toAscii`、`itoa`、`utoa`、`ltoa`、`ultoa` |
| 割り込み | `interrupts`、`noInterrupts` |
| 初期化 | `init`、`initVariant`（`setup()` の前に呼ばれる。スケッチで定義すると、それが呼ばれる） |

- C の標準ヘッダーの `stdlib.h`、`stdint.h`、`stdbool.h`、`string.h`、`math.h`、`ctype.h` も読み込む。
- `pinMode()` などの入出力、`Serial`、`delay()` などの時間の関数、`String` クラスはない。
- 使わない関数は .COM に含まれない。

## アセンブリ

スケッチのフォルダに、拡張子が `.S`（大文字）の Z80 アセンブリのファイルを置ける。書き方は SDCC のアセンブラ（sdasz80）に従う。
公式の Core と同じく、C のプリプロセッサを通すので、`#include`、`#define`、`#ifdef`、C のコメントも使える。

```asm
#include "values.h"

/* unsigned char next(unsigned char value); */
	.globl	_next
	.area	_CODE
_next::
	add	a, #STEP
	ret
```

## ライブラリ

### CPM（bdos.h、CP/M）

CP/M 2.2 の BDOS を呼ぶ関数。関数名は BDOS の機能の略称を小文字にしたもの。
詳しくは [`libraries/CPM/src/bdos.h`](libraries/CPM/src/bdos.h) のコメントを参照。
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
- `tools.mame.` で始まる名前と、環境変数は、Z80 Core 独自の設定で、MAME などのツールの設定や環境変数ではない（MAME の `mame.ini` の `rompath` は使わない）。
- 両方を指定した場合は、platform.local.txt を優先する。
- `make tools` と「[テスト](#テスト)」では、環境変数だけを使う（platform.local.txt は使わない）。
- make では、環境変数をリポジトリの `.env` にも書ける（`.env.example` を参照）。

| 指定するもの | platform.local.txt | 環境変数 | 指定しない場合 | 使う場面 |
|---|---|---|---|---|
| SDCC のフォルダ（末尾の区切り文字が必要） | `compiler.path` | － | 一緒にインストールされた SDCC、なければ PATH から探す | ビルド |
| MAME のコマンド | `tools.mame.mame` | `Z80CORE_MAME` | 一緒にインストールされた MAME、なければ PATH の `mame`（Linux / macOS では、なければ `/usr/games/mame`） | MAME での実行、IDE でのデバッグ、テスト |
| MAME の ROM フォルダ | `tools.mame.rom_dir` | `Z80CORE_ROM_DIR` | 「2. ROM の取得」の場所 | MAME での実行、IDE でのデバッグ、テスト、ROM の取得 |
| Python 3 のコマンド | `tools.mame.python` | `Z80CORE_PYTHON` | 一緒にインストールされた Python 3、なければ Linux / macOS では `python3`、Windows では `python`、なければ `py -3` | MAME での実行、IDE でのデバッグ、GDB 用の ELF の作成、テスト |
| GDB（IDE のデバッグ） | `debug.cortex-debug.custom.gdbPath` | － | 一緒にインストールされた GDB、なければ Core の `tools/deps/bin/z80-unknown-elf-gdb` | IDE でのデバッグ |
| GDB（テスト） | － | `Z80CORE_GDB` | 最初のビルドのときに取得した GDB | テスト |
| `make deploy`（WSL から、Windows 版 Arduino IDE に Core をコピー）の Arduino15 フォルダ（WSL のパス） | － | `Z80CORE_ARDUINO15_DIR` | Arduino IDE の設定から自動検出 | `make deploy` |

ROM フォルダには、MAME の既定のレイアウト（`<ROM フォルダ>/rc2014pro/24886009.bin`）で ROM を置く。CP/M 2.2 のシステムトラックも同じ場所（`<ROM フォルダ>/rc2014pro/cpm22-systrack.bin`）に置く。

別の GDB を指定しても、Core の GDB がなければ、ビルドのときに取得する（IDE がグローバル変数を調べるときに、一緒に入っている objdump と nm を使うため）。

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

### CPU クロック

`F_CPU` は、MAME で動かす RC2014 Pro の 7,372,800 Hz になっている。
違うクロックの機種で動かすときは、Core のフォルダの `boards.local.txt` で指定する（platform.local.txt と同じく、Core を更新すると削除される）。

```
cpm.build.f_cpu=4000000L
```

### ビルドのオプション

公式の Core と同じ名前で、SDCC などに渡すオプションを足せる。platform.local.txt か、Arduino CLI の `--build-property` で指定する。

| 名前 | 使う場面 |
|---|---|
| `build.extra_flags` | C、スケッチ（.ino）、アセンブリのすべて |
| `compiler.c.extra_flags` | C のファイル |
| `compiler.cpp.extra_flags` | スケッチ（.ino）と .cpp のファイル（C としてコンパイルする） |
| `compiler.S.extra_flags` | アセンブリのファイル（.S） |
| `compiler.ar.extra_flags` | ライブラリの作成（sdar） |
| `compiler.c.elf.extra_flags` | リンク |
| `compiler.optimization_flags.release`、`compiler.optimization_flags.debug` | 「スケッチ → デバッグに最適化」（Arduino CLI では `--optimize-for-debug`）がオフのときと、オンのとき（どちらも、既定は空） |

`compiler.optimization_flags.release` と `compiler.optimization_flags.debug` は、platform.local.txt だけで指定できる。
`--build-property` では効かないので、代わりに `compiler.optimization_flags` を指定する（Arduino CLI は、どちらを使うかを決めた後に、`--build-property` を読むため）。

### コンパイラの警告

「ファイル → 基本設定」の「コンパイラの警告」（Arduino CLI では `--warnings`）で選ぶ。

| 設定 | 内容 |
|---|---|
| なし（`none`） | 警告を表示しない |
| デフォルト（`default`） | SDCC の警告のうち、細かいもの（`--less-pedantic` で止まるもの）を除く |
| 詳細（`more`）、全て（`all`） | 「デフォルト」で除く、細かい警告も表示する |

## リポジトリの Core を使う

リポジトリのルートが、そのまま Core のフォルダになる。
Arduino IDE のスケッチブックフォルダの `hardware/Z80Core/z80` に、リポジトリをクローンして使う（Core を開発するときも同じ）。

SDCC、MAME、Python 3 をインストールし、PATH に追加しておく。PATH に追加しない場合は、「[設定](#設定)」の方法で場所を指定する。
GDB は、最初のビルドのときに Core の `tools/deps` に取得する。

Arduino IDE は、起動したときに Core を読み込む。IDE を開いたまま Core を入れたり、更新したりしたときは、IDE を起動し直す。

### Linux / macOS

`git`、`make`、`curl`、`unzip`、`tar` コマンドを使う。

- Ubuntu・Debian では、次のコマンドでインストールする（`tar` は最初から入っている）。ほかの Linux では、その OS のパッケージ管理のコマンドで、足りないものをインストールする。
  ```sh
  sudo apt update
  sudo apt install git make curl unzip
  ```
- macOS では、`git` と `make` は Xcode の Command Line Tools に入っている（`xcode-select --install` でインストールする）。ほかは最初から入っている。

スケッチブックフォルダが `~/Arduino` の場合の例：

```sh
git clone https://github.com/hidori/arduino-core-z80.git ~/Arduino/hardware/Z80Core/z80
cd ~/Arduino/hardware/Z80Core/z80
make tools
```

### Windows

スケッチブックフォルダが `%USERPROFILE%\Documents\Arduino` の場合の例：

```bat
git clone https://github.com/hidori/arduino-core-z80.git "%USERPROFILE%\Documents\Arduino\hardware\Z80Core\z80"
cd /d "%USERPROFILE%\Documents\Arduino\hardware\Z80Core\z80"
tools\fetch-rc2014.bat
tools\fetch-tools.bat gdb
```

### スケッチブックの場所を変えている場合

スケッチブックフォルダが既定の場所（Windows と macOS は「ドキュメント」の `Arduino`、Linux は `~/Arduino`）でないときは、スケッチブックフォルダの代わりに、Arduino15 フォルダの `packages/Z80Core/hardware/z80/0.0.1` にクローンする（`0.0.1` は `platform.txt` の版）。
スケッチブックフォルダに入れた Core があれば、削除する。

- Windows：`%LOCALAPPDATA%\Arduino15\packages\Z80Core\hardware\z80\0.0.1`
- macOS：`~/Library/Arduino15/packages/Z80Core/hardware/z80/0.0.1`
- Linux：`~/.arduino15/packages/Z80Core/hardware/z80/0.0.1`

ここはボードマネージャが Core を入れる場所なので、ボードマネージャで Core を更新・削除すると、フォルダごと消える。Core を変更するときは、別の場所にクローンしたものを変更して、ここにコピーする。

### WSL から Windows 版の Arduino IDE に入れる

WSL のリポジトリで実行する。

```sh
make deploy
```

Windows の Arduino15 フォルダの `packages/Z80Core/hardware/z80/<版>` にコピーする。スケッチブックの場所には関係なく、デバッグできる。
前の Core は、フォルダごと置き換える。`platform.local.txt` などの設定は、コピー先ではなく、リポジトリに置く（一緒にコピーする）。
`make tools` で取得した GDB は Linux 用なので、コピーしない。Windows 用の GDB と ROM は、コピーした後の最初のビルドのときに取得する（ROM は、取得済みなら取得しない）。
スケッチブックフォルダに、前に `make deploy` でコピーした Core が残っていれば、削除する（`Z80CORE_ARDUINO15_DIR` を指定したときは、削除しない）。
どちらかのフォルダにリポジトリのクローンがあるときは、何も変えずに、エラーで終わる。

## テスト

リポジトリの Core で、次のことを確かめる。

- `tests/cpm/` のスケッチと、Core 同梱ライブラリのサンプル（`libraries/*/examples/`）を、警告なしでビルドできる（「コンパイラの警告」は「全て」）。
- 公式の Core と同じビルドの設定が使える（`tests/build-options/`）。
- MAME の CP/M で実行した出力が、`expected.txt` と完全に同じになる（サンプルの分は `tests/examples/`）。
- 「書き込み」で MAME が起動し、プログラムの出力が画面に出る。
- GDB が表示する行が、C のソースの行と合う。
- 「デバッグの開始」と同じ方法で MAME と GDB を起動し、デバッグ画面の操作ができる。
- 「[設定](#設定)」の値が使われる。
- 手元の設定があっても、テストの結果が変わらない。
- ツールや ROM を取得できないときは、理由を示して失敗する。

Linux では、すべての項目を確かめる。Windows と macOS では、OS によって違う処理（スクリプト、パス、プロセスなど）を使う項目だけを確かめる。
Windows では、変数の値と止まる行を 1 行ずつ確かめる項目も加える（Windows の SDCC は、同じプログラムから違う命令を作ることがあるため）。
確かめられなかった項目は、飛ばさずに失敗にする（MAME・ROM・GDB がないときも）。

テストの間、MAME の画面と音は使わない。
作るファイルは `build/test-cpm/` に置き、スケッチブックや、Arduino と MAME の設定は変えない（ビルドが取得する GDB と ROM、デバッグ中であることを示す `debug.lock` は、通常と同じ場所に置く）。

Arduino CLI と、「[リポジトリの Core を使う](#リポジトリの-core-を使う)」のツールを使う。ROM と GDB は、最初のビルドのときに取得する。

- SDCC は PATH に追加しておく。MAME、ROM フォルダ、Python 3、GDB は、「[設定](#設定)」の環境変数でも指定できる。
- ほかの手元の設定は使わない（`platform.local.txt` と `boards.local.txt`、Arduino CLI・GDB・MAME の設定ファイル、`ARDUINO_` や `SDCC_` で始まる環境変数など）。
- 名前が `build/` で始まる項目と `standard-library` では、ボードマネージャでインストールされる版の SDCC を `build/test-cpm/` に取得して使う。スケッチ 2 個（`multi_file-1` と `Large`）と、ほかの項目が行うビルド（エクスポート、設定、失敗など）では、PATH の SDCC を使う。

### Linux / macOS

make で実行する。

```sh
make test
```

一部の項目だけを確かめるときは、項目の名前か、名前の `/` より後を指定する。

```sh
make test TESTS="run/Large command-line"
```

### Windows

スクリプトで実行する（make は使わない）。

```bat
python extras\test-cpm.py
```

一部の項目だけを確かめるときは、項目の名前か、名前の `/` より後を指定する。

```bat
python extras\test-cpm.py run/Large command-line
```

### 自動テスト

main に push すると、GitHub Actions（`.github/workflows/package.yml`）が、Windows・macOS・Linux で次のことを確かめる。

- [Arduino Lint](https://arduino.github.io/arduino-lint/latest/) の、いちばん厳しい設定（`--compliance strict`）でエラーが出ない（Linux だけ）
- リポジトリの Core（上と同じテスト。Linux ではすべての項目、Windows と macOS では OS によって違う処理を使う項目、Windows では 1 行ずつの確認も）と、「[リポジトリの Core を使う](#リポジトリの-core-を使う)」の手順
- ボードマネージャでのインストール、ビルド、書き込み、デバッグ、Core の更新（`extras/test-package.py`）
- Arduino IDE の画面でのインストール、検証、書き込み、デバッグ（`extras/test-ide.js`）

## 構成

Arduino CLI の Platform Specification に従い、公式の Arduino AVR Boards（Uno などの Core）と同じ構成にする。
ベンダー名は `Z80Core`、アーキテクチャ名は `z80`（FQBN は `Z80Core:z80:<ボード名>`）。
リポジトリのルートに Core を置く。

```
arduino-core-z80/
├── boards.txt          ボード定義
├── platform.txt        ビルド・書き込み・デバッグのレシピ定義
├── cores/arduino/      Core（Arduino.h とその関数、デフォルト main()）
├── variants/cpm/       CP/M Variant（.COM 用スタートアップ）
├── libraries/          同梱ライブラリ（CPM：CP/M の BDOS を呼ぶ bdos.h とサンプル）
├── tools/              SDCC のラッパー、ELF の変換ツール、MAME の起動スクリプト、ツールと ROM の取得スクリプト（deps/ にツールを置く）
├── extras/             配布物の作成・テスト・保守のスクリプト（配布する Core には入れない）
└── tests/              テストのスケッチと、期待する出力（配布する Core には入れない）
```

| 要素 | 内容 |
|---|---|
| `platform.txt` | SDCC によるコンパイル・アセンブル・アーカイブ・リンク、プリプロセス、実行形式変換、サイズ表示、書き込み（MAME の起動）、デバッグのレシピ |
| `boards.txt` | ボード名、Core / Variant の指定、ロードアドレス等のビルドパラメータ、CPU クロック、最大サイズ、MAME debugger のメニュー |
| `cores/arduino/` | `Arduino.h`（スケッチに自動インクルードされる）とその関数、デフォルト `main()` |
| `variants/<機種>/` | スタートアップコード（今後、時間管理の機種依存部分、メモリマップ定義） |
| `libraries/` | 機種のシステムの機能を呼ぶライブラリ（CP/M では `CPM`）とそのサンプル |
| `tools/` | SDCC のラッパー（`sdcc.sh` / `sdcc.bat`）、GDB 用 ELF の変換ツール、MAME の起動スクリプト（`run-cpm.sh` / `run-cpm.bat`、デバッグ用の `mame-gdbserver.sh` / `mame-gdbserver.ps1` / `mame-gdbserver.py`）、ROM の取得スクリプト（`fetch-rc2014.sh` / `fetch-rc2014.bat`）、ツールの取得スクリプト（`fetch-tools.sh` / `fetch-tools.bat`）とその一覧（`tools.txt`）、取得したツール（`deps/`） |
| `extras/` | 配布物の作成（`build-package.py`）、ツールの一覧の更新（`update-tools.py`）、テスト（`test-cpm.py` など） |
| `tests/` | テストのスケッチと、期待する出力 |

今後追加する予定のもの。

- `cores/arduino/` の `z80.h`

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
| [`variants/cpm/crt0.s`](variants/cpm/crt0.s)（SDCC の `crt0.s` と同じ処理を含む） | GPL-2.0-or-later とリンク例外 |
| インストールのときにダウンロードされるツール | それぞれのツールのライセンス |

`crt0.s` と SDCC のライブラリはリンク例外付きなので、この Core で作ったプログラムに GPL は及ばない。

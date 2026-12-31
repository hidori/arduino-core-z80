#!/usr/bin/env python3
"""
SDCC のデバッグ情報（.cdb / .adb）とリンク結果（.ihx / .noi）から、GDB で読める ELF を作る。

SDCC は Z80 で ELF を出力できない（--out-fmt-elf は hc08 / s08 / stm8 のみ）。
そこで、--debug で出力される情報を ELF（EM_Z80）と DWARF 2 に移す。

ELF に入れるもの：
  - .text          .ihx のコードとデータ（先頭から末尾までの連続した領域）
  - .symtab        関数・変数・リンカのシンボル（.cdb / .noi）
  - .debug_line    C のソース行とアドレスの対応
  - .debug_info    ソースファイルごとのコンパイル単位、関数、変数（型つき）
  - .debug_loc     ローカル変数の場所（命令の範囲ごと）
  - .debug_ranges  関数の中のブロックの範囲
  - .debug_aranges ソースファイルごとの、命令の番地

ローカル変数の場所は、.cdb に書いてあるものでは足りない。レジスタの割り当ては関数全体で 1 つだけで、値が残っている
範囲が分からず、初期値のある static 変数があると、スタック上の位置も誤っている。そこで、SDCC の中間コード
（--dump-i-code と --i-code-in-asm の出力）と機械語をたどって求める（LocalVariables）。
呼び出し元の求め方も .cdb にないので、機械語から求めて、GDB の設定ファイルに書く（Unwind）。

使い方：
  cdb2elf.py <入力 .ihx> <出力 .elf> [オプション...]

オプション：
  --cdb <ファイル>          リンカが出力した .cdb（既定は .ihx と同じ名前の .cdb）
  --noi <ファイル>          .noi（既定は .ihx と同じ名前の .noi）
  --adb-dir <ディレクトリ>  .adb を探すディレクトリ（サブディレクトリも探す。複数指定可）。
                            ライブラリ（.a）から取り込まれたモジュールの関数・変数の情報は
                            リンカの .cdb に入らないので、.adb から補う。
  --src <ディレクトリ>      ソースを探すディレクトリ（サブディレクトリも探す。複数指定可）
  --includes-cache <file>   Arduino CLI の includes.cache（使ったライブラリのディレクトリを読む）
  --gdb-script <ファイル>   MAME の gdbstub に接続するための GDB の設定ファイルも作る
  --tdesc <ファイル>        GDB の設定ファイルで読むレジスタ定義（mame-z80.xml）
  --port <番号>             GDB の設定ファイルの mame コマンドで接続するポート（既定 23946）
  --gdb <ファイル>          使う GDB（Windows で、設定ファイルの文字コードを決めるために読む）
  --python <コマンド>       GDB の設定ファイルの mame コマンドで使う Python 3（既定は、このスクリプトを動かしているもの）

制限：
  - 最適化で値が残っていない変数は、場所を書かない（GDB は <optimized out> と表示する）。
  - 引数とローカル変数は区別しない（.cdb に区別する情報がないため）。
  - アセンブリ（crt0 など）の行情報は入れない（シンボルのみ）。

必要なもの：Python 3（標準ライブラリのみ）
"""

import bisect
import functools
import itertools
import json
import os
import re
import shlex
import shutil
import struct
import sys

EM_Z80 = 220
EF_Z80_MACH_Z80 = 0x01

# GDB の Z80 のレジスタ番号（gdb/z80-tdep.h の enum z80_regnum）。
# GDB は Z80 の DWARF のレジスタ番号を変換しないので、DWARF でもこの番号を使う。
REG_AF, REG_BC, REG_DE, REG_HL, REG_SP, REG_PC, REG_IX, REG_IY = range(8)
REG_NAMES = ("af", "bc", "de", "hl", "sp", "pc", "ix", "iy")
# SDCC のレジスタ名 → (GDB のレジスタ番号, バイト位置)
BYTE_REGS = {
    "c": (REG_BC, 0), "b": (REG_BC, 1),
    "e": (REG_DE, 0), "d": (REG_DE, 1),
    "l": (REG_HL, 0), "h": (REG_HL, 1),
    "a": (REG_AF, 1),
    "iyl": (REG_IY, 0), "iyh": (REG_IY, 1),
    "ixl": (REG_IX, 0), "ixh": (REG_IX, 1),
}

# 関数の最後の命令（.cdb の XG / XF の位置）の長さ
# ED は reti か retn、DD と FD は jp (ix) と jp (iy)、FB（ei）は、割り込みの関数の最後の ei と reti
LAST_INSN_LEN = {0xC9: 1, 0xC3: 3, 0x18: 2, 0xE9: 1, 0xED: 2, 0xDD: 2, 0xFD: 2, 0xFB: 3}


def die(msg):
    sys.stderr.write("cdb2elf: %s\n" % msg)
    sys.exit(1)


# ---------------------------------------------------------------------------
# 入力ファイルの読み込み

def read_ihx(path):
    mem = {}
    upper = 0
    if not os.path.isfile(path):
        die("file not found: %s" % path)
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line.startswith(":"):
                continue
            b = bytes.fromhex(line[1:])
            n, addr, typ = b[0], (b[1] << 8) | b[2], b[3]
            if typ == 0:
                for i in range(n):
                    mem[upper + addr + i] = b[4 + i]
            elif typ == 4:
                upper = ((b[4] << 8) | b[5]) << 16
    if not mem:
        die("no code in the file: %s" % path)
    lo, hi = min(mem), max(mem) + 1
    return lo, bytes(mem.get(a, 0) for a in range(lo, hi))


def read_noi(path):
    syms = {}
    if path and os.path.exists(path):
        # ファイルのパス（OS の文字コードと違うことがある）も書いてある
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                p = line.split()
                # l__CODE などは、リンカが作る、領域の長さ。アドレスではない
                if len(p) == 3 and p[0] == "DEF" and not p[1].startswith("l__"):
                    try:
                        syms[p[1]] = int(p[2], 16)
                    except ValueError:
                        pass
    return syms


def base_name(name):
    """'G$main$0$0' や 'G$pt$0_0$0' から、末尾の 2 つ（レベル・ブロック）を除く。関数の中の変数（L）は、別のブロックに
    同じ名前の変数があるので、除かない。"""
    return name.rsplit("$", 2)[0] if name.count("$") >= 3 and not name.startswith("L") else name


def split_name(key):
    """'G$name' / 'Fmod$name' / 'Lmod.func$name' を (スコープ, 持ち主, 名前) に分ける。"""
    if key.startswith("G$"):
        return "G", None, key[2:].split("$")[0]
    if key.startswith("F") or key.startswith("L"):
        owner, _, rest = key[1:].partition("$")
        return key[0], owner, rest.split("$")[0]
    return None, None, key


def split_top(s):
    """括弧の外側の ',' で分ける。"""
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return out


def read_level(text):
    """SDCC のブロックの深さ「<深さ>_<番号>」。同じブロックの途中の宣言から後ろは、番号が増える"""
    level, _, number = text.partition("_")
    return int(level), int(number or 0)


def parse_symbol(body):
    """S: / F: 行の本体：name({size}type),space,onstack,offset[,regs]"""
    m = re.match(r"([^(]+)\(\{(\d+)\}([^)]*)\),(.*)$", body)
    if not m:
        return None
    name, size, typ, rest = m.group(1), int(m.group(2)), m.group(3), m.group(4)
    parts = split_top(rest)

    def num(i):
        return int(parts[i]) if len(parts) > i and parts[i].lstrip("-").isdigit() else 0

    sym = {"key": base_name(name), "size": size, "type": typ, "space": parts[0] or "Z",
           "onstack": num(1), "offset": num(2), "regs": []}
    level, block = name.split("$")[-2:] if name.count("$") >= 2 else ("0", "0")
    sym["level"], sym["block"] = read_level(level), int(block) if block.isdigit() else 0
    if parts[0].startswith("R") and len(parts) > 3 and parts[3].startswith("["):
        sym["regs"] = [r for r in parts[3].strip("[]").split(",") if r]
    sym["scope"], sym["owner"], sym["name"] = split_name(sym["key"])
    return sym


class Debug:
    """.cdb / .adb の内容"""

    def __init__(self):
        self.lines = []        # (ファイル名, 行, アドレス)
        self.insns = set()     # 命令があるアドレス
        self.labels = {}       # シンボル（'G$main' など）→ アドレス
        self.func_end = {}     # 関数のシンボル → 最後の命令のアドレス
        self.functions = {}    # 関数のシンボル → F: 行
        self.symbols = []      # S: 行（関数以外）
        self.structs = {}      # (モジュール, 構造体名) → [(オフセット, フィールド名, 型, 大きさ)]
        self.modules = set()

    def read(self, path, with_addresses):
        module = None
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.rstrip("\r\n")
                kind, body = line[:2], line[2:]
                if kind == "M:":
                    module = body
                    if module in self.modules:
                        return  # リンカの .cdb にすでに入っているモジュール
                    self.modules.add(module)
                elif kind == "L:" and with_addresses:
                    self._label(body)
                elif kind in ("S:", "F:"):
                    sym = parse_symbol(body)
                    if not sym:
                        continue
                    sym["module"] = module
                    if kind == "F:":
                        self.functions.setdefault(sym["key"], sym)
                    elif not sym["type"].startswith("DF"):
                        self.symbols.append(sym)
                elif kind == "T:":
                    self._struct(line)

    def _label(self, body):
        name, _, addr = body.rpartition(":")
        try:
            addr = int(addr, 16)
        except ValueError:
            return
        if name.startswith("C$"):
            p = name.split("$")
            if len(p) >= 3 and p[2].isdigit():
                self.lines.append((p[1], int(p[2]), addr))
        elif name.startswith("A$"):
            self.insns.add(addr)
        elif name.startswith(("XG$", "XF", "XL")):
            self.func_end[base_name(name[1:])] = addr
        else:
            self.labels.setdefault(base_name(name), addr)

    def _struct(self, line):
        m = re.match(r"T:F([^$]*)\$([^\[]+)\[(.*)\]$", line)
        if not m:
            return
        fields = []
        for fm in re.finditer(r"\(\{(\d+)\}S:S\$([^(]+)\(\{(\d+)\}([^)]*)\)", m.group(3)):
            fields.append((int(fm.group(1)), fm.group(2).split("$")[0], fm.group(4), int(fm.group(3))))
        self.structs[m.group(1), m.group(2)] = fields


# ヘッダーの static inline の関数を展開した所のように、関数のファイルとは別のファイルの行は、
# ファイルの番号（1 から） × FILE_LINES を足した行番号で表す
FILE_LINES = 1 << 20


def find_files(dirs, suffix):
    out = []
    for d in dirs:
        for root, subdirs, files in os.walk(d):
            subdirs.sort()
            for name in sorted(files):
                if name.endswith(suffix):
                    out.append(os.path.join(root, name))
    return out


# ---------------------------------------------------------------------------
# ソースファイルの場所

def cdb_name(name):
    """SDCC が .cdb に書くファイル名（英数字と . 以外は _ になる）"""
    return re.sub(r"[^A-Za-z0-9.]", "_", name)


def original_path(path):
    """Arduino CLI がビルドフォルダにコピーしたスケッチのファイルなら、元のファイルの場所を返す。

    コピーの先頭には、#line 1 "<元のファイル>" の行がある（" と \\ の前には \\ が付く）。"""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            m = re.match(r'#line 1 "(.*)"\s*$', f.readline())
    except OSError:
        return path
    return re.sub(r"\\(.)", r"\1", m.group(1)) if m else path


class SourceFinder:
    """.cdb のファイル名から、ソースファイルの場所を探す"""

    def __init__(self, dirs, files):
        self.dirs = [d for d in dirs if d and os.path.isdir(d)]
        self.included = {}  # 中間コードに出てきたファイル（SDCC に付いてくるヘッダーなど）
        self.cache = {}
        for f in files:  # ビルドでコンパイルしたファイル（名前が同じなら先のものを使う）
            self.cache.setdefault(cdb_name(os.path.basename(f)), os.path.abspath(original_path(f)))

    def find(self, name):
        key = cdb_name(name)
        if key not in self.cache:
            found = None
            for d in self.dirs:  # 先にフォルダの直下、次にその下のフォルダ
                found = found or self._match(d, sorted(os.listdir(d)), key)
            for d in self.dirs if found is None else []:
                for root, subdirs, files in os.walk(d):
                    subdirs[:] = sorted(x for x in subdirs if not x.startswith("."))
                    found = self._match(root, sorted(files), key)
                    if found:
                        break
                if found:
                    break
            found = found or self.included.get(key)
            self.cache[key] = os.path.abspath(found) if found else name
        return self.cache[key]

    @staticmethod
    def _match(folder, files, key):
        for f in files:
            path = os.path.join(folder, f)
            if cdb_name(f) == key and os.path.isfile(path):
                return path
        return None


def read_includes_cache(path):
    """Arduino CLI の includes.cache から、インクルードのディレクトリとコンパイルしたファイルを読む。"""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return [], []
    dirs, files = [], []
    for entry in data if isinstance(data, list) else []:
        if not isinstance(entry, dict):
            continue
        d = entry.get("added_include_path") or entry.get("Includepath")
        if d and d not in dirs:
            dirs.append(d)
        src = (entry.get("compile") or {}).get("source_path") or entry.get("Sourcefile")
        if src and os.path.splitext(src)[1] in (".c", ".S", ".s") and src not in files:
            files.append(src)
    return dirs, files


# ---------------------------------------------------------------------------
# DWARF の組み立て

def uleb(v):
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def sleb(v):
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if (v == 0 and not (b & 0x40)) or (v == -1 and (b & 0x40)):
            out.append(b)
            return bytes(out)
        out.append(b | 0x80)


def cstr(s):
    return s.encode("utf-8", "replace") + b"\0"


DW_TAG_array_type, DW_TAG_member, DW_TAG_pointer_type, DW_TAG_compile_unit = 0x01, 0x0D, 0x0F, 0x11
DW_TAG_structure_type, DW_TAG_subroutine_type, DW_TAG_subrange_type, DW_TAG_base_type = 0x13, 0x15, 0x21, 0x24
DW_TAG_subprogram, DW_TAG_variable, DW_TAG_lexical_block, DW_TAG_label = 0x2E, 0x34, 0x0B, 0x0A
DW_TAG_typedef = 0x16
DW_TAG_inlined_subroutine, DW_AT_call_file, DW_AT_call_line, DW_AT_inline = 0x1D, 0x58, 0x59, 0x20
DW_AT_location, DW_AT_name, DW_AT_byte_size, DW_AT_stmt_list = 0x02, 0x03, 0x0B, 0x10
DW_AT_low_pc, DW_AT_high_pc, DW_AT_language, DW_AT_comp_dir = 0x11, 0x12, 0x13, 0x1B
DW_AT_producer, DW_AT_upper_bound = 0x25, 0x2F
DW_AT_data_member_location, DW_AT_encoding = 0x38, 0x3E
DW_AT_bit_size, DW_AT_data_bit_offset = 0x0D, 0x6B
DW_AT_external, DW_AT_frame_base, DW_AT_type, DW_AT_ranges, DW_AT_decl_line = 0x3F, 0x40, 0x49, 0x55, 0x3B
DW_FORM_addr, DW_FORM_data1, DW_FORM_data2, DW_FORM_data4 = 0x01, 0x0B, 0x05, 0x06
DW_FORM_string, DW_FORM_flag, DW_FORM_ref4, DW_FORM_block1 = 0x08, 0x0C, 0x13, 0x0A
DW_ATE_boolean, DW_ATE_float, DW_ATE_signed, DW_ATE_signed_char = 0x02, 0x04, 0x05, 0x06
DW_ATE_unsigned, DW_ATE_unsigned_char = 0x07, 0x08
DW_OP_addr, DW_OP_reg0, DW_OP_breg0, DW_OP_plus_uconst, DW_OP_bit_piece = 0x03, 0x50, 0x70, 0x23, 0x9D
DW_OP_piece, DW_OP_lit8, DW_OP_shr, DW_OP_stack_value = 0x93, 0x38, 0x25, 0x9F
DW_LANG_C89 = 0x01

# 略号 → (タグ, 子を持つか, [(属性, 形式)])
ABBREVS = {
    "cu": (DW_TAG_compile_unit, True,
           [(DW_AT_name, DW_FORM_string), (DW_AT_comp_dir, DW_FORM_string), (DW_AT_producer, DW_FORM_string),
            (DW_AT_language, DW_FORM_data1), (DW_AT_stmt_list, DW_FORM_data4),
            (DW_AT_low_pc, DW_FORM_addr), (DW_AT_high_pc, DW_FORM_addr)]),
    "cu_ranges": (DW_TAG_compile_unit, True,  # 間に、ほかのファイルの関数があるとき
                  [(DW_AT_name, DW_FORM_string), (DW_AT_comp_dir, DW_FORM_string), (DW_AT_producer, DW_FORM_string),
                   (DW_AT_language, DW_FORM_data1), (DW_AT_stmt_list, DW_FORM_data4),
                   (DW_AT_low_pc, DW_FORM_addr), (DW_AT_ranges, DW_FORM_data4)]),
    "base": (DW_TAG_base_type, False,
             [(DW_AT_name, DW_FORM_string), (DW_AT_encoding, DW_FORM_data1), (DW_AT_byte_size, DW_FORM_data1)]),
    "typedef": (DW_TAG_typedef, False, [(DW_AT_name, DW_FORM_string), (DW_AT_type, DW_FORM_ref4)]),
    "ptr": (DW_TAG_pointer_type, False, [(DW_AT_byte_size, DW_FORM_data1), (DW_AT_type, DW_FORM_ref4)]),
    "function": (DW_TAG_subroutine_type, False, [(DW_AT_type, DW_FORM_ref4)]),
    "voidfunction": (DW_TAG_subroutine_type, False, []),
    "voidptr": (DW_TAG_pointer_type, False, [(DW_AT_byte_size, DW_FORM_data1)]),
    "array": (DW_TAG_array_type, True, [(DW_AT_type, DW_FORM_ref4)]),
    "subrange": (DW_TAG_subrange_type, False, [(DW_AT_upper_bound, DW_FORM_data2)]),
    "unbounded": (DW_TAG_subrange_type, False, []),
    "struct": (DW_TAG_structure_type, True, [(DW_AT_name, DW_FORM_string), (DW_AT_byte_size, DW_FORM_data2)]),
    "member": (DW_TAG_member, False,
               [(DW_AT_name, DW_FORM_string), (DW_AT_type, DW_FORM_ref4),
                (DW_AT_data_member_location, DW_FORM_block1)]),
    "bitfield": (DW_TAG_member, False,
                 [(DW_AT_name, DW_FORM_string), (DW_AT_type, DW_FORM_ref4),
                  (DW_AT_bit_size, DW_FORM_data1), (DW_AT_data_bit_offset, DW_FORM_data4)]),
    "func": (DW_TAG_subprogram, True,
             [(DW_AT_name, DW_FORM_string), (DW_AT_low_pc, DW_FORM_addr), (DW_AT_high_pc, DW_FORM_addr),
              (DW_AT_external, DW_FORM_flag), (DW_AT_frame_base, DW_FORM_block1),
              # 命令のない行のブレークポイントを、GDB が、次の関数の先頭に置かないようにする
              (DW_AT_decl_line, DW_FORM_data2)]),
    "block": (DW_TAG_lexical_block, True, [(DW_AT_ranges, DW_FORM_data4)]),
    # 呼び出した所に展開した関数（static inline など）。GDB は、呼び出しの一覧に、この関数と、呼び出した行を出す
    "inlined": (DW_TAG_inlined_subroutine, True,
                [(DW_AT_name, DW_FORM_string), (DW_AT_ranges, DW_FORM_data4), (DW_AT_call_file, DW_FORM_data1),
                 (DW_AT_call_line, DW_FORM_data2)]),
    # 展開した関数の名前だけ。GDB は、コンパイル単位のすぐ下にある名前で単位を探すので、展開した関数がほかのファイルに
    # あるときは、これがないと、関数の名前で置いたブレークポイントが、展開した所に置かれない
    "inline": (DW_TAG_subprogram, False, [(DW_AT_name, DW_FORM_string), (DW_AT_inline, DW_FORM_data1)]),
    "label": (DW_TAG_label, False, [(DW_AT_name, DW_FORM_string), (DW_AT_low_pc, DW_FORM_addr)]),
    "var": (DW_TAG_variable, False,
            [(DW_AT_name, DW_FORM_string), (DW_AT_type, DW_FORM_ref4), (DW_AT_external, DW_FORM_flag),
             (DW_AT_location, DW_FORM_block1)]),
    "var_nowhere": (DW_TAG_variable, False,  # 値を読めない変数（I/O ポート）
                    [(DW_AT_name, DW_FORM_string), (DW_AT_type, DW_FORM_ref4), (DW_AT_external, DW_FORM_flag)]),
    "var_list": (DW_TAG_variable, False,  # 位置が命令によって変わる変数（.debug_loc）
                 [(DW_AT_name, DW_FORM_string), (DW_AT_type, DW_FORM_ref4), (DW_AT_location, DW_FORM_data4)]),
}
ABBREV_CODE = {k: i + 1 for i, k in enumerate(ABBREVS)}

# ウォッチ式などで使える、C の標準と Arduino の型の名前。.cdb には、typedef の名前がない
TYPE_NAMES = {"bool": (":S", 1), "size_t": ("SI:U", 2), "boolean": (":S", 1), "byte": ("SC:U", 1), "word": ("SI:U", 2), **{
    "%sint%d_t" % (prefix, size * 8): (typ + sign, size) for prefix, sign in (("", ":S"), ("u", ":U"))
    for typ, size in (("SC", 1), ("SI", 2), ("SL", 4), ("SI", 8))}}

# SDCC の基本型 → (名前, 符号なしの名前, エンコード, 符号なしのエンコード, 大きさ)
BASE_TYPES = {
    "SC": ("char", "unsigned char", DW_ATE_signed_char, DW_ATE_unsigned_char, 1),
    "SI": ("int", "unsigned int", DW_ATE_signed, DW_ATE_unsigned, 2),
    "SL": ("long", "unsigned long", DW_ATE_signed, DW_ATE_unsigned, 4),
    "SF": ("float", "float", DW_ATE_float, DW_ATE_float, 4),
}


def build_abbrev():
    out = bytearray()
    for kind, (tag, children, attrs) in ABBREVS.items():
        out += uleb(ABBREV_CODE[kind]) + uleb(tag) + (b"\x01" if children else b"\x00")
        for at, form in attrs:
            out += uleb(at) + uleb(form)
        out += b"\0\0"
    return bytes(out + b"\0")


class CuWriter:
    """コンパイル単位 1 つ分の .debug_info"""

    HEADER_SIZE = 11

    def __init__(self, structs, module):
        self.buf = bytearray()
        self.types = {}
        # 同じ名前の構造体がほかのモジュールにもあれば、このモジュールのものを使う（SDCC は、名前のない構造体に、
        # モジュールごとに同じ名前を付ける）
        self.structs = {name: fields for (_, name), fields in structs.items()}
        self.structs.update({name: fields for (owner, name), fields in structs.items() if owner == module})
        self.fixups = []  # (型の参照を書く位置, SDCC の型, 大きさ)

    def die(self, kind, *values):
        """DIE を書き、その位置（CU の先頭から）を返す。型の参照の位置は self.ref_pos に入る。"""
        start = self.HEADER_SIZE + len(self.buf)
        self.buf += uleb(ABBREV_CODE[kind])
        self.ref_pos = None
        for (_, form), v in zip(ABBREVS[kind][2], values):
            if form == DW_FORM_string:
                self.buf += cstr(v)
            elif form in (DW_FORM_data1, DW_FORM_flag):
                self.buf += struct.pack("<B", v & 0xFF)
            elif form in (DW_FORM_data2, DW_FORM_addr):
                self.buf += struct.pack("<H", v & 0xFFFF)
            elif form == DW_FORM_data4:
                self.buf += struct.pack("<I", v)
            elif form == DW_FORM_ref4:
                self.ref_pos = len(self.buf)
                self.buf += struct.pack("<I", v)
            elif form == DW_FORM_block1:
                self.buf += struct.pack("<B", len(v)) + v
        return start

    def end_children(self):
        self.buf += b"\0"

    def type_ref(self, typ, size):
        """SDCC の型（'DG,SC:U' など）の DIE の位置"""
        key = (typ, 0 if typ.startswith("ST") else size)
        if key not in self.types:
            self.types[key] = self._make_type(typ.split(","), size)
        return self.types[key]

    def _later(self, typ, size):
        """型の参照を、構造体などを書き終えてから埋める（DIE の入れ子を避ける）。"""
        self.fixups.append((self.ref_pos, typ, size))

    def _base(self, name, enc, size):
        key = ("base", name)
        if key not in self.types:
            self.types[key] = self.die("base", name, enc, size)
        return self.types[key]

    def _make_type(self, parts, size):
        head, rest = parts[0], ",".join(parts[1:])
        if re.match(r"DA\d+d$", head):  # 配列：DA<要素数>d,<要素の型>
            count = int(head[2:-1])
            ref = self.die("array", 0)
            self._later(rest, size // max(count, 1))
            if count:
                self.die("subrange", count - 1)
            else:                        # 構造体の最後の、大きさのない配列
                self.die("unbounded")
            self.end_children()
            return ref
        if head == "DF":  # 関数：DF,<戻り値の型>
            if not rest or rest.startswith("SV:"):
                return self.die("voidfunction")
            ref = self.die("function", 0)
            self._later(rest, 0)
            return ref
        if head.startswith("D"):  # ポインタ
            if not rest or rest.startswith("SV:"):
                return self.die("voidptr", 2)
            ref = self.die("ptr", 2, 0)
            self._later(rest, 0)
            return ref
        if head.startswith("ST"):  # 構造体：ST<名前>:S
            name = head[2:].split(":")[0]
            fields = self.structs.get(name, [])
            total = max([o + s for o, _, _, s in fields] + [size])
            ref = self.die("struct", name, total)
            for offset, fname, ftype, fsize in fields:
                # ビットフィールド：SB<先頭のビット>$<ビット数>。= は、read_bit_fields が付けた印（元の型が続く）
                m = re.match(r"SB(\d+)\$(\d+)(=?)(:[SU])$", ftype)
                if m and re.match(r"__\d{8}$", fname):       # 名前のないもの（幅 0 など）
                    continue
                if m:
                    self.die("bitfield", fname, 0, int(m.group(2)), offset * 8 + int(m.group(1)))
                    self._later(*((m.group(4), fsize) if m.group(3) else ("SI" + m.group(4), 2)))
                else:
                    self.die("member", fname, 0, bytes([DW_OP_plus_uconst]) + uleb(offset))
                    self._later(ftype, fsize)
            self.end_children()
            return ref
        base, _, sign = head.partition(":")
        sign, _, known = sign.partition("#")    # point_sizes が付けたバイト数
        size, unsigned = int(known or size), sign == "U"
        if base == "SV":
            return self._base("void", DW_ATE_unsigned, 1)
        if base == "SI" and size == 8:  # .cdb では、long long も int になる
            return self._base("unsigned long long" if unsigned else "long long",
                              DW_ATE_unsigned if unsigned else DW_ATE_signed, size)
        if not base and size:  # .cdb では、_Bool と _BitInt の型の名前がない
            if size == 1 and not unsigned:
                return self._base("_Bool", DW_ATE_boolean, 1)
            return self._base("%s_BitInt(%d)" % ("unsigned " if unsigned else "", size * 8),
                              DW_ATE_unsigned if unsigned else DW_ATE_signed, size)
        if base in BASE_TYPES:
            name, uname, enc, uenc, bsize = BASE_TYPES[base]
            return self._base(uname if unsigned else name, uenc if unsigned else enc, bsize)
        return self._base("unsigned char", DW_ATE_unsigned_char, 1)

    def finish(self):
        while self.fixups:
            items, self.fixups = self.fixups, []
            for pos, typ, size in items:
                ref = self.type_ref(typ, size)
                self.buf[pos:pos + 4] = struct.pack("<I", ref)
        self.end_children()  # コンパイル単位の子の終わり
        body = struct.pack("<HIB", 2, 0, 2) + bytes(self.buf)
        return struct.pack("<I", len(body)) + body


def register_location(regs):
    """レジスタに置かれた値の位置（DWARF の式）。regs はバイトごとのレジスタの名前（下位から順）

    GDB の Z80 のレジスタは 16 ビットの組（HL など）なので、組の下位・上位が順に並べば組全体を、下位バイトは
    組の先頭 1 バイトを、上位バイト（h・d・b・a など）は組の値を 8 ビット右にずらした値（読み出しのみ）を使う。
    （DW_OP_bit_piece のオフセットで上位バイトを指すと、GDB は下位バイトを読む。）"""
    if any(r not in BYTE_REGS for r in regs):
        return None
    expr = bytearray()
    i = 0
    while i < len(regs):
        regnum, byte = BYTE_REGS[regs[i]]
        if byte == 0 and i + 1 < len(regs) and BYTE_REGS[regs[i + 1]] == (regnum, 1):
            expr += bytes([DW_OP_reg0 + regnum])
            if len(regs) > 2:
                expr += bytes([DW_OP_piece]) + uleb(2)
            i += 2
            continue
        if byte == 0:
            expr += bytes([DW_OP_reg0 + regnum])
        else:
            expr += (bytes([DW_OP_breg0 + regnum]) + sleb(0)
                     + bytes([DW_OP_lit8, DW_OP_shr, DW_OP_stack_value]))
        expr += bytes([DW_OP_piece]) + uleb(1)
        i += 1
    return bytes(expr)


def build_location_list(locations, base):
    out = bytearray()
    for start, end, expr in locations:
        out += struct.pack("<HHH", start - base, end - base, len(expr)) + expr
    return bytes(out + struct.pack("<HH", 0, 0))


def build_line_program(sequences, path, others):
    """sequences：[(終わりのアドレス, [(アドレス, 行, そこで止まるか)...])...]

    others は、FILE_LINES 以上の行番号で表すほかのファイル：{番号: パス}"""
    line_base, line_range, opcode_base = -5, 14, 10
    std_lens = bytes([0, 1, 1, 1, 1, 0, 0, 0, 1])
    used = [0] + sorted(others)
    paths = [os.path.split(others[n] if n else path) for n in used]
    folders = sorted({d for d, _ in paths if d})
    inc = b"".join(cstr(d) for d in folders) + b"\0"
    ftab = b"".join(cstr(b) + uleb(folders.index(d) + 1 if d else 0) + uleb(0) + uleb(0) for d, b in paths) + b"\0"
    hdr = struct.pack("<BBbBB", 1, 1, line_base, line_range, opcode_base) + std_lens + inc + ftab
    prog = bytearray()
    for end, rows in sequences:
        addr, line, stops, source = rows[0][0], 1, True, 0
        prog += b"\x00" + uleb(3) + b"\x02" + struct.pack("<H", addr)
        for a, ln, stop in rows:
            if a != addr:
                prog += b"\x02" + uleb(a - addr)
                addr = a
            if ln // FILE_LINES != source:
                source = ln // FILE_LINES
                prog += b"\x04" + uleb(used.index(source) + 1)
            if ln % FILE_LINES != line:
                prog += b"\x03" + sleb(ln % FILE_LINES - line)
                line = ln % FILE_LINES
            if stop != stops:
                prog += b"\x06"             # DW_LNS_negate_stmt
                stops = stop
            prog += b"\x01"
        if end > addr:
            prog += b"\x02" + uleb(end - addr)
        prog += b"\x00\x01\x01"
    body = struct.pack("<HI", 2, len(hdr)) + hdr + bytes(prog)
    return struct.pack("<I", len(body)) + body


# ---------------------------------------------------------------------------
# ELF の組み立て

def build_elf(base, code, entry, debug_sections, local_symbols, symbols):
    strtab = bytearray(b"\0")
    symtab = bytearray(16)
    # 変数の領域（.bss）：コードの後ろから、最後の変数の終わりまで。GDB は、番地のあるセクションの中から、変数の名前を探す。
    # ないと、変数を指すポインターを表示するときに、名前が出ない。ヘッダーに関数があるときは、警告も出る
    ram = base + len(code)
    top = max((value + size for _, value, size, kind, in_text in local_symbols + symbols if kind == "object" and not in_text),
              default=ram)
    bss = 2 + len(debug_sections)
    # ローカルのシンボルは、グローバルのものより前に置く（ELF の決まり）
    for binding, group in ((0, local_symbols), (1, symbols)):  # STB_LOCAL、STB_GLOBAL
        for name, value, size, kind, in_text in group:
            info = (binding << 4) | {"object": 1, "func": 2, "file": 4}.get(kind, 0)
            symtab += struct.pack("<IIIBBH", len(strtab), value & 0xFFFF, size, info, 0,
                                  1 if in_text else bss if kind == "object" and value >= ram else 0xFFF1)
            strtab += cstr(name)
    # (名前, 種類, フラグ, アドレス, 内容, link, info, align, entsize)
    secs = [(".text", 1, 6, base, code, 0, 0, 1, 0)]
    secs += [(name, 1, 0, 0, content, 0, 0, 1, 0) for name, content in debug_sections]
    secs.append((".bss", 8, 3, ram, b"", 0, 0, 1, 0))
    secs.append((".symtab", 2, 0, 0, bytes(symtab), len(secs) + 2, 1 + len(local_symbols), 4, 16))
    secs.append((".strtab", 3, 0, 0, bytes(strtab), 0, 0, 1, 0))
    shstr = bytearray(b"\0")
    names = []
    for s in secs + [(".shstrtab",)]:
        names.append(len(shstr))
        shstr += cstr(s[0])
    secs.append((".shstrtab", 3, 0, 0, bytes(shstr), 0, 0, 1, 0))

    ehsize, phentsize, shentsize = 52, 32, 40
    data, offsets = bytearray(), []
    for s in secs:
        offsets.append(ehsize + phentsize + len(data))
        data += s[4] + b"\0" * (-len(s[4]) % 4)
    shoff = ehsize + phentsize + len(data)
    out = bytearray(b"\x7fELF" + bytes([1, 1, 1, 0]) + bytes(8))
    out += struct.pack("<HHIIIIIHHHHHH", 2, EM_Z80, 1, entry, ehsize, shoff, EF_Z80_MACH_Z80,
                       ehsize, phentsize, 1, shentsize, len(secs) + 1, len(secs))
    out += struct.pack("<IIIIIIII", 1, offsets[0], base, base, len(code), len(code), 7, 1)  # PT_LOAD
    out += data + bytes(shentsize)
    for i, (_, typ, flags, addr, content, link, info, align, entsize) in enumerate(secs):
        out += struct.pack("<IIIIIIIIII", names[i], typ, flags, addr, offsets[i],
                           max(top - ram, 0) if typ == 8 else len(content), link, info, align, entsize)
    return bytes(out)


# ---------------------------------------------------------------------------
# 呼び出し元の情報（スタックの使い方）
#
# GDB が呼び出し元（コールスタック、ステップオーバー、ステップアウト）を求めるには、命令ごとに
# 「戻りアドレスと呼び出し元の IX がどこにあるか」が要る。SDCC はこの情報を出力せず、GDB の Z80 用の
# 推測は、配列などで大きなフレームを持つ関数を読み違える。そこで、機械語を関数の先頭からたどって求め、
# .gdb の Python で GDB に渡す（GDB の Z80 は、DWARF の .debug_frame を使わない）。
#
# 位置は CFA（関数を呼び出す直前の SP）からの距離で表す。関数の先頭では、戻りアドレスが CFA-2 にある。

RP = ("bc", "de", "hl", "sp")
R8 = ("bc", "bc", "de", "de", "hl", "hl", None, "af")  # b c d e h l (hl) a
RETURN, CALLER_IX = ("return",), ("caller-ix",)        # 値：戻りアドレス、呼び出し元の IX
# このほかの値：("cfa", n) は CFA-n、("const", n) は定数、None は不明


def insn_length(code, i):
    """位置 i の Z80 の命令の長さ"""
    op = code[i]
    if op in (0xDD, 0xFD):
        op = code[i + 1] if i + 1 < len(code) else 0
        if op == 0xCB:
            return 4
        if op in (0xDD, 0xFD, 0xED):
            return 1  # 意味のない接頭辞
        index = op in (0x34, 0x35, 0x36) or 0x40 <= op < 0xC0 and op != 0x76 and (
            op & 7 == 6 or 0x70 <= op < 0x78)
        return insn_length(code, i + 1) + 1 + index
    if op == 0xCB:
        return 2
    if op == 0xED:
        return 4 if i + 1 < len(code) and code[i + 1] & 0xC7 == 0x43 else 2
    if op & 0xCF == 0x01 or op in (0x22, 0x2A, 0x32, 0x3A, 0xC3, 0xCD) or op & 0xC7 in (0xC2, 0xC4):
        return 3
    if op & 0xC7 in (0x06, 0xC6) or op in (0x10, 0x18, 0x20, 0x28, 0x30, 0x38, 0xD3, 0xDB):
        return 2
    return 1


class State:
    """命令の直前の状態。sp は CFA-SP（関数の先頭では 2。不明なら None）、regs と slots は値（slots の n は CFA-n の 2 バイト）"""

    def __init__(self):
        self.sp = 2
        self.regs = {"bc": None, "de": None, "hl": None, "af": None, "iy": None, "ix": CALLER_IX}
        self.slots = {2: RETURN}

    def copy(self):
        new = State()
        new.sp, new.regs, new.slots = self.sp, dict(self.regs), dict(self.slots)
        return new

    def push(self, reg):
        if self.sp is not None:
            self.sp += 2
            self.slots.pop(self.sp - 1, None)
            self.slots[self.sp] = self.regs[reg]

    def pop(self):
        value = self.slots.get(self.sp)
        self.move(2)
        return value

    def move(self, n):
        """SP に n を足す"""
        if self.sp is not None:
            self.sp -= n
            self.slots = {k: v for k, v in self.slots.items() if k <= self.sp}

    def merge(self, other):
        """同じ命令に別の道から来た状態と合わせ、変わったかどうかを返す。"""
        before = (self.sp, dict(self.regs), dict(self.slots))
        if self.sp != other.sp:
            self.sp = None
        for mine, theirs in ((self.regs, other.regs), (self.slots, other.slots)):
            for key in mine:
                if theirs.get(key) != mine[key]:
                    mine[key] = None
        return before != (self.sp, self.regs, self.slots)


class Unwind:
    """関数を先頭からたどり、命令ごとの状態を求める"""

    MAX_ARGS = 16      # 関数へのポインタで呼ぶ関数が取り除く引数の、最大のバイト数
    MAX_TRIES = 1000

    def __init__(self, base, code, ranges):
        """ranges は、ソースのある関数の (先頭, 末尾の次)"""
        self.base, self.code, self.ranges = base, code, sorted(ranges)
        self.entries = {start for start, _ in ranges}
        # 関数の先頭 → 関数が、呼び出し元の代わりに取り除く引数のバイト数（分からない関数は None）。
        # 呼び出す関数の結果が決まったものから順に求める。最後まで決まらないもの（戻らない関数）は入らない。
        self.cleanup = {}
        self.tables = {}  # switch の jp (hl) のアドレス → 飛ぶ先のアドレスの集合
        self._find_entries()
        found = True
        while found:
            found = {}
            for entry in sorted(self.entries - set(self.cleanup)):
                exits = self._walk(entry, False)[1]
                if exits:
                    found[entry] = exits.pop() if len(exits) == 1 else None
            self.cleanup.update(found)
        self._changed = {}
        self.states = {}  # 命令のアドレス → (関数の先頭, State)
        for entry in sorted(self.entries):
            for addr, state in self._walk(entry, True)[0].items():
                # 複数の関数からたどれる命令は、手前にある最も近い関数のものとする
                if addr not in self.states or entry <= addr:
                    self.states[addr] = (entry, state)
        self.rows = self._rows()
        self.partial = {}  # 条件付きの命令のアドレス → 条件が成り立つときだけ実行する文の行（Function.merged_lines）
        self.bodies = {}   # 関数の先頭 → 最初の文のアドレス（Function.body）

    def _find_entries(self):
        """名前のない関数（標準ライブラリの中のものなど）を、呼び出しをたどって探す"""
        seen, todo, switches = set(), list(self.entries), []
        while todo or switches:
            if not todo:                # 表の終わりは、ほかの所からジャンプする先が分かってから決める
                todo += self._table(switches.pop(), seen)
                continue
            addr = todo.pop()
            i = addr - self.base
            if addr in seen or not 0 <= i < len(self.code):
                continue
            seen.add(addr)
            insn = self.insn(addr)
            if insn[0] == 0xCD or insn[0] & 0xC7 == 0xC4:
                target = insn[1] | insn[2] << 8
                if self.base <= target < self.base + len(self.code):
                    self.entries.add(target)
                    todo.append(target)
            todo += self.successors(addr)
            if insn[0] == 0xE9:
                switches.append(addr)

    def _table(self, addr, seen):
        """switch の jp (hl) が飛ぶ先を、すぐ後ろの表から求める。seen は、ほかの所から来る命令のアドレスの集合

        表は、jp・jr の並びか、番地の並び（.dw）。番地の並びの前には、表の番地を HL に入れる命令がある。"""
        out, after, end = [], addr + 1, self.base + len(self.code)
        if b"\x21" + struct.pack("<H", after) in self.code[max(addr - 16 - self.base, 0):addr - self.base]:
            stop = min((a for a in seen if a >= after), default=end)
            while after + 2 <= stop:
                target = struct.unpack_from("<H", self.code, after - self.base)[0]
                if not self.base <= target < end:
                    break
                out.append(target)
                after += 2
                if target >= after:
                    stop = min(stop, target)
        else:
            while after < end and self.code[after - self.base] in (0xC3, 0x18):
                out.append(after)
                after += len(self.insn(after))
        self.tables[addr] = out
        return out

    def _walk(self, entry, final):
        """関数 1 つをたどり、({アドレス: State}, 取り除く引数のバイト数の集合) を返す。

        final でなければ、結果が決まっていない関数を呼ぶ道は、そこでやめる。
        関数へのポインタで呼ぶ関数（cleanup が None）は、スタックのつじつまが合うバイト数を探す。"""
        guesses = {}
        first = None
        for _ in range(self.MAX_TRIES):
            states, exits, consistent = self._follow(entry, final, guesses)
            if consistent:
                return states, exits
            first = first or (states, exits)
            for site in guesses:
                guesses[site] += 1
                if guesses[site] <= self.MAX_ARGS:
                    break
                guesses[site] = 0
            else:
                break
        return first

    def _follow(self, entry, final, guesses):
        states, exits, consistent = {}, set(), True
        todo = [(entry, State())]
        while todo:
            addr, state = todo.pop()
            i = addr - self.base
            if not 0 <= i < len(self.code) or i + insn_length(self.code, i) > len(self.code):
                continue
            if addr in states:
                if state.sp != states[addr].sp:
                    consistent = False
                if not states[addr].merge(state):
                    continue
            else:
                states[addr] = state
            state = states[addr].copy()
            insn = self.code[i:i + insn_length(self.code, i)]
            op, after = insn[0], addr + len(insn)
            target = None
            if op in (0x10, 0x18, 0x20, 0x28, 0x30, 0x38):
                target = after + insn[1] - ((insn[1] & 0x80) << 1)
            elif op in (0xC3, 0xCD) or op & 0xC7 in (0xC2, 0xC4):
                target = insn[1] | insn[2] << 8
            inside = target is not None and self.base <= target < self.base + len(self.code)

            if op == 0xCD or op & 0xC7 in (0xC4, 0xC7):  # call、rst
                removed = 0  # BDOS など、プログラムの外にあるもの
                if inside:
                    if target not in self.cleanup and not final:
                        continue
                    removed = self.cleanup.get(target, 0)
                    if removed is None:
                        removed = guesses.setdefault(addr, 0)
                state.move(removed)
                for reg in ("bc", "de", "hl", "af", "iy"):
                    state.regs[reg] = None
                todo.append((after, state))
            elif target is not None:  # jp、jr、djnz
                if state.sp == 2 and (not inside or target != entry and target in self.entries):  # 末尾呼び出し
                    if not inside:
                        exits.add(0)
                    elif target in self.cleanup:
                        exits.add(self.cleanup[target])
                else:
                    todo.append((target, state.copy()))
                if op not in (0xC3, 0x18):
                    if op == 0x10:
                        state.regs["bc"] = None
                    todo.append((after, state))
            elif op == 0xC9 or op & 0xC7 == 0xC0 or op == 0xED and insn[1] & 0xC7 == 0x45:  # ret、reti、retn
                if state.sp is not None:
                    if state.slots.get(state.sp) == RETURN:
                        exits.add(2 - state.sp)
                    else:
                        consistent = False
                if op & 0xC7 == 0xC0:
                    todo.append((after, state))
            elif 0xE9 in (op, insn[-1]) and op in (0xE9, 0xDD, 0xFD) and len(insn) <= 2:  # jp (hl)、jp (ix)、jp (iy)
                if state.regs[{0xE9: "hl", 0xDD: "ix", 0xFD: "iy"}[op]] == RETURN:
                    if state.sp is not None:
                        exits.add(-state.sp)
                elif state.sp == 2:
                    exits.add(None)  # 関数へのポインタで呼ぶための関数（___sdcc_call_hl など）
                if state.regs["hl"] != RETURN:
                    todo += [(target, state.copy()) for target in self.tables.get(addr, ())]
            else:
                self.step(state, insn)
                todo.append((after, state))
        return states, exits, consistent

    def insn(self, addr):
        i = addr - self.base
        return self.code[i:i + insn_length(self.code, i)]

    def successors(self, addr):
        """関数の中で、addr の命令の次に実行する命令（関数の呼び出しでは、戻ってきた後の命令）"""
        insn = self.insn(addr)
        op, after, out = insn[0], addr + len(insn), []
        if op in (0x10, 0x18, 0x20, 0x28, 0x30, 0x38):
            out.append(after + insn[1] - ((insn[1] & 0x80) << 1))
        elif op == 0xC3 or op & 0xC7 == 0xC2:
            out.append(insn[1] | insn[2] << 8)
        if not (op in (0xC3, 0x18, 0xC9, 0xE9) or op in (0xDD, 0xFD) and insn[1:] == b"\xe9"
                or op == 0xED and insn[1] & 0xC7 == 0x45):
            out.append(after)
        return out + self.tables.get(addr, [])

    def restores(self, addr):
        """addr の命令が、inc c ; dec c（値が 0 かどうかを調べる組）の 2 つ目で、値を元に戻すか"""
        before = addr - 1
        if before not in self.states or addr not in self.states:
            return False
        first, second = self.insn(before), self.insn(addr)
        return first[0] & 0xC6 == 0x04 and first[0] & 0x38 != 0x30 and second == bytes([first[0] ^ 1]) \
            and self.successors(before) == [addr] and not self.restores(before)

    def changed(self, addr):
        """addr の命令が値を変えるレジスタの集合。1 バイトごとの名前で返す（関数の呼び出しでは空）"""
        if self.restores(addr) or len(self.insn(addr)) == 1 and self.restores(addr + 1):
            return set()
        if addr not in self._changed:
            insn, state = self.insn(addr), State()
            state.regs = {reg: ("value", reg) for reg in state.regs}
            if insn[0] == 0x10:
                state.regs["bc"] = None
            elif self.successors(addr) == [addr + len(insn)] and insn[0] != 0xCD and insn[0] & 0xC7 not in (0xC4, 0xC7):
                self.step(state, insn)
            pairs = {reg for reg, value in state.regs.items() if value != ("value", reg)}
            op = insn[1] if insn[0] in (0xDD, 0xFD) and insn[1] & 0xC7 == 0x46 else insn[0]  # ld r, (ix+d)
            if op == 0x10:
                one = "b"
            elif op == 0xCB:
                one = "bcdehl a"[insn[1] & 7]
            elif 0x40 <= op < 0x80 or op & 0xC6 == 0x04 or op & 0xC7 == 0x06:
                one = "bcdehl a"[op >> 3 & 7]
            elif 0xB8 <= op < 0xC0 or op in (0xFE, 0xB7, 0xA7, 0x37, 0x3F):  # cp、or a、and a、scf、ccf
                one = "f"
            else:
                one = None
            self._changed[addr] = {one} if one and pairs else {
                name for name, (regnum, _) in BYTE_REGS.items() if REG_NAMES[regnum] in pairs}
        return self._changed[addr]

    @staticmethod
    def reads(insn):
        """命令 insn が値を使うレジスタの集合（1 バイトごとの名前）。関数の呼び出しと ret の分は含まない"""
        op, hl = insn[0], {"h", "l"}
        plain = ("b", "c", "d", "e", "h", "l", None, "a")
        if op in (0xDD, 0xFD) and len(insn) > 1:
            hl = {"ixl", "ixh"} if op == 0xDD else {"iyl", "iyh"}
            insn, op = insn[1:], insn[1]
        pair = ({"b", "c"}, {"d", "e"}, hl, set())[op >> 4 & 3]
        source, dest = ({plain[n]} if plain[n] else hl for n in (op & 7, op >> 3 & 7))
        if op == 0xCB:
            return {plain[insn[-1] & 7]} if len(insn) == 2 and plain[insn[-1] & 7] else hl
        if op == 0xED:
            sub = insn[1]
            pair = ({"b", "c"}, {"d", "e"}, hl, set())[sub >> 4 & 3]
            if sub & 0xCF == 0x43:                     # ld (nn), rr
                return pair
            if sub & 0xC7 == 0x42:                     # adc / sbc hl, rr（sbc hl, hl は、前の値によらない）
                return set() if sub == 0x62 else hl | pair
            if sub & 0xC6 == 0x40:                     # in r, (c)、out (c), r
                return {"b", "c"} | ({plain[sub >> 3 & 7]} - {None} if sub & 1 else set())
            if sub in (0x67, 0x6F):                    # rrd、rld
                return {"a"} | hl
            return set("abcdehl") if sub >= 0xA0 else {"a"} if sub in (0x44, 0x47, 0x4F) else set()
        if op < 0x40:
            if op & 0xCF == 0x09:                      # add hl, rr
                return hl | pair
            if op in (0x02, 0x12):                     # ld (bc), a、ld (de), a
                return pair | {"a"}
            if op in (0x0A, 0x1A) or op & 7 == 3:      # ld a, (bc)、ld a, (de)、inc rr、dec rr
                return pair
            if op & 6 == 4:                            # inc r、dec r
                return dest
            return {0x10: {"b"}, 0x22: hl, 0x32: {"a"}, 0x36: hl}.get(
                op, {"a"} if op in (0x07, 0x08, 0x0F, 0x17, 0x1F, 0x27, 0x2F) else set())
        if op < 0x80:                                  # ld r, r'
            return set() if op == 0x76 else source | (hl if op >> 3 & 7 == 6 else set())
        if op < 0xC0:                                  # xor a, a などは、前の値によらない
            return set() if op in (0x97, 0x9F, 0xAF) else {"a"} | source
        if op & 0xCF == 0xC5:                          # push
            return pair if op != 0xF5 else {"a"}
        if op & 7 == 6 or op == 0xD3:
            return {"a"}
        return {0xE3: hl, 0xE9: hl, 0xF9: hl, 0xEB: set("dehl"), 0xD9: set("bcdehl")}.get(op, set())

    def stack_register(self, addr):
        """push なら (True, レジスタの組)、pop なら (False, レジスタの組)、ほかの命令なら None"""
        insn = self.insn(addr)
        prefix, op = (insn[0], insn[1]) if insn[0] in (0xDD, 0xFD) and len(insn) > 1 else (0, insn[0])
        if op & 0xCB != 0xC1 or op & 0x0F not in (0x01, 0x05):
            return None
        return bool(op & 4), {0xDD: "ix", 0xFD: "iy"}.get(prefix) or ("bc", "de", "hl", "af")[op >> 4 & 3]

    def depth(self, addr):
        """addr の命令の直前の CFA-SP。分からなければ None"""
        return self.states[addr][1].sp if addr in self.states else None

    def cells(self, addr):
        """addr の命令が読む、スタックの場所と、書く場所（CFA からの位置の集合）。関数の呼び出しの分は含まない。

        レジスタが指す場所が分からなければ、その分は None になる。"""
        if addr not in self.states:
            return None, None
        state, insn = self.states[addr][1], self.insn(addr)
        hl, offset, op = "hl", 0, insn[0]
        if op in (0xDD, 0xFD) and len(insn) > 1:
            hl, insn = "ix" if op == 0xDD else "iy", insn[1:]
            op = insn[0]
            if len(insn) > 1 and op not in (0x21, 0x22, 0x2A, 0x26, 0x2E):
                offset = insn[1] - (insn[1] & 0x80) * 2

        def at(pair, count=1, offset=0):
            value = state.regs[pair]
            if not value or value[0] == "const":
                return None if not value else set()  # 定数のアドレスは、スタックではない
            return {offset - value[1] + n for n in range(count)} if value[0] == "cfa" else None
        sp = state.sp
        if op & 0xCB == 0xC1 and op & 0x0F in (0x01, 0x05):  # pop、push
            if sp is None:
                return (set(), None) if op & 4 else (None, set())
            return (set(), {-sp - 1, -sp - 2}) if op & 4 else ({-sp, 1 - sp}, set())
        if op == 0xE3:                                 # ex (sp), hl
            return (None, None) if sp is None else ({-sp, 1 - sp}, {-sp, 1 - sp})
        if op == 0xED and insn[1] in (0xA0, 0xB0):     # ldi、ldir
            count = state.regs["bc"] if insn[1] == 0xB0 else ("const", 1)
            if not count or count[0] != "const":
                return None, None
            return at("hl", count[1]), at("de", count[1])
        if op in (0x02, 0x12, 0x0A, 0x1A):             # ld (bc), a など
            found = at("bc" if op in (0x02, 0x0A) else "de")
            return (found, set()) if op & 8 else (set(), found)
        sub = insn[-1] if op == 0xCB else op
        if op == 0xCB and sub & 7 == 6 or op in (0x34, 0x35):
            found = at(hl, 1, offset)
            return found, set() if op == 0xCB and 0x40 <= sub < 0x80 else found
        if 0x70 <= op < 0x78 and op != 0x76 or op == 0x36:
            return set(), at(hl, 1, offset)
        if 0x40 <= op < 0xC0 and op & 7 == 6 and op != 0x76:
            return at(hl, 1, offset), set()
        return set(), set()

    @staticmethod
    def step(state, insn):
        """分岐しない命令 1 つを実行する。SP が分からなくなったら、sp を None にする。"""
        regs, op, hl = state.regs, insn[0], "hl"
        if op in (0xDD, 0xFD) and len(insn) > 1:
            hl, op, insn = "ix" if op == 0xDD else "iy", insn[1], insn[1:]

        def add(value, n):
            if value and value[0] == "cfa":
                return "cfa", value[1] - n
            return ("const", value[1] + n) if value and value[0] == "const" else None

        def signed(n):
            return n - 0x10000 if n & 0x8000 else n
        pair = RP[op >> 4 & 3] if op >> 4 & 3 != 2 else hl
        if op == 0xCB:
            if len(insn) == 2 and not 0x40 <= insn[1] < 0x80 and R8[insn[1] & 7]:
                regs[R8[insn[1] & 7]] = None
        elif op == 0xED:
            sub = insn[1]
            if sub == 0x7B:  # ld sp, (nn)
                state.sp = None
            elif sub & 0xCF == 0x4B:  # ld rr, (nn)
                regs[RP[sub >> 4 & 3]] = None
            elif sub & 0xC7 == 0x42:  # adc / sbc hl, rr
                regs["hl"] = None
            elif sub & 0xC7 == 0x40 and R8[sub >> 3 & 7]:  # in r, (c)
                regs[R8[sub >> 3 & 7]] = None
            elif sub >= 0xA0:  # ldir など
                regs["bc"] = regs["de"] = regs["hl"] = None
            elif sub in (0x44, 0x57, 0x5F, 0x67, 0x6F):  # neg、ld a, i、ld a, r、rrd、rld
                regs["af"] = None
        elif op & 0xCB == 0xC1 and op & 0x0F in (0x01, 0x05):  # pop、push
            pair = ("bc", "de", hl, "af")[op >> 4 & 3]
            if op & 4:
                state.push(pair)
            else:
                regs[pair] = state.pop()
        elif op & 0xCF == 0x01:  # ld rr, nn
            if pair == "sp":
                state.sp = None
            else:
                regs[pair] = ("const", signed(insn[1] | insn[2] << 8))
        elif op & 0xC7 == 0x03:  # inc rr、dec rr
            n = -1 if op & 8 else 1
            if pair == "sp":
                state.move(n)
            else:
                regs[pair] = add(regs[pair], n)
        elif op & 0xCF == 0x09:  # add hl, rr
            other = regs[pair] if pair != "sp" else ("cfa", state.sp) if state.sp is not None else None
            value = regs[hl]
            if value and value[0] == "const":
                regs[hl] = add(other, value[1])
            elif other and other[0] == "const":
                regs[hl] = add(value, other[1])
            else:
                regs[hl] = None
        elif op == 0xF9:  # ld sp, hl
            value = regs[hl]
            if value and value[0] == "cfa":
                state.slots = {n: v for n, v in state.slots.items() if n <= value[1]}
                state.sp = value[1]
            else:
                state.sp = None
        elif op == 0xEB:  # ex de, hl
            regs["de"], regs["hl"] = regs["hl"], regs["de"]
        elif op == 0xE3:  # ex (sp), hl
            value, regs[hl] = regs[hl], state.slots.get(state.sp)
            if state.sp is not None:
                state.slots[state.sp] = value
        elif op == 0xD9:  # exx
            regs["bc"] = regs["de"] = regs["hl"] = None
        elif op == 0x2A:  # ld hl, (nn)
            regs[hl] = None
        elif 0x40 <= op < 0x80:  # ld r, r'
            dest = R8[op >> 3 & 7]
            if dest and op != 0x76 and op & 0x3F != (op >> 3 & 7) * 9:
                # (ix+d) を読むときの h・l は HL
                regs[hl if dest == "hl" and op & 7 != 6 else dest] = None
        elif op & 0xC6 == 0x04 or op & 0xC7 == 0x06:  # inc r、dec r、ld r, n
            dest = R8[op >> 3 & 7]
            if dest:
                regs[hl if dest == "hl" else dest] = None
        elif 0x80 <= op < 0xC0 or op & 0xC7 == 0xC6 or op in (0x07, 0x08, 0x0A, 0x0F, 0x17, 0x1A, 0x1F, 0x27,
                                                              0x2F, 0x37, 0x3A, 0x3F, 0xDB):
            regs["af"] = None

    def condition(self, addr):
        """条件付きの命令の条件：(調べるフラグ, 条件が成り立つときの、そのフラグの値)"""
        op = self.insn(addr)[0]
        kind = op >> 3 & (7 if op & 0x80 else 3)   # NZ、Z、NC、C、PO、PE、P、M（jr は C まで）
        flag = (0x40, 0x01, 0x04, 0x80)[kind >> 1]
        return flag, flag * (kind & 1)

    def tails(self):
        """ソースのある関数の最後の、ソースのない関数（標準ライブラリの掛け算など）への jp（条件付きのものもある）のアドレス"""
        def source(addr):
            return any(start <= addr < end for start, end in self.ranges)
        out = []
        for addr in sorted(self.states):
            insn = self.insn(addr)
            if (insn[0] == 0xC3 or insn[0] & 0xC7 == 0xC2) and self.depth(addr) == 2 and source(addr) \
                    and not source(insn[1] | insn[2] << 8):
                out.append(addr)
        return out

    def sources(self):
        """ソースのある関数の範囲（続いているものは 1 つにする）"""
        out = []
        for start, end in self.ranges:
            if out and start <= out[-1][1]:
                out[-1] = (out[-1][0], max(end, out[-1][1]))
            else:
                out.append((start, end))
        return out

    def _rows(self):
        """.gdb に書く表。1 行は、同じ情報が続く命令の範囲ごとに
        (先頭, 末尾の次, 関数の先頭, CFA を求めるレジスタ, それに足す数, 戻りアドレスの場所,
        呼び出し元の IX の場所, 関数が取り除く引数のバイト数)。

        場所は、CFA からの距離か、レジスタの名前。IX の場所が None なら、IX は変わっていない。"""
        out = []
        for addr in sorted(self.states):
            entry, state = self.states[addr]
            ix = state.regs["ix"]
            if ix and ix[0] == "cfa":
                cfa = ("ix", ix[1])
            elif state.sp is not None:
                cfa = ("sp", state.sp)
            else:
                continue
            places = []
            for value in (RETURN, CALLER_IX):
                found = [-n for n, v in sorted(state.slots.items()) if v == value]
                found += [r for r, v in sorted(state.regs.items()) if v == value]
                places.append(found[0] if found else None)
            if ix == CALLER_IX:
                places[1] = None
            elif places[1] is None:
                continue
            if places[0] is None:
                continue
            end = addr + insn_length(self.code, addr - self.base)
            row = (entry,) + cfa + tuple(places) + (self.cleanup.get(entry) or 0,)
            if out and out[-1][1] == addr and out[-1][2:] == row:
                out[-1] = (out[-1][0], end) + row
            else:
                out.append((addr, end) + row)
        return out


# ---------------------------------------------------------------------------
# ローカル変数の位置
#
# SDCC の .cdb には、変数ごとに場所が 1 つしか書かれず、その場所が有効な範囲も書かれない。レジスタや、計算の
# 途中の値を置くスタックの場所は、ほかの値にも使われるので、範囲の外で読むと誤った値になる。また、初期値の
# ある static 変数を持つ関数では、スタック上の配列などの位置が実際の命令と違う。
# そこで、SDCC の中間コード（--dump-i-code の .dumpraw1・.dumploop・.dumplospre・.dumprange・.dumprassgn と、
# --i-code-in-asm で .lst に入るコメント）から、場所と範囲を読む。範囲の外では、GDB は <optimized out> と表示する。

# 一時変数：番号、型、{ sir@ 元の変数の、SDCC が付けた名前}、[場所]
TEMP = r"iTemp\d+ \[k(\d+) lr\d+:\d+ so:-?\d+\]\{[^}]*\}\{([^}]*)\}(\{ sir@ \w*\})?(?:\[([^\]]*)\])?"


QUALIFIERS = r"(?:volatile-|const-|unsigned-|signed-|register-|restrict-)*"


def temp_size(typ):
    """中間コードの型（unsigned-int fixed など）→ バイト数。構造体や配列などは None"""
    if re.search(r"\*(?: \w+)*$", typ.strip()):  # int generic* fixed など
        return 2
    m = re.match(QUALIFIERS + r"(_BitInt\((\d+)\)|_Bool|char|int|long-int|longlong-int|float)(?: \w+)*$", typ.strip())
    if not m:
        return None
    return -(-int(m.group(2)) // 8) if m.group(2) else {
        "_Bool": 1, "char": 1, "int": 2, "long-int": 4, "float": 4, "longlong-int": 8}[m.group(1)]


def point_sizes(symbols, functions):
    """long long・_Bool・_BitInt を指すポインタの型に、指す先のバイト数を付ける（SI:S#8 など）

    .cdb では、指す先の大きさがなく、long long は int と、_Bool と _BitInt は 1 バイトの整数と区別できない。中間コードの型から求める。"""
    found = {}      # (モジュール, 関数, 中間コードでの名前) → バイト数
    for (module, func), info in functions.items():
        for name, typ, spilled in re.findall(
                r"(\w+) \[k\d+ lr\d+:\d+ so:-?\d+\]\{ [^}]*\}\{([^}]*)\}(?:\{ sir@ (\w+)\})?", "\n".join(code.text for code in info.raw)):
            m = re.match(QUALIFIERS + r"(longlong-int|_Bool|_BitInt\(\d+\))[^(]*\*", typ)
            if m:
                found[module, func, spilled or name] = temp_size(m.group(1))
    for sym in symbols:
        *outer, last = sym["type"].split(",")
        if not re.match(r"(?:SI)?:[SU]$", last) or not any(re.match("D[^AF]", t) for t in outer) or "DF" in outer:
            continue
        if sym["scope"] == "L":
            module, func = sym["owner"].split(".") if "." in sym["owner"] else (None, sym["owner"])
            block = r"\d+_%d" % sym["block"] if sym["block"] else r"10000_\d+"      # レジスタで渡される引数には、番号がない
            name = re.compile(r"_%s_%s_%s$|%s$" % (func, sym["name"], block, sym["name"]))
        else:
            func, name = None, re.compile("_%s$" % sym["name"])
        size = next((size for (m, f, n), size in found.items() if name.match(n) and (func is None or f == func and module in (None, m))), None)
        if size:
            sym["type"] += "#%d" % size


def cdb_type(text, structs, module):
    """構文木の型（const-char generic* const [3] など）→ (.cdb の型, バイト数)。分からなければ None"""
    m = re.match(QUALIFIERS + r"(?:struct (\w+)|void|_BitInt\(\d+\)|[\w-]+)", text)
    base = m.group(0).split("-")[-1]
    if m.group(1):
        size = max((offset + n for offset, _, _, n in structs.get((module, m.group(1)), ())), default=None)
        typ = "ST%s:S" % m.group(1)
    elif base == "void":
        size, typ = 0, "SV:S"
    else:
        size = temp_size(m.group(0))
        unsigned = "unsigned-" in m.group(0) or base == "char" and "signed-" not in m.group(0)
        code = "" if base.startswith("_") else {1: "SC", 2: "SI", 4: "SF" if base == "float" else "SL", 8: "SI"}.get(size)
        typ = None if code is None else code + (":U" if unsigned else ":S")
    # 型は、内側から順に書いてある（配列の配列は、内側の要素数が先）
    for token in re.findall(r"\w*\*|\[\d+\]|function +\([^()]*\)", text[m.end():]):
        if size is None or typ is None:
            return None
        if token.endswith("*"):
            size, typ = 2, "DG," + typ
        elif token.startswith("["):
            count = int(token[1:-1])
            size, typ = size * count, "DA%dd,%s" % (count, typ)
        else:
            size, typ = 2, "DF," + typ
    return (typ, size) if size and typ else None


def read_constants(stem, module, dbg):
    """const の変数の S: 行を、構文木と中間コード（<stem>.dumpast と .dumpraw1）の型から作って、dbg に加える

    SDCC は、const の変数の型を .cdb に書かない。アドレス（L: 行）だけがある。構文木には、宣言の初期値の式がない。"""
    types = {}                      # (名前, ブロックの番号) か、中間コードでの名前 → 型
    for suffix, pattern in ((".dumpraw1", r"\b(_\w+)() \[k\d+ lr[^]]*\]\{[^{}]*\}\{([^{}]*) __code\}"),
                            (".dumpast", r"SYMBOL \(L\S+ B(\d+) (\w+)=[^)]*\) type \((.*) __code\)")):
        try:
            f = open(stem + suffix, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with f:
            for first, second, typ in (found for text in f for found in re.findall(pattern, text)):
                types[(second, int(first)) if second else first] = typ
    known = {sym["key"] for sym in dbg.symbols}
    for key in list(dbg.labels):
        scope, owner, name = split_name(key)
        if key in known or name.startswith("__") or owner and owner.split(".")[0] != module:
            continue
        block = int(key.split("$")[-1]) if scope == "L" else 0
        mangled = r"_%s_%s_\d+_%d$" % (owner.split(".")[1], name, block) if scope == "L" else "_%s$" % name
        text = types.get((name, block)) or next((types[k] for k in types if isinstance(k, str) and re.match(mangled, k)), None)
        typ = text and cdb_type(text, dbg.structs, module)
        if typ:
            body = "%s({%d}%s),D,0,0" % (key if scope == "L" else key + "$0_0$0", typ[1], typ[0])
            dbg.symbols.append({**parse_symbol(body), "module": module})


def read_bit_fields(stem, module, dbg):
    """_Bool と _BitInt のビットフィールドの位置を、中間コード（<stem>.dumpraw1）と、前後のメンバーから決める

    SDCC は、この 2 つの型では、.cdb に、ビットフィールドであることも、ビットの位置も書かない。"""
    used = {}                       # 構造体の名前 → {(オフセット, 先頭のビット, ビット数)}（使っているメンバーだけ）
    try:
        f = open(stem + ".dumpraw1", encoding="utf-8", errors="replace")
    except OSError:
        return
    with f:
        for text in f:
            m = re.search(r"\{[^{}]*-bitfield \{(\d+),(\d+)\}[^{}]*\} = .*"
                          r"\{(?:const-|volatile-)*struct (\w+) [^{}]*\} \+ (\w+) \{", text)
            if m:
                used.setdefault(m.group(3), set()).add((int(m.group(4), 0), int(m.group(1)), int(m.group(2))))
    for (owner, name), fields in dbg.structs.items():
        if owner != module or not any(typ in (":S", ":U") for _, _, typ, _ in fields):
            continue
        places = used.get(name, set())
        # .cdb では、構造体と共用体の区別がない。先頭がバイトの途中にあるか、オフセットが 0 でないものがあれば、構造体
        struct = any(offset or re.match(r"SB[1-9]", typ) for offset, _, typ, _ in fields) or any(p[1] for p in places)
        found, end = [], (0, 0)     # end は、前のビットフィールドの終わり：(オフセット, ビット)
        for offset, field, typ, size in fields:
            start = end[1] if end[0] == offset else 0
            m = re.match(r"SB(\d+)\$(\d+)", typ)
            if m:
                end = (offset, int(m.group(1)) + int(m.group(2)))
            elif typ in (":S", ":U"):
                boolean = typ == ":S" and size == 1
                bits = {n for o, first, n in places if (o, first) == (offset, start) and (n == 1 or not boolean)}
                beside = [t for o, f, t, _ in fields if o == offset and f != field]
                if boolean and not bits and any(t == ":S" or t.startswith("SB") for t in beside):
                    bits = {1}
                if start and not (struct and bits):
                    continue        # 位置が決まらないメンバーは、書かない
                if len(bits) == 1:
                    typ, end = "SB%d$%d=%s" % (start, min(bits), typ), (offset, start + min(bits))
            found.append((offset, field, typ, size))
        fields[:] = found


def restore_arguments(stem, module, dbg):
    """スタックで渡される引数の型を、宣言の型に戻す

    SDCC は、上位のバイトを使わない引数の型を、バイト数の少ない型に変えて .cdb に書く。中間コード（<stem>.dumpraw1）には、
    宣言の型がある。"""
    starts, found = {}, []          # 関数の最初のブロックの番号 → 関数、引数らしい名前：[(ブロックの番号, 名前, 型)]
    try:
        f = open(stem + ".dumpraw1", encoding="utf-8", errors="replace")
    except OSError:
        return
    with f:
        for text in f:
            m = re.match(r".*?\(l\d+:s\d+:k\d+:[^)]*:b(\d+)\)\s+(?:proc _(\w+) )?", text)
            if m and m.group(2):
                starts[int(m.group(1))] = m.group(2)
            elif m:
                found += [(int(m.group(1)), name, typ) for name, typ in
                          re.findall(r"(?<!\w)([A-Za-z]\w*) \[k\d+ lr0:0 so:[1-9]\d*\]\{[^{}]*\}\{([^{}]*)\}", text)]
    types = {}
    for block, name, typ in found:
        start = max((b for b in starts if b <= block), default=None)
        types.setdefault((starts.get(start), name), typ)
    for sym in dbg.symbols:
        if sym["scope"] == "L" and sym["onstack"] and sym["offset"] > 0:
            owner, _, func = sym["owner"].partition(".")
            text = types.get((func, sym["name"])) if owner == module else None
            typ = text and cdb_type(text, dbg.structs, module)
            if typ and typ[1] > sym["size"]:
                sym["type"], sym["size"], sym["narrowed"] = *typ, True    # 渡される値は、上位のバイトがない


def argument_registers(types):
    """関数の引数の型のリスト → レジスタで渡される引数ごとの、バイトごとのレジスタ（SDCC の __sdcccall(1)）"""
    sizes = [2 if "*" in t else temp_size(t) for t in types]
    first = {1: ["a"], 2: ["l", "h"], 4: ["e", "d", "l", "h"]}.get(sizes[0]) if sizes else None
    second = {(1, 1): ["l"], (1, 2): ["e", "d"], (2, 2): ["e", "d"]}.get(tuple(sizes[:2]))
    return [regs for regs in (first, second) if regs]


class ICode:
    """中間コード 1 つ"""

    @staticmethod
    def _places(spilled, place):
        """一時変数の場所：バイトごとのレジスタ（[a d ] のように、名前ごとに空白が付く）か、スタックの上の変数の名前

        引数の名前には、SDCC が付ける _<関数>_ がないことがある。レジスタの b などと区別するために、= を付ける。"""
        if spilled == "{ sir@ }" and place and not place.endswith(" ") and place != "remat":
            return ["=" + place]
        return place.split()

    @staticmethod
    def _arrived(text):
        m = re.search(r" = p?call .*\{([^{}]*?) function   \(.*\) (__\w+\(\d\) |__\w+ )?fixed\}", text)
        if not m or m.group(2) not in (None, "__sdcccall(0) "):
            return None
        size = 2 if "*" in m.group(1) else temp_size(m.group(1))
        return ({1: ["l"], 2: ["l", "h"], 4: ["l", "h", "e", "d"]} if m.group(2) else
                {1: ["a"], 2: ["e", "d"], 4: ["e", "d", "l", "h"]}).get(size)

    def __init__(self, line):
        m = re.match(r"(.*?)\(l(\d+):s(\d+):k(\d+):[^)]*:b(\d+)\)\s+(.*)", line, re.S)
        self.path, self.text = m.group(1), m.group(6)
        self.line, self.order, self.key, self.block = (int(n) for n in m.groups()[1:5])
        text = m.group(6)
        m = re.match(r"proc _(\w+) \[[^\]]*\]\{[^}]*\}\{(?:(.*?) function )?", text)
        self.function = m and m.group(1)
        self.returns = m and m.group(2) or ""  # 関数の戻り値の型
        m = m and re.search(r" function   \( (.*)\) fixed\}\s*$", text)
        # 引数の型。( ) の中の , では分けない
        self.parameters = re.findall(r"(?:[^,()]|\([^()]*\))+", m.group(1)) if m else ()
        self.receives = " = recv " in text      # 引数を受け取る
        self.arrived = self._arrived(text)      # 関数の戻り値がある、バイトごとのレジスタ（分からなければ None）
        self.sends = bool(re.match(r"send |push ", text))  # 引数を渡す
        # スタックに積む引数の型と、アドレスか、スタックの上の変数に書く値の型
        m = re.match(r"push .*?\{([^{}]*)\}(?:\{ sir@ \w*\})?(?:\[[^]]*\])?\{parmPush", text)
        self.pushes = m and (2 if "*" in m.group(1) else temp_size(m.group(1).replace(" literal", "")) or -1)
        m = re.match(r"\*\(.* := .*?\{([^{}]*)\}(?:\{ sir@ \w*\})?(?:\[[^]]*\])?\s*$", text) \
            or re.match(r"(?!iTemp)\w+ \[k\d+ lr\d+:\d+ so:-?[1-9]\d*\]\{[^{}]*\}\{([^{}]*)\}(?:\[[^]]*\])? :?= ", text)
        self.width = m and temp_size(m.group(1).replace(" literal", ""))  # 書くバイト数
        self.calls = bool(re.search(r"(?:^| = )p?call ", text))
        self.temps = [(int(k), spilled[7:-1], self._places(spilled, place), temp_size(typ))
                      for k, typ, spilled, place in re.findall(TEMP, text)]
        self.result = self.temps[0][0] if re.match(TEMP + " :?= ", text) else None  # 値が決まる一時変数
        self.uses = [t[0] for t in self.temps[self.result is not None:]]
        self.copies = self.result is not None and len(self.uses) == 1 and " := " in text  # 一時変数の代入だけ
        # 値のビットが変わらない型の変換（int と unsigned int など）
        kinds = [re.search(r"float|_BitInt|_Bool|bool", typ) for _, typ, _, _ in re.findall(TEMP, text)]
        self.casts = self.result is not None and len(self.uses) == 1 and bool(re.search(r" = \([^)]*\)iTemp", text)) \
            and self.temps[0][3] == self.temps[1][3] and not any(kinds)
        m = self.result is not None and re.search(r" := ([-+.\w]+) \{[^}]*\}\s*$", text)
        self.constant = m.group(1) if m else None  # 代入する定数
        m = self.result is not None and re.search(r" = .*\} [-+] (0x[0-9a-f]+) \{[^}]*\}\s*$", text)
        self.shifts = bool(m and int(m.group(1), 16))  # 0 でない定数を足し引きする
        m = self.result is not None and re.search(r" := (?!iTemp)(\w+) \[k\d+ lr[^]]*\]\{[^}]*\}\{[^}]*\}(?:\[[^]]*\])?\s*$", text)
        self.loads = m.group(1) if m else None     # メモリーに置く変数の値を、一時変数に入れる
        m = re.match(r"(?!iTemp)(\w+) \[k\d+ lr\d+:\d+ so:[^]]*\]\{[^}]*\}\{[^}]*\}(?:\[[^]]*\])? :?= ", text)
        self.stores = m and m.group(1)         # メモリーに置く変数への代入
        self.memory = set(re.findall(r"\b(_\w+) \[k\d+ lr0:0 ", text))  # 読み書きする、メモリーに置く変数
        wrote = re.match(r"(_\w+) \[k\d+ lr0:0 [^]]*\]\{[^}]*\}\{([^}]*)\} :?= ", text)
        self.stores_to = (wrote.group(1), temp_size(wrote.group(2))) if wrote else (None, 0)  # 書くメモリーの変数と、そのバイト数
        self.address = " = &[" in text and "".join(self.memory)  # アドレスを取るだけの変数
        if self.address:
            self.memory = set()
        self.through = bool(re.search(r"@\[|^\*\(", text))  # アドレスで読み書きする
        self.mentions = re.findall(r"\b_\w+_\d+_\d+\b", text)  # 名前が出てくる変数
        self.assigns = " := " in text          # 計算のない代入
        self.computes = self.result is not None and not re.search(r" := | = (?:\(|recv |call )", text)  # 計算
        self.updates = bool(m) and m.group(1) in re.findall(r"(\w+) \[k\d+ lr", text[m.end():])  # その変数の値を使う計算
        m = re.match(r"([\w-]+)\(\$(\d+)\) :", text)           # case -5: のラベルには - がある
        self.label = m and m.group(1)
        # 次に実行する中間コード：ラベルの名前と、すぐ後ろに進むかどうか
        self.number = int(m.group(2)) if m else None
        self.targets = re.findall(r"goto ([\w-]+)", text) + re.findall(r"; ([\w-]+)", text if text.startswith("jtab") else "")
        self.falls = not re.match(r"goto |jtab|ret\b|eproc ", text)
        self.jumps = text.startswith("goto ")
        if re.match(r"ret\b", text):
            self.targets.append("_return")


class Extent:
    """変数の宣言のあるブロックの、構文木での範囲"""

    def __init__(self, block):
        self.last = block          # 中のブロックの、最後の番号
        self.next = float("inf")   # ブロックを出た後の、最初の番号
        self.line = 0              # 中の文の、最後の行


class Function:
    """中間コードから読んだ、関数 1 つの情報"""

    def __init__(self):
        self.addresses = {}  # 中間コードの番号 → 関数の先頭からの位置
        self.codes = []      # 最後の中間コード（ICode）。実行ファイルでの順
        self.names = {}      # 一時変数の番号 → (変数の名前, ブロックの番号)
        self.places = {}     # 一時変数の番号 → バイトごとの場所
        self.sizes = {}      # 一時変数の番号 → バイト数（最適化で、変数の型より小さくなることがある）
        self.stack = {}      # (変数の名前, ブロックの番号) → スタック上の位置
        self.raw = []        # 最適化の前の中間コード（ICode）。ソースでの順
        self.images = {}     # raw での番号 → 最適化の後で、その代入の値を決める中間コードの番号。値が消えていれば None
        self.syncs = set()   # ループの前後で、変数の今の値を、同じ変数の別の一時変数に入れる中間コードの番号
        self.returns = ""    # 戻り値の型
        self.live = None     # 中間コードごとの、直前と直後に値が要る一時変数の集合
        self.jumps = {}      # 関数の先頭からの位置 → その位置にある、関数の中へのジャンプ命令の、行き先のラベルの番号
        self.conditional = set()  # そのうちの、条件付きのジャンプ命令の位置
        self.marks = {}      # ジャンプ先のラベルの番号 → 位置
        self.memory = {}     # 関数の先頭からの位置 → その位置の命令が読み書きする、メモリーに置く変数の名前
        # アドレスに書く命令：(関数の先頭からの位置, 書く先のメモリーに置く変数の名前か None, 書くバイト数)
        self.writes = []
        self.stacked = {}    # 関数の先頭からの位置 → その位置の命令が pop なら 1、push なら -1
        self.changes = {}    # 関数の先頭からの位置 → その位置の ld・inc・dec が値を入れるレジスタ
        self.called = set()  # call 命令の、関数の先頭からの位置
        self.compiled = set()  # ソースのある関数の名前
        self.tails = {}      # 関数の外へのジャンプ命令の、関数の先頭からの位置 → その前の、最後の call 命令の位置
        self.calculations = set()  # レジスタの値を変えるだけの命令の、関数の先頭からの位置
        self.saves = set()   # A の値を、アドレスで書く命令（ld -1 (ix), a など）の位置
        self.after = {}      # 関数の先頭からの位置 → その次の命令の位置
        self.early = {}      # 前の文の命令の間で、値を決めていることがある中間コード → (一時変数, 元の位置, 移した位置)
        self.leaves = {}     # 関数の先頭からの位置 → その位置にある、関数の外へのジャンプ命令と ret が、無条件かどうか
        self.assigned = {}   # 展開した関数の最後の計算と、呼び出した側の代入が 1 つになった所：中間コードの番号 → (代入の位置, 代入の文)
        self.sharing = {}    # 中間コードの番号 → (その命令で一緒に実行する、後の文の行, その文の前に代入が済んでいる変数, その文)
        self.stale = []      # 後の文の行にした命令の (先頭, 末尾の次, 前の値が残っている変数)
        self.body = 0        # スタックなどを用意する命令の後の、最初の文の位置
        self.instant = False # 1 行で書いた関数で、用意する命令がないか
        self.merged = None   # merged_lines の答え
        self.partial = {}    # 条件付きの命令の位置 → 条件が成り立つときだけ実行する文の行
        self.returning = {}  # 条件付きの ret の位置 → (条件の中間コード, 条件が成り立つときだけ実行する return の行)
        self.extents = {}    # ブロックの番号 → Extent
        self.sites = {}      # 展開した関数のブロックの番号 → 呼び出しの文の行
        self.outers = {}     # 構文木のブロックの番号 → そのすぐ外側のブロックの番号
        self.bodies = {}     # 展開した関数の、引数と本体のブロックの番号 → 呼び出しの (パス, 行)
        self.owners = {}     # ソースの (パス, 行) → その行のある関数の名前
        self.entries = {}    # 呼び出しの文の行にした、展開した関数の最初の命令の位置 → (その次の命令の位置, 展開した関数の本体のブロックの番号)
        self.closing = None  # } の行の命令（ret など）の、関数の先頭からの位置

    def finish(self, before, after):
        """before・after は、変数を使う範囲ごとに一時変数を分ける処理の前と後の中間コード"""
        # 分けてできた一時変数には、変数の名前がない。同じ中間コードの、分ける前の一時変数の名前を付ける。
        before = {code.key: code for code in before}
        known = {t[0] for code in before.values() for t in code.temps}
        found = {}
        for code in after:
            old = before.get(code.key)
            pairs = []
            if old and old.result is not None and code.result is not None:
                pairs.append((old.result, code.result))
            if old and len(old.uses) == len(code.uses):
                pairs += zip(old.uses, code.uses)
            for a, b in pairs:
                if b not in known and a in self.names:
                    found.setdefault(b, set()).add(self.names[a])
        for temp, names in found.items():
            if len(names) == 1:
                self.names.setdefault(temp, names.pop())

        self.codes.sort(key=lambda code: code.order)
        # 掛け算や float の計算は、関数の呼び出しに変わり、中間コードの番号も変わる。前後の中間コードの間にある、番号の
        # 消えた代入が、その呼び出しの結果の代入になる。
        raw, calls = {code.key: i for i, code in enumerate(self.raw)}, {}
        for i, code in enumerate(self.codes):
            name = self.names.get(code.result) or code.stores
            if code.key not in raw and code.key not in self.syncs and name:
                last = next((raw[c.key] for c in reversed(self.codes[:i]) if c.key in raw), len(raw))
                after = next((raw[c.key] for c in self.codes[i:] if c.key in raw), 0)
                calls.setdefault((last, after, name), []).append(code.key)
        for (last, after, name), keys in calls.items():
            gone = []  # 計算した一時変数を変数に代入するところは、1 つにまとめる
            for d in range(last + 1, after):
                code = self.raw[d]
                if self.images[d] is None and name in (self.names.get(code.result), code.stores):
                    if gone and code.uses == [self.raw[gone[-1][-1]].result]:
                        gone[-1].append(d)
                    else:
                        gone.append([d])
            if len(gone) == len(keys):
                self.images.update({d: key for ds, key in zip(gone, keys) for d in ds})

        following = self.following(self.codes)
        live = [set() for _ in range(len(self.codes) + 1)]
        ends = [set() for _ in self.codes]
        changed = True
        while changed:
            changed = False
            for i in range(len(self.codes) - 1, -1, -1):
                code = self.codes[i]
                end = set().union(*(live[j] for j in following[i]))
                begin = (end - {code.result}) | set(code.uses)
                if begin != live[i] or end != ends[i]:
                    live[i], ends[i], changed = begin, end, True
        self.live = list(zip(live, ends))

    @staticmethod
    def following(codes):
        """中間コードごとの、次に実行する中間コードの位置"""
        labels = {}
        for i, code in enumerate(codes):
            if code.label:
                labels.setdefault(code.label, []).append(i)
        return [([i + 1] if code.falls and i + 1 < len(codes) else [])
                + [j for target in code.targets for j in labels.get(target, ())] for i, code in enumerate(codes)]

    @classmethod
    def reaching(cls, codes, defs):
        """中間コードごとの、直前に届いている代入の集合。defs は {代入の位置: 番号}。どの代入も通らない道は -1"""
        following = cls.following(codes)
        states = [None] * len(codes)
        todo = [(0, frozenset((-1,)))] if codes else []
        while todo:
            i, state = todo.pop()
            if states[i] is None or not state <= states[i]:
                states[i] = state if states[i] is None else states[i] | state
                state = frozenset((defs[i],)) if i in defs else states[i]
                todo += [(j, state) for j in following[i]]
        return states

    def valid(self, name, temps, lost=(), sharing=()):
        """変数 name の、ソースでの今の値を持っている中間コードの位置の集合（その直前の値で考える）：
        {一時変数か、None（メモリーに置いた変数）: 集合}

        最適化で、代入が消えたり、ほかの文の前や後ろに移ったりすると、一時変数の値は、その行での変数の値と違う。
        最適化の前の中間コードで、その場所に届いている代入が決める値だけを、変数の値とする。
        lost は、命令が消えている代入（最適化の後の中間コードの番号）、sharing は、メモリーの同じ場所を使う、ほかの変数の一時変数。"""
        kept = {code.key: i for i, code in enumerate(self.codes)}
        raw = {code.key: i for i, code in enumerate(self.raw)}
        stored = (name, (name[0], 0))  # スタックで渡される引数の名前には、ブロックの番号がない
        defs = {i for i, code in enumerate(self.raw) if self.names.get(code.result) == name or code.stores in stored}
        images = {i: None if self.images[i] in lost else self.images[i] for i in defs}
        # 計算した一時変数を変数に代入するところは、計算と代入が、最適化の後の 1 つの中間コードになる
        first = {key: min(d for d in defs if images[d] == key) for key in set(images.values()) - {None}}
        # 同じ定数の代入は、どれも同じ値になる（SDCC は、すでにその値なら、代入を消す）
        constants = {}
        for d in sorted(defs):
            if self.raw[d].constant is not None:
                constants.setdefault(self.raw[d].constant, d)

        def same(d):
            """代入 d と同じ値を決める代入の代表"""
            d = first.get(images[d], d)
            return constants.get(self.raw[d].constant, d)
        source = self.reaching(self.raw, {d: same(d) for d in defs})
        # 中間コードごとの、ソースでの位置。最適化で加わった中間コードは、前後の中間コードの間で同じ行のもの、なければ次の
        # （それもなければ前の）中間コードの位置
        converted = {self.images[d]: d for d in sorted(self.images, reverse=True) if self.images[d] not in raw}
        places, after = [None] * len(self.codes), None
        for i in range(len(self.codes) - 1, -1, -1):
            code = self.codes[i]
            after = raw.get(code.key, after if code.falls else None)
            places[i] = after
        last, turned = len(self.raw), {}
        for i, code in enumerate(self.codes):
            if code.key in raw or code.key in converted:
                last = raw.get(code.key, converted.get(code.key))
                places[i] = last
            elif code.key not in self.syncs and places[i] is not None:
                places[i] = next((r for r in range(last + 1, places[i]) if self.raw[r].line == code.line), places[i])
            elif code.constant is not None and places[i] is not None:  # ループの前の代入（i = 0 など）が変わったもの
                turned[i] = next((r for r in range(places[i] - 1, last, -1) if self.raw[r].key not in kept
                                  and self.raw[r].constant == code.constant
                                  and self.names.get(self.raw[r].result) == self.names.get(code.result)), None)
                if turned[i] is not None:
                    places[i] = turned[i]
        for i, code in enumerate(self.codes):
            if places[i] is None and i and self.codes[i - 1].falls and places[i - 1] is not None:
                places[i] = places[i - 1]

        def before(i):
            """中間コードの位置 i の直前に、ソースで届いている代入の集合"""
            place = places[i]
            if place is None or self.codes[i].key in raw or not self.raw[place].label:
                return source[place] if place is not None else None
            last = place - 1             # 最適化で、ラベルの直前に加わった中間コード
            if last >= 0 and self.raw[last].falls:
                return {same(last)} if last in defs else source[last]
            return arriving(i)

        def arriving(i):
            """位置 i の直前にある、最適化で加わったラベル（ループの終わりなど）に、ジャンプで届く代入の集合"""
            label = next((self.codes[j].label for j in range(i, -1, -1) if self.codes[j].label), None)
            jumps = [raw.get(code.key) for code in self.codes if label in code.targets]
            if not jumps or None in jumps or any(source[j] is None for j in jumps):
                return None
            return set().union(*(source[j] for j in jumps))
        moved = {}   # 中間コードの位置 → その前後を代入が移った、代入の集合
        for i, place in enumerate(places):
            moved[i] = {d for d in defs if images[d] in kept and place is not None and self.raw[d].constant is None
                        and (d < place) != (kept[images[d]] < i)}
        # 一時変数とメモリーごとの、届いている代入。別の場所への代入の後は、古い値が残っている（-2）
        stale = dict.fromkeys((kept[key] for key in images.values() if key in kept), -2)
        held = {}
        for temp in [None] + temps:
            held[temp] = self.reaching(self.codes, {**stale, **{
                i: i for i, code in enumerate(self.codes)
                if (code.stores in stored or code.result in sharing if temp is None else code.result == temp)}})

        def origins(i, seen=()):
            """中間コードの位置 i の代入が決める値は、最適化の前の、どの代入の値か"""
            if i < 0 or i in seen:
                return {i} if i < 0 else set()
            code = self.codes[i]
            if code.key in first:
                return {same(first[code.key])}
            if turned.get(i) is not None:
                return {same(turned[i])}
            if code.key in self.syncs:  # その位置での、変数の値を写したもの
                return before(i) or {-2}
            if code.loads in stored and held[None][i] is not None:
                return set().union(*(origins(j, (*seen, i)) for j in held[None][i]))
            copies = code.copies or code.stores and code.assigns and len(code.uses) == 1  # 一時変数の値をそのまま入れる
            if copies and held.get(code.uses[0]) and held[code.uses[0]][i] is not None:
                return set().union(*(origins(j, (*seen, i)) for j in held[code.uses[0]][i]))
            return {-2}
        out = {}
        for temp in held:
            out[temp] = set()
            for i, place in enumerate(places):
                sources = before(i)
                if place is None or sources is None or held[temp][i] is None:
                    continue
                found = set().union(*(origins(j) for j in held[temp][i]))
                # -1（どの代入も通らない道）は、一時変数では値がない（_track で除く）。メモリーでは最初の値
                if (found == sources if temp is None else found | {-1} == sources | {-1}) and not moved[i] & sources:
                    out[temp].add(i)
        return out

    def move_marks(self):
        """命令より前に書かれた、その命令の後の中間コードの位置を直す

        SDCC は、最後の最適化（peephole）で続きの命令をまとめて書き換えると、間にある中間コードの印を、書き換えた最初の
        命令の前に集める（例：and a,#3 ; jr nz,… ; ld d,#0 の最後が ld d,a になる）。そのままでは、条件付きのジャンプを
        するときも、しないときだけ実行する行で止まる。また、メモリーに置く変数への代入が終わる前に、次の行で止まる。"""
        self._move_marks_after_repeats()
        self._move_marks_before_jumps()
        self._move_marks_after_stores()
        self._move_marks_after_writes()
        self._move_marks_after_pops()
        self._move_marks_after_results()
        for i, code in enumerate(self.codes):
            if code.targets and code.falls:
                self._move_marks_after_jump(i)
                self._move_marks_after_return(i)
                self._move_marks_after_inverted_jump(i)

    def _branches(self, i):
        """i 番目の条件付きの中間コードの所から続く、分岐の命令の位置：([その中間コードの行き先へのジャンプ], 次の、ほかの分岐)

        行き先が関数の最後の ret なら、行き先へのジャンプは、条件付きの ret になっていることがある。"""
        numbers = {code.number: code.label for code in self.codes if code.label}
        wanted = {self._follow(target) for target in self.codes[i].targets}
        first = next((j for j in range(i, 0, -1) if self.codes[j - 1].label or self.codes[j - 1].targets), 0)
        begin = min((self.addresses[c.key] for c in self.codes[first:i + 1] if c.key in self.addresses), default=None)
        labels, found = {self.marks[n] for n in numbers if n in self.marks}, []
        jumps = {offset for offset, n in self.jumps.items() if n in numbers}     # 1 つの中間コードの中のジャンプは除く
        returning = any(c.label in wanted and self.leaves.get(self.addresses.get(c.key)) for c in self.codes) and not all(
            "_return" in c.targets for c in self._then(i))
        for offset in sorted(jumps | self.leaves.keys() | labels):
            if begin is None or offset < begin:
                continue
            if offset in labels and offset > begin:
                break
            if offset in self.leaves and not self.leaves[offset] and returning:
                found.append(offset)
            elif offset in self.leaves or offset in jumps and self._follow(numbers[self.jumps[offset]]) not in wanted:
                return found, offset
            if offset in jumps:
                found.append(offset)
        return found, None

    def _then(self, i):
        """i 番目の条件付きの中間コードの後の、次のラベルまでの中間コード"""
        return list(itertools.takewhile(lambda c: not c.label, self.codes[i + 1:]))

    def _move_marks_after_jump(self, i):
        """i 番目の条件付きの中間コードの後の印が、そのジャンプ命令より前にあれば、ジャンプ命令の後に移す"""
        found, then = self._branches(i)[0], self._then(i)
        places = [self.addresses[c.key] for c in then if c.key in self.addresses]
        if not found or not places or found[0] < min(places):
            return
        wanted = {self._follow(target) for target in self.codes[i].targets}
        # found と同じく、ほかの所に進む分岐の前まで
        same = sum(1 for c in itertools.takewhile(lambda c: not c.targets or wanted & {self._follow(t) for t in c.targets}, then)
                   if c.targets)
        if same and len(found) != same + 1:
            return                       # 同じ行き先の条件が続いていて、どのジャンプがどの条件のものか分からない
        last = found[0] if same else found[-1]
        for c in then:
            if self.addresses.get(c.key, last + 1) <= last:
                self.addresses[c.key] = self.after[last]

    def _move_marks_after_return(self, i):
        """i 番目の「条件が成り立てば return」が、条件付きの ret か、関数の終わりへの条件付きのジャンプ 1 つになっていれば、
        その後の中間コードを、その命令の後に移す"""
        offset = self._branches(i)[1]
        # || でつないだ条件では、return の前に、ほかの条件から来るラベルがある
        then = list(itertools.takewhile(lambda c: c.label not in self.codes[i].targets, self.codes[i + 1:]))
        after = self.codes[i + 1 + len(then):]
        numbers = {code.number: code.label for code in self.codes if code.label}
        if self.leaves.get(offset, offset not in self.conditional or numbers.get(self.jumps.get(offset)) != "_return") \
                or not after or not then or not all(c.label or "_return" in c.targets for c in then):
            return
        for c in then + after:
            if self.addresses.get(c.key, offset + 1) <= offset:
                self.addresses[c.key] = self.after[offset]
        self.returning[offset] = self.codes[i].key, {c.line for c in then if not c.label}

    def _move_marks_after_inverted_jump(self, i):
        """i 番目の「条件が成り立たなければ else へ」が、「成り立てば if の終わりへ」というジャンプ 1 つになっていれば、その後の
        中間コードを、そのジャンプの後に移す

        if の中の命令が全部消えて、if の終わりへの goto だけが残ると、SDCC は、この 2 つのジャンプをまとめて、if の中の文の
        印をジャンプの前に書く。"""
        goto = next((j for j in range(i + 1, len(self.codes)) if self.codes[j].label or self.codes[j].targets), None)
        if goto is None or not self.codes[goto].jumps or self.addresses.get(self.codes[goto].key) is None:
            return
        after = itertools.takewhile(lambda c: c.label, self.codes[goto + 1:])
        offset = self.addresses[self.codes[goto].key]
        target = next((c.label for c in self.codes if c.label and c.number == self.jumps.get(offset)), None)
        # switch の中の、中身のない case の break などでは、印が、2 つのジャンプの間にある
        before = next((o for o in self.conditional if self.after[o] == offset), None)
        first = next((c.label for c in self.codes if c.label and c.number == self.jumps.get(before)), None)
        if before is not None and offset not in self.conditional and target and first \
                and self._follow(target) == self._follow(self.codes[i].targets[0]) \
                and self._follow(first) == self._follow(self.codes[goto].targets[0]) != self._follow(target) \
                and all(self.addresses.get(c.key, offset) == offset for c in self.codes[i + 1:goto]):
            for c in self.codes[i + 1:goto + 1]:
                self.addresses.pop(c.key, None)
            self.returning[before] = self.codes[i].key, {c.line for c in self.codes[i + 1:goto + 1]}
            return
        if offset not in self.conditional or not any(c.label in self.codes[i].targets for c in after) \
                or self._follow(target) != self._follow(self.codes[goto].targets[0]):
            return
        for c in self.codes[i + 1:]:
            if self.addresses.get(c.key, offset + 1) <= offset:
                self.addresses[c.key] = self.after[offset]

    def _follow(self, label):
        """label に進んだ後に、最初に命令がある所のラベル（goto だけなら、その行き先）"""
        labels = {code.label: i for i, code in enumerate(self.codes) if code.label}
        seen = set()
        while label in labels and label not in seen:
            seen.add(label)
            i = labels[label]
            while i + 1 < len(self.codes) and self.codes[i].label:
                label, i = self.codes[i].label, i + 1
            if not self.codes[i].jumps:
                break
            label = self.codes[i].targets[0]
        return label

    def _move_marks_after_repeats(self):
        """1 つの中間コードの中の繰り返し（ld a,#3 ; 1$: srl h ; rr l ; dec a ; jr nz,1$ など）の途中にある、次の中間コードの印を、
        繰り返しの後に移す"""
        numbers = {code.number for code in self.codes if code.label}
        for offset, number in self.jumps.items():
            begin = self.marks.get(number, offset + 1)
            if number not in numbers and begin <= offset in self.after:
                for code in self.codes:
                    if begin < self.addresses.get(code.key, begin) <= offset:
                        self.addresses[code.key] = self.after[offset]

    def _move_marks_before_jumps(self):
        """計算とまとめて書かれた、条件付きのジャンプ命令（dec c ; jr nz,… の jr）を、ジャンプの中間コードのものにする

        SDCC は、計算の結果でそのままジャンプするとき、ジャンプの中間コードの印を、ジャンプ命令の後に書く。"""
        numbers = {code.label: code.number for code in self.codes if code.label}
        ranges = self.ranges()
        for i, (code, (begin, end)) in enumerate(zip(self.codes, ranges)):
            if not i or not code.targets or begin is None or begin != end or ranges[i - 1][0] is None:
                continue
            found = [offset for offset, number in self.jumps.items() if ranges[i - 1][0] < offset < begin
                     and self.after[offset] == begin and number in {numbers.get(target) for target in code.targets}]
            if found:
                self.addresses[code.key] = found[0]

    def _move_marks_after_stores(self):
        """変数の出てこない中間コードの所にある、その変数を読み書きする命令までを、変数の出てくる前の中間コードのものにする"""
        # 同じ変数に書く文（ticks++; ticks++; など）の印が、最初の命令の前に集まっていれば、書く命令の数で分ける
        for i, first in enumerate(self.codes):
            name, size = first.stores_to
            begin = self.addresses.get(first.key)
            if not size or begin is None:
                continue
            pile = list(itertools.takewhile(lambda code: self.addresses.get(code.key, begin) == begin and not (
                code.label or code.targets or code.calls), self.codes[i:]))
            count = sum(code.stores_to == first.stores_to for code in pile)
            end = next((self.addresses[code.key] for code in self.codes[i + len(pile):] if code.key in self.addresses), 0)
            stores = [offset for offset, n, length in self.writes
                      if begin <= offset < end and n == name for _ in range(length)]
            if count > 1 and len(stores) == count * size:
                for code in pile[1:]:
                    self._delay(code, self.after[stores[size - 1]])
        places = [i for i, code in enumerate(self.codes) if code.key in self.addresses]
        for offset, name in sorted(self.memory.items()):
            here = next((i for i in reversed(places) if self.addresses[self.codes[i].key] <= offset), None)
            for i in range(here if here is not None else -1, -1, -1):
                code = self.codes[i]
                begin = self.addresses.get(code.key, 0)     # 呼び出しの文の命令でも、call より前なら、前の文のものがある
                if name in code.memory or code.label or code.targets \
                        or code.calls and any(begin <= called < offset for called in self.called):
                    break
            else:
                continue
            if i != here and name in code.memory:
                for c in self.codes[i + 1:here + 1]:
                    self._delay(c, self.after[offset])

    def _delay(self, code, offset):
        """中間コード code の位置を、前の文の命令の後の offset に移す"""
        if code.key in self.addresses:
            first = self.early.get(code.key, (None, self.addresses[code.key]))[1]
            self.early[code.key] = code.result, first, offset
            self.addresses[code.key] = offset

    def _move_marks_after_writes(self):
        """スタックの上の変数や、アドレスで書く文（p->a = 0; p->b = 0; など）の書く命令が、次の文の印の後にあれば、印を移す

        書く命令の数が、それぞれの文が書くバイト数の合計と同じところだけを、順に分ける。"""
        def expected(code):
            """code が書くバイト数。分からなければ None。メモリーに置く変数は、ふつう ld (nn), a などで書くので 0"""
            if code.width or code.through and code.result is None or code.stores and not code.memory:
                return code.width
            places = self.places.get(code.result, ())
            if code.loads and places == ["=" + code.loads[0]] or code.copies and self.places.get(code.uses[0]) == places:
                return 0                 # 同じ場所にある値を、そのまま使う
            spilled = [p for p in places if p not in BYTE_REGS and p not in ("remat", "err")]
            return (self.sizes.get(code.result) if len(places) == 1 else len(spilled)) if spilled else 0

        def written(begin, end, codes):
            """begin 〜 end の書く命令の位置（1 バイトごと）。codes の中の、アドレスで書く文が書かない変数に書くものは除く"""
            names = {None}.union(*(code.memory for code in codes if code.width))
            return [offset for offset, name, size in self.writes if begin <= offset < end and name in names
                    for _ in range(size)]

        last = {after: offset for offset, after in self.after.items()}
        for i, (code, (begin, end)) in enumerate(zip(self.codes, self.ranges())):
            # A での計算が終わり、スタックかビットフィールドに書く命令が、次の文の印の後にあるとき
            if begin != end and last.get(end) in self.calculations and end in self.saves \
                    and (re.match(r"\*\(.*-bitfield \{", code.text) or self.places.get(code.result)
                         and not set(self.places[code.result]) & {*BYTE_REGS, "remat", "err"}):
                for following in self.codes[i + 1:]:
                    if following.label or following.targets or following.calls or self.addresses.get(following.key, end) != end:
                        break
                    if following.key in self.early:
                        self._delay(following, self.after[end])
                    elif following.key in self.addresses:
                        self.addresses[following.key] = self.after[end]
        ranges = self.ranges()
        for i, (code, (begin, end)) in enumerate(zip(self.codes, ranges)):
            # レジスタが足りなくてスタックに置いた計算の結果は、その書く命令が全部、次の文の印の後にあるときだけ調べる
            total = code.width or begin == end and expected(code)
            if not total or begin is None or len(written(begin, end, [code])) >= total:
                continue
            for j in range(i + 1, len(self.codes)):
                following, more = self.codes[j], expected(self.codes[j])
                if following.label or more is None:
                    break
                total += more
                writes = written(begin, ranges[j][1] or 0, self.codes[i:j + 1])
                if len(writes) > total:
                    break
                if len(writes) == total and ranges[j][0] < ranges[j][1]:
                    done = 0
                    for c in self.codes[i:j + 1]:
                        if done and self.addresses.get(c.key, begin) <= writes[done - 1]:
                            self._delay(c, self.after[writes[done - 1]])
                        done += expected(c)
                    break
                if following.targets:
                    break

    def _move_marks_after_pops(self):
        """メモリーに書く文の途中で、pop した値を push で戻す前に、次の文の印があれば、戻した後に移す"""
        ranges = self.ranges()
        for i, (code, (begin, end)) in enumerate(zip(self.codes, ranges)):
            taken = sum(n for offset, n in self.stacked.items() if begin is not None and begin <= offset < end)
            if not code.width or taken <= 0:
                continue
            stop = next((r[0] for c, r in zip(self.codes[i + 1:], ranges[i + 1:])
                         if (c.label or c.targets or c.calls or c.sends) and r[0] is not None), end)
            for offset in sorted(o for o in self.stacked if end <= o < stop):
                taken += self.stacked[offset]
                if not taken:
                    for c in self.codes[i + 1:]:
                        if self.addresses.get(c.key, offset + 1) <= offset:
                            self._delay(c, self.after[offset])
                    break

    def _move_marks_after_results(self):
        """前の文の計算の結果をレジスタに入れる命令（inc b など）の前に、次の中間コードの印があれば、その命令の後に移す"""
        for i, code in enumerate(self.codes[1:], 1):
            before = self.codes[i - 1]
            offset = self.addresses.get(code.key)
            if code.label or before.result is None or before.result == code.result or offset is None \
                    or self.live is None or before.result not in self.live[i][1]:
                continue
            registers = set(self.places.get(before.result, ()))
            if before.receives and self.arrivals.get(before.key) == self.places.get(before.result):
                continue                 # 引数は、もうそのレジスタにある
            begin = offset
            for c in self.codes[i:]:         # 同じ所にある、次の計算の結果のレジスタ。それを変える命令は、次の計算のもの
                first = self.early.get(c.key, (None, self.addresses.get(c.key, begin)))[1]     # 印を移す前の場所
                if first != begin or c.targets:
                    break
                registers -= set(self.places.get(c.result, ())) if c.result != before.result else set()
            while self.changes.get(offset, {""}) <= registers:
                offset = self.after[offset]
            end = min((self.addresses[c.key] for c in self.codes[i + 1:] if self.addresses.get(c.key, begin) > begin), default=offset)
            # 後でまた変わるなら、まだ計算の途中（r -= 4 の ld bc, #-4 ; add hl, bc ; ld c, l など）
            if offset != begin and not any(offset <= o < end and names & registers for o, names in self.changes.items()):
                self._delay(code, offset)

    def ranges(self):
        """中間コードごとの (先頭, 末尾の次)。命令がなければ、先頭 == 末尾の次"""
        out, after = [], None
        for code in reversed(self.codes):
            begin = self.addresses.get(code.key, after)
            out.append((begin, begin if after is None or begin is None else max(begin, after)))
            after = begin
        return out[::-1]

    def whole_ranges(self, size):
        """ranges の、最後の命令を関数の終わりまでとしたもの。size は関数のバイト数"""
        self.merged_lines()
        ranges = self.ranges()
        if ranges[-1][0] is None:        # 関数の終わりの命令がない（ループの終わりの jr が最後）
            last = max((i for i, (begin, _) in enumerate(ranges) if begin is not None), default=0)
            ranges[last] = (ranges[last][0], size)
        return ranges

    def statements(self):
        """中間コードごとの、表示する文：[最適化の前の中間コード（ICode）]

        最適化で、ほかの文の前や後ろに移った命令や、加わった命令には、その場所では実行していない文の行が付いている。
        （例：if の外に移った、if の中の計算。ループの前に加わった、ループの中の値の写し。）
        そのまま表示すると、通っていない行で止まったように見えるので、前の文の続きか、次の文の始まりとする。"""
        raw = {code.key: i for i, code in enumerate(self.raw)}
        order = [raw.get(code.key) for code in self.codes]

        entered = {target for code in self.raw + self.codes for target in code.targets}

        def branches(code):
            return bool(code.label in entered or code.targets or not code.falls)
        control = [(i, order[i]) for i, code in enumerate(self.codes) if order[i] is not None and branches(code)]

        def moved(i):
            """中間コード i が、分岐かラベルを越えて移っているか"""
            if order[i] is None:
                return True
            following = next((d for d in order[i + 1:] if d is not None), None)
            if self.codes[i].line != self.raw[order[i]].line and following is not None and following < order[i]:
                return True                  # 後ろにあった文の計算
            before = next((d for j, d in reversed(control) if j < i), -1)
            after = next((d for j, d in control if j > i), len(self.raw))
            return not before <= order[i] <= after
        labels = {code.label: i for i, code in enumerate(self.raw) if code.label}
        loops = {target for i, code in enumerate(self.raw) for target in code.targets if labels.get(target, i) < i}

        def joins(code):
            """行が、前にある（通っていないこともある）文のものになっているラベル。ループの先頭のラベルの行は、ループの文のもの
            だが、for と do の continue のラベルの行は、ループの中の最後の文のもの"""
            return code.label and (code.label not in loops or code.label.startswith(("_forcontinue_", "_docontinue_")))
        kept = [order[i] is not None and (branches(code) or not moved(i)) for i, code in enumerate(self.codes)]
        final = {code.key for code in self.codes}
        here = {code.key for code, keep in zip(self.codes, kept) if keep}
        out = []
        for i, code in enumerate(self.codes):
            if kept[i]:
                out.append(self._storing(code, order[i], final) or self.raw[order[i]])
                continue
            before = next((j for j in range(i - 1, -1, -1) if kept[j] or branches(self.codes[j])), None)
            if before is not None and (not kept[before] or branches(self.codes[before])):
                before = None                # 分岐かラベルの直後
            after = next((j for j in range(i + 1, len(self.codes)) if kept[j]), None)
            following = next((j for j in range(i + 1, len(self.codes)) if kept[j] and not joins(self.codes[j])), None)
            near = [self.raw[order[j]] for j in (before, following) if j is not None]
            if code.assigns or code.label:
                after = following
            # 掛け算などは、関数の呼び出しに変わっている。前後の間にある、番号の消えた中間コードの文
            for j, step in ((before, 1), (after, -1)):
                d, gone = order[j] + step if j is not None else -1, []
                while 0 <= d < len(self.raw) and not branches(self.raw[d]) and self.raw[d].key not in here:
                    if self.raw[d].key not in final:   # ほかの所に移ったものは除く
                        gone.append(self.raw[d])
                    d += step
                if step > 0 or j is None or not joins(self.codes[j]) or d < 0 or self.raw[d].key in final:
                    near += gone             # ラベルの前が、条件が定数で消えた if の中なら、通っていない
            if before is not None and code.jumps:
                near = near[:1]              # 前の文の後の、ほかの所へのジャンプ
            if code.key in self.syncs and code.constant is not None and following is not None:
                # ループの前の代入（i = 0 など）は、ループの中で使う一時変数への代入に変わっている
                first = next((order[j] for j in range(i - 1, -1, -1) if kept[j]), -1)
                last = next((d for d in range(order[following] - 1, first, -1)
                             if self.names.get(self.raw[d].result) == self.names[code.result]), None)
                if last is not None and self.raw[last].key not in final and self.raw[last].constant == code.constant:
                    out.append(self.raw[last])
                    continue
            line = code.line
            if code.calls and i and self.codes[i - 1].sends:
                # SDCC は、この呼び出しに、次の中間コードの行を付ける（SDCCBBlock.c の addiCodeToeBBlock）
                line = out[i - 1].line
            # 行の合う文がなければ、すぐ前の命令の文（ループの前に移った計算など）
            nearest = out[-1] if before is not None else near[0] if near else code
            out.append(next((c for c in near if c.line == line), nearest))
        return out

    def _storing(self, code, place, final):
        """中間コード code が、後の文の代入もしていれば、その文（最適化の前の中間コード）。place は、code の、最適化の前の位置

        SDCC は、計算と、その値の代入を 1 つにまとめて、計算の行を付ける。計算が、変数の値を決めるほかの文でもあれば（例：
        s = a + b; global = s;）、その文を表示して、代入の文の行にはブレークポイントだけを置けるようにする。"""
        if not code.stores or self.raw[place].stores:
            return None
        stores = [d for d in range(place + 1, len(self.raw)) if self.raw[d].stores == code.stores]
        labels = {c.label: d for d, c in enumerate(self.raw) if c.label}

        def always(d):
            """code の後に、必ず通る所か"""
            return all(labels.get(target, 0) <= d for c in self.raw[place + 1:d] for target in c.targets)
        # 条件がいつも同じ if では、通らない側の代入も消えている
        limit = min((d for d in range(place + 1, len(self.raw)) if self.raw[d].key in final), default=len(self.raw))
        found = next(itertools.chain((self.raw[d] for d in stores if d < limit and always(d)),
                                     (self.raw[d] for d in stores)), None)
        if found is None or found.key in final or found.line == code.line:
            return None
        if not code.receives and any(key == code.key and self.raw[d].line == code.line
                                     and self.raw[d].result in self.names for d, key in self.images.items()):
            order = {c.key: i for i, c in enumerate(self.codes)}
            changed = {self.names.get(self.raw[d].result) for d in range(place, self.raw.index(found)) if d in self.images
                       and order.get(self.images[d], order[code.key]) >= order[code.key]}
            self.sharing[code.key] = found.line, changed - {None}, found
            return None
        return found

    def lines(self, size):
        """関数の中の行：[(位置, 行, その行を表示するか, そこで止まるか)]。表示しない行は、ブレークポイントを置くためのもの

        size は関数のバイト数。"""
        merged, ranges = self.merged_lines(), self.whole_ranges(size)
        shown = self.statements()
        # ジャンプ先のラベルの前に加わった命令（ループを抜けた後の写しなど）は、ラベルの後の文の行にするが、そこでは止まらない。
        # 止まると、GDB はその文のブレークポイントをそこに置くので、ラベルにジャンプしてきたときに止まらない
        entered = {target for code in self.codes for target in code.targets}
        labels = {code.label: i for i, code in enumerate(self.codes) if code.label}
        places = {code.key: i for i, code in enumerate(self.codes)}
        rows, empty, passing = {}, {}, set()     # 位置 → 表示する行、命令のない行 → 位置、止まらない位置

        def leaves(i):
            """命令のない i 番目の中間コードの後、次の命令を実行せずに、ほかの所に進むか"""
            for code, (begin, end) in zip(self.codes[i:], ranges[i:]):
                if begin is not None and begin < end:
                    break
                if code.jumps:
                    return ranges[labels[code.targets[0]]][0] != ranges[i][0] if code.targets[0] in labels else True
            return False

        def joined(i):
            """命令のない i 番目の中間コードの後の、同じ位置に、ほかの所から来るラベルがあるか"""
            same = itertools.takewhile(lambda j: ranges[j][0] in (None, ranges[i][0]), range(i + 1, len(ranges)))
            return any(self.codes[j].label in entered for j in same)

        def outside(code, begin):
            """展開した関数の、命令のない文の後の命令が、その関数の外（呼び出した側など）にあるか。そこで止まっても、その関数の中ではない"""
            body = self._place(code)
            return body is not None and not any(body in self._callers(self._place(other)) for other, (first, last) in zip(shown, ranges)
                                                if first == begin and first < last)
        rests, calls = self._calls_expanded(shown, ranges)
        for i, (code, (begin, end)) in enumerate(zip(shown, ranges)):
            through = code.key in rests or any(self.codes[j].label in entered for j in range(i + 1, places.get(code.key, 0) + 1))
            if begin is not None and begin < end:
                rows[begin] = code.line
                if self.codes[i].key in self.sharing:   # 値を書く命令の前で、代入の文の行に止まる
                    follows = rows.get(max((o for o in rows if o < begin), default=None)) == code.line and not any(
                        c.label in entered for c in self.codes[:i] if self.addresses.get(c.key) == begin)
                    line, changed, storing = self.sharing[self.codes[i].key]
                    wrote = self._assigning(self.codes[i], begin, end, follows)
                    if wrote is None:
                        empty.setdefault(line, begin)
                    else:
                        rows[wrote] = line
                        if storing.key in rests:   # 展開した関数から戻った後の代入
                            passing.add(wrote)
                        if self._place(storing) != self._place(code):
                            self.assigned[code.key] = wrote, storing
                        self.stale.append((wrote, end, changed))
                if through:
                    passing.add(begin)
            elif begin is not None and not code.label and not through and not leaves(i) and not joined(i) \
                    and not outside(code, begin):
                empty.setdefault(code.line, begin)
        early = self._early_parts(shown, ranges, entered)
        passing |= early
        if min(rows, default=None) in early:   # 関数の先頭では必ず止まるので、先に終わる文の行にする
            first = min(rows)
            rows[first] = next(line for offset, line in sorted(rows.items()) if offset not in passing)
            passing.discard(first)
        unsplit = set()
        for offset, (line, body, previous, inner) in sorted(calls.items()):
            for n in inner:
                empty.setdefault(n, offset)
            # レジスタの値を変えるだけの、展開した関数の最初の命令を、呼び出しの文の行にする。その文の命令が 1 つしかなければ、
            # ブレークポイントだけを置く。別のファイルの関数には、それを置けない（GDB は、ファイルが変わる所にある、命令のない行を
            # 捨てる）ので、最初の文の代わりに、呼び出しの文の行で止まる
            second, other = self.after[offset], line // FILE_LINES != rows[offset] // FILE_LINES
            split = offset in self.calculations and rows.get(second, rows[offset]) == rows[offset]
            if previous in unsplit:      # 2 つ目の呼び出しの行にすると、その行のブレークポイントが、1 つ目の関数の後になる
                unsplit.add(offset)
                continue
            if other and not split:
                second = min((o for o in rows if o > offset), default=ranges[-1][0])
            if (split or other and second) and not {offset, second} & passing:
                empty.update((n, second) for n, o in empty.items() if o == offset and n // FILE_LINES != line // FILE_LINES)
                rows[second] = rows.get(second, rows[offset])
                rows[offset], self.entries[offset] = line, (second, body)
            elif not other:
                empty.setdefault(line, offset)
                unsplit.add(offset)
        end = ranges[-1][0]
        if end is not None and end < size:
            rows[end] = self.last_line(shown, ranges, rests)
            passing.discard(end)
            if self.closing is not None and self.closing > end:
                rows[self.closing] = self.codes[-1].line
        for offset, line, others in merged:
            if others:
                rows[offset] = line
                passing.discard(offset)
                empty.update((n, offset) for n in others)
        for offset, called in self.tails.items():
            # call と ret をまとめた jp。return や } の行にすると、呼ぶ前に、呼んだ後の行が表示される
            before = [i for i, (begin, _) in enumerate(ranges) if begin is not None and begin <= offset]
            i = next((i for i in reversed(before) if not re.match(r"ret\b|eproc |goto ", self.codes[i].text) and not self.codes[i].label), None)
            if i is None or not self.codes[i].calls or called >= ranges[i][0]:
                continue
            callee = re.search(r"\bcall _(\w+) ", self.codes[i].text)
            # ソースのない関数（掛け算など）で、呼び出しの文にほかの命令があれば、そのまま、return の行で止まる
            if not callee or callee.group(1) in self.compiled or shown[i].line not in {n for o, n in rows.items() if o != offset}:
                rows[offset] = shown[i].line
                (passing.add if shown[i].key in rests else passing.discard)(offset)    # 引数で関数を展開した文の途中では、止まらない
                empty = {n: o for n, o in empty.items() if o != offset or any(ranges[j][0] == o and shown[j].line == n for j in before[:i + 1])}
        first = self.codes[0].line
        self.body = min(rows, default=0)
        rows.setdefault(0, first)
        empty.setdefault(first, 0)
        seen = {line for offset, line in rows.items() if offset not in passing}
        hidden = [(offset, line, False, True) for line, offset in empty.items() if line not in seen and offset < size]
        # 同じ位置に行が 2 つ以上あると、GDB は最後の行を表示するので、表示する行も、もう一度書く
        for offset, _, _, _ in hidden:
            rows.setdefault(offset, rows[max(o for o in rows if o <= offset)])
        out, again = [], {offset for offset, _, _, _ in hidden}
        # GDB は、別の行から、行の途中に進むと、その行では止まらない。ジャンプ先は、前の行と同じでも、もう一度書く
        # （例：ループの前の代入と、ループの条件が同じ行のとき、ループの先頭に戻った所）
        # 1 行で書いた関数には、ほかの行がない
        if len(set(rows.values())) > 1:
            again |= {begin for code, (begin, _) in zip(self.codes, ranges) if code.label in entered}
        # 1 行で書いた関数でも、最初の文の前に、行の始まりをもう一度書く。GDB は、2 つ目の行の始まりをブレークポイントの場所に
        # する。1 つしかないと、自分で命令を読んで決めるが、ld iy, #-20 で始まる関数では、命令の途中になる
        start = next(((code, begin) for code, (begin, end) in zip(shown, ranges) if begin is not None and begin < end
                      and not (code.receives or code.function or code.label)), None)
        if start and start[0].line == first:
            again.add(start[1])
            self.instant = start[1] == 0
        if start and rows.get(self.body) == first:   # 引数を受け取る命令も、最初の文より前
            self.body = max(self.body, start[1])
        for offset, line in sorted(rows.items()):
            stops = offset not in passing or (offset, line, False, True) in hidden
            if not out or (line, stops) != (out[-1][1], out[-1][3]) or offset in again:
                out.append((offset, line, True, stops))
        return out + hidden

    @functools.cached_property
    def arrivals(self):
        """引数と、関数の戻り値がある、バイトごとのレジスタ：{中間コードの key: [レジスタ…]}（分からないものは除く）"""
        out = {code.key: code.arrived for code in self.codes if code.arrived}
        received = [code for code in self.codes if code.receives]
        registers = argument_registers(next((code.parameters for code in self.codes if code.function), ()))
        for i, code in enumerate(received):
            # 使わない引数は、最適化の後では、受け取らない
            found = [registers[i]] if len(received) == len(registers) else \
                [regs for regs in registers if len(regs) == self.sizes.get(code.result)]
            if len(found) == 1:
                out[code.key] = found[0]
        return out

    @functools.cached_property
    def finished(self):
        """文の最初の命令の前で、その文の代入がもう済んでいる変数：{(一時変数, 位置)}

        SDCC は、x = a; の x と a を同じレジスタに置いて、代入の命令を消すことがある。"""
        shown, ranges, out = self.statements(), self.ranges(), set()
        entered = {}                     # ラベル → そこへ進む文の行
        for code, statement in zip(self.codes, shown):
            for target in code.targets:
                entered.setdefault(target, set()).add(statement.line)
        places = {code.key: i for i, code in enumerate(self.codes)}
        last = max((i for i, r in enumerate(ranges) if r[0] is not None), default=None)   # 関数の最後の命令がある中間コード
        for i, (code, (begin, end)) in enumerate(zip(self.codes, ranges)):
            if code.result not in self.names or begin is None or begin != end:
                continue
            for j in range(i + 1, len(ranges)):
                # 同じ行からラベルに戻る（for の終わりの i--）ときは、その行で止まり直さない
                if entered.get(self.codes[j].label, set()) - {shown[i].line} or ranges[j][0] not in (None, begin):
                    break
                if ranges[j][0] is not None and (ranges[j][0] < ranges[j][1] or j == last):
                    # 次の命令が、ラベルの後の文のもの（lines の passing）なら、この文の行で止まる
                    if shown[j].line == shown[i].line or any(
                            self.codes[k].label in entered for k in range(j + 1, places.get(shown[j].key, 0) + 1)):
                        out.add((code.result, begin))
                    break
        return out

    def _assigning(self, code, begin, end, follows):
        """begin 〜 end の、計算と代入をまとめた中間コード code の、変数に値を書く最初の命令の位置

        計算の文の最初の命令なら None。follows は、begin の前にも、計算の文の命令があるか。"""
        name, block = code.stores
        same = {name} | {n for n in code.memory if re.fullmatch(r"_\w+_%s_\d+_%d" % (re.escape(name), block), n)}
        first = min((offset for offset, n, _ in self.writes if begin <= offset < end and n in same), default=None)
        return first if first != begin or follows else None

    def _early_parts(self, shown, ranges, entered):
        """前の文の命令の間に入った、後の文の命令の位置（後の文の残りの命令が、前の文の命令の後にあるもの）

        SDCC は、続けて実行する文の命令を混ぜることがある。後の文では、前の文の命令が終わってから止まるようにする。"""
        order = {code.key: i for i, code in enumerate(self.raw)}
        # ソースでの順 → 何番目の文か。インライン関数の中の行は、呼び出すたびに、別の文として出てくる
        same = list(itertools.accumulate(int(i > 0 and code.line != self.raw[i - 1].line) for i, code in enumerate(self.raw)))
        out, part = set(), []             # part は、分岐もラベルもない範囲の [(位置, 行, ソースでの順)]
        for code, statement, (begin, end) in zip(self.codes, shown, ranges):
            if code.label in entered:
                part = []
            if begin is not None and begin < end:
                line, place = statement.line, order.get(statement.key, 0)
                # この文の前の部分と、この命令との間に、この文より前の文の命令があれば、前の部分では止まらない
                between = [i for i, (_, other, where) in enumerate(part) if other != line and where < place]
                out |= {offset for offset, other, where in part[:between[-1]]
                        if other == line and same[where] == same[place]} if between else set()
                part.append((begin, line, place))
            if code.targets or not code.falls:
                part = []
        return out

    def expanded(self, code):
        """code が、呼び出した所に展開した関数（static inline など）の中のものか。関数の中で #include した行は除く"""
        return not self.codes[0].line <= code.line <= self.codes[-1].line and (code.block in self.sites or bool(code.label))

    def callee(self, block, blocks):
        """block が、展開した関数の本体なら、その関数の名前。blocks は inside の答え"""
        if block not in self.bodies:
            return None
        inner = set().union(*(self.inside(b, {}) for b in blocks & self.bodies.keys() - {block}))
        path, line = self.bodies[block]
        caller = self.owners.get((path, first_lines(path).get(line, line)))    # 呼び出しの文は、複数の行のことがある
        return next((self.owners[place] for place in ((c.path, c.line % FILE_LINES) for c in self.raw if c.block in blocks - inner)
                     if self.owners.get(place, caller) != caller), None)

    def around(self, block):
        """構文木で block と、その外側にあるブロックの番号（内側から順に）"""
        seen = []
        while block is not None and block not in seen:
            seen.append(block)
            block = self.outers.get(block)
        return seen

    def expansion(self, block):
        """block のある、展開した関数の本体（bodies の番号）。展開した関数の外なら None"""
        return next((b for b in self.around(block) if b in self.bodies), None)

    def _site(self, body):
        """展開した関数の本体 → 呼び出しの文の (パス, 行)"""
        path, line = self.bodies[body]
        return path, first_lines(path).get(line, line)

    def _place(self, code):
        """中間コードの文が、どの展開した関数の中にあるか（bodies の番号）。どの中でもなければ None

        呼び出しの文の、引数を渡すコードと戻った後のコードは、呼び出した側にある。"""
        if not self.expanded(code):
            return None
        body = self.expansion(code.block)
        if body is not None and self._site(body) == (code.path, code.line % FILE_LINES):
            return self.expansion(self.outers.get(body))
        return -1 if body is None else body

    def _calls_expanded(self, shown, ranges):
        """展開した関数を呼び出す文の (残りの中間コードの番号, {展開した関数の先頭の位置: (命令がその後にしかない文の行, 展開した関数の本体,
        同じ文の、前の呼び出しの位置, 最初の文で、続けてほかの関数を展開しているときの、その文の行のリスト)})

        関数から戻った後は、文の途中なので止まらない。関数の前で止まる。展開した関数の中で、ほかの関数を展開していることもある。"""
        begins = {}                      # 中間コードの番号 → 最初の命令の位置
        for statement, (begin, end) in zip(shown, ranges):
            if begin is not None and begin < end:
                begins.setdefault(statement.key, begin)
        places = [(code, self._place(code)) for code in self.raw]
        rests, calls, entered = set(), {}, set()
        for place in dict.fromkeys([None] + [body for _, body in places]):
            chain = {body: self._callers(body) for body in {body for _, body in places}}
            mine = [(code, body) for code, body in places if place in chain[body]]
            parts = [[code for code, _ in group] for _, group in itertools.groupby(mine, key=lambda x: (x[1] != place, x[0].line))]
            where = dict((code.key, body) for code, body in mine)
            before = previous = None     # すぐ前の、展開していない文、その文の、前の呼び出しの位置
            for n, part in enumerate(parts):
                if where[part[0].key] != place:
                    continue
                if n and where[parts[n - 1][0].key] != place and part[0].line == parts[n - 1][0].line \
                        and not any(code.key in begins for code in part):
                    continue             # 展開した関数の return の値の写し。return の行のまま、呼び出した側にある
                line = parts[before][0].line if before is not None else None
                called = None            # 展開した関数を呼び出す文の行。いくつか続くことがある
                if before is None or parts[before][0].key not in rests:
                    previous = None
                for m in range(before + 1, n) if before is not None else ():
                    begin = next((begins[code.key] for code in parts[m] if code.key in begins), None)
                    if begin is None:
                        continue
                    above = chain[where[parts[m][0].key]]
                    body = above[above.index(place) - 1]
                    site = self._site(body)[1] + line // FILE_LINES * FILE_LINES if body in self.bodies else line
                    # 展開した関数がすぐ続くとき（f(f(x)) など）も、2 つ目の前で止まる。GDB は、呼び出し元の命令を通らずに、
                    # 展開した関数から次の展開した関数に入ると、そこでは止まらない
                    if site != called and body not in entered and (site != line or not any(code.key in begins for code in parts[before])):
                        # 展開した関数の最初の文が、ほかの展開した関数の呼び出しだけなら、その文の命令はないことがある
                        files = {where[code.key]: code.line // FILE_LINES * FILE_LINES for code in reversed(self.raw)
                                 if code.key in where}
                        inner = [self._site(call)[1] + files[outer] for call, outer in zip(above, above[1:above.index(body) + 1])
                                 if call in self.bodies and outer in files]
                        calls.setdefault(begin, (site, body, previous if site == line else None, inner))
                        previous = begin if site == line else previous
                    called = site
                    entered.add(body)        # 呼び出し元の計算をはさんで続くときは、呼び出しではない
                if called is None and before is not None and parts[before][0].key in rests:
                    called = line        # 命令がすべて消えた、展開した関数の後も、文の途中
                if part[0].line == called and re.match(r"__\d|$", part[0].label or ""):     # ラベルは、関数の return の行き先だけ
                    rests |= {code.key for code in part}
                before = n
        return rests, calls

    def _callers(self, body):
        """展開した関数の本体と、それを呼び出した、展開した関数の本体（内側から順に。最後は None）"""
        out = [body]
        while out[-1] is not None:
            above = None if out[-1] == -1 else self.expansion(self.outers.get(out[-1]))
            out.append(None if above in out else above)
        return out

    def last_line(self, shown, ranges, rests):
        """関数の最後の命令（レジスタを戻すところから ret まで）の行

        return や最後の文の命令がほかになければ、その文の行（最後の文の関数の呼び出しは、ret とまとめて jp になる）。
        なければ } の行。rests は、展開した関数から戻った後の中間コード（return の文の途中なので、} で止まる）。"""
        end = ranges[-1][0]
        targets = [target for code in self.codes for target in code.targets]
        before = max(((begin, code.line) for code, (begin, stop) in zip(shown, ranges[:-1])
                      if begin is not None and begin < stop), default=(None, None))[1]
        for i in range(len(self.codes) - 2, -1, -1):
            code = self.codes[i]
            if code.label:
                if targets.count(code.label) > (i > 0 and code.label in self.codes[i - 1].targets):
                    break        # ほかの所からも、ここに来る
            elif ranges[i][0] != end or code.function or code.targets and code.falls or shown[i].line == before \
                    or shown[i].key in rests:
                break
            else:
                return shown[i].line
        return self.codes[-1].line

    def merged_lines(self):
        """命令の行の直し：[(位置, その命令の行, {その命令に含まれる、ほかの行})]

        if・while の行き先が、最後の関数の呼び出しや } だけなら、SDCC は、条件付きの jp f や ret にして、行き先のコードを
        消す。このとき、消したコードの行を、直前の goto の命令（ループの先頭に戻る jr など）に付ける。そのままでは、
        ループの中で止めたときに、ループの後の行が表示される。"""
        if self.merged is not None:
            return self.merged
        numbers = {code.number: code.label for code in self.codes if code.label}
        out = []
        for offset, (key, lines) in self.returning.items():
            line = next(code.line for code in self.codes if code.key == key)
            out.append((offset, line, lines))
            self.partial[offset] = lines - {line}
        for offset, number in sorted(self.jumps.items()):
            here = [i for i, code in enumerate(self.codes) if self.addresses.get(code.key) == offset]
            jump = next((i for i in here if self.codes[i].jumps
                         and self._follow(self.codes[i].targets[0]) == self._follow(numbers.get(number))), None)
            if jump is None or jump == here[-1]:
                continue
            rest = [self.codes[i] for i in here if i > jump]
            gone = {code.label for code in rest if code.label}
            if not any(gone & set(code.targets) for code in self.codes):
                continue  # 終わらないループの後の }。ここで止まれないと、ループの中が 1 行のとき、ステップが終わらない
            for code in rest:
                del self.addresses[code.key]
            out.append((offset, self.codes[jump].line, set()))
            ranges = self.ranges()
            for i, code in enumerate(self.codes):
                begin, end = ranges[i]
                if begin == end and i:  # 比較と条件付きのジャンプを、1 つ前の中間コードがまとめて出している
                    begin = ranges[i - 1][0]
                found = [n for n in self.leaves if begin <= n < end] \
                    if gone & set(code.targets) and None not in (begin, end) else ()
                if found:
                    last = max(found)
                    first = min(n for n, c in enumerate(rest) if c.label in code.targets)
                    lines = {c.line for c in rest[first:] if not c.label}    # 行き先より前の文は、通らない
                    line = max(lines) if self.leaves[last] else code.line
                    if last in self.returning:   # この return も、条件付きの ret に含まれている
                        line = next(c.line for c in self.codes if c.key == self.returning[last][0])
                    out.append((last, line, lines))
                    if not self.leaves[last]:
                        self.partial[last] = (self.partial.get(last, set()) | lines) - {line}
        self.merged = out
        return out

    def inside(self, block, levels):
        """ブロックと、その中のブロックの番号の集合。levels は、ブロックの番号 → 深さ（分からないブロックは、ないことがある）

        番号は、ソースで { や if、for などが出てくる順に付く。文の後の宣言からブロックの終わりまでも、深さの後ろの番号
        （read_level）が 1 つ大きいブロックになり、その中のブロックは、後ろの番号を引き継ぐ。深さが同じか浅いブロックや、
        後ろの番号が小さいブロックの前までが、その中になる。深さが分からないブロックは、ソースの順の中間コードで、番号が
        小さいブロックに戻るまでなら、その中とする。展開した関数のブロックは、番号が後の方になるので、構文木で決める。"""
        def outer(b):
            """構文木で b の外側にあるブロック（内側から順に）"""
            seen = {b}
            while self.outers.get(b, b) not in seen:
                b = self.outers[b]
                seen.add(b)
                yield b
        if block in self.sites:
            return {block} | {b for b in self.sites if block in outer(b)}
        depth, part = levels[block]
        end = min((b for b, (d, p) in levels.items()
                   if b > block and (d < depth or p < part or (d, p) == (depth, part))), default=float("inf"))
        extent = self.extents.get(block)  # 最適化で消えたブロックは、深さが分からないので、構文木の範囲も使う
        if extent:
            end = min(end, extent.next)
        last = block - 1
        for code in self.raw:
            if code.label and code.label.startswith("preHeaderLbl") or code.block in self.sites:
                continue  # SDCC がループの前に加えるラベルは、ブロックの番号が合っていない
            # 構文木に番号が出てこないブロックは、行で決める
            if code.block < block or code.block >= end \
                    or extent and code.block > extent.last and extent.line < code.line < FILE_LINES:
                if last >= block:
                    break
            else:
                last = max(last, code.block)
        inner = {block} | set(range(block, last + 1)) - self.sites.keys()
        # 命令のない宣言（ブロックの最後の行など）のブロックは、中間コードに番号が出てこないので、構文木で決める。
        # 番号は外側から順に増える（構文木では、文の後の宣言のブロックが、続く for のブロックの内側になっていることがある）
        return inner | {b for b in self.outers if b > block and not inner.isdisjoint(outer(b))}

    def scope(self, block, blocks, levels, size):
        """ブロックのコードの範囲：[(先頭, 末尾の次)]。コードがなければ空。blocks は inside の答え、size は関数のバイト数"""
        out, body, parts = [], self.expansion(block), []
        for code, (begin, end) in zip(self.statements(), self.whole_ranges(size)):
            if code.key in self.assigned:
                wrote, storing = self.assigned[code.key]
                parts += [(code, begin, wrote), (storing, wrote, end)]
            else:
                parts.append((code, begin, end))
        for code, begin, end in parts:
            found = code.block in blocks and not code.function and not code.receives  # 関数の先頭は、ブロックの外
            # 展開した関数に引数を渡すコードと、戻った後のコードには、展開した関数のブロックの番号が付いているが、呼び出した側にある
            if found and body is not None and body not in self._callers(self._place(code)):
                found = False
            if code is self.raw[-1]:  # 関数の最後の }。関数の直下の、文の後の宣言は、ここまで使える
                found, end = levels[block][0] == 1, size
            if found and begin is not None and begin < end:
                if out and out[-1][1] == begin:
                    out[-1] = out[-1][0], end
                else:
                    out.append((begin, end))
        return out


def _outer_blocks(outers, block):
    """外側のブロックの番号の一覧（内側から順に）"""
    found = []
    while outers.get(block, block) not in [block] + found:
        block = outers[block]
        found.append(block)
    return found


def read_scopes(path, sources):
    """構文木のファイル（<stem>.dumpast）から、{関数: ({ブロックの番号: Extent}, {switch の } の行: そのすぐ前の break の (行, ブロック)},
    {展開した関数（static inline など）のブロックの番号: 呼び出しの文の行}, {ブロックの番号: すぐ外側のブロックの番号},
    {展開した関数の本体のブロックの番号: 呼び出しの (パス, 行)}, {ソースの (パス, 行): 関数},
    {ブロックの番号: 中の最初の文の (パス, 行)})} を求める。
    展開した関数は、2 つの { } になる。外側では、引数の計算をして、__数字 という名前の場所に入れる。内側は、引数の変数と本体。
    どちらの { にも、呼び出しの文の行が付く。ほかの { には、行が付かない。
    文の後の宣言から始まるブロックの { には、外側のブロックの番号が付くので、番号は宣言から取る。
    if や switch のブロックの番号は出てこない。sources は、関数のファイル：{関数: パス}。ほかのファイルの行は除く。"""
    found = {}
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return found
    owners = {}
    with f:
        lines = f.readlines()
        for text, following in zip(lines, lines[1:] + [""]):
            m = re.match(r"FUNCTION \(_(\w+)=", text)
            if m:
                extents, breaks, sites, outers, bodies, _, firsts = found.setdefault(
                    m.group(1), ({}, {}, {}, {}, {}, owners, {}))
                func, kinds = m.group(1), []     # kinds は、いまの { } ごとの、展開した関数の "外側"・"内側"・それ以外の None
                nest, closed, last = [], [], -1  # いまの { } ごとの Extent の一覧と、閉じた Extent
                calls = []                       # いまの { } ごとの、呼び出しの文の行（展開した関数の中でなければ None）
                blocks = []                      # いまの { } ごとのブロックの番号の一覧
                source = sources.get(m.group(1))
                jump = kind = None               # 最後の文の break の (行き先, 行, ブロック)、すぐ前の行が GOTO か LABEL か
                continue
            m = re.match(r".*?:(\d+): *(GOTO|LABEL|SYMBOL)? ?(?:\(L\S+ B\d+ (_swBrk_\d+)=)?", text)
            if m and m.group(3) and kind == "GOTO":
                jump = m.group(3), int(m.group(1)), max(itertools.chain(*blocks), default=0)
            elif m and m.group(3) and kind == "LABEL" and jump and jump[0] == m.group(3):
                if text.startswith("%s:" % source):
                    breaks[int(m.group(1))] = jump[1:]
            elif m and int(m.group(1)):
                jump = None
            kind = m and m.group(2)
            m = re.match(r"(.*?):(\d+): *(?:(\{) L\S+ B(\d+)|(\})$|DECLARE SYMBOL \(L\S+ B(\d+) )?", text)
            if m is None or not nest and not m.group(3):
                continue
            path, line, opens, block, closes = m.group(1), int(m.group(2)), m.group(3), m.group(4) or m.group(6), m.group(5)
            if opens and block == "0":   # 構造体を値で渡すときなど。番号は、中の宣言から取る
                inner = re.search(r"DECLARE SYMBOL \(L\S+ B(\d+) ", following)
                block = inner.group(1) if inner else str(max(last, 0) + 1)
            own = line if path == source else 0
            if line and not any(kinds):
                owners.setdefault((path, first_lines(path).get(line, line)), func)
            if closes:
                kinds.pop()
                closed += nest.pop()
                blocks.pop()
                calls.pop()
            elif not block:
                if line and blocks[-1]:
                    firsts.setdefault(blocks[-1][-1], (path, first_lines(path).get(line, line)))
                for extent in itertools.chain(*nest) if own else ():
                    extent.line = max(extent.line, own)
            else:
                block = int(block)
                around = list(itertools.chain(*blocks))
                if around and block not in around:
                    outers.setdefault(block, around[-1])
                if opens:
                    result = re.search(r"DECLARE SYMBOL \(L\S+ B\d+ __\d+=", following)
                    kinds.append(None if not line else "内側" if kinds and kinds[-1] == "外側" and not result else "外側")
                    if kinds[-1] == "内側":
                        bodies[block] = path, line
                    nest.append([])
                    blocks.append([])
                    calls.append((calls[-1] if calls else None) or own or None)
                if calls[-1]:
                    sites[block] = calls[-1]
                blocks[-1].append(block)
                if not opens and block not in extents:
                    extents[block] = Extent(block)
                    nest[-1].append(extents[block])
                for extent in itertools.chain(*nest):
                    extent.last = max(extent.last, block)
                if block > last:
                    last = block
                    for extent in closed:
                        extent.next = block
                    closed = []
    return found


TOKEN = re.compile(r"""\s+|//(?:\\\r?\n|[^\n])*|/\*.*?(?:\*/|\Z)|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|(\w+|.)""", re.S)
DIRECTIVE = re.compile(r"[ \t]*#[ \t]*(\w*)(?:\\\r?\n|/\*.*?\*/|.)*")


@functools.lru_cache(maxsize=None)
def first_lines(path):
    """1 つの文を複数の行に書いた所の、{2 行目からの行: 文の最初の行}。ファイルが読めなければ空

    SDCC は、文の途中か最後の行を付ける。C のデバッガは、ふつう、文の最初の行で止まる。
    for の ( ) の中は、; で分けた 1 つずつを文とみなす（SDCC は、それぞれに命令を付ける）。"""
    try:
        with open(path, encoding="utf-8", errors="replace", newline="") as f:
            text = f.read()
    except OSError:
        return {}
    out, begins = {}, set()          # begins は、文が始まる行（ブロックの { だけの行は除く）
    line = at = 0                    # at は、いまの文の最初の行（文の間は 0）
    words, nest, blocks, saved = [], [], 0, []  # 文の単語、( [ と初期値の {、{ } のブロックの深さ、#if のときの状態
    pos, line, fresh = 0, 1, True    # fresh は、行の先頭（空白だけ）か
    while pos < len(text):
        m = fresh and DIRECTIVE.match(text, pos)
        if m:
            if m.group(1).startswith("if"):
                saved.append((at, words[:], nest[:], blocks))
            elif m.group(1).startswith("el") and saved:
                at, words, nest, blocks = saved[-1][0], saved[-1][1][:], saved[-1][2][:], saved[-1][3]
            elif m.group(1) == "endif" and saved:
                saved.pop()
        else:
            m = TOKEN.match(text, pos)
        begin, pos = line, m.end()
        line += m.group().count("\n")
        fresh = m.group().endswith("\n") or fresh and m.group().isspace()
        token = m.group(1) if m.re is TOKEN else None
        if token is None and (m.re is not TOKEN or m.group()[0] not in "\"'"):
            continue                 # 空白、注釈、# の行
        if not at:
            at = begin
            if token != "{":
                begins.add(begin)
        elif blocks and begin != at:
            out[begin] = at
        words.append(token)
        head = next((w for w in words if w not in ("else", "}")), None)
        ended = False
        if token in ("__asm", "_asm") and text[pos:pos + 1] != "(":
            end = re.compile(r"\b_?_endasm\b").search(text, pos)
            end = end.end() if end else len(text)
            begin, line, pos = line, line + text.count("\n", pos, end), end
            out.update((n, at) for n in range(begin + 1, line + 1))
        elif token in ("(", "["):
            nest.append(token)
        elif token == "{":
            # ( ) の中の = は、初期値の = ではない（NAME(int x = f(), x) { のように、if を書いたマクロ）
            depths = itertools.accumulate((w in ("(", "[")) - (w in (")", "]")) for w in words)
            value = nest or any(w == "=" and not depth for w, depth in zip(words, depths)) or head == "return" \
                or {"struct", "union", "enum"} & set(words) and ")" not in words
            if value and not (nest and nest[-1] == "(" and len(words) > 1 and words[-2] == ")" and "=" not in words):
                nest.append(token)
            else:
                blocks, ended = blocks + 1, True
        elif token in (")", "]", "}") and nest:
            nest.pop()
            ended = token == ")" and not nest and head in ("if", "for", "while", "switch") \
                and not (head == "while" and re.match(r"[ \t]*;", text[pos:pos + 80]))  # do { } while ( ) の終わり
            # if などを書いたマクロ。NAME( ) の次の行が、名前か { で始まるのは、マクロのときだけ
            if token == ")" and not nest and words[1:2] == ["("] and words.count("(") == words.count(")") \
                    and re.match(r"(?:[ \t]|//.*|/\*.*?\*/)*\n\s*(?!_?_asm)[A-Za-z_{]", text[pos:]):
                ended = True
        elif token == "}":
            blocks, ended = max(blocks - 1, 0), True
        elif token == ";":
            ended = not nest or nest == ["("] and head == "for"
            if nest and ended:       # for の ( ) の中の、次の部分
                at, words = 0, ["for"]
                continue
        elif token == ":":
            ended = not nest and (head in ("case", "default") or len(words) == 2)
        elif token in ("else", "do"):
            ended = len(words) == 1
        if ended:
            at, words = 0, []
    return {n: first for n, first in out.items() if n not in begins}


def _follow_pointers(line, pointed):
    """命令 1 つ（.lst の行）の後の、レジスタのアドレスが指す変数（pointed：{レジスタ: 変数の名前}）"""
    m = re.search(r"\t([a-z]\w*)(?:\t(.*?))?\s*$", line)
    if not m:
        return                       # 命令でないデータ
    op, operands = m.group(1), [x.strip() for x in (m.group(2) or "").split(",")]
    if op in ("call", "rst", "ex", "exx", "ldir", "lddr", "ldi", "ldd"):
        pointed.clear()
    elif op not in ("push", "cp", "bit", "jp", "jr", "djnz", "ret", "out", "and", "or", "xor", "sub") \
            and not (op in ("inc", "dec") and len(operands[0]) == 2):
        changed = operands[1] if op in ("set", "res") else operands[0]
        for pair in [p for p in pointed if changed in (p, *p)]:
            del pointed[pair]
        address = re.match(r"#\(?(_\w+)", operands[-1]) if op == "ld" and changed in ("hl", "de", "bc", "ix", "iy") else None
        if address:
            pointed[changed] = address.group(1)


def _shape(code, func):
    """中間コード 1 つの形。関数を展開した所と、展開した関数の中間コードとで、同じになる：一時変数と、SDCC が付けた変数・ラベルの
    番号、型を除き、return（展開した所では、__数字 という名前の場所への代入）を同じ形にする。関数の始まりと終わり、return の後の
    goto とラベルなど、片方にしかないものは None"""
    if code.function or code.receives or code.text.startswith("eproc ") or (code.label or "").startswith("preHeaderLbl"):
        return None
    if re.match(r"_return$|_entry$|__\d", code.label or code.jumps and code.targets[0] or ""):
        return None

    def name(rname):
        m = re.match(r"_%s_(\w+?)_\d+_\d+$" % func, rname)
        return "__" if m and re.match(r"__\d+$", m.group(1)) else m.group(1) if m else rname
    text = re.sub(r"iTemp\d+ (?:\[k[^]]*\])?((?:\{[^{}]*\})*)", lambda m: next(
        (name(n) for n in re.findall(r"\{ sir@ (\w+)\}", m.group(1))), "iTemp") + " ", code.text)
    text = re.sub(r"\[k\d+ lr[^]]*\]|\{[^{}]*\}|\(\$\d+\)", "", text)
    text = re.sub(r"\((?!\()[^()]*(?:fixed|auto|register)\)", "(cast)", text)
    text = re.sub(r"(goto |; )[\w-]+|^[\w-]+(?= :$)", r"\1label", text.strip())
    text = re.sub(r"\b_\w+_\d+_\d+\b", lambda m: name(m.group()), re.sub(r"\b___str_\d+\b", "str", text))
    return re.sub(r"^__\s+:= ", "ret ", " ".join(text.split()))


@functools.lru_cache(maxsize=None)
def _source(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().split("\n")
    except OSError:
        return []


def _called(path, line):
    """path の line 行から始まる文が呼び出す関数の名前（呼び出す順。引数の中の呼び出しは、その前になる）"""
    out, nest, word = [], [], ""
    for token in re.findall(r"//.*|/\*.*?\*/|'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|\w+|[^\w\s]", "\n".join(_source(path)[line - 1:line + 30])):
        if token == "(":
            nest.append(word)
        elif token == ")" and nest:
            out.append(nest.pop())
        elif token in "{;}" and not nest and out:
            break
        word = token
    return out


def _restore_initializers(raw, scopes, files):
    """宣言の初期値で展開した関数の、中間コードの行と、scopes（read_scopes の答え）を直す。直した {関数: {中間コードの番号: (行, パス, 展開した所の番号)}} を返す

    構文木（.dumpast）には、宣言の初期値の文がなく、SDCC は、その中で展開した関数の中間コードに、呼び出しの文の行を付ける。!= など、
    SDCC が作り直した条件の式も、構文木には出てこない。展開した関数の中間コードの並びは、その関数だけのものと同じ（_shape）なので、
    同じ並びを探して、その関数の行にする。"""
    fixed, templates = {}, {}        # templates は、前にある、値を返す関数の [(形, 中間コード)]。後ろの関数は展開されない

    def parts(func, name):
        m = re.match(r"_%s_(\w+?)_\d+_(\d+)$" % func, name)
        return (m.group(1), int(m.group(2))) if m else (name, 0)

    def restore(func, codes):
        """func の中の、宣言の初期値で展開した関数を探して直す。codes は [(形, 中間コード)]"""
        done, main, chosen = {}, raw[func][0].path, {}
        _, _, sites, outers, bodies, owners, _ = scopes.setdefault(func, ({}, {}, {}, {}, {}, {}, {}))
        shapes = [shape for shape, _ in codes]
        for callee, template in sorted(templates.items(), key=lambda item: -len(item[1])):
            wanted = [shape for shape, _ in template]
            count = len([t for t in next(c for c in raw[callee] if c.function).parameters if t.strip() != "void"])
            _, _, inner_sites, inner_outers, inner_bodies, _, _ = scopes[callee]
            for i in range(count, len(codes) - len(wanted) + 1):
                here = [code for _, code in codes[i:i + len(wanted)]]
                if shapes[i:i + len(wanted)] != wanted or not all(re.match(r"\w+ := __$", n) for n in shapes[i - count:i]) \
                        or any(code.key in done or code.block in sites for code in here):
                    continue
                # return の値を入れる場所と、呼び出しの文の行が付いている中間コード（引数を渡すものか、return の値を使うもの）
                result = next(copy.mentions[0] for (_, code), copy in zip(template, here) if code.text.startswith("ret "))
                call = codes[i - 1][1] if count else next(
                    (code for _, code in codes[i + len(wanted):] if result in code.mentions), here[-1])
                # 同じ形の関数が、ほかにもあれば、文の中で、この順に呼び出しているもの
                rivals = [name for name, codes_ in templates.items() if [shape for shape, _ in codes_] == wanted]
                if len(rivals) > 1:
                    order = [name for name in _called(call.path, call.line % FILE_LINES) if name in rivals]
                    nth = len({b for b, (_, other, name) in chosen.items() if other == call.line and name in rivals and b < i})
                    if order and order[min(nth, len(order) - 1)] != callee or not order and rivals[0] != callee:
                        continue
                    chosen[i] = call.key, call.line, callee
                body = min(code.block for code in here)
                blocks = {}                                      # 展開した関数でのブロックの番号 → ここでの番号
                for (_, code), copy in zip(template, here):
                    for (a, m), (b, n) in zip((parts(callee, name) for name in code.mentions),
                                              (parts(func, name) for name in copy.mentions)):
                        if a == b and m and n:
                            blocks[m] = n
                    if code.block in inner_sites or not code.label and not code.jumps:
                        blocks.setdefault(code.block, copy.block)
                # 外側から、引数を計算するブロック（引数があるとき）、引数のブロック、本体のブロック。引数の計算の中でも関数を展開して
                # いれば、番号が続かないので、引数を計算するブロックの番号は、引数の値を入れる場所の名前から取る
                first = next((n for name in codes[i - 1][1].mentions for a, n in [parts(func, name)] if a.startswith("__")),
                             body - 2) if count else body
                ours = {body, body - 1, first} | {code.block for code in here} | set(blocks.values())
                around = parts(func, result)[1]                  # 呼び出しの文のあるブロック
                line = call.line % FILE_LINES
                sites.update(dict.fromkeys(ours, sites.get(around, line)))
                bodies[body - 1] = call.path, line
                outers[body], outers[body - 1] = body - 1, first if count else around
                if count:
                    outers[first] = around
                for m, n in blocks.items():
                    if n != body:
                        above = inner_outers.get(m)
                        while above is not None and above not in blocks:     # 中間コードのないブロック（for の全体など）
                            above = inner_outers.get(above)
                        outers.setdefault(n, blocks.get(above, body))
                    if m in inner_bodies:
                        bodies[n] = inner_bodies[m]
                for (_, code), copy in zip(template, here):
                    line = code.line % FILE_LINES
                    if code.block not in inner_sites:
                        owners.setdefault((code.path, line), callee)
                    if code.path != main:
                        line += FILE_LINES * files.setdefault(code.path, len(files) + 1)
                    copy.line, copy.path = line, code.path
                    done[copy.key] = line, code.path, call.key
        return done
    for func in raw:
        codes = [(shape, code) for code in raw[func] for shape in [_shape(code, func)] if shape]
        returns = any(shape.startswith("ret ") for shape, _ in codes)
        fixed[func] = restore(func, codes) if returns else {}
        if returns:
            scopes.setdefault(func, ({}, {}, {}, {}, {}, {}, {}))
            templates[func] = codes
    return fixed


def read_functions(stem, files):
    """中間コードのファイル（<stem>.dumprassgn など）を読み、{(モジュール, 関数): Function} を返す。

    files は、関数のファイルとは別のファイル：{パス: 番号}。出てきたものを加える。"""
    functions = {}
    # SDCC は、ほかのファイルの関数を展開すると、その return の goto に、呼び出した側のファイル名を付ける。構文木では正しい
    try:
        with open(stem + ".dumpast", encoding="utf-8", errors="replace") as f:
            returns = {label: path for path, label in re.findall(
                r"^(.+?):\d+: *GOTO .*\n.*SYMBOL \(L\S+ B\d+ (__\d\w+)=", f.read(), re.M)}
    except OSError:
        returns = {}

    def read(suffix):
        """{関数の名前: [ICode]}（ソースでの順。同じ中間コードが何度も出てくるので、番号ごとに 1 つにする）

        SDCC は、基本ブロックを、実行する順（df）に書く。通らないブロック（df が 0）は、関数の先頭（proc）より前になる。"""
        found, parts, last = {}, [], None  # parts は、関数 1 つ分ずつの [(ブロックの番号, 中間コードの行)]
        try:
            f = open(stem + suffix, encoding="utf-8", errors="replace")
        except OSError:
            return {}
        with f:
            for line in f:
                m = re.match(r"Basic Block .* \(df:(\d+) bb:(\d+) ", line)
                if m:
                    order, block = int(m.group(1)), int(m.group(2))
                    if last is None or order < last or order == last != 0:
                        parts.append([])
                    last = order
                elif parts and re.match(r".*?\(l\d+:s\d+:k\d+:[^)]*\)\s", line):
                    parts[-1].append((block, line))
        for part in parts:
            codes = [ICode(line) for _, line in sorted(part, key=lambda x: x[0])]
            func, main = next(((code.function, code.path) for code in codes if code.function), (None, None))
            for code, following in zip(codes, codes[1:]):  # __critical { の始まりには、終わりの } の行が付く
                if code.text.startswith("(stack) = critical_start") and code.path == following.path:
                    code.line = min(code.line, following.line)
            for code in codes:
                if code.targets and not code.falls:
                    code.path = returns.get(code.targets[0], code.path)
                code.line = first_lines(code.path).get(code.line, code.line)
                if func and code.path != main:
                    code.line += FILE_LINES * files.setdefault(code.path, len(files) + 1)
            if func:  # なければ、static 変数の初期化のコード
                found.setdefault(func, {}).update((code.key, code) for code in codes)
        return {func: list(codes.values()) for func, codes in found.items()}

    def variable(func, rname):
        """SDCC が付けた名前 _<関数>_<変数>_<深さ>_<ブロック> を (変数, ブロック) に分ける"""
        m = re.match(r"_%s_(\w+)_\d+_(\d+)$" % func, rname)
        return (m.group(1), int(m.group(2))) if m else (rname, 0)

    raw, loops, before, after, final = (read(suffix) for suffix in (
        ".dumpraw1", ".dumploop", ".dumplospre", ".dumprange", ".dumprassgn"))
    scopes = read_scopes(stem + ".dumpast", {func: codes[0].path for func, codes in raw.items()})
    for func, codes in raw.items():
        _, _, sites, outers, bodies, owners, firsts = scopes.get(func, ({}, {}, {}, {}, {}, {}, {}))
        # 展開した関数の文には、呼び出した側のブロックの番号が付くことがある（構造体を値で渡したとき、引数の中で展開したとき）
        homes = {block: owners.get(place, func) for block, place in firsts.items()}
        inner = {body: min((b for b in firsts if b > body and body in _outer_blocks(outers, b)), default=body) for body in bodies}
        places = [(code.path, code.line % FILE_LINES) for code in codes]
        used = {code.block for code, place in zip(codes, places) if homes.get(code.block) == owners.get(place, func)}
        call = body = home = None    # 呼び出しの文、いまの関数の本体のブロック、いまの関数
        for i, code in enumerate(codes):
            if owners.get(places[i], func) != home:
                home, body = owners.get(places[i], func), None
                call = places[i - 1] if i else None
            if home != func and code.block not in sites:
                body = body or min((b for a, b in inner.items() if bodies[a] == call and b not in used
                                    and homes.get(b, home) == home), default=code.block)
                used.add(body)
                code.block = body
    for func, done in _restore_initializers(raw, scopes, files).items():
        for codes in (dump.get(func, ()) for dump in (raw, loops, before, after, final)):
            places = [done.get(code.key) for code in codes]
            for i, code in enumerate(codes):
                if places[i]:
                    code.line, code.path = places[i][:2]
                    continue
                # SDCC が加えた中間コード（ループの前のラベルなど）が、展開した関数の中にある
                before_it = next((place for place in reversed(places[:i]) if place), None)
                after_it = next((place for place in places[i + 1:] if place), None)
                if before_it and after_it and before_it[2] == after_it[2]:
                    code.line, code.path = (after_it if code.label else before_it)[:2]
    for func, codes in final.items():
        info = functions[func] = Function()
        info.codes = codes
        info.extents, breaks, sites, info.outers, info.bodies, info.owners, _ = scopes.get(func, ({}, {}, {}, {}, {}, {}, {}))
        info.sites = {block: first_lines(codes[0].path).get(line, line) for block, line in sites.items()}
        # 最適化の後の中間コードでは、一時変数に、別の変数の名前が付いていることがある
        for code in raw.get(func, ()):
            for temp, rname, _, _ in code.temps:
                if rname:
                    info.names[temp] = variable(func, rname)
        # ブロックの最後の文の後の goto は、行がその文と同じで、ブロックが外側になる。その行で止まったときに、
        # 外側のブロックの同じ名前の変数を表示しないように、文のブロックに入れる。
        blocks = {}
        for code in raw.get(func, ()):
            if not code.jumps and not code.label:
                blocks.setdefault(code.line, set()).add(code.block)
        for code in raw.get(func, ()):
            if code.jumps and len(blocks.get(code.line, ())) == 1:
                code.block = max(code.block, *blocks[code.line])
        # switch の最後の break の goto は、すぐ後ろに進むだけなので、最初から消えている。その後の goto（if の終わりの、else を
        # 飛び越えるものなど）の行は } の行なので、break の行にする
        for before_jump, code in zip(raw.get(func, ()), raw.get(func, [])[1:]):
            if code.jumps and not before_jump.label and code.line in breaks:
                line, block = breaks[code.line]
                code.line, code.block = line, max(code.block, block)
        # 文の後の宣言の初期値を入れるコードは、ブロックが外側になることがある。外側のブロックのコードには、内側の
        # 変数は出てこないので、出てくれば、その変数のブロックに入れる
        for code in raw.get(func, ()):
            code.mentions = {variable(func, name)[1] for name in code.mentions}
        for i, code in enumerate(raw.get(func, ())):
            block, inner = code.block, max(code.mentions, default=0)
            while inner > block and i >= 0 and (raw[func][i].line, raw[func][i].block) == (code.line, block):
                raw[func][i].block = inner
                i -= 1
        # p++ のような文（計算した一時変数を p に代入する）の代入が最適化で消えると、p の値は、計算した一時変数にある。
        # 計算が別の行に移っていないものだけを、p として扱う。
        kept, lines = {code.key for code in codes}, {}
        for code in raw.get(func, ()):
            lines.setdefault(code.result, set()).add(code.line)
        for code in reversed(raw.get(func, ())):
            if code.key not in kept and (code.copies or code.casts) and code.result in info.names \
                    and code.uses[0] not in info.names and lines.get(code.uses[0]) == {code.line}:
                info.names[code.uses[0]] = info.names[code.result]
        # スタックで渡される引数は、メモリーに置いたまま、計算の間だけ一時変数に入れることがある。代入が最適化で
        # 消えると、値は一時変数だけにある。
        for code in raw.get(func, ()):
            if code.stores:
                code.stores = variable(func, code.stores)
                if code.key not in kept and len(code.uses) == 1:
                    info.names.setdefault(code.uses[0], code.stores)
        for code in codes:
            code.stores = code.stores and variable(func, code.stores)
            code.loads = code.loads and variable(func, code.loads)
        info.raw = raw.get(func, [])
        # ループの中で値が変わる変数は、ループの前後で別の一時変数に写して、ループの中ではそちらを使う。
        first = {code.key for code in raw.get(func, ())}
        info.syncs = {code.key for code in loops.get(func, ())
                      if code.key in kept - first and code.result in info.names and (
                          code.constant is not None
                          or code.copies and info.names.get(code.uses[0]) == info.names[code.result])}
        results, final_codes = {}, {code.key: code for code in codes}
        for code in info.raw:
            results.setdefault(code.result, []).append(code)
        for i, code in enumerate(info.raw):
            # 代入が消えていれば、その値を計算した中間コードが、変数に直接入れているかを調べる。SDCC は、アドレスとして 1 回使う
            # だけの足し算（q = p + 1; x = *q; など）を、読み出す命令の中に移す（offsetFoldUse）。残った代入の値は、足す前の値
            name, source, seen = code.stores or info.names.get(code.result), code, set()
            while source and source.key not in kept:
                seen.add(source.key)
                before_cast = results.get(source.uses[0], ()) if len(source.uses) == 1 and not source.shifts else ()
                source = before_cast[0] if len(before_cast) == 1 and before_cast[0].key not in seen else None
            result = source and final_codes[source.key]
            if result and source.shifts and result.copies:
                source = None
            info.images[i] = source.key if source and (source is code or name and (
                name in (info.names.get(source.result), result.stores or info.names.get(result.result)))) else None
        origins = {}  # 一時変数 → それがアドレスを指す、メモリーに置く変数
        for code in codes:
            names = {origins[temp] for temp in code.uses if temp in origins}
            if code.through:
                code.memory |= names
            elif code.address or len(names) == 1:
                origins[code.result] = code.address or names.pop()
        for code in codes:
            info.returns = info.returns or code.returns
            for temp, _, places, size in code.temps:
                info.places[temp] = places
                info.sizes[temp] = size
        info.finish(before.get(func, ()), after.get(func, ()))

    module = func = names = start = None
    pointed = {}     # レジスタ → そのアドレスが指す、メモリーに置く変数の名前
    keys = []        # まだ命令が出てこない中間コードの番号
    marks = []       # まだ命令が出てこない、ジャンプ先のラベルの番号
    closing = False  # 関数の終わりの印（XG か XF）の後、まだ命令が出てこない
    called = -1      # 最後の call 命令のアドレス
    try:
        f = open(stem + ".lst", encoding="utf-8", errors="replace")
    except OSError:
        return {}
    with f:
        for line in f:
            if ";ic:" in line:
                keys.append(int(line.split(";ic:")[1].split(":")[0]))
                for m in names.finditer(line) if names else ():
                    functions[func].stack[m.group(1), int(m.group(2))] = int(m.group(3))
                continue
            m = re.match(r"\s+([0-9A-F]{6,8})\s", line)
            if m and func:
                addr = int(m.group(1), 16)
                if start is None:
                    start = addr
                else:
                    functions[func].after[last - start] = addr - start
                last = addr
                m = re.search(r"\t(?:ld\t(?:a, )?)\(#?\(?(_\w+)", line)
                if m:
                    functions[func].memory[addr - start] = m.group(1)
                m = re.search(r"\tld\t\(#?\(?(_\w+)[^,]*, ?(\w+)", line)
                if m:
                    functions[func].writes.append((addr - start, m.group(1), len(m.group(2)) if m.group(2) != "sp" else 2))
                m = re.search(r"\t(?:ld|inc|dec|set|res|r[lr]c?|s[lr][al])\t(?:\d, ?)?(?:-?\d+ )?\((hl|de|bc|ix|iy)\)", line)
                if m:
                    functions[func].writes.append((addr - start, pointed.get(m.group(1)), 1))
                if re.search(r"\tld\t(?:-?\d+ )?\((?:hl|ix|iy)\), ?a\s*$", line):
                    functions[func].saves.add(addr - start)
                _follow_pointers(line, pointed)
                m = re.search(r"\t(pop|push)\t", line)
                if m:
                    functions[func].stacked[addr - start] = 1 if m.group(1) == "pop" else -1
                m = re.search(r"\t(?:ld|inc|dec)\t([a-ehl]{1,2})\b", line)
                if m:
                    functions[func].changes[addr - start] = set(m.group(1))
                if re.search(r"\t(?:(?:ld|inc|dec|add|adc|sub|sbc|s[lr][al]|r[lr]c?)\t(?:[a-ehl]|af|bc|de|hl|ix|iy)\b|(?:and|x?or|cp)\t)", line):
                    functions[func].calculations.add(addr - start)
                for key in keys:
                    functions[func].addresses.setdefault(key, addr - start)
                for number in marks:
                    functions[func].marks[number] = addr - start
                keys, marks = [], []
                m = re.search(r"\t(?:(?:djnz|j[pr])\s+(\w+, ?)?(?:(\d+)\$)?|ret(\t\w+)?$)", line.rstrip())
                if m and m.group(2):
                    functions[func].jumps[addr - start] = int(m.group(2)) - 100
                    if m.group(1) or "\tdjnz\t" in line:
                        functions[func].conditional.add(addr - start)
                elif m:
                    functions[func].leaves[addr - start] = not (m.group(1) or m.group(3))
                if "\tcall\t" in line:
                    called = addr
                    functions[func].called.add(addr - start)
                elif re.search(r"\tj[pr]\s+(?:_\w+|0x\w+|\((?:hl|ix|iy)\))$", line.rstrip()):
                    functions[func].tails[addr - start] = called - start
                if closing:
                    functions[func].closing, closing = addr - start, False
            m = re.search(r"\s(\d{5})\$:$", line.rstrip())
            if m and func:
                marks.append(int(m.group(1)) - 100)
                pointed.clear()
            closing = closing or "\tXG$" in line or "\tXF" in line
            m = re.search(r"\t\.module (\S+)|; Function (\w+)$", line)
            if m and m.group(1):
                module = m.group(1)
            elif m:
                func, start, keys, marks, closing = m.group(2), None, [], [], False
                functions.setdefault(func, Function())
                pointed.clear()
                names = re.compile(r"\b_%s_(\w+)_\d+_(\d+) \[k\d+ lr\d+:\d+ so:(-\d+)\]" % func)
    for info in functions.values():
        info.move_marks()
    return {(module, name): info for name, info in functions.items() if info.live is not None}


def _pointer(insn):
    """insn が (bc)・(de)・(hl) を読み書きするなら、そのレジスタの組。それ以外は None"""
    op = insn[0]
    if op in (0x02, 0x0A, 0x12, 0x1A):
        return "bc" if op < 0x10 else "de"
    if op in (0x34, 0x35, 0x36) or op != 0x76 and (op & 0xF8 == 0x70 or op & 0xC7 in (0x46, 0x86)) \
            or op == 0xCB and insn[1] & 7 == 6:
        return "hl"
    return None


def _computes(insn):
    """A の値を、A の今の値から計算する命令か"""
    op = insn[1] if insn[0] in (0xDD, 0xFD) and len(insn) > 2 else insn[0]
    return 0x80 <= op < 0xB8 or op & 0xC7 == 0xC6 and op != 0xFE or op == 0x2F or insn == b"\xed\x44"


class LocalVariables:
    """関数 1 つのローカル変数の位置"""

    def __init__(self, info, symbols, unwind, start, end, big_return):
        self.info, self.symbols, self.unwind = info, symbols, unwind
        self.start, self.end, self.big_return = start, end, big_return
        self.rows = [row for row in unwind.rows if row[2] == start and row[1] <= end]
        self.addrs = [addr for addr in range(start, end) if addr in unwind.states]
        self.rows = self._split_calls(self.rows)
        self.arguments = self._arguments() if info else {}
        self._alive = None
        self._slots = None

    def _called(self, addr):
        """addr の命令が、関数を呼び出すか"""
        op = self.unwind.insn(addr)[0]
        return op == 0xCD or op & 0xC7 == 0xC4

    def _split_calls(self, rows):
        """呼び出した関数が引数を取り除くときに、call の最後の 1 バイトの SP を、戻った後のものにした rows

        GDB は、呼び出し元の変数の場所を、戻りアドレスの 1 つ前で調べる。そのときの SP は、戻った後のもの。"""
        out = []
        for row in rows:
            begin, end = row[:2]
            for addr in self.addrs:
                after = self.unwind.depth(addr + 3)
                if begin <= addr < end and row[3] == "sp" and self._called(addr) and after is not None and after < row[4]:
                    out += [(begin, addr + 2) + row[2:], (addr + 2, addr + 3) + row[2:4] + (after,) + row[5:]]
                    begin = addr + 3
            if begin < end:
                out.append((begin, end) + row[2:])
        return out

    def _arguments(self):
        """{呼び出しの命令: スタックに積んである引数の場所（CFA からの距離）の集合}

        呼び出した関数は、引数の値を変えることがある。同じ値の変数があっても、その場所としては使えない。"""
        pushed, group = {}, []         # 引数を積み終えた位置 → バイト数、続けて積む引数：[(先頭, 末尾の次, バイト数)]
        for code, (begin, end) in zip(self.info.codes, self.info.ranges()):
            if code.pushes and begin is not None:
                # レジスタを退避する push や、2 つの引数をまとめた push があるので、積み終えた所で、まとめて数える
                group.append((self.start + begin, self.start + end, code.pushes))
                first, last = group[0][0], group[-1][1]
                pushed.pop(group[-2][1] if len(group) > 1 else None, None)
                whole = (self.unwind.depth(last) or 0) - (self.unwind.depth(first) or 0)
                sizes = [size for _, _, size in group]
                pushed[last] = sum(sizes) if min(sizes) > 0 else max(whole, 0)
            elif code.calls or code.label or code.targets:
                group = []
        out, now = {}, set()
        for addr in self.addrs:
            depth = self.unwind.depth(addr)
            if depth is None:
                now = set()
                continue
            now = {n for n in now if n <= depth} | {depth - i for i in range(pushed.get(addr, 0))}
            if self._called(addr):
                after = self.unwind.depth(addr + 3)
                out[addr] = now | set(range(after + 1, depth + 1) if after is not None else ())
        return out

    def key(self, sym):
        """.cdb の変数の、中間コードでの (名前, ブロック)。レジスタで渡される引数は、.cdb のブロックが 0 になる。"""
        name = sym["name"]
        known = {k for k in list(self.info.names.values()) + list(self.info.stack) if k[0] == name}
        if (name, sym["block"]) not in known:
            known -= {(s["name"], s["block"]) for s in self.symbols}
            if len(known) == 1:
                return known.pop()
        return name, sym["block"]

    def find(self, sym):
        """[(先頭, 末尾の次, DWARF の式)]"""
        whole = (self.start, self.end)
        if self.info is None:  # 中間コードがない（別のオプションでコンパイルした）とき
            if sym["onstack"]:
                return self._stack(self._cfa_offset(sym["offset"]), *whole)
            expr = register_location(sym["regs"]) if sym["regs"] else None
            return [whole + (expr,)] if expr else []
        key = self.key(sym)
        temps = [t for t in self.info.places if self.info.names.get(t) == key]
        offset = self.info.stack.get(key, sym["offset"] if sym["offset"] > 0 else None)
        onstack = sym["onstack"] and offset is not None and (not temps or offset > 0)
        lost, late = set(), []  # メモリーに書く命令が消えている代入と、後ろに移っている代入（それまでの範囲）
        ranges = [r if r[0] is None else (self.start + r[0], self.start + r[1]) for r in self.info.ranges()]
        for i, code in enumerate(self.info.codes if onstack else ()):
            if code.stores in (key, (key[0], 0)) and ranges[i][0] is not None:
                at = self._stored(i, ranges, {offset + n for n in range(sym["size"])})
                if at is None:
                    lost.add(code.key)
                elif at > ranges[i][1]:
                    late.append((ranges[i][1], at))
        cells = {offset + n for n in range(sym["size"])} if onstack else set()
        sharing = {t for t, places in self.info.places.items() if t not in temps and self._cells(places) & cells}
        valid, found = self.info.valid(key, temps, lost, sharing), []
        for temp in temps:
            places = self.info.places[temp]
            if self.info.sizes[temp] not in (None, sym["size"]):
                continue  # 使わない上位のバイトの計算が、最適化で消えている
            if places and not {"remat", "err"} & set(places):
                found += self._track(temp, temps, valid[temp])
        for temp, begin, end in self.info.early.values():
            # その文で止まったとき（最初の命令の前）は、もう値が変わっているので、表示しない（例：global = 0; i++; の i++）
            begin = temp in temps and self._first_write(self.start + begin, self.start + end, self.info.places[temp])
            if begin:
                end += self.start + len(self.unwind.insn(self.start + end))
                found = [(b, e, expr) for first, last, expr in found
                         for b, e in ((first, min(last, begin)), (max(first, end), last)) if b < e]
        # 値が変わった後で、まだ前の値がある命令
        hidden = [(self.start + place, self.start + place + len(self.unwind.insn(self.start + place)))
                  for temp, place in self.info.finished if temp in temps]
        hidden += [(self.start + begin, self.start + end) for begin, end, changed in self.info.stale if key in changed]
        for begin, end in hidden:
            found = [(b, e, expr) for first, last, expr in found
                     for b, e in ((first, min(last, begin)), (max(first, end), last)) if b < e]
        if onstack and "narrowed" not in sym:
            for begin, end in self._spans(valid[None]):
                for b, e in sorted([f[:2] for f in found] + late):
                    if begin < b < end:
                        found += self._stack(self._cfa_offset(offset), begin, b)
                    if b < end and begin < e:
                        begin = max(begin, e)
                if begin < end:
                    found += self._stack(self._cfa_offset(offset), begin, end)
        return sorted(found)

    def fixed(self, sym):
        """関数の中の static 変数 sym のメモリーに、変数の今の値がある範囲：[(先頭, 末尾の次)]

        SDCC は、すぐに上書きする代入の命令を消す。その間は、メモリーに前の値が残っている。"""
        if self.info is None:
            return [(self.start, self.end)]
        key, lost = self.key(sym), set()
        for code, (begin, end) in zip(self.info.codes, self.info.ranges()):
            if code.stores in (key, (key[0], 0)) and begin is not None \
                    and not self._stores(self.start + begin, self.start + end):
                lost.add(code.key)
        return self._spans(self.info.valid(key, [], lost)[None])

    def _stores(self, begin, end):
        """begin 〜 end に、メモリーに書く命令（push と call は除く）があるか"""
        while begin < end:
            insn = self.unwind.insn(begin)
            op = insn[1] if insn[0] in (0xDD, 0xFD) and len(insn) > 1 else insn[0]
            if op in (0x02, 0x12, 0x22, 0x32, 0x34, 0x35, 0x36, 0xCB) or 0x70 <= op <= 0x77 \
                    or insn[0] == 0xED and (insn[1] & 0xCF == 0x43 or insn[1] in (0xA0, 0xB0)):
                return True
            begin += len(insn)
        return False

    def _restored(self, addr):
        """addr の push が、直前に pop で取り出した値を、同じ場所に戻しているか（スタックの先頭の変数を読む pop hl ; push hl）"""
        pushes, pair = self.unwind.stack_register(addr) or (None, None)
        depth, i = self.unwind.depth(addr), bisect.bisect_left(self.addrs, addr)
        while pushes and depth is not None and i:
            i -= 1
            before = self.addrs[i]
            if self.unwind.successors(before) != [self.addrs[i + 1]] or self.unwind.insn(before)[0] == 0xCD:
                break
            if self.unwind.stack_register(before) == (False, pair):
                return self.unwind.depth(before) == depth + 2
            if self.unwind.changed(before) & self._bytes(pair):
                break
        return False

    def _first_write(self, begin, end, places):
        """begin 〜 end で、places（レジスタか、スタックの上の場所）のどれかを変える最初の命令の、次の命令。なければ None"""
        cells = {self._cfa_offset(n) for n in self._cells(places)}
        while begin < end:
            insn = self.unwind.insn(begin)
            after = begin + len(insn)
            if (self.unwind.cells(begin)[1] or set()) & cells or self._written(begin, after) & set(places):
                return after
            begin = after
        return None

    def _spans(self, valid):
        """中間コードの位置の集合 → 命令の範囲：[(先頭, 末尾の次)]。関数の先頭の、中間コードのない命令も入れる"""
        out, last, ranges = [], self.start, self.info.ranges()
        for i, (begin, end) in enumerate(ranges):
            if begin is not None and i not in valid:
                end = self.end if i == len(ranges) - 1 else self.start + end
                if last < self.start + begin:
                    out.append((last, self.start + begin))
                last = max(last, end)
        return out + [(last, self.end)] * (last < self.end)

    def _track(self, temp, temps, valid):
        """一時変数 temp に変数の値がある命令と、そのときの場所：[(先頭, 末尾の次, DWARF の式)]

        temps は、同じ変数の一時変数。valid は、その値が変数の値である中間コードの位置（Function.valid）。命令を順にたどり、値を決めた後、値がどこに残っているかを調べる。
        SDCC は、関数を呼び出す間などに、レジスタの値をスタックに退避する（push）。退避した値を別のレジスタに
        取り出したり（pop）、レジスタの値を入れ替えたりする（ex de, hl）こともある。
        値がある場所は、レジスタの組ごとに、"reg"・退避した場所（CFA からの距離）・取り出したレジスタの組の集合で表す。"""
        places = self.info.places[temp]
        regs = {REG_NAMES[BYTE_REGS[p][0]]: set() for p in places if p in BYTE_REGS}  # レジスタの組 → 使うレジスタ
        for place in places:
            if place in BYTE_REGS:
                regs[REG_NAMES[BYTE_REGS[place][0]]].add(place)
        pairs = sorted(regs)
        nowhere, fresh = (frozenset(),) * (len(pairs) + 1), (frozenset(("reg",)),) * (len(pairs) + 1)
        ranges = [(self.start + b, self.start + e) if b is not None else None for b, e in self.info.ranges()]
        if ranges and ranges[-1]:
            ranges[-1] = ranges[-1][0], self.end
        wrong = {addr for i, r in enumerate(ranges) if r and i not in valid for addr in range(*r)}
        wrong |= {addr for addr in self.addrs if self.unwind.restores(addr)}  # inc c ; dec c の間
        needed = set()                 # SDCC が値を残している命令
        entering, falling = {}, {}     # 命令 → 直前に（falling は、前の命令から進んだときだけ）決まる場所
        looping = {}                   # 値を決めるのと同時に分岐する命令（djnz）→ 直後に決まる場所
        landing = {}                   # ラベルの番号 → そのラベルにジャンプした後、命令なしで決まる場所
        arrived = []                   # 引数か関数の戻り値がまだ割り当てたレジスタに入っていない所：[(先頭, いまあるレジスタ)]
        for i, (code, (before, after), r) in enumerate(zip(self.info.codes, self.info.live, ranges)):
            if r is None:
                continue
            if temp in before:
                needed.update(range(*r) if temp in after else (), (r[0],))
            others = self.info.places.get(code.result, ())
            if code.result == temp and temp in after:
                state = fresh
            elif code.result == temp or self._cells(others) & self._cells(places):
                state = nowhere        # この場所に別の値が入った
            else:
                continue
            at = r[1]
            if state is fresh and code.computes and r[0] == r[1] and places == ["b"] and self.unwind.insn(at)[0] == 0x10:
                looping[at] = state    # 次の中間コードの djnz が計算する
                continue
            registers = self.info.arrivals.get(code.key) if state is fresh and all(p in BYTE_REGS for p in places) else None
            if registers and self._arrives(code, r, registers, places):
                if registers != places:
                    at, state = self._loaded(i, pairs, ranges, fresh, nowhere)
                    if at == r[1]:
                        state = nowhere
                    arrived.append((r[1], registers))
            elif state is fresh and pairs:
                at, state = self._loaded(i, pairs, ranges, fresh, nowhere)
            passing = self.info.arrivals.get(code.key) if code.receives else None  # 引数を渡すレジスタ
            if state is not nowhere and code.result == temp and self._cells(places) and (passing or not code.receives):
                stored = self._stored(i, ranges, self._cells(places))
                at, state = (max(at, stored), state) if stored is not None else (at, nowhere)
                if passing and at != r[1]:  # スタックに書く命令が、次の文の命令の後ろに移っている
                    arrived.append((r[1], passing))
            later = zip(self.info.codes[i + 1:], ranges[i + 1:])
            jumped = any(c.label for c, _ in itertools.takewhile(lambda x: x[1] and x[1][0] == r[1], later))
            last = r[1] - 2
            if last >= r[0] and last in self.unwind.states and self.unwind.insn(last)[0] == 0x10:
                looping[last] = state
            used, written = {p for p in places if p in BYTE_REGS}, self._written(*r)
            # 引数を渡すレジスタのまま使うとき。呼び出し元は、2 バイトまでの引数なら、使わないバイトも必ず入れる
            passed = code.receives and not used & written and used <= set("ahlde") and len(used) <= 2
            if len(used) > 1:
                written.discard("a")   # 計算の途中で使っているだけのことがある
            if state is not nowhere and not passed and not used <= self.alive(at) | written:
                state = nowhere        # 使わないバイトは、値を入れる命令が消えていることがある
            if at != r[1]:             # 値を入れる命令が後ろに移っていれば、それまでは前の値が残っている
                (falling if jumped else entering).setdefault(r[1], nowhere)
            entering.pop(at, None)
            (falling if jumped else entering)[at] = state
            for j in range(i - 1, -1, -1):  # 同じ位置の、この中間コードより前のラベル
                if not ranges[j] or ranges[j][0] != at or r[0] != r[1] or self.info.codes[j].jumps:
                    break
                if self.info.codes[j].label:
                    landing[self.info.codes[j].number] = state

        results = {addr: {self._cfa_offset(n) for n in self._cells(self.info.places.get(code.result, ()))}
                   for code, r in zip(self.info.codes, ranges) if r for addr in range(*r)}

        frame = self.unwind.depth(self.start + self.info.body) or 0  # ローカル変数の領域の、CFA からの大きさ
        cells = {self._cfa_offset(n) for n in self._cells(places)}
        # ポインターからも書ける、名前のある変数の場所。pop hl ; push de や ex (sp), hl がここに書いた値は、続くとは限らない
        named = {self._cfa_offset(offset + n) for offset, size in self._named() for n in range(size)}
        named -= {self._cfa_offset(n) for name in {p for found in self.info.places.values() for p in found if "_sloc" in p}
                  for n in self._cells([name])}
        own = {addr for code, r in zip(self.info.codes, ranges) if r and code.result == temp for addr in range(*r)}

        def overwritten(addr):
            """addr の命令が書く、スタックの上の場所（CFA からの位置）の集合"""
            written, sp = self.unwind.cells(addr)[1], self.unwind.depth(addr)
            if self.unwind.stack_register(addr):
                # push は、ふつう、いま使っていない場所に書く。pop hl ; push de は、ローカル変数の領域への代入
                return written if written and sp is not None and sp < frame and not self._restored(addr) else set()
            return results.get(addr, set()) if written is None else written

        def after_insn(addr, state, target):
            if addr in looping:
                return looping[addr]
            if state == nowhere or addr not in own and cells & (self.unwind.cells(addr)[1] or set()) and not self._restored(addr):
                return nowhere           # 場所が分からない一時変数の値が入ることもある
            insn, out = self.unwind.insn(addr), []
            changed, sp = self.unwind.changed(addr), self.unwind.depth(addr)
            sp_after = self.unwind.depth(target)
            call = insn[0] == 0xCD or insn[0] & 0xC7 in (0xC4, 0xC7)
            pushes, stacks = self.unwind.stack_register(addr) or (None, None)
            lost, swap = overwritten(addr), {"de": "hl", "hl": "de"} if insn[0] == 0xEB else {}
            top = sp if insn[0] == 0xE3 else None  # ex (sp), hl：スタックの先頭と HL を入れ替える
            for pair, where in zip(pairs, state):
                stacked = {n for n in where if isinstance(n, int) and sp_after is not None and n <= sp_after
                           and not lost & {-n, 1 - n}}
                stacked -= {n for n in stacked if self.arguments.get(addr, set()) & {n, n - 1}}
                keep = "reg" in where
                taken = set() if call else {
                    reg for reg in where - {"reg"} if reg in REG_NAMES and not changed & self._bytes(reg)}
                if top is not None:
                    held = keep if pair == "hl" else "hl" in where
                    stacked = {n for n in stacked if abs(n - top) > 1} | ({top} if held and -top not in named else set())
                    taken -= {"hl"}
                    if pair == "hl":
                        keep = top in where
                    elif top in where:
                        taken.add("hl")
                elif pushes and (keep if stacks == pair else stacks in where) and sp is not None:
                    if -sp - 2 not in named:
                        stacked.add(sp + 2)
                elif stacks == pair and pushes is False:
                    keep = sp in where
                elif pushes is False and sp in where:
                    taken.add(stacks)
                elif call:  # 退避せずに呼び出し、後で使うなら、呼び出す関数はこのレジスタを変えない
                    keep = keep and (pair == "ix" or not stacked and target in needed)
                elif swap:  # ex de, hl
                    taken = {swap.get(reg, reg) for reg in where - {"reg"} if reg in REG_NAMES}
                    taken |= {swap[pair]} if keep and pair in swap else set()
                    keep = pair in taken if pair in swap else keep
                    taken.discard(pair)
                elif regs[pair] & changed:
                    keep = False
                out.append(frozenset(stacked | taken | ({"reg"} if keep else set())))
            return tuple(out) + state[len(pairs):] if all(out) else nowhere

        todo = [a for a in list(entering) + list(falling) + list(looping) if a in self.unwind.states]
        inside = set(todo)
        while todo:  # 値があるかもしれない命令を集める
            addr = todo.pop()
            for target in self.unwind.successors(addr):
                if target not in inside and self.start <= target < self.end and target in self.unwind.states:
                    inside.add(target)
                    todo.append(target)
        insns = sorted(inside)
        sources = {}
        for addr in self.addrs:
            for target in self.unwind.successors(addr):
                if target in inside:
                    sources.setdefault(target, []).append(addr)
        states = dict.fromkeys(insns)  # 命令 → 直前の場所。別の道から来たときに違う場所は除く
        changed = True
        while changed:
            changed = False
            for addr in insns:
                if addr in entering:
                    state = entering[addr]
                else:
                    arrivals = []
                    for source in sources.get(addr, ()):
                        falls = source < addr <= source + len(self.unwind.insn(source))
                        if addr in falling and falls:
                            arrivals.append(falling[addr])
                        elif not falls and self.info.jumps.get(source - self.start) in landing:
                            arrivals.append(landing[self.info.jumps[source - self.start]])
                        elif source not in states:
                            arrivals.append(nowhere)
                        elif states[source] is not None:
                            arrivals.append(after_insn(source, states[source], addr))
                    if not arrivals:
                        if sources.get(addr):
                            continue  # まだ分からない
                        arrivals = [nowhere]
                    state = tuple(frozenset.intersection(*where) for where in zip(*arrivals))
                    state = state if all(state) else nowhere
                if state != states[addr]:
                    states[addr] = state
                    changed = True

        out = []
        for addr in insns:
            state = states[addr]
            if not state or state == nowhere or addr in wrong:
                continue
            end = addr + len(self.unwind.insn(addr))
            spans = [(addr, end, False)]
            if self.unwind.insn(addr)[0] in (0xCD, 0xC4, 0xCC, 0xD4, 0xDC, 0xE4, 0xEC, 0xF4, 0xFC):
                # 呼び出した関数の中で止まったとき（GDB は、戻りアドレスの 1 つ前で調べる）
                spans = [(addr, end - 1, False), (end - 1, end, True)]
            for begin, end, called in spans:
                where = {}
                for pair, found in zip(pairs, state):
                    stacked = sorted(n for n in found if isinstance(n, int)
                                     and not (called and self.arguments.get(addr, set()) & {n, n - 1}))
                    if "reg" in found and (not called or pair == "ix" and not stacked):
                        where[pair] = "reg"
                    elif stacked:
                        where[pair] = stacked[0]
                    elif not called and found - {"af"}:
                        where[pair] = min(found - {"af"})
                    else:  # 呼び出した関数がレジスタを変えているかもしれないか、AF に取り出した間（F の値は表せない）
                        where = None
                        break
                if where is None:
                    continue
                for piece in self._places(places, begin, end, where):
                    if out and out[-1][1:] == (piece[0], piece[2]):
                        out[-1] = (out[-1][0],) + piece[1:]
                    else:
                        out.append(piece)
        labels = {r[0] for code, r in zip(self.info.codes, ranges) if code.label and r}
        for addr, registers in arrived:
            begin = addr
            while addr in self.unwind.states and self.start <= addr < self.end and addr not in labels | wrong \
                    and states.get(addr) in (None, nowhere):
                insn, targets, changed = self.unwind.insn(addr), self.unwind.successors(addr), self.unwind.changed(addr)
                addr += len(insn)
                if insn[0] == 0xCD or targets != [addr] or changed & set(registers):
                    break
            if begin < addr:
                out.append((begin, addr, register_location(registers)))
        return sorted(out)

    def _arrives(self, code, r, registers, places):
        """引数か関数の戻り値の、registers にある値が、中間コード code の命令の後も、まだそこにあるか"""
        if code.receives:
            return not self._written(*r) & set(registers + places)
        return r[1] - 3 >= r[0] and r[1] - 3 in self.unwind.states and self.unwind.insn(r[1] - 3)[0] == 0xCD

    def alive(self, addr):
        """addr の命令の直前の値を、その後の命令が使うレジスタの集合（1 バイトごとの名前）

        SDCC は、変数の上位のバイトなど、後で使わない値をレジスタに入れる命令を消す。このとき、中間コードでは値が
        あるはずのレジスタに、関係のない値が残っている。"""
        if self._alive is None:
            codes, uses, results = self.info.codes, {}, {}

            def places(code, temps):
                return {p for t in temps for p in self.info.places.get(t, ()) if p in BYTE_REGS}
            returned = {p for code in codes if "_return" in code.targets for p in places(code, code.uses)}
            sent = {p for code in codes if code.sends for p in places(code, code.uses)}
            args = set()
            for code, (begin, end) in zip(codes, self.info.ranges()):
                if code.sends:
                    args |= places(code, code.uses)
                if begin is None or not code.calls:
                    continue
                for at in range(self.start + begin, self.start + end):
                    if at in self.unwind.states and self.unwind.insn(at)[0] == 0xCD:
                        uses[at] = args | places(code, code.uses)
                        results[at] = places(code, [code.result])
                args = set()
            alive, changed = dict.fromkeys(self.addrs, frozenset()), True
            while changed:
                changed = False
                for at in reversed(self.addrs):
                    insn, after, leaves = self.unwind.insn(at), set(), False
                    targets = self.unwind.successors(at)
                    for target in targets:
                        after |= alive.get(target, frozenset())
                        leaves = leaves or target not in alive
                    if insn[0] == 0xCD or insn[0] & 0xC7 == 0xC4:
                        before = after - results.get(at, set()) | uses.get(at, set(BYTE_REGS))
                    elif insn == b"\xeb":  # ex de, hl
                        before = {{"d": "h", "e": "l", "h": "d", "l": "e"}.get(p, p) for p in after}
                    else:
                        before = after - self.unwind.changed(at) | self.unwind.reads(insn)
                    if leaves or not targets or insn[0] & 0xC7 == 0xC0:
                        before = before | returned | (sent if targets else set())
                    if before != alive[at]:
                        alive[at], changed = frozenset(before), True
            self._alive = alive
        return self._alive.get(addr, frozenset())

    @staticmethod
    def _bytes(pair):
        """レジスタの組 → 1 バイトごとの名前"""
        return {name for name, (regnum, _) in BYTE_REGS.items() if REG_NAMES[regnum] == pair}

    def _written(self, begin, end):
        """begin 〜 end の命令が値を入れるレジスタの集合（1 バイトごとの名前）"""
        written = set()
        while begin < end:
            insn = self.unwind.insn(begin)
            written |= set("adehl") if insn[0] == 0xCD else self.unwind.changed(begin)  # 関数の戻り値
            begin += len(insn)
        return written

    def _loaded(self, i, pairs, ranges, fresh, nowhere):
        """i 番目の中間コードが決める一時変数の値が、pairs のレジスタに入った後の命令と、そのときの場所

        SDCC の最後の最適化で、レジスタに値を入れる命令が、割り当てと違うことがある。"""
        code, (begin, end) = self.info.codes[i], ranges[i]
        temp = code.result
        for j in range(i + 1, len(ranges)):  # 値を入れる命令が、次の中間コードの命令の後ろに移ったとき
            if ranges[j] is None or temp not in self.info.live[j][0] & self.info.live[j][1]:
                break
            if ranges[j][0] < ranges[j][1]:
                # 後の中間コードが、同じレジスタで計算する命令が、前に移ったとき。変えるのは、temp に値を入れる命令ではない
                following = itertools.takewhile(lambda k: ranges[k] and ranges[k][0] == ranges[k][1] == ranges[j][1],
                                                range(j + 1, len(ranges)))
                if any(self.info.codes[k].computes and set(self.info.places.get(self.info.codes[k].result, ()))
                       & set(self.info.places[temp]) & set(BYTE_REGS) for k in following):
                    break
                moved = self._moved(*ranges[j], temp, self.info.codes[j].through and temp in self.info.codes[j].uses)
                if moved != ranges[j][0]:
                    return moved, fresh
                break
        written = self._written(begin, end)
        kept = {place for use in code.uses for place in self.info.places.get(use, ())} - written
        regs = {p for p in self.info.places[temp] if p in BYTE_REGS}
        if code.computes and begin == end and code.key not in self.info.early:
            return end, nowhere              # 計算する命令が、次の中間コードの命令とまとめられている
        # x + 2 と、その次の - 1 が 1 つの命令にまとめられたとき。途中の値は、どこにもない
        for code_after, r in zip(self.info.codes[i + 1:], ranges[i + 1:]):
            if not r or r != (end, end):
                break
            if re.search(r" = .*[}\]] [-+] 0x", code_after.text) and regs & set(self.info.places.get(code_after.result, ())):
                return end, nowhere
        # 足し算の結果を、割り当てたレジスタに入れる命令（ld c, l など）が、次の中間コードの命令の後ろに移ったとき。結果は HL にある
        last = self.unwind.insn(max(a for a in self.addrs if a < end)) if begin < end and len(pairs) == 1 else b""
        if (last[:1], pairs) in ((b"\x09", ["bc"]), (b"\x19", ["de"])) and self._sums(i, ranges):
            return end, (frozenset(("hl",)),) + fresh[1:]
        if code.receives or regs <= written or (begin == end or written & regs) and regs - written <= kept:
            return end, fresh
        # 値を退避する push が、割り当てたレジスタの代わりに、計算した結果のレジスタを直接退避するとき
        pushed, depth = self.unwind.stack_register(end), self.unwind.depth(end)
        if len(pairs) == 1 and pushed and pushed[0] and depth is not None:
            return end + len(self.unwind.insn(end)), (frozenset((depth + 2,)),) + fresh[1:]
        return end, nowhere

    def _sums(self, i, ranges):
        """i 番目の中間コードの値が、その命令の範囲で計算した、足し算か引き算の結果か"""
        code = self.info.codes[i]
        while not code.computes:
            i = next((j for j in range(i - 1, -1, -1) if self.info.codes[j].result in code.uses), None)
            if i is None or not ranges[i] or ranges[i][0] != ranges[i][1]:
                return False
            code = self.info.codes[i]
        return bool(re.search(r" = .*[}\]] [-+] ", code.text))

    def _stored(self, i, ranges, cells):
        """i 番目の中間コードが決める値が、スタックの上の場所 cells に全部入った後の命令。入らなければ None

        値を入れる命令は、SDCC の最適化で、次の中間コードの命令の後ろに移ることがある。"""
        code, (begin, end) = self.info.codes[i], ranges[i]
        size, left = self.info.sizes.get(code.result), set(cells)
        if size and len(self.info.places[code.result]) == 1:
            left = set(sorted(cells)[:size])
        if code.loads and {sym["offset"] for sym in self.symbols if sym["onstack"] and sym["name"] == code.loads[0]} == {min(cells)}:
            return end                # 引数の場所を、そのまま使う（int r = b; の r を b の場所に置く）
        inside = code.updates         # 元の値と同じ場所で計算する。変わらないバイトには書かない
        for use in code.uses:
            if left <= self._cells(self.info.places[use]):
                inside = True
                j = next((j for j in range(i - 1, -1, -1) if self.info.codes[j].result == use), None)
                if code.copies:       # その値が入るのも、後ろに移ることがある
                    if j is None or not ranges[j] or ranges[j][1] is None or ranges[j][1] < begin:
                        return end
                    return self._stored(j, ranges, self._cells(self.info.places[use]))
        other = {}                    # 後の中間コードの命令 → その中間コードが値を入れる場所
        for later, r in zip(self.info.codes[i + 1:], ranges[i + 1:]):
            if r and r[0] is not None:
                places = {offset for (name, _), offset in self.info.stack.items() if later.stores and name == later.stores[0]}
                other.update(dict.fromkeys(range(*r), self._cells(self.info.places.get(later.result, ())) | places))
        where = {self._cfa_offset(n): n for n in cells}
        # どこに書いているか分からない命令は、ポインタが指す所への代入のことも、この場所に書くこともある。まず前者と考える
        at, whole = self._written_all(code, begin, end, left, where, other, inside, False)
        return at if whole else self._written_all(code, begin, end, left, where, other, inside, True)[0]

    def _written_all(self, code, begin, end, left, where, other, inside, unknown):
        """(_stored の結果, left の全部のバイトに書く命令があったか)。unknown は、書く場所が分からない命令が left に書くとみなすか"""
        addr, at, straight, written = begin, end, True, not code.updates
        pending = False               # 書いた後に、A で計算が続いているか
        while addr < self.end and (addr < end or straight):
            insn = self.unwind.insn(addr)
            reads, writes = self.unwind.cells(addr)
            read, write = ({where[n] for n in found or () if n in where} for found in (reads, writes))
            if addr >= end and (read - write or write - left or write & other.get(addr, set())):
                return at if written else None, False  # 読んでいるか、次の値を書いているので、もう入っている
            addr += len(insn)
            if write:
                if write & left and addr > end:
                    at = addr
                written = written or bool(write & left)
                left = left - write
                pending = False
            elif addr <= end and writes is None and unknown:
                left, pending = set(), False  # どこに書いているか分からない
            elif addr <= end and _computes(insn) and not left:
                pending = True
            if not left and addr >= end:
                return None if pending else at, not pending  # 計算の前に書いたのは、前の中間コードの値
            straight = self.unwind.successors(addr - len(insn)) == [addr] and insn[0] != 0xCD
        return at if inside and written else None, False

    def _moved(self, begin, end, temp, through):
        """begin 〜 end の命令が、変えないはずの temp のレジスタの値を変えるとき、最後に変える命令の次を返す。

        値を入れる命令は、SDCC の最適化で、次の中間コードの命令の後ろに移ることがある。through は、temp が指す所を読み書きするか。"""
        regs = {p for p in self.info.places[temp] if p in BYTE_REGS}
        pairs = {REG_NAMES[BYTE_REGS[p][0]] for p in regs}
        state, addr, moved = State(), begin, begin
        state.regs = {reg: ("value", reg) for reg in state.regs}
        while addr < end:
            insn = self.unwind.insn(addr)
            if insn[0] != 0xCD and insn[0] & 0xC7 != 0xC4 and addr + len(insn) == end and len(self.unwind.successors(addr)) == 2:
                break         # if の最後の、条件付きのジャンプ
            if insn[0] == 0xCD or self.unwind.successors(addr) != [addr + len(insn)]:
                return begin  # 呼び出し（前後で退避する）や分岐がある
            pushes, pair = self.unwind.stack_register(addr) or (False, None)
            if pushes and state.regs[pair] in [("value", mine) for mine in pairs]:
                return begin  # 関数の呼び出しなどの前の退避（ex de, hl ; push hl のことも）。値は、もう入っている
            if through and pairs == {_pointer(insn)}:
                break         # temp が指す所を読み書きする。値は、もう入っていて、この後は、次のバイトに進めるだけ
            changed = self.unwind.changed(addr)
            addr += len(insn)
            if len(changed) == 1 and not changed & regs:
                continue  # 同じ組の、もう 1 つのレジスタだけを変える
            Unwind.step(state, insn)
            if changed & regs:
                moved = addr
        return moved if any(state.regs[p] != ("value", p) for p in pairs) else begin

    def _places(self, places, begin, end, where):
        """バイトごとの場所を DWARF の式にする：[(先頭, 末尾の次, 式)]

        where は、レジスタの組の値がある場所（"reg"、ほかのレジスタの組の名前、スタックに退避した場所の CFA からの距離）"""
        found = []  # バイトごとの、レジスタの名前か、CFA からの位置
        for i, place in enumerate(places):
            if place in BYTE_REGS:
                regnum, byte = BYTE_REGS[place]
                pair = where[REG_NAMES[regnum]]
                if isinstance(pair, int):
                    found.append(byte - pair)
                elif pair == "reg":
                    found.append(place)
                else:
                    found.append(next(n for n, (r, b) in BYTE_REGS.items() if (REG_NAMES[r], b) == (pair, byte)))
            else:
                slot = self._slot(place)
                if slot is None:
                    return []
                found.append(self._cfa_offset(slot["offset"]) + (i if len(places) > 1 else 0))
        if all(p in BYTE_REGS for p in found):
            return [(begin, end, register_location(found))]
        if all(isinstance(o, int) for o in found) and found == list(range(found[0], found[0] + len(found))):
            return self._stack(found[0], begin, end)
        return [(b, e, b"".join(
            register_location([p]) if p in BYTE_REGS else self._row_expr(row, p) + bytes([DW_OP_piece]) + uleb(1)
            for p in found)) for row, b, e in self._clip(begin, end)]

    def _slot(self, place):
        """退避した場所の名前（_<関数>_sloc0_1_0 など）から、.cdb の変数を求める

        static 変数の初期化のコードがある関数では、SDCC（SDCCast.c の createFunction）は、それを作った後で .cdb を書く。
        このとき、スタックの位置を割り当て直しているので、.cdb の位置は、関数の命令と違う。命令から求めた位置を使う。"""
        if self._slots is None:
            names = {p for places in self.info.places.values() for p in places} - set(BYTE_REGS) - {"remat", "err"}
            self._slots = {name: self._symbol(name) for name in names}
            if any(not sym["onstack"] and sym["space"] != "R" for sym in self.symbols):
                found = self._positions({name: sym["size"] for name, sym in self._slots.items()
                                         if sym and sym["offset"] < 0})
                self._slots.update({name: offset is not None and {**self._slots[name], "offset": offset} or None
                                    for name, offset in found.items()})
        return self._slots.get(place)

    def _named(self):
        """名前のある変数の、スタックの上の (SDCC の位置, バイト数)。.cdb の位置は、中間コードの位置と違うことがある（_slot）"""
        for sym in self.symbols:
            if sym["onstack"] and not re.match(r"sloc\d+$", sym["name"]):
                yield self.info.stack.get(self.key(sym), sym["offset"]), sym["size"]

    def _symbol(self, place):
        for block in ("%d", r"\d+"):  # レジスタで渡される引数は、.cdb のブロックが 0 になる
            for sym in self.symbols:
                name = r"(.*_%s_\d+_%s|=?%s)$" % (sym["name"], block.replace("%d", str(sym["block"])), sym["name"])
                if sym["onstack"] and re.match(name, place):
                    return sym
        return None

    def _positions(self, sizes):
        """退避した場所の、SDCC の位置：{名前: 位置}。読み書きする命令から求める。決められなければ None

        sizes は {名前: バイト数}。"""
        votes, touched = {name: {} for name in sizes}, []  # touched は、中間コードごとの (読む場所, 書く場所)
        for begin, end in self.info.ranges():
            touched.append((set(), set()))
            addr = self.start + (begin or 0)
            while begin is not None and addr < self.start + end:
                for cells, found in zip(touched[-1], self.unwind.cells(addr)):
                    cells |= found or set()
                addr += len(self.unwind.insn(addr))
        for i, (code, (read, written)) in enumerate(zip(self.info.codes, touched)):
            for later, (_, cells) in zip(self.info.codes[i + 1:], touched[i + 1:]):
                # 書く命令が、スタックに書かない次の中間コードの所にあることがある
                if written or later.label or later.targets or set(sizes) & set(self.info.places.get(later.result, ())):
                    break
                written = cells
            for temp in {code.result, *code.uses}:
                places = self.info.places.get(temp, ())
                for name in set(places) & set(sizes):
                    count = min(self.info.sizes.get(temp) or sizes[name], sizes[name])
                    inside = range(count) if len(places) == 1 else [i for i, p in enumerate(places) if p == name]
                    cells = written if temp == code.result else read
                    for offset in {n - i for n in cells for i in inside}:
                        found = sum(offset + i in cells for i in inside) / len(inside)
                        if temp != code.result or found == 1:  # 使うバイトだけを読むことがある
                            votes[name][offset] = votes[name].get(offset, 0) + found * (1 + (temp == code.result))
        out = {}
        for name, found in votes.items():
            best = [offset for offset in found if found[offset] == max(found.values())]
            out[name] = best[0] - self._cfa_offset(0) if len(best) == 1 and found[best[0]] >= 2 else None
        # 同時に値がある、別の場所と重なっていれば、どちらかが誤っている
        wrong = set()
        for before, _ in self.info.live:
            used = {name for temp in before for name in self.info.places.get(temp, ()) if out.get(name) is not None}
            for one, other in itertools.combinations(sorted(used), 2):
                if out[one] < out[other] + sizes[other] and out[other] < out[one] + sizes[one]:
                    wrong |= {one, other}
        return {name: None if name in wrong else offset for name, offset in out.items()}

    def _cells(self, places):
        """places のうち、スタックの上の場所の、SDCC の位置の集合（名前が違っても、同じ場所を使うことがある）"""
        slots = [(i, self._slot(place)) for i, place in enumerate(places) if place not in BYTE_REGS]
        return {slot["offset"] + i + n for i, slot in slots if slot
                for n in range(1 if len(places) > 1 else slot["size"])}

    def _clip(self, begin, end):
        for row in self.rows:
            if row[0] < end and begin < row[1]:
                yield row, max(begin, row[0]), min(end, row[1])

    def _cfa_offset(self, offset):
        """SDCC の位置（IX をフレームポインタにしたときの、IX からの位置）を、CFA からの位置にする。"""
        if offset > 0:  # 引数。戻り値が大きい関数では、その前に、戻り値を書く場所のアドレスがある
            return offset - 4 + (2 if self.big_return else 0)
        frame = [row[4] for row in self.rows if row[3] == "ix"]
        # SDCC は、小さな関数では IX を使わず、SP からの位置で読み書きする。
        # __critical の関数は、先頭で割り込みの状態を退避する（ld a, i / di / push af）
        head = self.unwind.code[self.start - self.unwind.base:][:4]
        return offset - (frame[0] if frame else 4 if head == b"\xed\x57\xf3\xf5" else 2)

    @staticmethod
    def _row_expr(row, cfa_offset):
        return bytes([DW_OP_breg0 + (REG_IX if row[3] == "ix" else REG_SP)]) + sleb(row[4] + cfa_offset)

    def _stack(self, cfa_offset, begin, end):
        """CFA からの位置が cfa_offset の変数：[(先頭, 末尾の次, 式)]"""
        out = []
        for row, b, e in self._clip(begin, end):
            if row[3] == "sp" and cfa_offset < -row[4]:
                continue  # まだ場所を取っていない
            expr = self._row_expr(row, cfa_offset)
            if out and out[-1][1:] == (b, expr):
                out[-1] = (out[-1][0], e, expr)
            else:
                out.append((b, e, expr))
        return out


# ---------------------------------------------------------------------------

def function_ranges(dbg, noi, base, code):
    """関数のシンボル → (先頭, 末尾の次)"""
    code_end = base + len(code)
    funcs = {}
    for key, start in dbg.labels.items():
        if key in dbg.func_end:
            last = dbg.func_end[key]
            op = code[last - base] if base <= last < code_end else 0xC9
            funcs[key] = (start, last + LAST_INSN_LEN.get(op, 1))
    # 終わりの印（XG）がない関数（__naked や、引数を取り除いて戻る関数など）は、次の関数・シンボルか、命令のない行の手前まで
    # とする。最後の行（} の行）には命令がなく、その後ろには標準ライブラリの、名前のない部分が
    # 続くことがある。
    bounds = sorted(set([dbg.labels[k] for k in dbg.functions if k in dbg.labels] +
                        [v for k, v in noi.items() if "$" not in k] +
                        [a for _, _, a in dbg.lines if a not in dbg.insns] + [code_end]))
    for key in dbg.functions:
        start = dbg.labels.get(key)
        if start is not None and key not in funcs:
            funcs[key] = (start, min([b for b in bounds if b > start] + [code_end]))
    return funcs


def convert(ihx, out, cdb_path, adb_paths, noi_path, finder):
    base, code = read_ihx(ihx)
    code_end = base + len(code)
    noi = read_noi(noi_path)
    dbg = Debug()
    if cdb_path and os.path.exists(cdb_path):
        dbg.read(cdb_path, True)
    functions, files = {}, {}
    for p in adb_paths:
        dbg.read(p, False)
        found = read_functions(p[:-len(".adb")], files)
        functions.update(found)
        for module in {module for module, _ in found}:
            read_bit_fields(p[:-len(".adb")], module, dbg)
            read_constants(p[:-len(".adb")], module, dbg)
            restore_arguments(p[:-len(".adb")], module, dbg)
    point_sizes(dbg.symbols, functions)
    compiled = {func for _, func in functions}
    for info in functions.values():
        info.compiled = compiled
    funcs = function_ranges(dbg, noi, base, code)
    unwind = Unwind(base, code, list(funcs.values()))

    # 中間コードがある関数の行は、命令を出した文から決める。included は、その命令で止まったときに表示しない行、
    # passing は、止まらずに通り過ぎる行
    paths = {number: path for path, number in files.items()}
    finder.included.update((cdb_name(re.split(r"[\\/]", path)[-1]), path) for path in files if os.path.isfile(path))
    included, passing, instant, homes = set(), set(), set(), {}
    for key, (fs, fe) in funcs.items():
        fdef = dbg.functions.get(key)
        info = functions.get((fdef["module"], split_name(key)[2])) if fdef else None
        inside = [row for row in dbg.lines if fs <= row[2] < fe]
        if not info or not inside:
            continue
        # 前の関数（__naked）の } の行が、この関数の先頭のアドレスになっていることがある
        names = [row[0] for row in inside]
        home = cdb_name(re.split(r"[\\/]", info.codes[0].path)[-1])
        homes[key] = fname = home if home in names else max(sorted(set(names)), key=names.count)
        dbg.lines = [row for row in dbg.lines if not fs <= row[2] < fe]
        rest = {}  # 文の最初の行 → 同じ文の、2 行目からの行
        for number in {code.line // FILE_LINES for code in info.codes}:
            for line, first in first_lines(paths.get(number, info.codes[0].path)).items():
                rest.setdefault(first + number * FILE_LINES, []).append(line + number * FILE_LINES)
        for offset, line, shown, stops in info.lines(fe - fs):
            # 文の 2 行目からの行にも、ブレークポイントを置けるようにする（止まったときは、最初の行を表示する）
            for number in [line] + rest.get(line, []):
                dbg.lines.append((fname, number, fs + offset))
                if not shown or number != line:
                    included.add((fs + offset, number))
                if not stops:
                    passing.add((fs + offset, number))
        unwind.partial.update((fs + offset, [line % FILE_LINES for line in lines])
                              for offset, lines in info.partial.items() if lines)
        if info.body:
            unwind.bodies[fs] = fs + info.body
        if info.instant:
            instant.add(fs)

    # ソースファイルごとの行：ファイル名 → [(アドレス, 行)]（同じアドレスの複数の行も残す）
    per_file = {}
    for fname, line, addr in dbg.lines:
        rows = per_file.setdefault(fname, [])
        if (addr, line) not in rows:
            rows.append((addr, line))

    # 関数がどのファイルにあるか（関数の範囲に入る行が最も多いファイル）。
    # __naked の関数の最後の行（} の行）は、次の関数の先頭のアドレスになることがあるため、
    # 最初に見つかったファイルにはしない。
    func_file = {}
    for key, (fs, fe) in funcs.items():
        counts = {}
        for fname, rows in per_file.items():
            n = sum(1 for a, _ in rows if fs <= a < fe)
            if n:
                counts[fname] = n
        if counts:
            func_file[key] = homes.get(key) or max(sorted(counts), key=counts.get)
    # モジュールがどのファイルにあるか（そのモジュールの関数のファイル。ヘッダーに書いた static の関数もあるので、名前が
    # モジュールと同じファイルを先に使う）と、ファイルにある関数のモジュール
    module_file, file_module = {}, {}
    for key, fname in func_file.items():
        f = dbg.functions.get(key)
        module = f["module"] if f else (split_name(key)[1] if key.startswith("F") else None)
        if module:
            file_module.setdefault(fname, module)
            if module not in module_file or module in (re.sub(r"\W", "_", n) for n in (fname, os.path.splitext(fname)[0])):
                module_file[module] = fname

    debug_line, debug_info, debug_loc, debug_ranges = bytearray(), bytearray(), bytearray(), bytearray()
    debug_aranges = bytearray()
    placed = set()
    for fname in sorted(per_file, key=lambda f: min(per_file[f])):
        rows = sorted(per_file[fname], key=lambda r: r[0])
        my_funcs = sorted((r, k) for k, r in funcs.items() if func_file.get(k) == fname)
        # 行の並び：関数ごとに 1 つ。関数の先頭に行がなければ、関数の中の最初の行を置く。
        sequences = []
        for (fs, fe), _ in my_funcs:
            inside = [r for r in rows if fs <= r[0] < fe]
            # 同じアドレスに複数の行があると、GDB は最後の行を表示する
            inside.sort(key=lambda r: (r[0], r not in included, r[1]))
            if inside[0][0] != fs:
                inside.insert(0, (fs, inside[0][1]))
            # 関数の先頭に同じアドレスの行が 2 つあると、GDB は、用意する命令がないとみなして、先頭にブレークポイントを置く。
            # 1 つだと、if の中などの、次の行の始まりに置く
            if fs in instant:
                inside.insert(0, inside[0])
            sequences.append((fe, [(addr, line, (addr, line) not in passing) for addr, line in inside]))
        # 関数の外の行は入れない。SDCC は、__naked の関数の } の行に、関数の後ろのアドレス
        # （次の関数の先頭やデータ）を付ける。入れると、別の関数の行と重なる。
        if not sequences:
            continue
        path = finder.find(fname)
        stmt_off = len(debug_line)
        debug_line += build_line_program(sequences, path, {
            number: finder.find(re.split(r"[\\/]", other)[-1]) for number, other in paths.items()})

        lo = min(s[1][0][0] for s in sequences)
        hi = max(s[0] for s in sequences)
        if my_funcs:
            lo, hi = my_funcs[0][0][0], max(r[1] for r, _ in my_funcs)
        cu = CuWriter(dbg.structs, file_module.get(fname))
        about = path, os.path.dirname(path), "SDCC (cdb2elf.py)", DW_LANG_C89, stmt_off, lo
        if any(lo <= start < hi and func_file.get(key) != fname for key, (start, _) in funcs.items()):
            cu.die("cu_ranges", *about, len(debug_ranges))
            for (fs, fe), _ in my_funcs:
                debug_ranges.extend(struct.pack("<HH", fs - lo, fe - lo))
            debug_ranges.extend(b"\0\0\0\0")
        else:
            cu.die("cu", *about, hi)
        named, callees = set(), set()    # この単位の関数の名前と、この単位で展開した関数の名前
        for (fs, fe), key in my_funcs:
            scope, owner, name = split_name(key)
            fdef = dbg.functions.get(key)
            module = fdef["module"] if fdef else owner
            rtype = ",".join(fdef["type"].split(",")[1:]) if fdef else ""
            info = functions.get((module, name))
            long_long = bool(info) and "longlong" in info.returns and "*" not in info.returns
            # ローカル変数（型の DIE は関数の DIE より前に作る）
            places = [sym for sym in dbg.symbols
                      if sym["scope"] == "L" and sym["owner"] in ("%s.%s" % (module, name), name)]
            # SDCC が作った変数（レジスタの値を退避する場所など）は、デバッガに見せない
            symbols = [sym for sym in places if not re.match(r"sloc\d+$|__\d+$", sym["name"])]
            types = [cu.type_ref(sym["type"], sym["size"]) for sym in symbols]
            frame = bytes([DW_OP_breg0 + REG_IX, 0])
            # 戻り値の型は書かない。書くと、GDB はステップアウトのときに戻り値を求めるが、GDB が知っている渡し方は
            # __sdcccall(0) のものなので、SDCC の既定の渡し方では誤った値になり、long long では GDB が異常終了する。
            named.add(name)
            declared = info.codes[0].line % FILE_LINES if info else 0     # 0 は、分からないとき
            declared = first_lines(info.codes[0].path).get(declared, declared) if info else 0
            cu.die("func", name, fs, fe, scope == "G", frame, declared)
            # 4 バイトより大きい戻り値は、呼び出し元が場所を用意し、そのアドレスを渡す
            variables = LocalVariables(info, places, unwind, fs, fe, long_long or rtype.startswith("ST"))

            def write_variables(block):
                """ブロック（None は関数の直下）の変数と、その中のブロックを書く"""
                for sym, ref in zip(symbols, types):
                    if (sym["block"] if sym["block"] in blocks else None) != block:
                        continue
                    addr = dbg.labels.get(sym["key"])
                    if addr is not None:
                        fixed = bytes([DW_OP_addr]) + struct.pack("<H", addr)
                        locations = [(b, e, fixed) for b, e in variables.fixed(sym)]
                    else:
                        locations = variables.find(sym)
                    if addr is not None and [loc[:2] for loc in locations] == [(fs, fe)]:
                        cu.die("var", sym["name"], ref, 0, fixed)
                    else:
                        # 場所がないときも、空の一覧を書く。場所の情報を書かないと、GDB は変数の一覧に出さず、
                        # 外側のブロックに同じ名前の変数があると、その値だけを表示する
                        cu.die("var_list", sym["name"], ref, len(debug_loc))
                        debug_loc.extend(build_location_list(locations, lo))
                for inner, ranges in blocks.items():
                    if inner is not None and ranges and parent_of(inner) == block:
                        callee = info.callee(inner, inner_blocks[inner])
                        if callee:
                            source, line = info.bodies[inner]
                            number = files.get(source) if source != info.codes[0].path else None
                            callees.add(callee)
                            cu.die("inlined", callee, len(debug_ranges), sorted(paths).index(number) + 2 if number else 1, line)
                        else:
                            cu.die("block", len(debug_ranges))
                        for b, e in ranges:
                            debug_ranges.extend(struct.pack("<HH", b - lo, e - lo))
                        debug_ranges.extend(b"\0\0\0\0")
                        if inner not in declared:    # GDB は、中に何もないブロックを捨てる
                            cu.die("label", "expanded_%d" % inner, ranges[0][0])
                        write_variables(inner)
                        cu.end_children()

            # 関数の中のブロックで宣言した変数。別のブロックの同じ名前の変数と区別できるように、範囲を付ける
            blocks, inner_blocks = {None: [(fs, fe)]}, {}
            declared = {sym["block"]: sym["level"] for sym in symbols if sym["block"]}
            for block in sorted(b for b in declared if info and declared[b] > (1, 0)):
                blocks[block] = []
                # 使わない変数だけのブロックは、中間コードに番号が出てこないことがあるので、中のブロックでも調べる
                if any(block == c.block or block in c.mentions
                       or c.block > block and block in _outer_blocks(info.outers, c.block) for c in info.raw):
                    inner_blocks[block] = info.inside(block, declared)
                    blocks[block] = [(fs + b, fs + e)
                                     for b, e in info.scope(block, inner_blocks[block], declared, fe - fs)]

            # 展開した関数の中。GDB は、同じブロックの中の同じ行には、最初の 1 か所にしかブレークポイントを置かない
            # 展開した関数の return の値の写しは、呼び出した側のブロックにあるので除く
            for block in sorted(({c.block for c in info.raw if info.expanded(c) and info.expansion(c.block) is not None
                                  and not (c.label or "").startswith("preHeaderLbl")}
                                 | set(info.bodies)) - set(blocks)) if info else ():
                inner_blocks[block] = info.inside(block, declared) if block in info.sites else {block}
                blocks[block] = [(fs + b, fs + e)
                                 for b, e in info.scope(block, inner_blocks[block], {block: (2, 0)}, fe - fs)]
            for block in set(info.sites) & set(blocks) if info else ():
                around = info.around(block)
                blocks[block] = [(fs + info.entries[b - fs][0] if info.entries.get(b - fs, (0, None))[1] in around else b, e)
                                 for b, e in blocks[block]]
                if any(info.outers.get(inner) == block for inner in info.bodies):     # 引数を計算するブロック
                    del blocks[block], inner_blocks[block]

            def parent_of(block):
                """外側のブロック。None は関数の直下"""
                return max((o for o in inner_blocks if o != block and block in inner_blocks[o]), default=None)
            write_variables(None)
            cu.end_children()
        for callee in sorted(callees - named):
            cu.die("inline", callee, 1)    # DW_INL_inlined
        # 大域変数・static 変数（定義したモジュールのファイルの単位に入れる）
        for sym in dbg.symbols:
            addr = dbg.labels.get(sym["key"])
            if sym["scope"] not in ("G", "F") or addr is None or sym["key"] in placed:
                continue
            module = sym["module"] if sym["scope"] == "G" else sym["owner"]
            if module_file.get(module, fname) != fname or sym["name"].startswith("__"):
                continue
            placed.add(sym["key"])
            what = sym["name"], cu.type_ref(sym["type"], sym["size"]), sym["scope"] == "G"
            if sym["space"] == "I":     # I/O ポート（__sfr）。GDB から読めるのはメモリーだけ
                # 外部の名前（最後が True）で場所がないと、GDB は、<optimized out> の代わりに、エラーを表示する
                cu.die("var_nowhere", *what[:2], False)
            else:
                cu.die("var", *what, bytes([DW_OP_addr]) + struct.pack("<H", addr))
        for name, typ in TYPE_NAMES.items():
            cu.die("typedef", name, cu.type_ref(*typ))
        # ソースファイルごとの、命令の番地。命令の間にある const の変数は入れない。これがないと、GDB は、const の変数を
        # 指すポインターを表示するたびに、変数の番地を命令とみなして警告（Internal error）を出す
        body = struct.pack("<HIBB", 2, len(debug_info), 2, 0) + b"".join(
            struct.pack("<HH", fs, fe - fs) for (fs, fe), _ in my_funcs or [((lo, hi), None)]) + bytes(4)
        debug_aranges += struct.pack("<I", len(body)) + body
        debug_info += cu.finish()

    # シンボル表のローカルのシンボル：ソースファイルと、そのファイルの static 変数。
    # IDE のデバッグ画面の「変数」の Static は、ここから作られる。
    statics = {}
    for sym in dbg.symbols:
        addr = dbg.labels.get(sym["key"])
        if sym["scope"] == "F" and addr is not None and sym["owner"] in module_file and sym["space"] != "I":
            statics.setdefault(module_file[sym["owner"]], {})[sym["name"]] = (
                sym["name"], addr, sym["size"], "object", base <= addr < code_end)
    # GDB は、ブレークポイントの命令（RST 08h）の飛び先をこの名前で探し、なければ、デバッグを始めるたびに警告を表示する
    local_symbols = [("_break_handler", 0x0008, 0, "none", False)]
    # 関数の中の static 変数（関数::変数。GDB の式と同じ書き方）。ファイルの前に置くと、IDE の一覧には出ない
    for sym in dbg.symbols:
        addr = dbg.labels.get(sym["key"])
        if sym["scope"] == "L" and addr is not None and sym["space"] != "I":
            local_symbols.append((sym["owner"].split(".")[-1] + "::" + sym["name"], addr, sym["size"], "object",
                                  base <= addr < code_end))
    for fname in sorted(statics):
        local_symbols.append((finder.find(fname), 0, 0, "file", False))
        local_symbols += [v for _, v in sorted(statics[fname].items())]

    # シンボル表：関数、.cdb の変数、.noi の残り
    symbols, seen = [], {sym["name"] for sym in dbg.symbols if sym["space"] == "I"}     # I/O ポートは書かない
    for key, (fs, fe) in sorted(funcs.items(), key=lambda x: x[1]):
        name = split_name(key)[2]
        symbols.append((name, fs, fe - fs, "func", True))
        seen.add(name)
    for sym in dbg.symbols:
        addr = dbg.labels.get(sym["key"])
        if sym["scope"] == "G" and addr is not None and sym["name"] not in seen:
            symbols.append((sym["name"], addr, sym["size"], "object", base <= addr < code_end))
            seen.add(sym["name"])
    for name, v in sorted(noi.items(), key=lambda x: x[1]):
        disp = name[1:] if re.match(r"_[A-Za-z]", name) else name
        if "$" in name or disp in seen or name in seen:
            continue
        seen.add(disp)
        area = name.startswith("s__")  # リンカが作る、領域の先頭。関数ではない
        kind = "func" if disp in dbg.functions and not area else "none"
        symbols.append((disp, v, 0, kind, base <= v < code_end and not area))

    sections = []
    if debug_info:
        sections = [(".debug_abbrev", build_abbrev()), (".debug_info", bytes(debug_info)),
                    (".debug_line", bytes(debug_line)), (".debug_loc", bytes(debug_loc)),
                    (".debug_ranges", bytes(debug_ranges)), (".debug_aranges", bytes(debug_aranges))]
    with open(out, "wb") as f:
        f.write(build_elf(base, code, base, sections, local_symbols, symbols))
    return unwind


GDB_SCRIPT = """\
# MAME の gdbstub に接続するための GDB の設定（cdb2elf.py が生成）
#
# 使い方：
#   z80-unknown-elf-gdb -x {script} {elf}
#   (gdb) mame                 ← localhost:{port} の MAME に接続する
#
# MAME 0.289 以前の gdbstub は、レジスタ定義の名前が GDB の期待と違い、
# GDB がレジスタを読み違える。接続の直後にレジスタ定義を差し替える。
#
# 接続とリセットの直後は、ROM のモニタが 0000h〜7FFFh で動いている。プログラムのアドレスに置いた
# ブレークポイントで ROM のコードが止まらないよう、CP/M の CCP（D000h）に来るまで実行してから
# 制御を返す。
#
# 切断するとき（IDE の「停止」を含む）は、MAME を終了させる。

# 接続した後、応答を待つ秒数。「デバッグの開始」では、MAME の起動を待たずに接続するため
# （tools/mame-gdbserver.py。MAME の起動は、初回などに 10 秒を超えることがある）。
set remotetimeout 120
# 接続できないときに、再試行しない。「デバッグの開始」の途中で停止したときに、GDB が残って
# 再試行を続けると、次のデバッグにつながってしまう。
set tcp auto-retry off
{cd}
define z80core-fix-registers
  set tdesc filename {tdesc}
  maintenance flush register-cache
  set remote fetch-register-packet off
end

define z80core-wait-cpm
  tbreak *0xD000
  continue
end

# 「デバッグの開始」で、デバッグが一時停止中に終わるとき（新しいプログラムのデバッグが始まったときと、
# MAME のウィンドウを閉じたとき）は、GDB に続行させる。GDB は止まっている間、接続先が終わっても
# 気付かず、終わったデバッグが IDE の一覧に残るため。終わることは、tools/mame-gdbserver.py が、
# 要求 qz80core.end に答えるポートの接続で知らせる。
# また、ソースのない関数への jp のアドレスなどを、tools/mame-gdbserver.py に知らせる（Relay を参照）。
# $_streq は、Python が使える GDB にだけある。Python の部分は、文字コードによらず読めるように英数字だけで書く。
if ! $_isvoid($_streq)
  python
import socket
import threading


def z80core_finish():
    thread = gdb.selected_thread()
    if thread and thread.is_stopped():
        gdb.execute("continue")


def z80core_wait_end(notice):
    try:
        if notice.recv(1):
            gdb.post_event(z80core_finish)
    except OSError:
        pass


# ソースのない関数への jp のアドレス、ソースのある範囲、関数の先頭と最初の文（tools/mame-gdbserver.py の Relay が使う）
z80core_code = [("tails", "{tails}".split()), ("sources", "{sources}".split()), ("bodies", "{bodies}".split())]


def z80core_send_code():
    try:
        connection = gdb.selected_inferior().connection
        for name, items in z80core_code:
            for i in range(0, len(items), 50):
                connection.send_packet("qz80core." + name + ":" + ",".join(items[i:i + 50]))
    except gdb.error:
        pass


def z80core_watch_end():
    try:
        port = gdb.selected_inferior().connection.send_packet("qz80core.end")
        if not port:
            return
        notice = socket.create_connection(("127.0.0.1", int(port)))
    except (gdb.error, OSError):
        return
    getattr(gdb, "Thread", threading.Thread)(target=z80core_wait_end, args=(notice,), daemon=True).start()
  end
end

# 条件付きの命令 1 つにまとめられた文（ループの後の、関数の呼び出しなど）のブレークポイントは、その文に進むときだけ止まる
# ようにする。そうしないと、条件を調べるたびに止まる。表は、命令のアドレス → (文の行, フラグ, 進むときのフラグの値)。
if ! $_isvoid($_streq)
  python
z80core_partial = {partial}


def z80core_breakpoint_created(breakpoint):
    if breakpoint.type != gdb.BP_BREAKPOINT or breakpoint.pending or not hasattr(breakpoint, "locations"):
        return
    conditions, charset = [], gdb.parameter("host-charset")
    if not any(location.address in z80core_partial for location in breakpoint.locations):
        return
    # location.source は、ファイルの名前と行番号の組。名前に、GDB の文字コードで読めない文字があると失敗するので、
    # 使わない名前は、どのバイトも読める文字コードで読む
    gdb.execute("set host-charset ISO-8859-1", to_string=True)
    try:
        for location in breakpoint.locations:
            lines, flag, value = z80core_partial.get(location.address, ((), 0, 0))
            if location.source and location.source[1] in lines:
                conditions.append("($pc != %d || ($af & %d) == %d)" % (location.address, flag, value))
    finally:
        gdb.execute("set host-charset " + charset, to_string=True)
    if conditions:
        if breakpoint.condition:
            conditions.append("(" + breakpoint.condition + ")")
        breakpoint.condition = " && ".join(conditions)


gdb.events.breakpoint_created.connect(z80core_breakpoint_created)
  end
end

define z80core-connected
  if ! $_isvoid($_streq)
    python z80core_send_code()
    python z80core_watch_end()
  end
end

# 呼び出し元の求め方。GDB の推測は、配列などのある関数を読み違えるため、cdb2elf.py が機械語から求めた表を使う
# （表の意味は、cdb2elf.py の Unwind._rows を参照）。Python のない GDB では、GDB の推測のままになる。
if ! $_isvoid($_streq)
  python
import bisect
import gdb.unwinder

z80core_rows = {rows}


class Z80coreFrameId:
    def __init__(self, sp, pc):
        self.sp = sp
        self.pc = pc


class Z80coreUnwinder(gdb.unwinder.Unwinder):
    def __init__(self):
        super().__init__("z80core")
        self.starts = [row[0] for row in z80core_rows]

    def find(self, pc):
        index = bisect.bisect_right(self.starts, pc) - 1
        return z80core_rows[index] if index >= 0 and pc < z80core_rows[index][1] else None

    def __call__(self, frame):
        def register(name):
            return int(frame.read_register(name)) & 0xFFFF

        def load(cfa, place):
            if isinstance(place, str):
                return register(place)
            return int.from_bytes(gdb.selected_inferior().read_memory((cfa + place) & 0xFFFF, 2), "little")

        def value(name, number):
            return gdb.Value(number & 0xFFFF).cast(frame.read_register(name).type)

        row = self.find(register("pc"))
        if row is None:
            return None
        _, _, function, base, distance, pc_place, ix_place, removed = row
        cfa = register(base) + distance
        pc = load(cfa, pc_place)
        info = frame.create_unwind_info(Z80coreFrameId(value("sp", cfa), value("pc", function)))
        info.add_saved_register("pc", value("pc", pc))
        info.add_saved_register("sp", value("sp", cfa + removed))
        info.add_saved_register("ix", value("ix", load(cfa, ix_place or "ix")))
        return info


gdb.unwinder.register_unwinder(None, Z80coreUnwinder(), replace=True)
  end
end

define target hookpost-remote
  z80core-fix-registers
  z80core-connected
  z80core-wait-cpm
end

define target hookpost-extended-remote
  z80core-fix-registers
  z80core-connected
  z80core-wait-cpm
end

# IDE の「再起動」と「Reset device」。この後に IDE が続行し、CP/M が起動したらブレークポイントを
# 有効に戻して、そのまま続行する
define z80core-restart
  monitor softreset
  disable breakpoints
  tbreak *0xD000
  commands
    enable breakpoints
    continue
  end
end

define hook-disconnect
  kill
end

# tools/mame-gdbserver.py を間に入れて接続する（理由は Relay を参照）
define mame
  target extended-remote | {relay}
end
document mame
Connect to the MAME gdbstub (localhost:{port}).
end
"""


# Windows だけで .gdb に入れる設定
GDB_CD = """
# GDB のカレントフォルダを移す（IDE はスケッチのフォルダにする）。Windows の GDB は、文字コードが UTF-8 で
# ないとき（自分で用意した GDB など）、名前に英語以外の文字があるフォルダのソースを、.elf にある UTF-8 の
# パスでは開けず、カレントフォルダから探す。見つけると、パスを Windows の文字コードで IDE に返すため、
# IDE がソースを表示できない。
cd /
"""


def gdb_encoding(gdb):
    """GDB がファイル名を読む文字コードを返す（None は OS の文字コード）。

    Windows の GDB は、マニフェストの activeCodePage で変わる（Core の GDB は fetch-tools.ps1 が UTF-8 にする）。"""
    if os.name == "nt" and gdb:
        try:
            with open(shutil.which(gdb) or gdb, "rb") as f:
                if b">UTF-8</activeCodePage>" in f.read():
                    return "utf-8"
        except OSError:
            pass
    return None


def write_gdb_script(path, elf, tdesc, port, gdb, python, unwind):
    server = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mame-gdbserver.py")
    command = [python or sys.executable, server, "--relay", str(port)]
    if os.name == "nt":
        relay = " ".join('"%s"' % arg.replace("\\", "/") for arg in command)
    else:
        # Core の GDB は、GDB と一緒に入れた Python とライブラリを使うように、環境変数を設定してある（fetch-tools.sh）。
        # 別の版の Python は、これを引き継ぐと起動できない
        relay = "unset PYTHONHOME LD_LIBRARY_PATH; exec " + " ".join(shlex.quote(arg) for arg in command)
    rows = "".join("    (0x%04x, 0x%04x, 0x%04x, %r, %r, %r, %r, %r),\n" % row for row in unwind.rows)
    partial = "".join("    0x%04x: (%r, 0x%02x, 0x%02x),\n" % ((addr, sorted(lines)) + unwind.condition(addr))
                      for addr, lines in sorted(unwind.partial.items()))
    # その文字コードで書けない文字（説明の日本語など）は ? にする
    with open(path, "w", newline="\n", encoding=gdb_encoding(gdb), errors="replace") as f:
        f.write(GDB_SCRIPT.format(script=os.path.basename(path), elf=os.path.basename(elf),
                                  tdesc=os.path.abspath(tdesc).replace("\\", "/"), port=port, relay=relay,
                                  cd=GDB_CD if os.name == "nt" else "",
                                  rows="[\n%s]" % rows, partial="{\n%s}" % partial, tails=" ".join("%x" % a for a in unwind.tails()),
                                  sources=" ".join("%x-%x" % r for r in unwind.sources()),
                                  bodies=" ".join("%x-%x" % r for r in sorted(unwind.bodies.items()))))


def main(argv):
    pos = []
    opts = {"src": [], "adb-dir": [], "cdb": None, "noi": None, "gdb-script": None, "tdesc": None,
            "port": "23946", "includes-cache": None, "gdb": None, "python": None}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a.startswith("--") and a[2:] in opts:
            if i + 1 >= len(argv):
                die("missing value for %s" % a)
            if isinstance(opts[a[2:]], list):
                opts[a[2:]].append(argv[i + 1])
            else:
                opts[a[2:]] = argv[i + 1]
            i += 2
        elif a.startswith("--"):
            die("unknown option: %s" % a)
        else:
            pos.append(a)
            i += 1
    if len(pos) != 2:
        die("usage: cdb2elf.py <input .ihx> <output .elf> [options...]")
    ihx, out = pos
    stem = os.path.splitext(ihx)[0]
    dirs, files = list(opts["src"]), []
    if opts["includes-cache"]:
        more_dirs, files = read_includes_cache(opts["includes-cache"])
        dirs += more_dirs
    adbs = find_files(opts["adb-dir"], ".adb")
    unwind = convert(ihx, out, opts["cdb"] or stem + ".cdb", adbs, opts["noi"] or stem + ".noi",
                     SourceFinder(dirs, files))
    if opts["gdb-script"]:
        if not opts["tdesc"]:
            die("--gdb-script requires --tdesc")
        write_gdb_script(opts["gdb-script"], out, opts["tdesc"], int(opts["port"]), opts["gdb"],
                         opts["python"], unwind)


if __name__ == "__main__":
    main(sys.argv[1:])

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
LAST_INSN_LEN = {0xC9: 1, 0xC3: 3, 0x18: 2, 0xE9: 1}


def die(msg):
    sys.stderr.write("cdb2elf: %s\n" % msg)
    sys.exit(1)


# ---------------------------------------------------------------------------
# 入力ファイルの読み込み

def read_ihx(path):
    mem = {}
    upper = 0
    if not os.path.isfile(path):
        die("ファイルがありません: %s" % path)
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
        die("コードがありません: %s" % path)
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
        self.blocks = []       # (アドレス, ブロックの番号, 深さ)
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
            if len(p) == 5 and p[4].isdigit() and read_level(p[3]) > (0, 0):
                self.blocks.append((addr, int(p[4]), read_level(p[3])))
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
DW_TAG_subprogram, DW_TAG_variable, DW_TAG_lexical_block = 0x2E, 0x34, 0x0B
DW_AT_location, DW_AT_name, DW_AT_byte_size, DW_AT_stmt_list = 0x02, 0x03, 0x0B, 0x10
DW_AT_low_pc, DW_AT_high_pc, DW_AT_language, DW_AT_comp_dir = 0x11, 0x12, 0x13, 0x1B
DW_AT_producer, DW_AT_upper_bound = 0x25, 0x2F
DW_AT_data_member_location, DW_AT_encoding = 0x38, 0x3E
DW_AT_bit_size, DW_AT_data_bit_offset = 0x0D, 0x6B
DW_AT_external, DW_AT_frame_base, DW_AT_type, DW_AT_ranges = 0x3F, 0x40, 0x49, 0x55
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
    "base": (DW_TAG_base_type, False,
             [(DW_AT_name, DW_FORM_string), (DW_AT_encoding, DW_FORM_data1), (DW_AT_byte_size, DW_FORM_data1)]),
    "ptr": (DW_TAG_pointer_type, False, [(DW_AT_byte_size, DW_FORM_data1), (DW_AT_type, DW_FORM_ref4)]),
    "function": (DW_TAG_subroutine_type, False, [(DW_AT_type, DW_FORM_ref4)]),
    "voidfunction": (DW_TAG_subroutine_type, False, []),
    "voidptr": (DW_TAG_pointer_type, False, [(DW_AT_byte_size, DW_FORM_data1)]),
    "array": (DW_TAG_array_type, True, [(DW_AT_type, DW_FORM_ref4)]),
    "subrange": (DW_TAG_subrange_type, False, [(DW_AT_upper_bound, DW_FORM_data2)]),
    "struct": (DW_TAG_structure_type, True, [(DW_AT_name, DW_FORM_string), (DW_AT_byte_size, DW_FORM_data2)]),
    "member": (DW_TAG_member, False,
               [(DW_AT_name, DW_FORM_string), (DW_AT_type, DW_FORM_ref4),
                (DW_AT_data_member_location, DW_FORM_block1)]),
    "bitfield": (DW_TAG_member, False,
                 [(DW_AT_name, DW_FORM_string), (DW_AT_type, DW_FORM_ref4),
                  (DW_AT_bit_size, DW_FORM_data1), (DW_AT_data_bit_offset, DW_FORM_data4)]),
    "func": (DW_TAG_subprogram, True,
             [(DW_AT_name, DW_FORM_string), (DW_AT_low_pc, DW_FORM_addr), (DW_AT_high_pc, DW_FORM_addr),
              (DW_AT_external, DW_FORM_flag), (DW_AT_frame_base, DW_FORM_block1)]),
    "block": (DW_TAG_lexical_block, True, [(DW_AT_ranges, DW_FORM_data4)]),
    "var": (DW_TAG_variable, False,
            [(DW_AT_name, DW_FORM_string), (DW_AT_type, DW_FORM_ref4), (DW_AT_external, DW_FORM_flag),
             (DW_AT_location, DW_FORM_block1)]),
    "var_list": (DW_TAG_variable, False,  # 位置が命令によって変わる変数（.debug_loc）
                 [(DW_AT_name, DW_FORM_string), (DW_AT_type, DW_FORM_ref4), (DW_AT_location, DW_FORM_data4)]),
}
ABBREV_CODE = {k: i + 1 for i, k in enumerate(ABBREVS)}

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
            self.die("subrange", max(count - 1, 0))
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
                m = re.match(r"SB(\d+)\$(\d+):([SU])$", ftype)  # ビットフィールド：SB<先頭のビット>$<ビット数>
                if m:
                    self.die("bitfield", fname, 0, int(m.group(2)), offset * 8 + int(m.group(1)))
                    self._later("SI:" + m.group(3), 2)
                else:
                    self.die("member", fname, 0, bytes([DW_OP_plus_uconst]) + uleb(offset))
                    self._later(ftype, fsize)
            self.end_children()
            return ref
        base, _, sign = head.partition(":")
        unsigned = sign == "U"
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


def build_line_program(sequences, path):
    """sequences：[(終わりのアドレス, [(アドレス, 行, そこで止まるか)...])...]"""
    line_base, line_range, opcode_base = -5, 14, 10
    std_lens = bytes([0, 1, 1, 1, 1, 0, 0, 0, 1])
    d, b = os.path.split(path)
    inc = (cstr(d) if d else b"") + b"\0"
    ftab = cstr(b) + uleb(1 if d else 0) + uleb(0) + uleb(0) + b"\0"
    hdr = struct.pack("<BBbBB", 1, 1, line_base, line_range, opcode_base) + std_lens + inc + ftab
    prog = bytearray()
    for end, rows in sequences:
        addr, line, stops = rows[0][0], 1, True
        prog += b"\x00" + uleb(3) + b"\x02" + struct.pack("<H", addr)
        for a, ln, stop in rows:
            if a != addr:
                prog += b"\x02" + uleb(a - addr)
                addr = a
            if ln != line:
                prog += b"\x03" + sleb(ln - line)
                line = ln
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
    # ローカルのシンボルは、グローバルのものより前に置く（ELF の決まり）
    for binding, group in ((0, local_symbols), (1, symbols)):  # STB_LOCAL、STB_GLOBAL
        for name, value, size, kind, in_text in group:
            info = (binding << 4) | {"object": 1, "func": 2, "file": 4}.get(kind, 0)
            symtab += struct.pack("<IIIBBH", len(strtab), value & 0xFFFF, size, info, 0,
                                  1 if in_text else 0xFFF1)
            strtab += cstr(name)
    # (名前, 種類, フラグ, アドレス, 内容, link, info, align, entsize)
    secs = [(".text", 1, 6, base, code, 0, 0, 1, 0)]
    secs += [(name, 1, 0, 0, content, 0, 0, 1, 0) for name, content in debug_sections]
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
        out += struct.pack("<IIIIIIIIII", names[i], typ, flags, addr, offsets[i], len(content),
                           link, info, align, entsize)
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

    def _find_entries(self):
        """名前のない関数（標準ライブラリの中のものなど）を、呼び出しをたどって探す"""
        seen, todo = set(), list(self.entries)
        while todo:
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
            if insn[0] == 0xE9:  # switch。すぐ後ろに並ぶ jp・jr のどれかへ飛ぶ
                after = addr + 1
                while after - self.base < len(self.code) and self.code[after - self.base] in (0xC3, 0x18):
                    todo.append(after)
                    after += len(self.insn(after))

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
                if state.regs["hl"] != RETURN:  # switch。すぐ後ろに並ぶ jp・jr のどれかへ飛ぶ
                    while after - self.base < len(self.code) and self.code[after - self.base] in (0xC3, 0x18):
                        todo.append((after, state.copy()))
                        after += insn_length(self.code, after - self.base)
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
        return out

    def changed(self, addr):
        """addr の命令が値を変えるレジスタの集合。1 バイトごとの名前で返す（関数の呼び出しでは空）"""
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

    def tails(self):
        """ソースのある関数の最後の、ソースのない関数（標準ライブラリの掛け算など）への jp のアドレス"""
        def source(addr):
            return any(start <= addr < end for start, end in self.ranges)
        out = []
        for addr in sorted(self.states):
            insn = self.insn(addr)
            if insn[0] == 0xC3 and self.depth(addr) == 2 and source(addr) and not source(insn[1] | insn[2] << 8):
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

# 一時変数：番号、{ sir@ 元の変数の、SDCC が付けた名前}、[場所]
TEMP = r"iTemp\d+ \[k(\d+) lr\d+:\d+ so:-?\d+\]\{[^}]*\}\{([^}]*)\}(?:\{ sir@ (\w*)\})?(?:\[([^\]]*)\])?"


def temp_size(typ):
    """中間コードの型（unsigned-int fixed など）→ バイト数。ポインタや構造体などは None"""
    m = re.match(r"(?:volatile-|const-|unsigned-|signed-|register-)*(_BitInt\((\d+)\)|_Bool|char|int|long-int|long-long-int|float)(?: \w+)*$",
                 typ.strip())
    if not m:
        return None
    return -(-int(m.group(2)) // 8) if m.group(2) else {
        "_Bool": 1, "char": 1, "int": 2, "long-int": 4, "float": 4, "long-long-int": 8}[m.group(1)]


class ICode:
    """中間コード 1 つ"""

    def __init__(self, line):
        m = re.match(r".*?\(l(\d+):s(\d+):k(\d+):[^)]*:b(\d+)\)\s+(.*)", line, re.S)
        self.line, self.order, self.key, self.block = (int(n) for n in m.groups()[:4])
        text = m.group(5)
        m = re.match(r"proc _(\w+) \[[^\]]*\]\{[^}]*\}\{(?:(.*?) function )?", text)
        self.function = m and m.group(1)
        self.returns = m and m.group(2) or ""  # 関数の戻り値の型
        self.receives = " = recv " in text      # 引数を受け取る
        self.sends = bool(re.match(r"send |push ", text))  # 引数を渡す
        self.calls = bool(re.search(r"(?:^| = )call ", text))
        self.temps = [(int(k), rname, (place or "").split(), temp_size(typ))
                      for k, typ, rname, place in re.findall(TEMP, text)]
        self.result = self.temps[0][0] if re.match(TEMP + " :?= ", text) else None  # 値が決まる一時変数
        self.uses = [t[0] for t in self.temps[self.result is not None:]]
        self.copies = self.result is not None and len(self.uses) == 1 and " := " in text  # 一時変数の代入だけ
        # 値のビットが変わらない型の変換（int と unsigned int など）
        kinds = [re.search(r"float|_BitInt|_Bool|bool", typ) for _, typ, _, _ in re.findall(TEMP, text)]
        self.casts = self.result is not None and len(self.uses) == 1 and bool(re.search(r" = \([^)]*\)iTemp", text)) \
            and self.temps[0][3] == self.temps[1][3] and not any(kinds)
        m = self.result is not None and re.search(r" := ([-+.\w]+) \{[^}]*\}\s*$", text)
        self.constant = m.group(1) if m else None  # 代入する定数
        m = self.result is not None and re.search(r" ([|&]) (0x[0-9a-f]+) \{[^}]*\}\s*$", text)
        self.masks = m and (m.group(1), int(m.group(2), 16))  # 定数との | か &
        m = self.result is not None and re.search(r" := (?!iTemp)(\w+) \[k\d+ lr[^]]*\]\{[^}]*\}\{[^}]*\}(?:\[[^]]*\])?\s*$", text)
        self.loads = m.group(1) if m else None     # メモリーに置く変数の値を、一時変数に入れる
        m = re.match(r"(?!iTemp)(\w+) \[k\d+ lr\d+:\d+ so:[^]]*\]\{[^}]*\}\{[^}]*\}(?:\[[^]]*\])? :?= ", text)
        self.stores = m and m.group(1)         # メモリーに置く変数への代入
        self.memory = set(re.findall(r"\b(_\w+) \[k\d+ lr0:0 ", text))  # 名前が出てくる、メモリーに置く変数
        self.mentions = re.findall(r"\b_\w+_\d+_\d+\b", text)  # 名前が出てくる変数
        self.assigns = " := " in text          # 計算のない代入
        self.computes = self.result is not None and not re.search(r" := | = (?:\(|recv |call )", text)  # 計算
        self.updates = bool(m) and m.group(1) in re.findall(r"(\w+) \[k\d+ lr", text[m.end():])  # その変数の値を使う計算
        m = re.match(r"(\w+)\(\$(\d+)\) :", text)
        self.label = m and m.group(1)
        # 次に実行する中間コード：ラベルの名前と、すぐ後ろに進むかどうか
        self.number = int(m.group(2)) if m else None
        self.targets = re.findall(r"goto (\w+)", text) + re.findall(r"; (\w+)", text if text.startswith("jtab") else "")
        self.falls = not re.match(r"goto |jtab|ret\b|eproc ", text)
        self.jumps = text.startswith("goto ")
        if re.match(r"ret\b", text):
            self.targets.append("_return")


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
        self.memory = {}     # 関数の先頭からの位置 → その位置の命令が読み書きする、メモリーに置く変数の名前
        self.after = {}      # 関数の先頭からの位置 → その次の命令の位置
        self.early = {}      # 前の文の命令の間で、値を決めていることがある中間コード → (一時変数, 元の位置, 移した位置)
        self.leaves = {}     # 関数の先頭からの位置 → その位置にある、関数の外へのジャンプ命令と ret が、無条件かどうか
        self.tails = set()   # 関数の外への無条件のジャンプ命令（関数の呼び出しと ret をまとめたもの）の、関数の先頭からの位置
        self.merged = None   # merged_lines の答え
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
        last = len(self.raw)
        for i, code in enumerate(self.codes):
            if code.key in raw or code.key in converted:
                last = raw.get(code.key, converted.get(code.key))
                places[i] = last
            elif code.key not in self.syncs and places[i] is not None:
                places[i] = next((r for r in range(last + 1, places[i]) if self.raw[r].line == code.line), places[i])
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
            if code.key in self.syncs:  # その位置での、変数の値を写したもの
                return before(i) or {-2}
            if code.loads in stored and held[None][i] is not None:
                return set().union(*(origins(j, (*seen, i)) for j in held[None][i]))
            if code.copies and held.get(code.uses[0]) and held[code.uses[0]][i] is not None:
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
        self._move_marks_after_stores()
        numbers = {code.label: code.number for code in self.codes if code.label}
        first = 0                    # 分岐もラベルもない範囲の、最初の中間コード
        for i, code in enumerate(self.codes):
            if code.label:
                first = i
            elif code.targets:
                end = next((j for j in range(i + 1, len(self.codes))
                            if self.codes[j].label or self.codes[j].targets), len(self.codes))
                known = next((j for j in range(end, len(self.codes)) if self.codes[j].key in self.addresses), end)
                rest = self.codes[end:known + 1]     # 命令のないラベルには、位置がないことがある
                places = [[self.addresses[c.key] for c in codes if c.key in self.addresses]
                          for codes in (self.codes[first:i + 1], self.codes[i + 1:end], rest)]
                first = i + 1
                wanted = {numbers.get(target) for target in code.targets}
                if not code.falls or not all(places) or wanted & {numbers.get(t) for c in rest for t in c.targets}:
                    continue
                found = [offset for offset, number in self.jumps.items()
                         if number in wanted and min(places[0]) <= offset < places[2][0]]
                if found and min(found) >= places[1][0]:
                    for c in self.codes[i + 1:end]:
                        if self.addresses.get(c.key, self.after[max(found)]) <= max(found):
                            self.addresses[c.key] = self.after[max(found)]
            if code.targets and code.falls:
                self._move_marks_after_inverted_jump(i)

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

    def _move_marks_after_stores(self):
        """変数の出てこない中間コードの所にある、その変数を読み書きする命令までを、変数の出てくる前の中間コードのものにする"""
        places = [i for i, code in enumerate(self.codes) if code.key in self.addresses]
        for offset, name in sorted(self.memory.items()):
            here = next((i for i in reversed(places) if self.addresses[self.codes[i].key] <= offset), None)
            for i in range(here if here is not None else -1, -1, -1):
                code = self.codes[i]
                if name in code.memory or code.label or code.targets:
                    break
            else:
                continue
            if i != here and name in code.memory:
                for c in self.codes[i + 1:here + 1]:
                    if c.key in self.addresses:
                        first = self.early.get(c.key, (None, self.addresses[c.key]))[1]
                        self.early[c.key] = c.result, first, self.after[offset]
                        self.addresses[c.key] = self.after[offset]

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
            before = next((d for j, d in reversed(control) if j < i), -1)
            after = next((d for j, d in control if j > i), len(self.raw))
            return not before <= order[i] <= after
        labels = {code.label: i for i, code in enumerate(self.codes) if code.label}
        loops = {target for i, code in enumerate(self.codes) for target in code.targets if labels.get(target, i) < i}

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
                out.append(self.raw[order[i]])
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
                d = order[j] + step if j is not None else -1
                while 0 <= d < len(self.raw) and not branches(self.raw[d]) and self.raw[d].key not in here:
                    if self.raw[d].key not in final:   # ほかの所に移ったものは除く
                        near.append(self.raw[d])
                    d += step
            if before is not None and code.jumps:
                near = near[:1]              # 前の文の後の、ほかの所へのジャンプ
            line = code.line
            if code.calls and i and self.codes[i - 1].sends:
                # SDCC は、この呼び出しに、次の中間コードの行を付ける（SDCCBBlock.c の addiCodeToeBBlock）
                line = out[i - 1].line
            out.append(next((c for c in near if c.line == line), near[0] if near else code))
        return out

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
        for i, (code, (begin, end)) in enumerate(zip(shown, ranges)):
            through = any(self.codes[j].label in entered for j in range(i + 1, places.get(code.key, 0)))
            if begin is not None and begin < end:
                rows[begin] = code.line
                if through:
                    passing.add(begin)
            elif begin is not None and not code.label and not through and not leaves(i):
                empty.setdefault(code.line, begin)
        early = self._early_parts(shown, ranges, entered)
        passing |= early
        if min(rows, default=None) in early:   # 関数の先頭では必ず止まるので、先に終わる文の行にする
            first = min(rows)
            rows[first] = next(line for offset, line in sorted(rows.items()) if offset not in passing)
            passing.discard(first)
        end = ranges[-1][0]
        if end is not None and end < size:
            rows[end] = self.last_line(shown, ranges)
            passing.discard(end)
            if self.closing is not None and self.closing > end:
                rows[self.closing] = self.codes[-1].line
        for offset, line, others in merged:
            if others:
                rows[offset] = line
                passing.discard(offset)
                empty.update((n, offset) for n in others)
        first = self.codes[0].line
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
        again |= {begin for code, (begin, _) in zip(self.codes, ranges) if code.label in entered}
        for offset, line in sorted(rows.items()):
            stops = offset not in passing or (offset, line, False, True) in hidden
            if not out or (line, stops) != (out[-1][1], out[-1][3]) or offset in again:
                out.append((offset, line, True, stops))
        return out + hidden

    def _early_parts(self, shown, ranges, entered):
        """前の文の命令の間に入った、後の文の命令の位置（後の文の残りの命令が、前の文の命令の後にあるもの）

        SDCC は、続けて実行する文の命令を混ぜることがある。後の文では、前の文の命令が終わってから止まるようにする。"""
        order = {code.key: i for i, code in enumerate(self.raw)}
        out, part = set(), []             # part は、分岐もラベルもない範囲の [(位置, 行, ソースでの順)]
        for code, statement, (begin, end) in zip(self.codes, shown, ranges):
            if code.label in entered:
                part = []
            if begin is not None and begin < end:
                line, place = statement.line, order.get(statement.key, 0)
                # この文の前の部分と、この命令との間に、この文より前の文の命令があれば、前の部分では止まらない
                between = [i for i, (_, other, where) in enumerate(part) if other != line and where < place]
                out |= {offset for offset, other, _ in part[:between[-1]] if other == line} if between else set()
                part.append((begin, line, place))
            if code.targets or not code.falls:
                part = []
        return out

    def last_line(self, shown, ranges):
        """関数の最後の命令（レジスタを戻すところから ret まで）の行

        return や最後の文の命令がほかになければ、その文の行（最後の文の関数の呼び出しは、ret とまとめて jp になる）。
        なければ } の行。"""
        end = ranges[-1][0]
        targets = [target for code in self.codes for target in code.targets]
        before = max(((begin, code.line) for code, (begin, stop) in zip(shown, ranges[:-1])
                      if begin is not None and begin < stop), default=(None, None))[1]
        for i in range(len(self.codes) - 2, -1, -1):
            code = self.codes[i]
            if code.label:
                if end not in self.tails and targets.count(code.label) > (
                        i > 0 and code.label in self.codes[i - 1].targets):
                    break        # ほかの所からも、ここに来る
            elif ranges[i][0] != end or code.function or code.targets and code.falls or shown[i].line == before:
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
            lines = {code.line for code in rest if not code.label}
            ranges = self.ranges()
            for i, code in enumerate(self.codes):
                begin, end = ranges[i]
                if begin == end and i:  # 比較と条件付きのジャンプを、1 つ前の中間コードがまとめて出している
                    begin = ranges[i - 1][0]
                found = [n for n in self.leaves if begin <= n < end] \
                    if gone & set(code.targets) and None not in (begin, end) else ()
                if found:
                    last = max(found)
                    out.append((last, max(lines) if self.leaves[last] else code.line, lines))
        self.merged = out
        return out

    def inside(self, block, levels):
        """ブロックと、その中のブロックの番号の範囲。levels は、ブロックの番号 → 深さ（分からないブロックは、ないことがある）

        番号は、ソースで { や if、for などが出てくる順に付く。文の後の宣言からブロックの終わりまでも、深さの後ろの番号
        （read_level）が 1 つ大きいブロックになり、その中のブロックは、後ろの番号を引き継ぐ。深さが同じか浅いブロックや、
        後ろの番号が小さいブロックの前までが、その中になる。深さが分からないブロックは、ソースの順の中間コードで、番号が
        小さいブロックに戻るまでなら、その中とする。"""
        depth, part = levels[block]
        end = min((b for b, (d, p) in levels.items()
                   if b > block and (d < depth or p < part or (d, p) == (depth, part))), default=float("inf"))
        last = block - 1
        for code in self.raw:
            if code.label and code.label.startswith("preHeaderLbl"):
                continue  # SDCC がループの前に加えるラベルは、ブロックの番号が合っていない
            if code.block >= end or code.block < block <= last:
                break
            last = max(last, code.block)
        return range(block, last + 1)

    def scope(self, block, blocks, levels, size):
        """ブロックのコードの範囲：[(先頭, 末尾の次)]。コードがなければ空。blocks は inside の答え、size は関数のバイト数"""
        out = []
        for code, (begin, end) in zip(self.statements(), self.whole_ranges(size)):
            found = code.block in blocks and not code.function and not code.receives  # 関数の先頭は、ブロックの外
            if code is self.raw[-1]:  # 関数の最後の }。関数の直下の、文の後の宣言は、ここまで使える
                found, end = levels[block][0] == 1, size
            if found and begin is not None and begin < end:
                if out and out[-1][1] == begin:
                    out[-1] = out[-1][0], end
                else:
                    out.append((begin, end))
        return out


def read_functions(stem):
    """中間コードのファイル（<stem>.dumprassgn など）を読み、{(モジュール, 関数): Function} を返す。"""
    functions = {}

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
            func = next((code.function for code in codes if code.function), None)
            if func:  # なければ、static 変数の初期化のコード
                found.setdefault(func, {}).update((code.key, code) for code in codes)
        return {func: list(codes.values()) for func, codes in found.items()}

    def variable(func, rname):
        """SDCC が付けた名前 _<関数>_<変数>_<深さ>_<ブロック> を (変数, ブロック) に分ける"""
        m = re.match(r"_%s_(\w+)_\d+_(\d+)$" % func, rname)
        return (m.group(1), int(m.group(2))) if m else (rname, 0)

    raw, loops, before, after, final = (read(suffix) for suffix in (
        ".dumpraw1", ".dumploop", ".dumplospre", ".dumprange", ".dumprassgn"))
    for func, codes in final.items():
        info = functions[func] = Function()
        info.codes = codes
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
            # 代入が消えていれば、その値を計算した中間コードが、変数に直接入れているかを調べる
            name, source, seen = code.stores or info.names.get(code.result), code, set()
            while source and source.key not in kept:
                seen.add(source.key)
                before_cast = results.get(source.uses[0], ()) if len(source.uses) == 1 else ()
                source = before_cast[0] if len(before_cast) == 1 and before_cast[0].key not in seen else None
            result = source and final_codes[source.key]
            info.images[i] = source.key if source and (source is code or name and (
                name in (info.names.get(source.result), result.stores or info.names.get(result.result)))) else None
        for code in codes:
            info.returns = info.returns or code.returns
            for temp, _, places, size in code.temps:
                info.places[temp] = places
                info.sizes[temp] = size
        info.finish(before.get(func, ()), after.get(func, ()))

    module = func = names = start = None
    keys = []        # まだ命令が出てこない中間コードの番号
    closing = False  # 関数の終わりの印（XG か XF）の後、まだ命令が出てこない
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
                m = re.search(r"\t(?:ld\t(?:a, )?)\(#?(_\w+)", line)
                if m:
                    functions[func].memory[addr - start] = m.group(1)
                for key in keys:
                    functions[func].addresses.setdefault(key, addr - start)
                keys = []
                m = re.search(r"\t(?:(?:djnz|j[pr])\t(\w+, )?(?:(\d+)\$)?|ret(\t\w+)?$)", line.rstrip())
                if m and m.group(2):
                    functions[func].jumps[addr - start] = int(m.group(2)) - 100
                    if m.group(1):
                        functions[func].conditional.add(addr - start)
                elif m:
                    functions[func].leaves[addr - start] = not (m.group(1) or m.group(3))
                if re.search(r"\tjp\t_\w+$", line.rstrip()):
                    functions[func].tails.add(addr - start)
                if closing:
                    functions[func].closing, closing = addr - start, False
            closing = closing or "\tXG$" in line or "\tXF" in line
            m = re.search(r"\t\.module (\S+)|; Function (\w+)$", line)
            if m and m.group(1):
                module = m.group(1)
            elif m:
                func, start, keys, closing = m.group(2), None, [], False
                functions.setdefault(func, Function())
                names = re.compile(r"\b_%s_(\w+)_\d+_(\d+) \[k\d+ lr\d+:\d+ so:(-\d+)\]" % func)
    for info in functions.values():
        info.move_marks()
    return {(module, name): info for name, info in functions.items() if info.live is not None}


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
        self._alive = None
        self._slots = None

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
        if onstack:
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

    def _first_write(self, begin, end, places):
        """begin 〜 end で、places（レジスタか、スタックの上の場所）のどれかを変える最初の命令の、次の命令。なければ None"""
        cells = self._cells(places)
        while begin < end:
            insn = self.unwind.insn(begin)
            after = begin + len(insn)
            stored = len(insn) > 2 and insn[0] == 0xDD and (0x70 <= insn[1] <= 0x77 or insn[1] in (0x34, 0x35, 0x36, 0xCB)) \
                and insn[2] - (insn[2] & 0x80) * 2 in cells
            if stored or self._written(begin, after) & set(places):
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
        needed = set()                 # SDCC が値を残している命令
        entering, falling = {}, {}     # 命令 → 直前に（falling は、前の命令から進んだときだけ）決まる場所
        looping = {}                   # 値を決めるのと同時に分岐する命令（djnz）→ 直後に決まる場所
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
            if state is fresh and pairs:
                at, state = self._loaded(i, pairs, ranges, fresh, nowhere)
            if state is not nowhere and code.result == temp and len(self._cells(places)) and not code.receives:
                stored = self._stored(i, ranges, self._cells(places))
                at, state = (max(at, stored), state) if stored is not None else (at, nowhere)
            later = zip(self.info.codes[i + 1:], ranges[i + 1:])
            jumped = any(c.label for c, _ in itertools.takewhile(lambda x: x[1] and x[1][0] == r[1], later))
            last = r[1] - 2
            if last >= r[0] and last in self.unwind.states and self.unwind.insn(last)[0] == 0x10:
                looping[last] = state
            used, written = {p for p in places if p in BYTE_REGS}, self._written(*r)
            # 引数を渡すレジスタのまま使うとき。呼び出し元は、2 バイトまでの引数なら、使わないバイトも必ず入れる
            passed = code.receives and not used & written and used <= set("ahlde") and len(used) <= 2
            if state is fresh and not passed and not used <= self.alive(at) | written:
                state = nowhere        # 使わないバイトは、値を入れる命令が消えていることがある
            if at != r[1]:             # 値を入れる命令が後ろに移っていれば、それまでは前の値が残っている
                (falling if jumped else entering).setdefault(r[1], nowhere)
            if state is fresh and self._combined(code, *r):
                state = nowhere
            entering.pop(at, None)
            (falling if jumped else entering)[at] = state

        results = {addr: {self._cfa_offset(n) for n in self._cells(self.info.places.get(code.result, ()))}
                   for code, r in zip(self.info.codes, ranges) if r for addr in range(*r)}

        def overwritten(addr, insn):
            """addr の命令が書く、スタックの上の場所（CFA からの位置）の集合"""
            if insn[0] == 0xDD and len(insn) > 2 and (0x70 <= insn[1] < 0x78 or insn[1] in (0x34, 0x35, 0x36, 0xCB)):
                row = next((row for row in self.rows if row[0] <= addr < row[1] and row[3] == "ix"), None)
                return {insn[2] - (insn[2] & 0x80) * 2 - row[4]} if row else set()
            if 0x70 <= insn[0] < 0x76 or insn[0] in (0x02, 0x12, 0x34, 0x35, 0x36, 0x77, 0xE3, 0xFD) or insn == b"\xed\xb0":
                return results.get(addr, set())  # BC、DE、HL、IY、SP で書いている
            return set()

        def after_insn(addr, state, target):
            if addr in looping:
                return looping[addr]
            if state == nowhere:
                return state
            insn, out = self.unwind.insn(addr), []
            changed, sp = self.unwind.changed(addr), self.unwind.depth(addr)
            sp_after = self.unwind.depth(target)
            call = insn[0] == 0xCD or insn[0] & 0xC7 in (0xC4, 0xC7)
            pushes, stacks = self.unwind.stack_register(addr) or (None, None)
            lost, swap = overwritten(addr, insn), {"de": "hl", "hl": "de"} if insn[0] == 0xEB else {}
            for pair, where in zip(pairs, state):
                stacked = {n for n in where if isinstance(n, int) and sp_after is not None and n <= sp_after
                           and not lost & {-n, 1 - n}}
                keep = "reg" in where
                taken = set() if call else {
                    reg for reg in where - {"reg"} if reg in REG_NAMES and not changed & self._bytes(reg)}
                if pushes and (keep if stacks == pair else stacks in where) and sp is not None:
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
                        if addr in falling and source < addr <= source + len(self.unwind.insn(source)):
                            arrivals.append(falling[addr])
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
                spans = [(addr, addr + 1, False), (addr + 1, end, True)]
            for begin, end, called in spans:
                where = {}
                for pair, found in zip(pairs, state):
                    stacked = sorted(n for n in found if isinstance(n, int))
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
        return out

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
                moved = self._moved(*ranges[j], temp)
                if moved != ranges[j][0]:
                    return moved, fresh
                break
        written = self._written(begin, end)
        kept = {place for use in code.uses for place in self.info.places.get(use, ())} - written
        regs = {p for p in self.info.places[temp] if p in BYTE_REGS}
        if code.computes and begin == end and code.key not in self.info.early:
            return end, nowhere              # 計算する命令が、次の中間コードの命令とまとめられている
        if code.receives or regs <= written or (begin == end or written & regs) and regs - written <= kept:
            return end, fresh
        # 値を退避する push が、割り当てたレジスタの代わりに、計算した結果のレジスタを直接退避するとき
        pushed, depth = self.unwind.stack_register(end), self.unwind.depth(end)
        if len(pairs) == 1 and pushed and pushed[0] and depth is not None:
            return end + len(self.unwind.insn(end)), (frozenset((depth + 2,)),) + fresh[1:]
        return end, nowhere

    def _stored(self, i, ranges, cells):
        """i 番目の中間コードが決める値が、スタックの上の場所 cells に全部入った後の命令。入らなければ None

        値を入れる命令は、SDCC の最適化で、次の中間コードの命令の後ろに移ることがある。"""
        code, (begin, end) = self.info.codes[i], ranges[i]
        size, left = self.info.sizes.get(code.result), set(cells)
        if size and len(self.info.places[code.result]) == 1:
            left = set(sorted(cells)[:size])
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
        addr, at, straight, written = begin, end, True, not code.updates
        pending = False               # 書いた後に、A で計算が続いているか
        while addr < self.end and (addr < end or straight):
            insn = self.unwind.insn(addr)
            cell = insn[2] - (insn[2] & 0x80) * 2 if len(insn) > 2 and insn[0] == 0xDD else None
            write = cell is not None and (0x70 <= insn[1] <= 0x77 or insn[1] in (0x34, 0x35, 0x36, 0xCB))
            if addr >= end and cell in cells and (not write or cell not in left or cell in other.get(addr, ())):
                return at if written else None  # 読んでいるか、次の値を書いているので、もう入っている
            addr += len(insn)
            if write:
                if cell in left and addr > end:
                    at = addr
                written = written or cell in left
                left.discard(cell)
                pending = pending and cell not in cells
            elif addr <= end and (insn[0] in (0x02, 0x12, 0x34, 0x35, 0x36, 0xE3) or 0x70 <= insn[0] <= 0x77
                                  or insn in (b"\xed\xb0", b"\xed\xa0") or insn[0] & 0xCF == 0xC5):
                left, pending = set(), False  # BC・DE・HL・SP で書いている
            elif addr <= end and _computes(insn) and not left:
                pending = True
            if not left and addr >= end:
                return None if pending else at  # 計算の前に書いたのは、前の中間コードの値
            straight = self.unwind.successors(addr - len(insn)) == [addr] and insn[0] != 0xCD
        return at if inside and written else None

    def _combined(self, code, begin, end):
        """begin 〜 end の中間コード code の計算 | か & が、次の中間コードの同じ計算とまとめられているか

        SDCC の最後の最適化で、or a, #9 と or a, #3 が、後のほうの or a, #11 だけになる。間の値はどこにもない。"""
        places = self.info.places[code.result]
        if not code.masks or "a" not in places or end not in self.unwind.states:
            return False
        operator, mask = code.masks
        same = {"|": 0xF6, "&": 0xE6}[operator]
        if mask >> 8 * places.index("a") & 0xFF == {"|": 0, "&": 0xFF}[operator] or self.unwind.insn(end)[0] != same:
            return False
        last = None                   # A に値を入れる最後の命令
        while begin < end:
            insn = self.unwind.insn(begin)
            last = insn[0] if insn[0] == 0xCD or "a" in self.unwind.changed(begin) else last
            begin += len(insn)
        return last != same

    def _moved(self, begin, end, temp):
        """begin 〜 end の命令が、変えないはずの temp のレジスタの値を変えるとき、最後に変える命令の次を返す。

        値を入れる命令は、SDCC の最適化で、次の中間コードの命令の後ろに移ることがある。"""
        regs = {p for p in self.info.places[temp] if p in BYTE_REGS}
        pairs = {REG_NAMES[BYTE_REGS[p][0]] for p in regs}
        state, addr, moved = State(), begin, begin
        state.regs = {reg: ("value", reg) for reg in state.regs}
        while addr < end:
            insn = self.unwind.insn(addr)
            if insn[0] == 0xCD or self.unwind.successors(addr) != [addr + len(insn)]:
                return begin  # 呼び出し（前後で退避する）や分岐がある
            changed = self.unwind.changed(addr)
            addr += len(insn)
            if len(changed) == 1 and not changed & regs:
                continue  # 同じ組の、もう 1 つのレジスタだけを変える
            before = [state.regs[p] for p in pairs]
            Unwind.step(state, insn)
            if before != [state.regs[p] for p in pairs]:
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

    def _symbol(self, place):
        for block in ("%d", r"\d+"):  # レジスタで渡される引数は、.cdb のブロックが 0 になる
            for sym in self.symbols:
                name = r"(.*_%s_\d+_%s|%s)$" % (sym["name"], block.replace("%d", str(sym["block"])), sym["name"])
                if sym["onstack"] and re.match(name, place):
                    return sym
        return None

    def _positions(self, sizes):
        """退避した場所の、SDCC の位置：{名前: 位置}。読み書きする命令から求める。決められなければ None

        sizes は {名前: バイト数}。"""
        votes = {name: {} for name in sizes}
        for code, (begin, end) in zip(self.info.codes, self.info.ranges()):
            read, written, addr = set(), set(), self.start + (begin or 0)
            while begin is not None and addr < self.start + end:
                for cells, found in zip((read, written), self.unwind.cells(addr)):
                    cells |= found or set()
                addr += len(self.unwind.insn(addr))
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
    functions = {}
    for p in adb_paths:
        dbg.read(p, False)
        functions.update(read_functions(p[:-len(".adb")]))
    funcs = function_ranges(dbg, noi, base, code)
    unwind = Unwind(base, code, list(funcs.values()))

    # 中間コードがある関数の行は、命令を出した文から決める。included は、その命令で止まったときに表示しない行、
    # passing は、止まらずに通り過ぎる行
    included, passing = set(), set()
    for key, (fs, fe) in funcs.items():
        fdef = dbg.functions.get(key)
        info = functions.get((fdef["module"], split_name(key)[2])) if fdef else None
        inside = [row for row in dbg.lines if fs <= row[2] < fe]
        if not info or not inside:
            continue
        # 前の関数（__naked）の } の行が、この関数の先頭のアドレスになっていることがある
        fname = max(sorted({row[0] for row in inside}), key=[row[0] for row in inside].count)
        dbg.lines = [row for row in dbg.lines if not fs <= row[2] < fe]
        for offset, line, shown, stops in info.lines(fe - fs):
            dbg.lines.append((fname, line, fs + offset))
            if not shown:
                included.add((fs + offset, line))
            if not stops:
                passing.add((fs + offset, line))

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
            func_file[key] = max(sorted(counts), key=counts.get)
    # モジュールがどのファイルにあるか（そのモジュールの関数のファイル）
    module_file = {}
    for key, fname in func_file.items():
        f = dbg.functions.get(key)
        module = f["module"] if f else (split_name(key)[1] if key.startswith("F") else None)
        if module:
            module_file.setdefault(module, fname)

    debug_line, debug_info, debug_loc, debug_ranges = bytearray(), bytearray(), bytearray(), bytearray()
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
            sequences.append((fe, [(addr, line, (addr, line) not in passing) for addr, line in inside]))
        # 関数の外の行は入れない。SDCC は、__naked の関数の } の行に、関数の後ろのアドレス
        # （次の関数の先頭やデータ）を付ける。入れると、別の関数の行と重なる。
        if not sequences:
            continue
        path = finder.find(fname)
        stmt_off = len(debug_line)
        debug_line += build_line_program(sequences, path)

        lo = min(s[1][0][0] for s in sequences)
        hi = max(s[0] for s in sequences)
        if my_funcs:
            lo, hi = my_funcs[0][0][0], max(r[1] for r, _ in my_funcs)
        cu = CuWriter(dbg.structs, next((m for m, f in module_file.items() if f == fname), None))
        cu.die("cu", path, os.path.dirname(path), "SDCC (cdb2elf.py)", DW_LANG_C89, stmt_off, lo, hi)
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
            cu.die("func", name, fs, fe, scope == "G", frame)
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
                        cu.die("block", len(debug_ranges))
                        for b, e in ranges:
                            debug_ranges.extend(struct.pack("<HH", b - lo, e - lo))
                        debug_ranges.extend(b"\0\0\0\0")
                        write_variables(inner)
                        cu.end_children()

            # 関数の中のブロックで宣言した変数。別のブロックの同じ名前の変数と区別できるように、範囲を付ける
            blocks, inner_blocks = {None: [(fs, fe)]}, {}
            declared = {sym["block"]: sym["level"] for sym in symbols if sym["block"]}
            # 変数のないブロックの深さは、行の印にある。ブロックの先頭の宣言の初期値の印は、深さが違うことがあるので、
            # いちばん浅い深さと、いちばん大きい後ろの番号を使う
            marked = {}
            for addr, block, (depth, part) in dbg.blocks:
                if fs <= addr < fe:
                    old = marked.get(block, (depth, part))
                    marked[block] = min(old[0], depth), max(old[1], part)
            # 後ろの番号は内側のブロックに引き継がれるので、使っている変数の番号より小さくはならない
            for user, used in {(c.block, used) for c in (info.raw if info else ()) for used in c.mentions}:
                if user in marked and used in declared:
                    marked[user] = marked[user][0], max(marked[user][1], declared[used][1])
            levels = {**marked, **declared}
            for block in sorted(b for b in declared if info and levels[b] > (1, 0)):
                blocks[block] = []
                if any(block == c.block or block in c.mentions for c in info.raw):
                    inner_blocks[block] = info.inside(block, levels)
                    blocks[block] = [(fs + b, fs + e)
                                     for b, e in info.scope(block, inner_blocks[block], levels, fe - fs)]

            def parent_of(block):
                """外側のブロック。None は関数の直下"""
                return max((o for o in inner_blocks if o != block and block in inner_blocks[o]), default=None)
            write_variables(None)
            cu.end_children()
        # 大域変数・static 変数（定義したモジュールのファイルの単位に入れる）
        for sym in dbg.symbols:
            addr = dbg.labels.get(sym["key"])
            if sym["scope"] not in ("G", "F") or addr is None or sym["key"] in placed:
                continue
            module = sym["module"] if sym["scope"] == "G" else sym["owner"]
            if module_file.get(module, fname) != fname or sym["name"].startswith("__"):
                continue
            placed.add(sym["key"])
            cu.die("var", sym["name"], cu.type_ref(sym["type"], sym["size"]),
                   sym["scope"] == "G", bytes([DW_OP_addr]) + struct.pack("<H", addr))
        debug_info += cu.finish()

    # シンボル表のローカルのシンボル：ソースファイルと、そのファイルの static 変数。
    # IDE のデバッグ画面の「変数」の Static は、ここから作られる。
    statics = {}
    for sym in dbg.symbols:
        addr = dbg.labels.get(sym["key"])
        if sym["scope"] == "F" and addr is not None and sym["owner"] in module_file:
            statics.setdefault(module_file[sym["owner"]], {})[sym["name"]] = (
                sym["name"], addr, sym["size"], "object", base <= addr < code_end)
    # GDB は、ブレークポイントの命令（RST 08h）の飛び先をこの名前で探し、なければ、デバッグを始めるたびに警告を表示する
    local_symbols = [("_break_handler", 0x0008, 0, "none", False)]
    for fname in sorted(statics):
        local_symbols.append((finder.find(fname), 0, 0, "file", False))
        local_symbols += [v for _, v in sorted(statics[fname].items())]

    # シンボル表：関数、.cdb の変数、.noi の残り
    symbols, seen = [], set()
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
                    (".debug_ranges", bytes(debug_ranges))]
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
# 切断するとき（IDE の「デバッグを停止」を含む）は、MAME を終了させる。

# 接続した後、応答を待つ秒数。「デバッグを開始」では、MAME の起動を待たずに接続するため
# （tools/mame-gdbserver.py。MAME の起動は、初回などに 10 秒を超えることがある）。
set remotetimeout 120
# 接続できないときに、再試行しない。「デバッグを開始」の途中で停止したときに、GDB が残って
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

# 「デバッグを開始」で、デバッグが一時停止中に終わるとき（新しいプログラムのデバッグが始まったときと、
# MAME のウィンドウを閉じたとき）は、GDB に続行させる。GDB は止まっている間、接続先が終わっても
# 気付かず、終わったデバッグが IDE の一覧に残るため。終わることは、tools/mame-gdbserver.py が、
# 要求 qz80core.end に答えるポートの接続で知らせる。
# また、ソースのない関数への jp のアドレスを、tools/mame-gdbserver.py に知らせる（Relay を参照）。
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


# ソースのない関数への jp のアドレスと、ソースのある範囲（tools/mame-gdbserver.py の Relay が使う）
z80core_code = [("tails", "{tails}".split()), ("sources", "{sources}".split())]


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
    # その文字コードで書けない文字（説明の日本語など）は ? にする
    with open(path, "w", newline="\n", encoding=gdb_encoding(gdb), errors="replace") as f:
        f.write(GDB_SCRIPT.format(script=os.path.basename(path), elf=os.path.basename(elf),
                                  tdesc=os.path.abspath(tdesc).replace("\\", "/"), port=port, relay=relay,
                                  cd=GDB_CD if os.name == "nt" else "",
                                  rows="[\n%s]" % rows, tails=" ".join("%x" % a for a in unwind.tails()),
                                  sources=" ".join("%x-%x" % r for r in unwind.sources())))


def main(argv):
    pos = []
    opts = {"src": [], "adb-dir": [], "cdb": None, "noi": None, "gdb-script": None, "tdesc": None,
            "port": "23946", "includes-cache": None, "gdb": None, "python": None}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a.startswith("--") and a[2:] in opts:
            if i + 1 >= len(argv):
                die("%s の値がありません" % a)
            if isinstance(opts[a[2:]], list):
                opts[a[2:]].append(argv[i + 1])
            else:
                opts[a[2:]] = argv[i + 1]
            i += 2
        elif a.startswith("--"):
            die("不明なオプションです: %s" % a)
        else:
            pos.append(a)
            i += 1
    if len(pos) != 2:
        die("使い方: cdb2elf.py <入力 .ihx> <出力 .elf> [オプション...]")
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
            die("--gdb-script には --tdesc が必要です")
        write_gdb_script(opts["gdb-script"], out, opts["tdesc"], int(opts["port"]), opts["gdb"],
                         opts["python"], unwind)


if __name__ == "__main__":
    main(sys.argv[1:])

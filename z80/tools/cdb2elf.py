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
                if len(p) == 3 and p[0] == "DEF":
                    try:
                        syms[p[1]] = int(p[2], 16)
                    except ValueError:
                        pass
    return syms


def base_name(name):
    """'G$main$0$0' や 'G$pt$0_0$0' から、末尾の 2 つ（レベル・ブロック）を除く。"""
    return name.rsplit("$", 2)[0] if name.count("$") >= 3 else name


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
DW_AT_external, DW_AT_frame_base, DW_AT_type = 0x3F, 0x40, 0x49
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
    "block": (DW_TAG_lexical_block, True, [(DW_AT_low_pc, DW_FORM_addr), (DW_AT_high_pc, DW_FORM_addr)]),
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
    """sequences：[(終わりのアドレス, [(アドレス, 行)...])...]"""
    line_base, line_range, opcode_base = -5, 14, 10
    std_lens = bytes([0, 1, 1, 1, 1, 0, 0, 0, 1])
    d, b = os.path.split(path)
    inc = (cstr(d) if d else b"") + b"\0"
    ftab = cstr(b) + uleb(1 if d else 0) + uleb(0) + uleb(0) + b"\0"
    hdr = struct.pack("<BBbBB", 1, 1, line_base, line_range, opcode_base) + std_lens + inc + ftab
    prog = bytearray()
    for end, rows in sequences:
        addr, line = rows[0][0], 1
        prog += b"\x00" + uleb(3) + b"\x02" + struct.pack("<H", addr)
        for a, ln in rows:
            if a != addr:
                prog += b"\x02" + uleb(a - addr)
                addr = a
            if ln != line:
                prog += b"\x03" + sleb(ln - line)
                line = ln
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
TEMP = r"iTemp\d+ \[k(\d+) lr\d+:\d+ so:-?\d+\]\{[^}]*\}\{[^}]*\}(?:\{ sir@ (\w*)\})?(?:\[([^\]]*)\])?"


class ICode:
    """中間コード 1 つ"""

    def __init__(self, line):
        m = re.match(r".*?\(l(\d+):s(\d+):k(\d+):[^)]*:b(\d+)\)\s+(.*)", line, re.S)
        self.line, self.order, self.key, self.block = (int(n) for n in m.groups()[:4])
        text = m.group(5)
        m = re.match(r"proc _\w+ \[[^\]]*\]\{[^}]*\}\{(.*?) function ", text)
        self.returns = m.group(1) if m else ""  # 関数の戻り値の型
        self.receives = " = recv " in text      # 引数を受け取る
        self.sends = bool(re.match(r"send |push ", text))  # 引数を渡す
        self.calls = bool(re.search(r"(?:^| = )call ", text))
        self.temps = [(int(k), rname, (place or "").split()) for k, rname, place in re.findall(TEMP, text)]
        self.result = self.temps[0][0] if re.match(TEMP + " :?= ", text) else None  # 値が決まる一時変数
        self.uses = [t[0] for t in self.temps[self.result is not None:]]
        self.copies = self.result is not None and len(self.uses) == 1 and " := " in text  # 一時変数の代入だけ
        m = re.match(r"(?!iTemp)(\w+) \[k\d+ lr\d+:\d+ so:[^]]*\]\{[^}]*\}\{[^}]*\}(?:\[[^]]*\])? := ", text)
        self.stores = m and m.group(1)         # メモリーに置く変数への代入
        m = re.match(r"(\w+)\(\$\d+\) :", text)
        self.label = m and m.group(1)
        # 次に実行する中間コード：ラベルの名前と、すぐ後ろに進むかどうか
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
        self.stack = {}      # (変数の名前, ブロックの番号) → スタック上の位置
        self.defs = {}       # (変数の名前, ブロックの番号) → 最適化の前に、値を決めていた中間コードの番号の集合
        self.dropped = {}    # メモリーに置く変数の名前 → 最適化で消えた代入の、直前の中間コードの番号の集合
        self.levels = {}     # ブロックの番号 → 深さ（read_level）
        self.returns = ""    # 戻り値の型
        self.live = None     # 中間コードごとの、直前と直後に値が要る一時変数の集合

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
        labels = {}
        for i, code in enumerate(self.codes):
            if code.label:
                labels.setdefault(code.label, []).append(i)
        live = [set() for _ in range(len(self.codes) + 1)]
        ends = [set() for _ in self.codes]
        changed = True
        while changed:
            changed = False
            for i in range(len(self.codes) - 1, -1, -1):
                code = self.codes[i]
                end = set(live[i + 1]) if code.falls else set()
                for target in code.targets:
                    for j in labels.get(target, ()):
                        end |= live[j]
                begin = (end - {code.result}) | set(code.uses)
                if begin != live[i] or end != ends[i]:
                    live[i], ends[i], changed = begin, end, True
        self.live = list(zip(live, ends))

    def ranges(self):
        """中間コードごとの (先頭, 末尾の次)。命令がなければ、先頭 == 末尾の次"""
        out, after = [], None
        for code in reversed(self.codes):
            begin = self.addresses.get(code.key, after)
            out.append((begin, begin if after is None or begin is None else max(begin, after)))
            after = begin
        return out[::-1]

    def late_calls(self):
        """掛け算や float の計算などを、標準ライブラリの関数の呼び出しに変えたもの：[(行, 先頭, 末尾の次)]

        SDCC は、この呼び出しに、次の中間コードの行を付ける（SDCCBBlock.c の addiCodeToeBBlock）。そのままでは、
        x = a * b; の次の行で止めても、x の値が変わっていない。"""
        ranges = self.ranges()
        return [(code.line,) + ranges[i] for i, code in enumerate(self.codes)
                if i and code.calls and self.codes[i - 1].sends and self.codes[i - 1].line != code.line
                and ranges[i][0] is not None]

    def block_range(self, block):
        """ブロックとその中のブロックのコードの範囲"""
        inside = {block}
        for other in sorted(b for b in self.levels if b > block):
            if self.levels[other] <= self.levels.get(block, (0, 0)):
                break
            inside.add(other)
        found = [r for code, r in zip(self.codes, self.ranges()) if code.block in inside and r[0] is not None]
        return (min(b for b, _ in found), max(e for _, e in found)) if found else (0, 0)


def read_functions(stem):
    """中間コードのファイル（<stem>.dumprassgn など）を読み、{(モジュール, 関数): Function} を返す。"""
    functions = {}

    def read(suffix):
        """{関数の名前: [ICode]}（同じ中間コードが何度も出てくるので、番号ごとに 1 つにする）"""
        found, func = {}, None
        try:
            f = open(stem + suffix, encoding="utf-8", errors="replace")
        except OSError:
            return {}
        with f:
            for line in f:
                m = re.match(r".*?\(l\d+:s\d+:k(\d+):[^)]*\)\s+(?:proc _(\w+) \[)?", line)
                if m and m.group(1) == "0":
                    func = None  # 次の関数か、static 変数の初期化のコード
                elif m and m.group(2):
                    func = m.group(2)
                if m and func:
                    code = ICode(line)
                    found.setdefault(func, {})[code.key] = code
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
            for temp, rname, _ in code.temps:
                if rname:
                    info.names[temp] = variable(func, rname)
        # ブロックの最後の文の後の goto は、行がその文と同じで、ブロックが外側になる。その行で止まったときに、
        # 外側のブロックの同じ名前の変数を表示しないように、文のブロックに入れる。
        blocks = {}
        for code in raw.get(func, ()):
            if not code.jumps and not code.label:
                blocks.setdefault(code.line, set()).add(code.block)
        for code in codes:
            if code.jumps and len(blocks.get(code.line, ())) == 1:
                code.block = max(code.block, *blocks[code.line])
        # p++ のような文（計算した一時変数を p に代入する）の代入が最適化で消えると、p の値は、計算した一時変数にある。
        # 計算が別の行に移っていないものだけを、p として扱う。
        kept, lines = {code.key for code in codes}, {}
        for code in raw.get(func, ()):
            lines.setdefault(code.result, set()).add(code.line)
        for code in raw.get(func, ()):
            if code.key not in kept and code.copies and code.result in info.names and code.uses[0] not in info.names \
                    and lines.get(code.uses[0]) == {code.line}:
                info.names[code.uses[0]] = info.names[code.result]
        # 引数の数が決まっていない関数の引数は、メモリーに置いたまま、計算の間だけ一時変数に入れることがある。
        # 代入が最適化で消えると、値は一時変数だけにある。
        last = None
        for code in raw.get(func, ()):
            if code.stores and code.key not in kept:
                info.dropped.setdefault(code.stores, set()).add(last)
                if len(code.uses) == 1:
                    info.names.setdefault(code.uses[0], (code.stores, 0))
            last = code.key if code.key in kept else last
        # ループの中で値が変わる変数は、ループの前で別の一時変数に写して、ループの中ではそちらを使う。元の代入が
        # 最適化で消えていれば、同じ行にある、写す中間コードが、代わりに値を決める。
        first = {code.key for code in raw.get(func, ())}
        copied = {(info.names[code.result], code.line): code.key for code in loops.get(func, ())
                  if code.key in kept - first and code.copies and code.result in info.names
                  and info.names.get(code.uses[0]) == info.names[code.result]}
        for code in raw.get(func, ()):
            name = info.names.get(code.result)
            moved = code.key not in kept and code.copies and info.names.get(code.uses[0]) == name
            if name and not moved:
                key = code.key if code.key in kept else copied.get((name, code.line), code.key)
                info.defs.setdefault(name, set()).add(key)
        for code in codes:
            info.returns = info.returns or code.returns
            for temp, _, places in code.temps:
                info.places[temp] = places
        info.finish(before.get(func, ()), after.get(func, ()))

    module = func = names = start = None
    keys = []  # まだ命令が出てこない中間コードの番号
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
                start = addr if start is None else start
                for key in keys:
                    functions[func].addresses.setdefault(key, addr - start)
                keys = []
                m = re.search(r"\tC\$\S+\$\d+\$(\d+_\d+)\$(\d+)\t", line)
                if m:
                    functions[func].levels[int(m.group(2))] = read_level(m.group(1))
            m = re.search(r"\t\.module (\S+)|; Function (\w+)$", line)
            if m and m.group(1):
                module = m.group(1)
            elif m:
                func, start, keys = m.group(2), None, []
                functions.setdefault(func, Function())
                names = re.compile(r"\b_%s_(\w+)_\d+_(\d+) \[k\d+ lr\d+:\d+ so:(-\d+)\]" % func)
    return {(module, name): info for name, info in functions.items() if info.live is not None}


class LocalVariables:
    """関数 1 つのローカル変数の位置"""

    def __init__(self, info, symbols, unwind, start, end, big_return):
        self.info, self.symbols, self.unwind = info, symbols, unwind
        self.start, self.end, self.big_return = start, end, big_return
        self.rows = [row for row in unwind.rows if row[2] == start and row[1] <= end]
        self.addrs = [addr for addr in range(start, end) if addr in unwind.states]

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
        if not temps:
            offset = self.info.stack.get(key, sym["offset"] if sym["offset"] > 0 else None)
            return self._stack(self._cfa_offset(offset), *whole) if sym["onstack"] and offset is not None else []
        found = []
        for temp in temps:
            places = self.info.places[temp]
            if places and not {"remat", "err"} & set(places):
                found += self._track(temp, temps)
        if sym["onstack"] and sym["name"] in self.info.dropped:
            # 最初の値は、メモリーにある
            for begin, end in self._before(self.info.dropped[sym["name"]], temps):
                found = [f for f in found if f[1] <= begin or end <= f[0]]
                found += self._stack(self._cfa_offset(sym["offset"]), begin, end)
        return sorted(found)

    def _before(self, dropped, temps):
        """dropped の中間コードも、temps の値を決める中間コードも、まだ実行していない命令の範囲：[(先頭, 末尾の次)]"""
        todo = [self.start + (r[0] if code.result in temps else r[1])
                for code, r in zip(self.info.codes, self.info.ranges())
                if r[0] is not None and (code.key in dropped or code.result in temps)]
        after = set()
        while todo:
            addr = todo.pop()
            if addr not in after:
                after.add(addr)
                todo += self.unwind.successors(addr)
        out = []
        for addr in self.addrs:
            if addr not in after:
                end = addr + len(self.unwind.insn(addr))
                out.append((out.pop()[0] if out and out[-1][1] == addr else addr, end))
        return out

    def _track(self, temp, temps):
        """一時変数 temp に変数の値がある命令と、そのときの場所：[(先頭, 末尾の次, DWARF の式)]

        temps は、同じ変数の一時変数。命令を順にたどり、値を決めた後、値がどこに残っているかを調べる。
        SDCC は、関数を呼び出す間などに、レジスタの値をスタックに退避する（push）。退避した値を別のレジスタに
        取り出して、すぐに戻すこともある（スタックの、その下の値を読むため）。
        値がある場所は、レジスタの組ごとに、"reg"・退避した場所（CFA からの距離）・取り出したレジスタの組の集合で表す。"""
        places = self.info.places[temp]
        regs = {REG_NAMES[BYTE_REGS[p][0]]: set() for p in places if p in BYTE_REGS}  # レジスタの組 → 使うレジスタ
        for place in places:
            if place in BYTE_REGS:
                regs[REG_NAMES[BYTE_REGS[place][0]]].add(place)
        pairs = sorted(regs)
        nowhere, fresh = (frozenset(),) * (len(pairs) + 1), (frozenset(("reg",)),) * (len(pairs) + 1)
        ranges = [(self.start + b, self.start + e) if b is not None else None for b, e in self.info.ranges()]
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
            elif code.result in temps and others != places or code.result == temp or \
                    self._cells(others) & self._cells(places):
                state = nowhere        # 変数の値が別の場所に入ったか、この場所に別の値が入った
            else:
                continue
            at = r[1]
            if state is fresh and pairs:
                at, state = self._loaded(i, pairs, ranges, fresh, nowhere)
            later = zip(self.info.codes[i + 1:], ranges[i + 1:])
            jumped = any(c.label for c, _ in itertools.takewhile(lambda x: x[1] and x[1][0] == r[1], later))
            last = r[1] - 2
            if last >= r[0] and last in self.unwind.states and self.unwind.insn(last)[0] == 0x10:
                looping[last] = state
            entering.pop(at, None)
            (falling if jumped else entering)[at] = state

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
            for pair, where in zip(pairs, state):
                stacked = {n for n in where if isinstance(n, int) and sp_after is not None and n <= sp_after}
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

        # 値を決める文が最適化で消えていれば、もう使わない値は、変数の今の値とは限らない
        defs = {code.key for code in self.info.codes if code.result in temps}
        complete = self.info.defs.get(self.info.names[temp], set()) <= defs
        out = []
        for addr in insns:
            state = states[addr]
            if not state or state == nowhere or not complete and addr not in needed:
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
                    where[pair] = stacked[0] if stacked and (called or "reg" not in found) else "reg"
                    if where[pair] == "reg" and (called and pair != "ix" or "reg" not in found):
                        where = None  # 呼び出した関数がレジスタを変えているかもしれないか、別のレジスタに取り出した間
                        break
                if where is None:
                    continue
                for piece in self._places(places, begin, end, where):
                    if out and out[-1][1:] == (piece[0], piece[2]):
                        out[-1] = (out[-1][0],) + piece[1:]
                    else:
                        out.append(piece)
        return out

    @staticmethod
    def _bytes(pair):
        """レジスタの組 → 1 バイトごとの名前"""
        return {name for name, (regnum, _) in BYTE_REGS.items() if REG_NAMES[regnum] == pair}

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
        written, addr = set(), begin
        while addr < end:
            insn = self.unwind.insn(addr)
            written |= set("adehl") if insn[0] == 0xCD else self.unwind.changed(addr)  # 関数の戻り値
            addr += len(insn)
        kept = {place for use in code.uses for place in self.info.places.get(use, ())} - written
        regs = {p for p in self.info.places[temp] if p in BYTE_REGS}
        if code.receives or regs <= written or (begin == end or written & regs) and regs - written <= kept:
            return end, fresh
        # 値を退避する push が、割り当てたレジスタの代わりに、計算した結果のレジスタを直接退避するとき
        pushed, depth = self.unwind.stack_register(end), self.unwind.depth(end)
        if len(pairs) == 1 and pushed and pushed[0] and depth is not None:
            return end + len(self.unwind.insn(end)), (frozenset((depth + 2,)),) + fresh[1:]
        return end, nowhere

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

        where は、レジスタの組の値がある場所（"reg" か、スタックに退避した場所の、CFA からの距離）"""
        if all(p in BYTE_REGS and where[REG_NAMES[BYTE_REGS[p][0]]] == "reg" for p in places):
            return [(begin, end, register_location(places))]
        offsets = []  # バイトごとの、CFA からの位置。レジスタにあれば None
        for i, place in enumerate(places):
            if place in BYTE_REGS:
                regnum, byte = BYTE_REGS[place]
                saved = where[REG_NAMES[regnum]]
                offsets.append(None if saved == "reg" else byte - saved)
            else:
                slot = self._slot(place)
                if slot is None:
                    return []
                offsets.append(self._cfa_offset(slot["offset"]) + (i if len(places) > 1 else 0))
        if None not in offsets and (len(places) == 1 or offsets == list(range(offsets[0], offsets[0] + len(offsets)))):
            return self._stack(offsets[0], begin, end)
        return [(b, e, b"".join(
            register_location([p]) if o is None else self._row_expr(row, o) + bytes([DW_OP_piece]) + uleb(1)
            for p, o in zip(places, offsets))) for row, b, e in self._clip(begin, end)]

    def _slot(self, place):
        """退避した場所の名前（_<関数>_sloc0_1_0 など）から、.cdb の変数を求める"""
        for block in ("%d", r"\d+"):  # レジスタで渡される引数は、.cdb のブロックが 0 になる
            for sym in self.symbols:
                name = r"(.*_%s_\d+_%s|%s)$" % (sym["name"], block.replace("%d", str(sym["block"])), sym["name"])
                if sym["onstack"] and re.match(name, place):
                    return sym
        return None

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

    # 次の行に数えられている呼び出しを、元の行に入れる
    late = {}
    for key, (fs, fe) in funcs.items():
        fdef = dbg.functions.get(key)
        info = functions.get((fdef["module"], split_name(key)[2])) if fdef else None
        for line, begin, end in info.late_calls() if info else ():
            late[line, fs + begin] = fs + end
    dbg.lines = [(fname, line, late.get((line, addr), addr)) for fname, line, addr in dbg.lines]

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

    debug_line, debug_info, debug_loc = bytearray(), bytearray(), bytearray()
    placed = set()
    for fname in sorted(per_file, key=lambda f: min(per_file[f])):
        rows = sorted(per_file[fname], key=lambda r: r[0])
        my_funcs = sorted((r, k) for k, r in funcs.items() if func_file.get(k) == fname)
        # 行の並び：関数ごとに 1 つ。関数の先頭に行がなければ、関数の中の最初の行を置く。
        sequences = []
        for (fs, fe), _ in my_funcs:
            inside = [r for r in rows if fs <= r[0] < fe]
            # 同じアドレスに複数の行があると、GDB は最後の行を表示する。関数の最初の行
            # （関数名か { の行）と最後の行（}）ではない行を最後に置き、その行を表示させる。
            # （例：末尾呼び出しは、最後の文と } が同じ jp 命令になる。）
            # そういう行がなければ、最初の行を表示させる（空の関数）。
            first = min(l for _, l in inside)
            last = max(l for _, l in inside)

            def rank(line):
                if line not in (first, last):
                    return (2, line)
                return (1, 0) if line == first else (0, 0)
            inside.sort(key=lambda r: (r[0], rank(r[1])))
            if inside[0][0] != fs:
                inside.insert(0, (fs, inside[0][1]))
            sequences.append((fe, inside))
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

            def write_variables(block, start, end):
                """ブロック（None は関数の直下）の変数と、その中のブロックを書く"""
                for sym, ref in zip(symbols, types):
                    if block_of(sym) != block:
                        continue
                    addr = dbg.labels.get(sym["key"])
                    locations = [] if addr is not None else variables.find(sym)
                    if addr is not None:
                        cu.die("var", sym["name"], ref, 0, bytes([DW_OP_addr]) + struct.pack("<H", addr))
                    else:
                        # 場所がないときも、空の一覧を書く。場所の情報を書かないと、GDB は変数の一覧に出さず、
                        # 外側のブロックに同じ名前の変数があると、その値だけを表示する
                        cu.die("var_list", sym["name"], ref, len(debug_loc))
                        debug_loc.extend(build_location_list(locations, lo))
                for inner, (b, e) in sorted(blocks.items(), key=lambda x: (x[1][0], -x[1][1], x[0])):
                    if parents[inner] == block:
                        cu.die("block", max(b, start), min(e, end))
                        write_variables(inner, max(b, start), min(e, end))
                        cu.end_children()

            # 関数の中のブロックで宣言した変数。別のブロックの同じ名前の変数と区別できるように、範囲を付ける
            blocks = {}
            if info:  # 行の深さは、次の文の深さになっていることがある
                info.levels.update({sym["block"]: sym["level"] for sym in symbols if sym["block"]})
            for sym in symbols:
                if info and sym["level"] >= (2, 0):
                    b, e = info.block_range(sym["block"])
                    if b < (e or fe - fs):
                        blocks[sym["block"]] = (fs + b, fs + e if e else fe)

            def block_of(sym):
                return sym["block"] if sym["block"] in blocks else None
            parents = {}
            for inner, (b, e) in blocks.items():
                outer = [(oe - ob, o) for o, (ob, oe) in blocks.items()
                         if o < inner and ob <= b and e <= oe and info.levels.get(o, (0, 0)) < info.levels.get(inner, (0, 0))]
                parents[inner] = min(outer)[1] if outer else None
            write_variables(None, fs, fe)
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
        kind = "none" if name.startswith(("s__", "l__")) else "func" if disp in dbg.functions else "none"
        symbols.append((disp, v, 0, kind, base <= v < code_end))

    sections = []
    if debug_info:
        sections = [(".debug_abbrev", build_abbrev()), (".debug_info", bytes(debug_info)),
                    (".debug_line", bytes(debug_line)), (".debug_loc", bytes(debug_loc))]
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

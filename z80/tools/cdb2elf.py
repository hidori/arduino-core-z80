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

制限：
  - レジスタに割り当てられた変数の位置は、SDCC が .cdb に書いた割り当てをそのまま使う。
    関数の途中でそのレジスタが別の用途に使われると、正しい値を表示しない。
  - スタック上の変数は IX（フレームポインタ）からの位置として扱う。
  - 引数とローカル変数は区別しない（.cdb に区別する情報がないため）。
  - アセンブリ（crt0 など）の行情報は入れない（シンボルのみ）。

必要なもの：Python 3（標準ライブラリのみ）
"""

import json
import os
import re
import shutil
import struct
import sys

EM_Z80 = 220
EF_Z80_MACH_Z80 = 0x01

# GDB の Z80 のレジスタ番号（gdb/z80-tdep.h の enum z80_regnum）。
# GDB は Z80 の DWARF のレジスタ番号を変換しないので、DWARF でもこの番号を使う。
REG_AF, REG_BC, REG_DE, REG_HL, REG_SP, REG_PC, REG_IX, REG_IY = range(8)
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
    if parts[0].startswith("R") and len(parts) > 3 and parts[3].startswith("["):
        sym["regs"] = [r for r in parts[3].strip("[]").split(",") if r]
    sym["scope"], sym["owner"], sym["name"] = split_name(sym["key"])
    return sym


class Debug:
    """.cdb / .adb の内容"""

    def __init__(self):
        self.lines = []        # (ファイル名, 行, アドレス)
        self.insns = set()     # 命令がある (モジュール, アドレス)
        self.labels = {}       # シンボル（'G$main' など）→ アドレス
        self.func_end = {}     # 関数のシンボル → 最後の命令のアドレス
        self.functions = {}    # 関数のシンボル → F: 行
        self.symbols = []      # S: 行（関数以外）
        self.structs = {}      # 構造体名 → [(オフセット, フィールド名, 型, 大きさ)]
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
            self.insns.add((name.split("$")[1], addr))
        elif name.startswith(("XG$", "XF", "XL")):
            self.func_end[base_name(name[1:])] = addr
        else:
            self.labels.setdefault(base_name(name), addr)

    def _struct(self, line):
        m = re.match(r"T:F[^$]*\$([^\[]+)\[(.*)\]$", line)
        if not m:
            return
        fields = []
        for fm in re.finditer(r"\(\{(\d+)\}S:S\$([^(]+)\(\{(\d+)\}([^)]*)\)", m.group(2)):
            fields.append((int(fm.group(1)), fm.group(2).split("$")[0], fm.group(4), int(fm.group(3))))
        self.structs[m.group(1)] = fields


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
DW_TAG_structure_type, DW_TAG_subrange_type, DW_TAG_base_type = 0x13, 0x21, 0x24
DW_TAG_subprogram, DW_TAG_variable = 0x2E, 0x34
DW_AT_location, DW_AT_name, DW_AT_byte_size, DW_AT_stmt_list = 0x02, 0x03, 0x0B, 0x10
DW_AT_low_pc, DW_AT_high_pc, DW_AT_language, DW_AT_comp_dir = 0x11, 0x12, 0x13, 0x1B
DW_AT_producer, DW_AT_upper_bound = 0x25, 0x2F
DW_AT_data_member_location, DW_AT_encoding = 0x38, 0x3E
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
    "voidptr": (DW_TAG_pointer_type, False, [(DW_AT_byte_size, DW_FORM_data1)]),
    "array": (DW_TAG_array_type, True, [(DW_AT_type, DW_FORM_ref4)]),
    "subrange": (DW_TAG_subrange_type, False, [(DW_AT_upper_bound, DW_FORM_data2)]),
    "struct": (DW_TAG_structure_type, True, [(DW_AT_name, DW_FORM_string), (DW_AT_byte_size, DW_FORM_data2)]),
    "member": (DW_TAG_member, False,
               [(DW_AT_name, DW_FORM_string), (DW_AT_type, DW_FORM_ref4),
                (DW_AT_data_member_location, DW_FORM_block1)]),
    "func": (DW_TAG_subprogram, True,
             [(DW_AT_name, DW_FORM_string), (DW_AT_low_pc, DW_FORM_addr), (DW_AT_high_pc, DW_FORM_addr),
              (DW_AT_external, DW_FORM_flag), (DW_AT_frame_base, DW_FORM_block1)]),
    "func_t": (DW_TAG_subprogram, True,
               [(DW_AT_name, DW_FORM_string), (DW_AT_low_pc, DW_FORM_addr), (DW_AT_high_pc, DW_FORM_addr),
                (DW_AT_external, DW_FORM_flag), (DW_AT_frame_base, DW_FORM_block1),
                (DW_AT_type, DW_FORM_ref4)]),
    "var": (DW_TAG_variable, False,
            [(DW_AT_name, DW_FORM_string), (DW_AT_type, DW_FORM_ref4), (DW_AT_external, DW_FORM_flag),
             (DW_AT_location, DW_FORM_block1)]),
    "var_noloc": (DW_TAG_variable, False,
                  [(DW_AT_name, DW_FORM_string), (DW_AT_type, DW_FORM_ref4)]),
}
ABBREV_CODE = {k: i + 1 for i, k in enumerate(ABBREVS)}

# SDCC の基本型 → (名前, 符号なしの名前, エンコード, 符号なしのエンコード, 大きさ)
BASE_TYPES = {
    "SC": ("char", "unsigned char", DW_ATE_signed_char, DW_ATE_unsigned_char, 1),
    "SI": ("int", "unsigned int", DW_ATE_signed, DW_ATE_unsigned, 2),
    "SL": ("long", "unsigned long", DW_ATE_signed, DW_ATE_unsigned, 4),
    "SF": ("float", "float", DW_ATE_float, DW_ATE_float, 4),
    "SX": ("_Bool", "_Bool", DW_ATE_boolean, DW_ATE_boolean, 1),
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

    def __init__(self, structs):
        self.buf = bytearray()
        self.types = {}
        self.structs = structs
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
        if typ not in self.types:
            self.types[typ] = self._make_type(typ.split(","), size)
        return self.types[typ]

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
            self._later(rest, 0)
            self.die("subrange", max(count - 1, 0))
            self.end_children()
            return ref
        if head.startswith("D"):  # ポインタ（DF は関数そのもの。関数へのポインタも void * で表す）
            if head == "DF" or not rest or rest.startswith("SV:"):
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
                self.die("member", fname, 0, bytes([DW_OP_plus_uconst]) + uleb(offset))
                self._later(ftype, fsize)
            self.end_children()
            return ref
        base, _, sign = head.partition(":")
        unsigned = sign == "U"
        if base.startswith("SB"):  # ビットフィールド
            return self._base("unsigned int" if unsigned else "int",
                              DW_ATE_unsigned if unsigned else DW_ATE_signed, 2)
        if base == "SV":
            return self._base("void", DW_ATE_unsigned, 1)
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


def location_for(sym, addr):
    """変数の位置（DWARF の式）。分からなければ None。"""
    if addr is not None:
        return bytes([DW_OP_addr]) + struct.pack("<H", addr)
    if sym["regs"]:
        # SDCC はバイトごとのレジスタ（下位から順）を記録する。GDB の Z80 のレジスタは
        # 16 ビットの組（HL など）なので、組の下位・上位が順に並べば組全体を、下位バイトは
        # 組の先頭 1 バイトを、上位バイト（h・d・b・a など）は組の値を 8 ビット右にずらした値
        # （読み出しのみ）を使う。
        # （DW_OP_bit_piece のオフセットで上位バイトを指すと、GDB は下位バイトを読む。）
        regs = sym["regs"]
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
    if sym["onstack"]:
        return bytes([DW_OP_breg0 + REG_IX]) + sleb(sym["offset"])
    return None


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

def function_ranges(dbg, noi, base, code):
    """関数のシンボル → (先頭, 末尾の次)"""
    code_end = base + len(code)
    funcs = {}
    for key, start in dbg.labels.items():
        if key in dbg.func_end:
            last = dbg.func_end[key]
            op = code[last - base] if base <= last < code_end else 0xC9
            funcs[key] = (start, last + LAST_INSN_LEN.get(op, 1))
    # 終わりの印（XG）がない関数（__naked など）は、次の関数・シンボルか、命令のない行の手前まで
    # とする。最後の行（} の行）には命令がなく、その後ろには標準ライブラリの、名前のない部分が
    # 続くことがある。
    bounds = sorted(set([s for s, _ in funcs.values()] +
                        [v for k, v in noi.items() if "$" not in k] +
                        [a for f, _, a in dbg.lines if (f, a) not in dbg.insns] + [code_end]))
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
    for p in adb_paths:
        dbg.read(p, False)
    funcs = function_ranges(dbg, noi, base, code)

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

    debug_line, debug_info = bytearray(), bytearray()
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
        cu = CuWriter(dbg.structs)
        cu.die("cu", path, os.path.dirname(path), "SDCC (cdb2elf.py)", DW_LANG_C89, stmt_off, lo, hi)
        for (fs, fe), key in my_funcs:
            scope, owner, name = split_name(key)
            fdef = dbg.functions.get(key)
            module = fdef["module"] if fdef else owner
            rtype = ",".join(fdef["type"].split(",")[1:]) if fdef else ""
            rref = cu.type_ref(rtype, 0) if rtype and not rtype.startswith("SV:") else None
            # ローカル変数（型の DIE は関数の DIE より前に作る）
            local_vars = []
            for sym in dbg.symbols:
                if sym["scope"] == "L" and sym["owner"] in ("%s.%s" % (module, name), name):
                    local_vars.append((sym, cu.type_ref(sym["type"], sym["size"])))
            frame = bytes([DW_OP_breg0 + REG_IX, 0])
            if rref is None:
                cu.die("func", name, fs, fe, scope == "G", frame)
            else:
                cu.die("func_t", name, fs, fe, scope == "G", frame, rref)
            for sym, ref in local_vars:
                loc = location_for(sym, dbg.labels.get(sym["key"]))
                if loc is None:
                    cu.die("var_noloc", sym["name"], ref)
                else:
                    cu.die("var", sym["name"], ref, 0, loc)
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
                   sym["scope"] == "G", location_for(sym, addr))
        debug_info += cu.finish()

    # シンボル表のローカルのシンボル：ソースファイルと、そのファイルの static 変数。
    # IDE のデバッグ画面の「変数」の Static は、ここから作られる。
    statics = {}
    for sym in dbg.symbols:
        addr = dbg.labels.get(sym["key"])
        if sym["scope"] == "F" and addr is not None and sym["owner"] in module_file:
            statics.setdefault(module_file[sym["owner"]], {})[sym["name"]] = (
                sym["name"], addr, sym["size"], "object", base <= addr < code_end)
    local_symbols = []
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
                    (".debug_line", bytes(debug_line))]
    with open(out, "wb") as f:
        f.write(build_elf(base, code, base, sections, local_symbols, symbols))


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
# 要求 qz80core.end に答えるポートの接続で知らせる（MAME に直接つないだときは、答えがない）。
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

define z80core-watch-end
  if ! $_isvoid($_streq)
    python z80core_watch_end()
  end
end

define target hookpost-remote
  z80core-fix-registers
  z80core-watch-end
  z80core-wait-cpm
end

define target hookpost-extended-remote
  z80core-fix-registers
  z80core-watch-end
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

define mame
  set tcp auto-retry on
  target extended-remote localhost:{port}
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


def write_gdb_script(path, elf, tdesc, port, gdb):
    # その文字コードで書けない文字（説明の日本語など）は ? にする
    with open(path, "w", newline="\n", encoding=gdb_encoding(gdb), errors="replace") as f:
        f.write(GDB_SCRIPT.format(script=os.path.basename(path), elf=os.path.basename(elf),
                                  tdesc=os.path.abspath(tdesc).replace("\\", "/"), port=port,
                                  cd=GDB_CD if os.name == "nt" else ""))


def main(argv):
    pos = []
    opts = {"src": [], "adb-dir": [], "cdb": None, "noi": None, "gdb-script": None, "tdesc": None,
            "port": "23946", "includes-cache": None, "gdb": None}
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
    convert(ihx, out, opts["cdb"] or stem + ".cdb", adbs, opts["noi"] or stem + ".noi", SourceFinder(dirs, files))
    if opts["gdb-script"]:
        if not opts["tdesc"]:
            die("--gdb-script には --tdesc が必要です")
        write_gdb_script(opts["gdb-script"], out, opts["tdesc"], int(opts["port"]), opts["gdb"])


if __name__ == "__main__":
    main(sys.argv[1:])

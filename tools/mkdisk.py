#!/usr/bin/env python3
"""CP/M 2.2 のディスクイメージ（RC2014 の CF カードの A: ドライブ）を作る。

cpmtools を使わずに、.COM などのファイルを入れたイメージを作る。
形式は RC2014 公式の CP/M 2.2 の CF イメージ（Grant Searle 氏の CBIOS）の A: ドライブ：
  セクタ 512 バイト、1 トラック 32 セクタ、512 トラック（先頭 1 トラックはシステム用）、
  ブロック 4096 バイト、ディレクトリ 512 エントリ。
システムトラックには、公式の CF イメージの先頭 1 トラック（CP/M 2.2 と CBIOS。
fetch-rc2014 で取得する cpm22-systrack.bin）を入れる。
MAME の rc2014pro の CF カード（-hard）には、このイメージをそのまま渡せる。

使い方：
  mkdisk.py [--system=<system track>] <output image> <file>...

--system を省くと、システムトラックは空（0xE5）になる（CP/M は起動できない）。

CP/M 上のファイル名は、ファイル名を 8.3 形式に切り詰めて大文字にしたもの
（例：HelloWorld.ino.com → HELLOWOR.COM。拡張子は最後の . の後ろ）。
ファイルはすべてユーザー 0 に置く。
"""

import os
import sys

SECTOR = 512
SECTORS_PER_TRACK = 32
TRACKS = 512
BOOT_TRACKS = 1
BLOCK = 4096
DIR_ENTRIES = 512

RECORD = 128                        # CP/M のレコード（128 バイト）
TRACK_BYTES = SECTOR * SECTORS_PER_TRACK
IMAGE_SIZE = TRACK_BYTES * TRACKS
DATA_OFFSET = TRACK_BYTES * BOOT_TRACKS
BLOCKS = (TRACKS - BOOT_TRACKS) * TRACK_BYTES // BLOCK   # DSM + 1
DIR_BLOCKS = DIR_ENTRIES * 32 // BLOCK
PTRS_PER_ENTRY = 8                  # DSM > 255 なのでブロック番号は 16 ビット
RECORDS_PER_ENTRY = PTRS_PER_ENTRY * BLOCK // RECORD     # 1 エントリが扱うレコード数
RECORDS_PER_EXTENT = 128            # 論理エクステント（16 KB）


def cpm_name(path):
    base = os.path.basename(path)
    if "." in base:
        name, ext = base.split(".", 1)[0], base.rsplit(".", 1)[1]
    else:
        name, ext = base, ""
    name = name.upper()[:8]
    ext = ext.upper()[:3]
    if not name or not all(0x21 <= ord(c) < 0x7F and c not in '<>.,;:=?*[]' for c in name + ext):
        raise ValueError("cannot be a CP/M file name: %s" % base)
    return name, ext


def make_image(files, system=None):
    """files を入れたイメージを作る。system はシステムトラックの内容（bytes）。"""
    image = bytearray(b"\xE5" * IMAGE_SIZE)
    if system is not None:
        if len(system) > DATA_OFFSET:
            raise ValueError("the system track is too large (%d bytes)" % len(system))
        image[:len(system)] = system
    entries = []
    next_block = DIR_BLOCKS
    seen = set()

    for path in files:
        name, ext = cpm_name(path)
        if (name, ext) in seen:
            raise ValueError("duplicate CP/M file name: %s.%s" % (name, ext))
        seen.add((name, ext))

        with open(path, "rb") as f:
            data = f.read()
        records = (len(data) + RECORD - 1) // RECORD
        # 最後のレコードの余りは 0x1A（CP/M の EOF）で埋める
        data = data + b"\x1A" * (records * RECORD - len(data))

        # 空のファイルでもディレクトリエントリを 1 つ作る
        n_entries = max(1, (records + RECORDS_PER_ENTRY - 1) // RECORDS_PER_ENTRY)
        for e in range(n_entries):
            recs = min(RECORDS_PER_ENTRY, records - e * RECORDS_PER_ENTRY)
            n_blocks = (recs * RECORD + BLOCK - 1) // BLOCK
            ptrs = []
            for b in range(n_blocks):
                if next_block >= BLOCKS:
                    raise ValueError("not enough space on the disk")
                start = (e * RECORDS_PER_ENTRY * RECORD) + b * BLOCK
                chunk = data[start:start + BLOCK]
                off = DATA_OFFSET + next_block * BLOCK
                image[off:off + len(chunk)] = chunk
                ptrs.append(next_block)
                next_block += 1

            if recs > 0:
                last_ext = e * (RECORDS_PER_ENTRY // RECORDS_PER_EXTENT) + (recs - 1) // RECORDS_PER_EXTENT
                rc = recs - ((recs - 1) // RECORDS_PER_EXTENT) * RECORDS_PER_EXTENT
            else:
                last_ext = 0
                rc = 0
            entry = bytearray(32)
            entry[0] = 0                                  # ユーザー 0
            entry[1:9] = name.ljust(8).encode("ascii")
            entry[9:12] = ext.ljust(3).encode("ascii")
            entry[12] = last_ext & 0x1F                   # EX
            entry[13] = 0                                 # S1
            entry[14] = last_ext >> 5                     # S2
            entry[15] = rc                                # RC
            for i, p in enumerate(ptrs):
                entry[16 + i * 2] = p & 0xFF
                entry[17 + i * 2] = p >> 8
            entries.append(bytes(entry))

    if len(entries) > DIR_ENTRIES:
        raise ValueError("not enough directory entries")
    for i, entry in enumerate(entries):
        off = DATA_OFFSET + i * 32
        image[off:off + 32] = entry
    return image


def main(argv):
    system_path = None
    if argv and argv[0].startswith("--system="):
        system_path = argv[0][len("--system="):]
        argv = argv[1:]
    if len(argv) < 2:
        print("usage: mkdisk.py [--system=<system track>] <output image> <file>...", file=sys.stderr)
        return 1
    try:
        system = None
        if system_path:
            with open(system_path, "rb") as f:
                system = f.read()
        image = make_image(argv[1:], system)
    except (OSError, ValueError) as e:
        print("error: %s" % e, file=sys.stderr)
        return 1
    with open(argv[0], "wb") as f:
        f.write(image)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

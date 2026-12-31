"""MAME の画面（終わるときに保存される PNG）の確認。extras/test-cpm.py と extras/test-package.py から使う。
extras/test-ide.js からは、コマンドとして使う（違うところがあれば、表示して終了コード 1 で終わる）：
  python3 extras/screencheck.py <PNG> <スケッチの名前> <expected.txt>

「書き込み」では、MAME のシリアル端末（80 文字 x 24 行）にプログラムの出力が出る。端末のフォントは
リポジトリにないので、出ているべき文字列と画面を 1 文字ずつ対応させ、同じ文字は同じ形、違う文字は
違う形、文字のない所は空白であることを確かめる。
"""

import sys
import zlib

COLUMNS, ROWS = 80, 24
CELL_WIDTH, CELL_HEIGHT = 8, 10

# CP/M を起動し、「書き込み」の自動入力でプログラムを実行するまでに出るもの
BOOT_LINES = ["Z80 CP/M BIOS 1.0 by G. Searle 2007-13", "", "CP/M 2.2 Copyright 1979 (c) by Digital Research", ""]


def read_png(path):
    """PNG（8 ビットの RGB / RGBA）を (幅, 高さ, [行ごとの、画素が明るいか]) にする"""
    with open(path, "rb") as f:
        data = f.read()
    pos, idat = 8, b""
    while pos < len(data):
        size = int.from_bytes(data[pos:pos + 4], "big")
        kind, body = data[pos + 4:pos + 8], data[pos + 8:pos + 8 + size]
        if kind == b"IHDR":
            width, height = int.from_bytes(body[:4], "big"), int.from_bytes(body[4:8], "big")
            if body[8] != 8 or body[9] not in (2, 6):
                raise ValueError("unsupported PNG format: %s" % path)
            bpp = 3 if body[9] == 2 else 4
        elif kind == b"IDAT":
            idat += body
        pos += 12 + size
    raw = zlib.decompress(idat)
    stride = width * bpp
    prev, rows = bytearray(stride), []
    for y in range(height):
        start = y * (stride + 1)
        kind, line = raw[start], bytearray(raw[start + 1:start + 1 + stride])
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b = prev[x]
            c = prev[x - bpp] if x >= bpp else 0
            if kind == 1:
                p = a
            elif kind == 2:
                p = b
            elif kind == 3:
                p = (a + b) // 2
            elif kind == 4:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                p = a if pa <= pb and pa <= pc else b if pb <= pc else c
            else:
                p = 0
            line[x] = (line[x] + p) & 0xFF
        rows.append([max(line[x:x + 3]) > 127 for x in range(0, stride, bpp)])
        prev = line
    return width, height, rows


def check_screen(path, sketch, expected):
    """スケッチ sketch（名前）の「書き込み」の画面に、expected（tests/ の expected.txt の内容。CP/M に戻るもの）
    だけが出ていることを確かめる。違うところの説明か、None を返す"""
    # CP/M のファイル名（run-cpm.sh と同じ決め方）
    name = sketch.replace("_", "")[:8].upper()
    lines = BOOT_LINES + ["A>A:" + name] + expected.splitlines()
    width, height, rows = read_png(path)
    if (width, height) != (COLUMNS * CELL_WIDTH, ROWS * CELL_HEIGHT):
        return "wrong screen size (%d x %d)" % (width, height)
    shapes, chars = {}, {}
    for r in range(ROWS):
        text = (lines[r] if r < len(lines) else "").ljust(COLUMNS)
        for c, char in enumerate(text):
            if (r, c) == (len(lines) - 1, len(lines[-1])):
                continue        # カーソル
            y, x = r * CELL_HEIGHT, c * CELL_WIDTH
            shape = tuple(tuple(row[x:x + CELL_WIDTH]) for row in rows[y:y + CELL_HEIGHT])
            if (char == " ") != (not any(map(any, shape))):
                ok = False
            else:
                ok = shapes.setdefault(char, shape) == shape and chars.setdefault(shape, char) == char
            if not ok:
                return "screen line %d, column %d is not \"%s\" (expected line: \"%s\")" % (r + 1, c + 1, char, text.rstrip())
    return None


if __name__ == "__main__":
    with open(sys.argv[3], encoding="utf-8") as f:
        sys.exit(check_screen(sys.argv[1], sys.argv[2], f.read()))

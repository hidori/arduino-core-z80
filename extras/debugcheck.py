"""デバッグ（IDE の「デバッグの開始」）の確認。extras/test-cpm.py から使う。

1. check_lines：ビルドした .elf の行の対応を確かめる。
   SDCC のアセンブラのリスト（.lst）にある中間コードと命令のアドレス、最適化の前の中間コード（.dumpraw1）にある
   ソースの行を、GDB の答えと突き合わせる（cdb2elf.py とは別に読む）。
   - 行表の構造：別のファイルの行の範囲が重ならないこと、関数の先頭から最後の命令まで
     その関数のファイルの行があること、関数の外のアドレスに行がないこと、別の関数の行がないこと。
     （範囲が重なると、GDB が表示する行が実行ごとに変わるため、GDB の答えだけでは確かめない。）
   - アドレス → 行：命令を出した中間コードの行であること。最適化で、分岐やラベルを越えて移った中間コードと、
     最適化で加わった中間コードの命令は、その前後にある文の行であること。
   - 行 → アドレス：文の命令があれば（ほかの文の命令とまとめられていても）、ブレークポイントを置けること。
   - スケッチの .ino の行の記録があること（記録が 1 つもないと、上の確認は何も調べずに終わるため）。

2. DebugSession：cortex-debug 1.5.1 と同じ形でデバッグを動かす。
   arduino-cli debug --info の設定から、サーバー（OpenOCD の代わりに MAME を起動するスクリプト）を
   cortex-debug と同じ引数で起動し（openocd.ts の serverArguments）、起動の印
   （overrideGDBServerStartedRegex）を 10 秒（cortex-debug の SERVER_TIMEOUT）待つ。
   GDB を MI で、cortex-debug と同じ順にコマンドを送って動かす（gdb.ts の launch の流れ。
   拡張機能に同梱の gdbsupport.init と gdb-swo.init は読まない）。
   確かめられないとき（GDB がコマンドを受け付けない、MAME が動いていないなど）は、DebugError にする。
"""

import glob
import itertools
import json
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time

LINE_RE = re.compile(r"L:C\$([^$]+)\$(\d+)\$[^:]*:([0-9A-Fa-f]+)$")
INSN_RE = re.compile(r"L:A\$([^$]+)\$[^:]*:([0-9A-Fa-f]+)$")
LABEL_RE = re.compile(r"L:(X?)(G\$[^$]+|F[^$]+\$[^$]+)\$0\$0:([0-9A-Fa-f]+)$")
FUNC_RE = re.compile(r"F:(G\$[^$]+|F[^$]+\$[^$]+)\$")

# cortex-debug 1.5.1 の値
SERVER_TIMEOUT = 10          # backend/server.ts の SERVER_TIMEOUT（ミリ秒を秒に）


class DebugError(Exception):
    """デバッグの操作ができなかった"""


def check_messages(name, lines):
    """name の出力に、警告やエラーがないこと"""
    for l in lines:
        # テストで音を使わない MAME が、音の装置のない Linux で出すものは除く
        if re.search("warning|error|exception|traceback", l, re.I) and not l.startswith("ALSA lib "):
            raise DebugError("%s showed a warning or an error: %s" % (name, l))


# ---------------------------------------------------------------------------
# 1. 行の対応


def _read_debug_info(build):
    """.cdb から行の記録（ファイル, 行, アドレス）・関数の範囲・命令のアドレス、.cdb と .adb から関数の一覧を読む"""
    cdb = glob.glob(os.path.join(build, "*.ino.cdb"))[0]
    recs, starts, ends, insns, funcs = [], {}, {}, [], set()
    with open(cdb, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            m = LINE_RE.match(line)
            if m:
                recs.append((m.group(1), int(m.group(2)), int(m.group(3), 16)))
                continue
            m = INSN_RE.match(line)
            if m:
                insns.append((int(m.group(2), 16), m.group(1)))
                continue
            m = LABEL_RE.match(line)
            if m:
                (ends if m.group(1) else starts)[m.group(2)] = int(m.group(3), 16)
                continue
            m = FUNC_RE.match(line)
            if m:
                funcs.add(m.group(1))
    # リンカの .cdb には、ライブラリのメンバーの関数（F: の行）が入らないため、.adb から補う
    for adb in glob.glob(os.path.join(build, "**", "*.adb"), recursive=True):
        with open(adb, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = FUNC_RE.match(line)
                if m:
                    funcs.add(m.group(1))
    starts = {k: v for k, v in starts.items() if k in funcs}
    return list(dict.fromkeys(recs)), starts, ends, insns


class _Code:
    """中間コード 1 つ：番号・行・文字列・ラベルの名前・進む先のラベル・展開した関数の中なら呼び出しの行"""

    def __init__(self, key, line, text, call=None):
        self.key, self.line, self.text, self.call = key, line, text.strip(), call
        m = re.match(r"([\w-]+)\(\$\d+\) :", self.text)
        self.label = m and m.group(1)
        self.targets = re.findall(r"goto ([\w-]+)", text) + re.findall(r"; ([\w-]+)", text if "jtab" in text else "")
        self.leaves = re.match(r"goto |jtab|ret\b|eproc ", self.text) is not None
        if re.match(r"ret\b", self.text):
            self.targets.append("_return")


def _read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def _calls(path, place):
    """構文木（.dumpast）から、展開した関数の、{ブロックの番号: 呼び出しの行}。place は (パス, 行) → 行の番号

    呼び出した所に展開した関数の { にだけ、行（呼び出しの行）が付く。中のブロックの { に行はない。"""
    found, nest = {}, []
    with open(path, encoding="utf-8", errors="replace") as f:
        for source, line, brace, block in re.findall(r"^(.+?):(\d+): *(?:(\{) L\S+ B(\d+)|\}$)", f.read(), re.M):
            if not brace:
                nest.pop()
                continue
            nest.append(nest[-1] if nest and nest[-1] else place(source, int(line)) if int(line) else None)
            if nest[-1]:
                found[int(block)] = nest[-1]
    return found


def _codes(path, place, calls):
    """中間コードのダンプの、関数ごとの中間コード（ソースでの順）：{関数: {番号: _Code}}。place は (パス, 行) → 行の番号、
    calls は _calls の結果

    SDCC は、ヘッダーの関数を展開すると、その return の goto に、呼び出した側のファイル名を付ける。前の中間コードと行が同じ
    なら、同じファイルのものとする。

    ダンプは基本ブロックごとで、関数の中では実行する順（df）、通らないブロック（df が 0）は関数の先頭より前にある。"""
    parts, last, block, before = [], None, 0, ("", 0)
    with open(path, encoding="utf-8", errors="replace") as f:
        for text in f:
            m = re.match(r"Basic Block .* \(df:(\d+) bb:(\d+) ", text)
            if m:
                order, block = int(m.group(1)), int(m.group(2))
                if last is None or order < last or order == last != 0:
                    parts.append([])
                last = order
            m = re.match(r"(.*?)\(l(\d+):s\d+:k(\d+):(?:\w+:)*b(\d+)\)\s+(.*)", text)
            if m and parts:
                source, line = m.group(1), int(m.group(2))
                if m.group(5).startswith("goto ") and line == before[1]:
                    source = before[0]
                before = source, line
                parts[-1].append((block, _Code(int(m.group(3)), place(source, line), m.group(5), calls.get(int(m.group(4))))))
    found = {}
    for part in parts:
        codes = [code for _, code in sorted(part, key=lambda x: x[0])]
        name = next((re.match(r"proc _(\w+)", c.text).group(1) for c in codes if c.text.startswith("proc ")), None)
        for code, following in zip(codes, codes[1:]):  # __critical { の始まりには、終わりの } の行が付く
            if code.text.startswith("(stack) = critical_start"):
                code.line = min(code.line, following.line)
        if name:
            found.setdefault(name, {}).update((c.key, c) for c in codes)
    return found


def _listing(path):
    """アセンブラのリスト（.lst）の関数：
    {(ファイル, 関数): ([(関数の先頭からの位置, 最初のバイト, [番号])], {番号: 中間コード})}

    番号は、その命令の直前にある中間コードのもの。"""
    found, texts, source, home, name, keys = {}, {}, None, None, None, []
    with open(path, encoding="utf-8", errors="replace") as f:
        for text in f:
            code = re.search(r";ic:(\d+): \s*(?:proc _(\w+) )?", text)
            insn = re.match(r" +([0-9A-F]{6,8}) ([0-9A-F]{2})[0-9A-Fr ]* +\[", text)
            jump = re.search(r"\t(?:j[pr]|djnz)\t(\w+, ?)?(\d+)\$", text)
            memory = re.search(r"\tld\t(?:a, )?\(#?(_\w+)", text)
            place = re.search(r";(.+):\d+: ", text)
            if code:
                if code.group(2):
                    name, home = code.group(2), source    # 展開した関数の行には、ほかのファイルのものがある
                keys.append(int(code.group(1)))
                texts[keys[-1]] = text[code.end():]
            elif place:
                source = re.split(r"[/\\]", place.group(1))[-1]
            elif re.search(r"\t(?:G|F[^$\s]+)\$\w+\$0\$0\t= \.", text):
                name, keys, texts = None, [], {}    # 次の関数が始まる
            elif insn and name:
                found.setdefault((home, name), ([], texts))[0].append(
                    [int(insn.group(1), 16), int(insn.group(2), 16), keys, jump and int(jump.group(2)) - 100,
                     memory and memory.group(1), bool(jump and jump.group(1))])
                keys = []
    for rows, texts in found.values():
        _settle(rows, texts)
    return {key: ([(row[0] - rows[0][0], row[1], row[2]) for row in rows], texts)
            for key, (rows, texts) in found.items()}


def statement_lines(build, source):
    """SDCC が .rst に書いた、文の始まり：{命令のアドレス: (ファイル, 行, その文を含む文の行)}

    展開した関数（static inline）の行には、行の印（C$...）がなく、行の説明（;<パス>:<行>:）だけがある。展開した関数は、
    呼び出しの文の一部なので、その後の最初の印が、呼び出しの行。"""
    found, waiting, mark, place = {}, [], None, None
    for text in _read(os.path.join(build, "sketch", source + ".cpp.rst")).splitlines():
        m = re.search(r"\tC\$%s\$(\d+)\$\S+\t= \.$" % re.escape(source), text)
        comment = re.match(r" +\d+ ;(?!ic:)(.+?):(\d+): ", text)
        insn = re.match(r" +([0-9A-F]{6,8}) [0-9A-F]{2}[0-9A-Fr ]* +\[", text)
        if m:
            mark = int(m.group(1))
            found.update((addr, place + (mark,)) for addr, place in waiting)
            waiting = []
        elif comment:
            place = re.split(r"[/\\]", comment.group(1))[-1], int(comment.group(2))
        elif insn and place:
            addr = int(insn.group(1), 16)
            if mark:
                found[addr] = place + (mark,)
            else:
                waiting.append((addr, place))
        if insn:
            mark = place = None
    return found


def _settle(rows, texts):
    """前の中間コードの命令が残っているのに書かれた中間コードの番号を、その命令の次の命令に移す

    - 条件付きのジャンプの命令。ジャンプするときも通るので、ジャンプしないときだけ実行する文の行にはならない。
      if の中の命令が消えて、if の終わりへのジャンプだけになったとき、条件を逆にした 1 つのジャンプになることもある。
    - メモリーに置く変数を読み書きする命令。その変数の出てこない文の行にすると、代入が終わる前に、次の行で止まる。
    rows は [位置, 最初のバイト, [番号], ジャンプ先のラベルの番号か None, 読み書きする変数の名前か None, 条件付きのジャンプか]
    のリスト、texts は {番号: 中間コード}。"""
    def goto(key):
        return [int(n) for n in re.findall(r"goto [\w-]+\(\$(\d+)\)", texts[key])]

    def cut(key):
        """分岐かラベル"""
        return bool(goto(key) or re.match(r"\s*(?:\w+\(\$\d+\) :|ret\b|jtab|eproc )", texts[key]))
    pointers, used = {}, {}      # アドレスを取っただけの一時変数 → 変数、番号 → 読み書きする変数
    for key in (key for row in rows for key in row[2]):
        names = set(re.findall(r"\b(_\w+) \[", texts[key]))
        result = re.match(r"\s*(iTemp\d+) .*? :?= (.*)", texts[key], re.S)
        through = {pointers[t] for t in re.findall(r"\biTemp\d+\b", result.group(2) if result else texts[key])
                   if t in pointers}
        if " = &[" in texts[key] and names:      # コードにある定数の配列などには、名前がない
            pointers[result.group(1)], names = names.pop(), set()
        elif re.search(r"@\[|^\s*\*\(", texts[key]):
            names |= through
        elif result and len(through) == 1:
            pointers[result.group(1)] = through.pop()
        used[key] = names
    for r, row in enumerate(rows):
        before = [(q, key) for q in range(r + 1) for key in rows[q][2]]
        since = next((i for i in range(len(before) - 1, -1, -1)
                      if cut(before[i][1]) or re.search(r"(?:^\s*| = )call ", texts[before[i][1]])), -1)
        users = [i for i in range(max(since, 0), len(before)) if row[4] in used[before[i][1]]]
        if users and users[-1] < len(before) - 1:
            late = before[users[-1] + 1:]
            for q, key in late:
                rows[q][2] = [k for k in rows[q][2] if k != key]
            rows[r + 1][2] = [key for _, key in late] + rows[r + 1][2]
    start = 0            # 直前の分岐かラベルの行
    for r in range(len(rows)):
        for key in list(rows[r][2]):
            if re.match(r"\s*if ", texts[key]) and key in rows[r][2]:
                target = goto(key)[0]
                later = rows[r][2][rows[r][2].index(key) + 1:]
                t = r
                while t < len(rows) - 1 and rows[t][3] != target and not any(cut(k) for k in later + rows[t + 1][2]):
                    t += 1
                    later = later + rows[t][2]
                after = next((k for k in rows[t + 1][2] if cut(k)), None) if t + 1 < len(rows) else None
                if later and rows[t][3] == target and not any(cut(k) for k in later) \
                        and not any(row[3] == target for row in rows[start:r]) \
                        and not (after is not None and target in goto(after)):
                    for row in rows[r:t + 1]:
                        row[2] = [k for k in row[2] if k not in later]
                    rows[t + 1][2] = later + rows[t + 1][2]
            if cut(key):
                start = r
    placed = [(r, key) for r, row in enumerate(rows) for key in row[2]]

    def label(key):
        m = re.match(r"\s*\w+\(\$(\d+)\) :", texts[key])
        return m and int(m.group(1))

    def arrive(number):
        """ラベルの後に、最初に命令がある所"""
        for _ in placed:
            at = next((i for i, (_, key) in enumerate(placed) if label(key) == number), None)
            if at is None:
                return number
            while at < len(placed) and label(placed[at][1]) is not None:
                number, at = label(placed[at][1]), at + 1
            if at == len(placed) or not texts[placed[at][1]].strip().startswith("goto "):
                return number
            number = goto(placed[at][1])[0]
        return number
    for i, (_, key) in enumerate(placed):
        jump = next((j for j in range(i + 1, len(placed)) if cut(placed[j][1])), None)
        if re.match(r"\s*if ", texts[key]) and jump is not None and texts[placed[jump][1]].strip().startswith("goto "):
            others = [label(k) for _, k in itertools.takewhile(lambda x: label(x[1]) is not None, placed[jump + 1:])]
            r = placed[jump][0]
            if goto(key)[0] in others and rows[r][5] and arrive(rows[r][3]) == arrive(goto(placed[jump][1])[0]):
                late = [k for q, k in placed[i + 1:] if q <= r]
                for row in rows[:r + 1]:
                    row[2] = [k for k in row[2] if k not in late]
                rows[r + 1][2] = late + rows[r + 1][2]
                placed = [(q, k) for q, row in enumerate(rows) for k in row[2]]


def _expected_lines(raw, insns, texts):
    """関数 1 つの、{関数の先頭からの位置: 表示してよい行の集合}、ブレークポイントを置けるはずの行の集合、
    止まる所がないはずの行の集合、
    {止まってはいけない位置: 行}（合流するラベルの前。止まると、ラベルに来たときにブレークポイントで止まらない）

    raw は最適化の前の中間コード、insns と texts は _listing の結果。"""
    order = {key: i for i, key in enumerate(raw)}
    codes = list(raw.values())
    # 何番目の文か（展開した関数は、呼び出すたびに、同じ行の別の文になる）と、展開した関数の呼び出しから戻った後の、文の残り
    runs = list(itertools.accumulate(int(i > 0 and code.line != codes[i - 1].line) for i, code in enumerate(codes)))
    rests, calling = set(), None
    for i, code in enumerate(codes):
        if not codes[0].line <= code.line <= codes[-1].line:
            calling = calling or i and codes[i - 1].line
        elif calling:
            if code.line == calling and not (code.label and not re.match(r"__\d", code.label)):
                rests |= {c.key for c, run in zip(codes, runs) if run == runs[i]}
            calling = None
    final = {key: _Code(key, None, text) for key, text in texts.items()}
    entered = {target for code in codes + list(final.values()) for target in code.targets}
    jumped = {target for code in final.values() if not code.text.startswith("ret") for target in code.targets}
    sources = {}                     # ラベル → そこに進む中間コード
    for key, code in final.items():
        for target in code.targets:
            sources.setdefault(target, set()).add(key)

    def branches(code):
        return code.label in entered or bool(code.targets) or code.leaves
    listed = [key for _, _, keys in insns for key in keys]
    labels = {final[key].label: i for i, key in enumerate(listed) if final[key].label}
    heads = {t for i, key in enumerate(listed) for t in final[key].targets if labels.get(t, i) < i}  # ループの先頭
    control = [(i, order[key]) for i, key in enumerate(listed) if key in raw and branches(raw[key])]

    def between(i):
        """i 番目の中間コードの前後の、分岐かラベル（raw での番号）"""
        return (next((d for j, d in reversed(control) if j < i), -1),
                next((d for j, d in control if j > i), len(codes)))
    def near(i, addr):
        """i 番目の、移ったか加わった中間コードの所で実行している文の行"""
        text = texts[listed[i]].strip()
        before = next((key for key in reversed(listed[:i]) if key in placed or branches(final[key])), None)
        if before is not None and branches(final[before]):
            before = None        # 分岐の後には、前の文から続けては来ない
        if before is not None and text.startswith("goto "):
            return {raw[before].line}
        # 合流するラベルと、for・do の continue のラベルの行は、前にある（通っていないこともある）文の行なので、その次の
        # 文の行だけが正しい
        after = next((j for j in range(i + 1, len(listed)) if listed[j] in placed
                      and (not raw[listed[j]].label or raw[listed[j]].label in heads
                           and not re.match("_(?:for|do)continue_", raw[listed[j]].label))), None)
        if after is None:
            after = len(listed) - 1
        found = {raw[listed[after]].line} | ({raw[before].line} if before is not None else set())
        if before is None and any(final[key].label in entered for key in listed[i + 1:after]):
            passing[addr] = raw[listed[after]].line
        # 掛け算などは、番号の違う中間コードに変わっている。前後の間の、番号の消えた文の行でもよい
        if " := " not in text:
            after = next((j for j in range(i + 1, len(listed)) if listed[j] in placed), after)
        for key, step in ((before, 1), (listed[after], -1)):
            d = order[key] + step if key is not None else -1
            while 0 <= d < len(codes) and codes[d].key not in placed and not branches(codes[d]):
                if codes[d].key not in final:
                    found.add(codes[d].line)
                d += step
        return found
    placed = set()
    for i, key in enumerate(listed):
        low, high = between(i)
        if key in raw and (branches(raw[key]) or low <= order[key] <= high):
            placed.add(key)
    expected, passing, position = {}, {}, 0
    for addr, op, keys in insns:
        position += len(keys)
        if not keys:
            continue
        last = keys[-1]
        jump = next((key for key in keys if key in raw and raw[key].text.startswith("goto ")), None)
        if jump is not None and op in (0x18, 0xC3) and last != jump:
            # ループの終わりの、ループの後の行とまとめられた jr
            # 終わらないループでは、} の行（ループが 1 行のとき、ここで止まれないと、ステップが終わらない）
            after = codes[order[jump] + 1:order.get(last, order[jump]) + 1]
            expected[addr] = {raw[jump if any(code.label in entered for code in after) else last].line}
        elif last in placed and not raw[last].leaves and not raw[last].label:
            expected[addr] = {raw[last].line}
        elif last not in placed and not final[last].label:
            expected[addr] = near(position - 1, addr)
        else:
            # ラベル、関数の終わり：前後の、その場所にある中間コードの間の文
            low = next((order[key] for key in reversed(listed[:position - 1]) if key in placed), 0)
            high = next((order[key] for key in listed[position - (last in placed):] if key in placed), len(codes) - 1)
            expected[addr] = {code.line for code in codes[min(low, high):max(low, high) + 1]}
    # 2 つの文の命令が混ざっている所：後の文では、前の文の命令が終わってから止まる。関数の先頭では、前の文の行を表示する
    part = []
    for addr, _, keys in insns:
        if any(final[key].label in entered for key in keys):
            part = []
        if keys and keys[-1] in placed and not raw[keys[-1]].label:
            line, place = raw[keys[-1]].line, order[keys[-1]]
            for n, (early, other, _) in enumerate(part):
                between = [l for _, l, where in part[n + 1:] if l != line and where < place]
                if other == line and runs[part[n][2]] == runs[place] and between:
                    passing[early] = line
                    if early == 0:
                        expected[early] = {between[0]}
            part.append((addr, line, place))
        if any(branches(final[key]) and not final[key].label for key in keys):
            part = []
    lines, removed, begun = set(), set(), set()
    for addr, op, keys in insns:
        # 展開した関数から戻った後の、文の残り。その文の、最初の命令なら、文の始まり
        if keys and keys[-1] in rests and runs[order[keys[-1]]] in begun:
            passing.setdefault(addr, raw[keys[-1]].line)
        begun |= {runs[order[key]] for key in keys if key in placed}
        # 関数の最後の呼び出しと ret をまとめた jp。その後の return や } には来ない
        sends = [i for i, key in enumerate(keys) if re.search(r"(?:^|= )p?call ", final[key].text)]
        if sends and op in (0xC3, 0xE9, 0xFD) and all(final[key].leaves or final[key].label == "_return" for key in keys[sends[-1] + 1:]):
            keys = keys[:sends[-1] + 1]
        elif addr == insns[-1][0] and op in (0xE9, 0xDD, 0xFD):     # 関数へのポインタでの呼び出しと ret をまとめた jp (hl) など
            keys = [key for key in keys if not final[key].text.startswith("eproc ")]
        for i, key in enumerate(keys):
            # 命令が消えた文の後の goto も、ほかのジャンプとまとめられて消えると、次の命令には進まないので、止まる所がない
            jumps = [k for k in keys if final[k].text.startswith("goto ")]
            goto = next((k for k in keys[i:] if k in jumps), None)
            here = {final[k].label for k in keys}
            tail = {final[k].label for k in keys[keys.index(jumps[0]):i + 1]} if op in (0x18, 0xC3) and jumps else set()
            if "_return" in tail and "_return" in entered and not tail & jumped:
                continue             # 終わらないループの中の return が、ret 1 つになっている。その後の } には来ない
            if key in raw and raw[key].call not in (None, raw[key].line) and keys[-1] in raw and (
                    raw[keys[-1]].line == raw[key].call or not raw[keys[-1]].call or keys[-1] in rests):
                continue             # 展開した関数の最後の、命令のない文。次の命令は、呼び出した側にある
            stored = key in raw and re.match(r"\s*(_\w+ \[)", final[key].text)
            if stored and raw[key].line not in {c.line for c in raw.values() if c.text.lstrip().startswith(stored.group(1))}:
                continue             # 別の文の代入が使う計算だけが残った文。その代入の行になる
            if key in placed and not raw[key].label:
                if i < len(keys) - 1 and any(final[k].label in entered for k in keys[i + 1:]):
                    # 命令が消えた文で、ほかの所からも、ここに来る。通っていないのに止まることになるので、置けない
                    # 条件付きの ret の return は、.gdb の Python が、戻るときだけ止める
                    # 関数の終わりへの条件付きのジャンプも同じ。その表にあることは、check_lines で確かめる
                    if addr and op & 0xC7 != 0xC0 and any(raw[source].line != raw[key].line for k in keys[i + 1:]
                                    for source in sources.get(final[k].label, ()) if source in raw):
                        passing.setdefault(addr, raw[key].line)
                    continue
                follows = goto is None or op in (0x18, 0xC3, 0xC9) and goto == jumps[0] \
                    or here & set(final[goto].targets)
                (lines if follows else removed).add(raw[key].line)
    # 前後の文の命令は混ざり、計算と代入が 1 つにまとまる。どこから次の文かは、印だけでは決まらないので、前後の印の行と、その間の
    # 命令が消えた文の行、同じ位置に印が集まった文の行でもよいとする。1 行ずつ実行したときの行の順番は、PC で実行した結果（steps.txt）と比べる
    marks, orders = sorted(expected), {addr: [order[key] for key in keys if key in placed] for addr, _, keys in insns}
    wide = {}
    for i, addr in enumerate(marks):
        around = marks[max(i - 1, 0):i + 2]
        found = [d for a in around for d in orders[a]]
        wide[addr] = set().union(*(expected[a] for a in around)) | {codes[d].line for d in orders[addr] if not codes[d].label} | {
            code.line for code in codes[min(found, default=0):max(found, default=0) + 1] if code.key not in final}
    # 展開した関数の先頭：呼び出しの行で止まる
    called = None                        # 前の命令の、呼び出しの行（呼び出しから戻った後なら、その文の行）
    for addr, _, keys in insns:
        if keys and keys[-1] in placed:
            code = raw[keys[-1]]
            if code.call and code.call != called and not raw[keys[-1]].label:
                wide[addr].add(code.call)
                lines.add(code.call)
            called = code.call or code.key in rests and code.line
    # ループを繰り返す djnz は、その前に残っている if のジャンプなので、必ず、その行を表示する
    wide.update((addr, {raw[key].line}) for addr, op, keys in insns if op == 0x10
                for key in keys if key in raw and raw[key].text.startswith("if "))
    return wide, lines, removed - lines, passing


def _tree_lines(path, place):
    """構文木（.dumpast）に出てくる行の集合"""
    with open(path, encoding="utf-8", errors="replace") as f:
        return {place(source, int(n)) for source, n in set(re.findall(r"^(.+?):(\d+): ", f.read(), re.M)) if int(n)}


def _first_lines(path):
    """複数の行に書いた文の、{2 行目からの行: 最初の行}。1 行に 1 つの文か、文の一部だけを書いたソース用"""
    # 注釈と、#else から #endif まで（テストのスケッチの #if は、どれも #if 1）を除く。__asm の中の ( などは数えない
    source = re.sub(r"/\*.*?\*/|//[^\n]*|^#else\b.*?^#endif", lambda m: "\n" * m.group().count("\n"), _read(path),
                    flags=re.S | re.M)
    source = re.sub(r"(?<=__asm\n).*?(?=__endasm)", lambda m: re.sub(r"\S.*", "x", m.group()), source, flags=re.S)
    found, first, depth, text = {}, None, 0, ""     # depth は ( ) と、初期値の { } の深さ、text はいまの文
    for n, line in enumerate(source.splitlines(), 1):
        line = re.sub(r"'(\\.|[^'\\])*'|\"(\\.|[^\"\\])*\"", "0", line).strip()
        if not line or line.startswith("#"):
            continue
        if first is None:
            first, text = n, ""
        elif not re.match(r"\w[\w ]*[ *]\w+\(", source.splitlines()[first - 1]):   # 関数の先頭の行は除く
            found[n] = first
        text += line + " "
        depth += line.count("(") - line.count(")")
        block = line.endswith("{") and not re.search(r"[=,(] *\{$", line)
        value = not block and (depth > 0 or text.count("{") > text.count("}") and "=" in text)
        header = re.match(r"(?:\} )?(?:else )?(?:if|for|while|switch) \(", text) and depth == 0 \
            or re.fullmatch(r"[A-Z]\w*\(.*\) ", text) and depth == 0    # if などを書いたマクロ
        if block or not value and (line[-1] in ";}:" or header or text.strip() in ("else", "} else", "do")) or "__endasm;" in line:
            if "__asm" not in text or "__endasm" in text:
                first, depth = None, 0
    return found


def _switch_ends(path):
    """構文木（.dumpast）で、switch の終わりのラベルだけがある行（switch の最後の } の行）の集合：{(パス, 行)}"""
    with open(path, encoding="utf-8", errors="replace") as f:
        nodes = re.findall(r"^(.+?):(\d+): *(.*)", f.read(), re.M)
    ends = {(source, int(n)) for source, n, text in nodes if re.search(r"\b_swBrk_\d+=", text)}
    return ends - {(source, int(n)) for source, n, text in nodes if not re.search(r"\b_swBrk_\d+=", text)}


class _Places:
    """行の番号。関数のファイルの行はそのまま、ほかのファイル（展開した関数のヘッダー）の行は、大きな数を足して表す"""
    STEP = 1 << 20

    def __init__(self, path):
        self.paths, self.files, self.first = [path], [os.path.basename(path)], [_first_lines(path)]

    def __call__(self, path, line):
        name = os.path.basename(path)
        if name not in self.files:
            if not os.path.isfile(path):
                return line
            self.paths.append(path)
            self.files.append(name)
            self.first.append(_first_lines(path))
        n = self.files.index(name)
        return n * self.STEP + self.first[n].get(line, line)

    def number(self, name, line):
        """GDB の行表の行の番号。関数のファイルの、文の 2 行目からの行は、そのまま。中間コードに出てこないファイルなら None"""
        return line if name == self.files[0] else self(name, line) if name in self.files else None

    def text(self, number):
        return "%s:%d" % (self.files[number // self.STEP], number % self.STEP)

    def initials(self):
        """宣言の初期値で、展開する関数を呼び出す行の、{行: その関数と、その中で展開する関数の行の集合}

        SDCC は、初期値で展開した関数の命令に、宣言の行を付ける。展開した関数の、どの行の命令かは、記録に残らない。"""
        bodies, sources = {}, []         # 関数の名前 → (行の集合, 文字列)
        for n, path in enumerate(self.paths):
            source = _read(path)
            sources.append(source)
            for m in re.finditer(r"^static inline [^\n;]*?(\w+)\([^;{]*\)\n\{.*?^\}", source, re.M | re.S):
                begin = source.count("\n", 0, m.start()) + 1
                bodies[m.group(1)] = {self(path, begin + i) for i in range(m.group().count("\n") + 1)}, m.group()

        def expanded(text, seen=()):
            names = {name for name in re.findall(r"\b(\w+)\(", text) if name in bodies and name not in seen}
            return set().union(*(bodies[name][0] | expanded(bodies[name][1].split("{", 1)[1], (*seen, name)) for name in names))
        return {self(path, i): expanded(line) for path, source in zip(self.paths, sources)
                for i, line in enumerate(source.splitlines(), 1)
                if re.match(r"\s*(?:for \()?(?:\w+ )+\**\w+(?:\[\w*\])* = .*\w\(", line)}


def _function_ranges(starts, ends, insns):
    """関数 → (先頭, 最後の命令のアドレス)。最後の印（XG/XF）がない関数（__naked など）は
    次の関数の手前にある、同じファイルの最後の命令まで"""
    modules = dict(insns)
    ordered = sorted(starts.items(), key=lambda x: x[1])
    ranges = {}
    for i, (name, start) in enumerate(ordered):
        if name in ends:
            ranges[name] = (start, ends[name])
        else:
            limit = ordered[i + 1][1] if i + 1 < len(ordered) else 0x10000
            ranges[name] = (start, max([a for a, module in insns if start <= a < limit and
                                         module == modules.get(start)] + [start]))
    return ranges


def _function_at(addr, ranges):
    for name, (start, last) in ranges.items():
        if start <= addr <= last:
            return name
    return None


def _gdb_output(cmd, commands=""):
    r = subprocess.run(cmd, input=commands.encode(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    output = r.stdout.decode("utf-8", "replace")
    if r.returncode != 0:
        raise DebugError("GDB failed (%d): %s" % (r.returncode, output[-2000:]))
    return output


def _gdb_batch(gdb, elf, commands):
    """GDB に複数のコマンドを送り、コマンドごとの出力を返す"""
    # コマンドは標準入力から渡す（Windows のコマンド行の長さの上限を超えるため）
    lines = ["set prompt", "maint expand-symtabs"]
    for i, c in enumerate(commands):
        lines += ["echo @@%d\\n" % i, c]
    out = _gdb_output([gdb, "-q", "-nx", "-ex", "set width 0", "-ex", "set pagination off", elf],
                      "\n".join(lines) + "\n")
    res = {}
    for part in out.split("@@")[1:]:
        n, _, body = part.partition("\n")
        if n.isdigit():
            res[int(n)] = body.strip().replace("\n", " ")
    return res


def _line_table(gdb, elf):
    """GDB の行表と、止まらない行（IS-STMT が Y でない行）：
    [(ファイル名, 行, 先頭, 終わり)]（終わりは次の行か END のアドレス）、{(ファイル名, 行, 先頭)}"""
    out = _gdb_output([gdb, "-batch", "-nx", "-ex", "maint expand-symtabs",
                       "-ex", "maint info line-table", elf])
    rows, passing, fname, prev = [], set(), None, None
    for line in out.splitlines():
        if line.startswith("symtab:"):
            fname = os.path.basename(line[len("symtab:"):].split(" ((struct symtab")[0].strip())
            prev = None
            continue
        m = re.match(r"^\d+\s+(\S+)\s+0x([0-9a-fA-F]+)\s+\S+\s*(Y?)", line)
        if not m or fname is None:
            continue
        addr = int(m.group(2), 16)
        if prev is not None:
            rows.append((fname, prev[0], prev[1], addr))
        prev = None if m.group(1) == "END" else (int(m.group(1)), addr)
        if prev and not m.group(3):
            passing.add((fname,) + prev)
    return rows, passing


def _condition(op):
    """条件付きのジャンプ命令の、最初のバイト op の条件：(調べるフラグ, ジャンプするときの、そのフラグの値)。ほかの命令は ()"""
    if op & 0xE7 != 0x20 and op & 0xC7 != 0xC2:
        return ()
    kind = op >> 3 & (3 if op < 0x40 else 7)         # NZ、Z、NC、C、PO、PE、P、M（jr は C まで）
    flag = {0: 0x40, 1: 0x01, 2: 0x04, 3: 0x80}[kind // 2]
    return flag, flag * (kind % 2)


def check_lines(gdb, build):
    """行の対応のずれを、説明の文字列のリストで返す（空ならずれなし）"""
    elf = glob.glob(os.path.join(build, "*.ino.elf"))[0]
    recs, starts, ends, insns = _read_debug_info(build)
    # SDCC は、.cdb のファイル名の英数字と . 以外を _ に変えるため、GDB の行表のファイル名に戻す
    table, passing = _line_table(gdb, elf)
    names = {re.sub(r"[^A-Za-z0-9.]", "_", row[0]): row[0] for row in table}
    recs = [(names.get(f, f), line, addr) for f, line, addr in recs]
    ranges = _function_ranges(starts, ends, insns)
    # .gdb の Python が、条件が成り立つときだけ止める所：(アドレス, 行) → (調べるフラグ, その値)
    partial = {(int(a, 16), int(n)): (int(flag, 16), int(value, 16)) for a, lines, flag, value in re.findall(
        r"^    (0x\w+): \(\[([\d, ]*)\], (0x\w+), (0x\w+)\),$", _read(elf[:-4] + ".gdb"), re.M) for n in lines.split(",")}
    problems = []

    # 関数ごとの行の記録と、関数のファイル（関数の中の行の記録が最も多いファイル）
    in_func = {}
    for fname, line, addr in recs:
        name = _function_at(addr, ranges)
        if name:
            in_func.setdefault(name, []).append((fname, line, addr))
    func_file = {}
    for name, rs in in_func.items():
        counts = {}
        for fname, _, _ in rs:
            counts[fname] = counts.get(fname, 0) + 1
        func_file[name] = max(sorted(counts), key=counts.get)
    valid = [(n, f, l, a) for n, rs in in_func.items() for f, l, a in rs if f == func_file[n]]

    sketch = os.path.basename(elf)[:-4]
    if sketch not in [f for _, f, _, _ in valid]:
        problems.append("%s has no line records" % sketch)

    # 行表の構造
    for i, (f1, l1, s1, e1) in enumerate(table):
        for f2, l2, s2, e2 in table[i + 1:]:
            if f1 != f2 and s1 < e2 and s2 < e1:
                problems.append("line ranges overlap: %s:%d (0x%x-0x%x) and %s:%d (0x%x-0x%x)"
                                % (f1, l1, s1, e1, f2, l2, s2, e2))
    for fname, line, start, end in table:
        if _function_at(start, ranges) is None:
            problems.append("line outside of a function: %s:%d (0x%x)" % (fname, line, start))
    for name, (start, last) in sorted(ranges.items(), key=lambda x: x[1][0]):
        if name not in func_file:
            continue
        fname = func_file[name]
        missing = [a for a in range(start, last + 1)
                   if not any(s <= a < e for _, _, s, e in table)]
        if missing:
            problems.append("function %s (%s): no line at 0x%x for %d bytes"
                            % (name, fname, missing[0], len(missing)))

    # アドレス → 行、行 → アドレス
    commands, expects, checked = [], [], set()
    for path in glob.glob(os.path.join(build, "**", "*.lst"), recursive=True):
        dump = os.path.splitext(path)[0] + ".dumpraw1"
        source = os.path.exists(dump) and re.search(r"^(.+?)\(l\d+:s\d+:k", _read(dump), re.M)
        places = source and _Places(source.group(1))
        first = places.first[0] if source else {}
        raws = _codes(dump, places, _calls(os.path.splitext(path)[0] + ".dumpast", places)) if source else {}
        initials = places.initials() if source else {}
        for (source, func), (listed, texts) in _listing(path).items():
            # ライブラリに同じ名前の関数があっても、使われないことがある（スケッチに main() があるときの Core の main() など）
            name = next((n for n, f in func_file.items() if f == source and n.endswith("$" + func)), None)
            if name is None or func not in raws:
                continue
            checked.add(name)
            fname, start = func_file[name], starts[name]
            expected, lines, removed, through = _expected_lines(raws[func], listed, texts)
            # SDCC は、switch の終わりの break の goto に、その次の } の行を付ける。break の行は、構文木だけにある
            known = {code.line for code in raws[func].values()}
            tree = _tree_lines(os.path.splitext(path)[0] + ".dumpast", places)
            others = tree - known
            switch_ends = {places(source, n) for source, n in _switch_ends(os.path.splitext(path)[0] + ".dumpast")}
            expected = {addr: wants.union(*({n for n in others if min(part) <= n <= max(part)} for part in
                                            [[n for n in wants if n // places.STEP == file] for file in range(len(places.files))]
                                            if part)) for addr, wants in expected.items()}
            expected = {addr: wants.union(*(initials.get(n, ()) for n in wants)) for addr, wants in expected.items()}
            for offset, wants in sorted(expected.items()):
                commands.append("info line *0x%x" % (start + offset))
                expects.append((places, start + offset, wants))
            stops, shown = {}, []        # 行 → 止まる位置、この関数の (行, 位置)
            for f, line, addr, _ in table:
                if _function_at(addr, ranges) == name:
                    number = places.number(f, line)
                    if number is None:
                        problems.append("0x%x: %s:%d is not a line of the function %s" % (addr, f, line, name))
                        continue
                    shown.append((number, addr))
                    if (f, line, addr) not in passing:
                        stops.setdefault(number, set()).add(addr)
            ops = {offset: op for offset, op, _ in listed}
            for offset, line in sorted(through.items()):
                if start + offset in stops.get(line, ()) and line not in initials and not (
                        partial.get((start + offset, line % places.STEP)) == _condition(ops[offset])):
                    problems.append("0x%x: stops at %s, which is not the start of a statement of this line" % (start + offset, places.text(line)))
            # 複数の行に書いた文は、どの行にも、最初の行と同じ位置に、ブレークポイントを置けること
            for line in sorted(first):
                if stops.pop(line, None) != stops.get(first[line]):
                    problems.append("%s:%d (%s): the breakpoint is not at the first line of the statement (line %d)"
                                    % (fname, line, name, first[line]))
            rows = set(stops)
            # 上の、最後の break の goto は、} の行でなく、break の行に置けること
            for line in sorted(lines & switch_ends):
                before = max((n for n in tree if n < line), default=None)
                if before in others:
                    lines = lines - {line} | {before}
            for line in sorted(lines - rows):
                problems.append("%s (%s): cannot set a breakpoint" % (places.text(line), name))
            for line in sorted(rows & removed):
                problems.append("%s (%s): has no instructions, but stops at another statement" % (places.text(line), name))
            # 続きを実行しない for と do の、continue のラベルだけが残っている行は、途中で一時停止したときにも表示しない
            ends_loop = re.compile("_(?:for|do)continue_|preHeaderLbl")
            only = {code.line for code in raws[func].values()} - switch_ends - {
                code.line for code in raws[func].values() if not ends_loop.match(code.label or "")}
            for line, addr in shown:
                if line in only:
                    problems.append("0x%x: %s is a line of a statement that does not run" % (addr, places.text(line)))
            for line in sorted(rows - known.union(*(initials.get(n, ()) for n in known)) - others):
                problems.append("%s is not a line of the function %s" % (places.text(line), name))
    for name in sorted(set(func_file) - checked):
        problems.append("no intermediate code of the function %s" % name)
    answers = _gdb_batch(gdb, elf, commands)
    for i, (places, addr, wants) in enumerate(expects):
        answer = answers.get(i, "")
        m = re.search(r'Line (\d+) of "([^"]+)"', answer)
        if not m or places.number(os.path.basename(m.group(2)), int(m.group(1))) not in wants:
            problems.append("0x%x: should be shown as %s, but GDB shows \"%s\""
                            % (addr, " / ".join(places.text(n) for n in sorted(wants)), answer))
    return problems


# ---------------------------------------------------------------------------
# 2. cortex-debug と同じ形でのデバッグ


def debug_info(arduino_cli, fqbn, build, sketch, env):
    """arduino-cli debug --info の結果を、IDE（vscode-arduino-tools 0.1.3 の mergeLaunchConfig）が
    cortex-debug に渡す形にする"""
    r = subprocess.run([arduino_cli, "debug", "--info", "-b", fqbn, "--input-dir", build,
                        sketch, "--format", "json"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                       encoding="utf-8")
    if r.returncode != 0:
        raise DebugError("arduino-cli debug --info failed (%d): %s%s"
                         % (r.returncode, r.stdout, r.stderr))
    info = json.loads(r.stdout)
    conf = dict(info.get("custom_configs", {}).get("cortex-debug", {}))
    conf.update({
        "executable": info["executable"],
        "servertype": info.get("server"),
        "serverpath": info.get("server_path"),
        "configFiles": info.get("server_configuration", {}).get("scripts", []),
        "toolchain": info.get("toolchain"),
        "toolchainPrefix": info.get("toolchain_prefix"),
        "toolchainPath": info.get("toolchain_path"),
    })
    return conf


def gdb_path_of(conf):
    """cortex-debug の getGdbPath（gdb.ts）と同じ決め方"""
    if conf.get("gdbPath"):
        return conf["gdbPath"]
    exe = conf["toolchainPrefix"] + "-gdb" + (".exe" if os.name == "nt" else "")
    if conf.get("toolchainPath"):
        exe = os.path.normpath(os.path.join(conf["toolchainPath"], exe))
    return exe


def server_arguments(conf, port, cwd):
    """cortex-debug の OpenOCD 用の引数（openocd.ts の serverArguments）"""
    args = ["-c", "gdb_port %d" % port, "-c", "tcl_port %d" % (port + 1),
            "-c", "telnet_port %d" % (port + 2)]
    search = conf.get("searchDir") or []
    for d in search:
        args += ["-s", d]
    if not search:
        args += ["-s", cwd]
    args += ["-f", "cortex-debug/support/openocd-helpers.tcl"]
    for f in conf.get("configFiles", []):
        args += ["-f", f]
    return args + list(conf.get("serverArgs") or [])


def _free_ports(n):
    """連続した n 個の空きポートの先頭"""
    for _ in range(100):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        base = s.getsockname()[1]
        s.close()
        ok = True
        for p in range(base, base + n):
            t = socket.socket()
            try:
                t.bind(("127.0.0.1", p))
            except OSError:
                ok = False
            finally:
                t.close()
        if ok:
            return base
    raise RuntimeError("no free ports")


class _Reader:
    def __init__(self, stream):
        self.q = queue.Queue()
        self.lines = []
        threading.Thread(target=self._run, args=(stream,), daemon=True).start()

    def _run(self, stream):
        for raw in iter(stream.readline, b""):
            self.q.put(raw.decode("utf-8", "replace").rstrip("\r\n"))
        self.q.put(None)

    def wait(self, pred, timeout):
        deadline = time.monotonic() + timeout
        while True:
            rest = deadline - time.monotonic()
            if rest <= 0:
                return None
            try:
                line = self.q.get(timeout=rest)
            except queue.Empty:
                return None
            if line is None:
                return None
            self.lines.append(line)
            if pred(line):
                return line


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    class _ProcessEntry(ctypes.Structure):     # PROCESSENTRY32W
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]

    def processes():
        """動いているプロセス：{PID: (親の PID, MAME か)}"""
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        for f in (kernel32.Process32FirstW, kernel32.Process32NextW):
            f.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        snapshot = kernel32.CreateToolhelp32Snapshot(2, 0)      # TH32CS_SNAPPROCESS
        entry, found = _ProcessEntry(dwSize=ctypes.sizeof(_ProcessEntry)), {}
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            found[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile.lower() == "mame.exe")
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        kernel32.CloseHandle(snapshot)
        if os.getpid() not in found:
            raise DebugError("cannot get the list of processes")
        return found

    def _is_child(pid, parent):
        """pid が parent から起動されたか。Windows では、親が終わった後、その PID が別のプロセスに使われることが
        あるため、起動した時刻も調べる（関係のないプロセスを終わらせないため）"""
        times = []
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        for p in (parent, pid):
            handle = kernel32.OpenProcess(0x1000, False, p)     # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                return False
            t = [wintypes.FILETIME() for _ in range(4)]
            kernel32.GetProcessTimes(handle, *map(ctypes.byref, t))
            kernel32.CloseHandle(handle)
            times.append((t[0].dwHighDateTime, t[0].dwLowDateTime))
        return times[0] <= times[1]
else:
    def _is_child(pid, parent):
        return True

    def processes():
        """動いているプロセス：{PID: (親の PID, MAME か)}。終わって、親に確かめられていないもの（Z）は除く"""
        out = subprocess.run(["ps", "-A", "-o", "pid=", "-o", "ppid=", "-o", "stat=", "-o", "args="],
                             stdout=subprocess.PIPE, check=True).stdout.decode("utf-8", "replace")
        found = {}
        for line in out.splitlines():
            pid, ppid, stat, args = (line.split(None, 3) + [""])[:4]
            if not stat.startswith("Z"):
                # MAME を起動する run-cpm.sh とテストのスクリプトは、MAME に置き換わる（exec）前は sh として見える
                found[int(pid)] = (int(ppid), " rc2014pro -rompath " in args
                                   and os.path.basename(args.split()[0]) not in ("sh", "bash", "dash"))
        if os.getpid() not in found:
            raise DebugError("cannot get the list of processes")
        return found


def _descendants(pid):
    """pid の子孫のプロセス：{PID: MAME か}"""
    table, found, parents = processes(), {}, [pid]
    while parents:
        parent = parents.pop()
        for p, (ppid, mame) in table.items():
            if ppid == parent and p != parent and p not in found and _is_child(p, parent):
                found[p] = mame
                parents.append(p)
    return found


def kill_tree(pid, others=()):
    """pid のプロセスと、その子孫と others を終わらせる"""
    for p in [pid] + list({**dict.fromkeys(others), **_descendants(pid)}):
        try:
            os.kill(p, 9)
        except OSError:
            pass


def _mi_path(s):
    """MI の文字列のパスを、cortex-debug と同じく UTF-8 で読む（英語以外の文字は \\303 のような 8 進数で来る）"""
    data = re.sub(rb"\\([0-7]{3}|.)", lambda m: bytes([int(m.group(1), 8)]) if len(m.group(1)) == 3 else m.group(1),
                  s.encode("utf-8", "surrogateescape"))
    return data.decode("utf-8", "replace")


def free_port():
    """サーバーに渡せる空きポート"""
    return _free_ports(3)


def _listening_on_ipv6(port):
    """::1 の port が使われているか。IPv6 が使えない環境では、GDB も使わないので、使われているとみなす"""
    for number in (0, port):
        try:
            with socket.socket(socket.AF_INET6) as s:
                s.bind(("::1", number))
        except OSError:
            return True
    return False


class DebugSession:
    """cortex-debug と同じ形で、サーバーと GDB を動かす。

    IDE の操作は、cortex-debug（gdb.ts）が GDB に送る MI に置き換えて行う：
    続行 exec-continue、一時停止 exec-interrupt、ステップ exec-step / exec-next / exec-finish、
    ブレークポイント break-insert / break-delete、再起動と Reset device は
    止める → overrideRestartCommands → 続行（restartRequest）、停止は止める → break-delete →
    target-disconnect（disconnectRequest）。
    停止は (理由, ファイル名, 行, アドレス) で表す。操作を GDB が受け付けなければ DebugError にする。
    """

    def __init__(self, conf, cwd, env, log, server_path=None, search_dir=None, gdb_cwd=None, launcher=()):
        """gdb_cwd：GDB のカレントフォルダ（IDE ではスケッチのフォルダ）。既定は cwd
        launcher：サーバーを起動するコマンド。kill_ide で、IDE の代わりに終わらせる"""
        self.conf = dict(conf)
        if server_path:
            self.conf["serverpath"] = server_path
        if search_dir is not None:
            self.conf["searchDir"] = search_dir
        self.cwd, self.env = cwd, env
        self.slow_env = env       # MAME の起動が遅いときの環境変数（test-cpm.py の scenario_again が使う）
        self.gdb_cwd, self.launcher = gdb_cwd or cwd, list(launcher)
        self.logf = open(log, "ab")
        self.server = self.gdb = None
        self.pids = {}
        self.token = 0
        self.stopped = ""         # GDB が最後に知らせた停止
        self.bps = {}
        self.places = {}             # 行 → その行のブレークポイントを置いたアドレス

    def _log(self, text):
        self.logf.write((text + "\n").encode())
        self.logf.flush()

    def start(self, breakpoints=(), port=None):
        """サーバーを起動して GDB を接続し、ブレークポイントを置いて実行を始める。
        port は、サーバーに渡すポート（既定は空きポート）。エラーの文字列か None を返す"""
        conf = self.conf
        port = port or _free_ports(3)
        server_cmd = [conf["serverpath"]] + server_arguments(conf, port, self.cwd)
        self._log("$ %r" % server_cmd)
        self.server = subprocess.Popen(self.launcher + server_cmd, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, cwd=self.cwd, env=self.env)
        self.srv_out = _Reader(self.server.stdout)
        started = re.compile(conf.get("overrideGDBServerStartedRegex")
                             or r"Info\s:[^\n]*Listening on port \d+ for gdb connection", re.I)
        if self.srv_out.wait(lambda l: started.search(l), SERVER_TIMEOUT) is None:
            return ("the server did not report its start within %d seconds (cortex-debug gives up here)"
                    % SERVER_TIMEOUT)
        if not _listening_on_ipv6(port):
            return "not listening on port %d of IPv6 (::1) (connecting to localhost takes 2 more seconds on Windows)" % port
        # -nh は、テストだけの指定（利用者の .gdbinit を読まない）
        gdb_cmd = ([gdb_path_of(conf), "-nh", "-q", "--interpreter=mi2"]
                   + list(conf.get("debuggerArgs") or []) + [conf["executable"]])
        self._log("$ %r" % gdb_cmd)
        # IDE は、LC_ALL があると C に変えて GDB に引き継ぐ
        self.gdb = subprocess.Popen(gdb_cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, cwd=self.gdb_cwd, env=dict(self.env, LC_ALL="C"))
        self.out = _Reader(self.gdb.stdout)
        # gdb.ts の launch の流れ（cortex-debug 1.5.1 のログで確かめた順序）
        self.mi("gdb-version")
        self.mi("gdb-set target-async on")
        self.mi('interpreter-exec console "set print demangle on"')
        self.mi('interpreter-exec console "set print asm-demangle on"')
        r = self.mi("target-select extended-remote localhost:%d" % port, 120)
        # .gdb の接続後のフック（CP/M の起動待ち）が continue するので、^running も接続できた印
        if r is None or not re.match(str(self.token) + r"\^(connected|running)", r):
            return "GDB cannot connect (%s)" % r
        for c in conf.get("overrideLaunchCommands") or []:
            self.do(self._command(c))
        for path, line in breakpoints:
            self.add_breakpoint(path, line)
        if conf.get("runToEntryPoint"):
            self.do("break-insert -t --function %s" % conf["runToEntryPoint"])
        self.mi("exec-continue --all")
        return None

    @staticmethod
    def _command(c):
        """cortex-debug の COMMAND_MAP：- で始まれば MI、そうでなければ CLI"""
        if c.startswith("-"):
            return c[1:]
        return 'interpreter-exec console "%s"' % c.replace("\\", "\\\\").replace('"', '\\"')

    def mi(self, cmd, timeout=60):
        self.token += 1
        t = str(self.token)
        self._log("> %s-%s" % (t, cmd))
        self.gdb.stdin.write(("%s-%s\n" % (t, cmd)).encode())
        self.gdb.stdin.flush()
        line = self.out.wait(lambda l: l.startswith(t + "^"), timeout)
        self._flush()
        return line

    def do(self, cmd, timeout=60):
        """GDB が受け付けることを確かめて送る"""
        line = self.mi(cmd, timeout)
        if line is None or not re.match(r"\d+\^(done|running|connected)", line):
            raise DebugError("GDB rejected the command: %s: %s" % (cmd, line))
        return line

    def _flush(self):
        lines = list(self.out.lines)
        self.out.lines.clear()
        for l in lines:
            self._log("< " + l)
        for l in lines:           # IDE の「デバッグ コンソール」に、赤い字で表示される。起動の途中の警告は、MI の形ではない
            if (l.startswith('&"') or not re.match(r'\d*[\^*+=~@&]|\(gdb\)', l)) \
                    and re.search("warning|exception", l, re.I):
                raise DebugError("GDB showed a warning: %s" % l)

    def wait_stop(self, timeout):
        """次の停止を待つ。CP/M の起動待ち（D000h の一時ブレークポイント）での停止は、
        cortex-debug と同じく続行して数えない"""
        deadline = time.monotonic() + timeout
        while True:
            line = self.out.wait(lambda l: l.startswith("*stopped"),
                                 max(0.1, deadline - time.monotonic()))
            self._flush()
            if line is None:
                return None
            reason = re.search(r'reason="([^"]*)"', line)
            fname = re.search(r'file="([^"]*)"', line)
            full = re.search(r'fullname="([^"]*)"', line)
            if full and not os.path.exists(_mi_path(full.group(1))):
                # cortex-debug は、このときソースを表示しない
                self._log("no source file: %r" % _mi_path(full.group(1)))
                fname = None
            lno = re.search(r'line="(\d+)"', line)
            addr = re.search(r'addr="(0x[0-9a-fA-F]+)"', line)
            self.stopped = line
            stop = (reason.group(1) if reason else "",
                    os.path.basename(fname.group(1)) if fname else None,
                    int(lno.group(1)) if lno else None,
                    int(addr.group(1), 16) if addr else None)
            if stop[3] == 0xD000:
                # 再起動のときは .gdb のコマンドが続行済みで、受け付けられないことがある
                self.mi("exec-continue --thread 1")
                continue
            if stop[3] == 0 and not stop[0]:
                continue      # 接続の直後の停止
            return stop

    def add_breakpoint(self, path, line, condition=None):
        """置いたブレークポイントの行を返す（文のない行なら、GDB は次の文の行に置く）"""
        # cortex-debug と同じく、\ を \\ にして送る
        r = self.do('break-insert %s"%s:%d"' % ('-c "%s" ' % condition if condition else "",
                                                path.replace("\\", "\\\\"), line))
        self.bps[(os.path.basename(path), line)] = re.search(r'number="(\d+)"', r).group(1)
        self.places[line] = {int(addr, 16) for addr in re.findall(r'addr="(0x[0-9a-f]+)"', r)}
        found = re.findall(r'[{,]line="(\d+)"', r)
        return int(found[0]) if found else None

    def delete_breakpoint(self, path, line):
        self.do("break-delete %s" % self.bps.pop((os.path.basename(path), line)))

    def add_breakpoint_running(self, path, line):
        """実行中に置く（cortex-debug は止めてから置き、続行する）"""
        self.mi("exec-interrupt")
        self.out.wait(lambda l: l.startswith("*stopped"), 10)
        self._flush()
        self.add_breakpoint(path, line)
        self.cont()

    def cont(self):
        self.do("exec-continue --thread 1")

    def pause(self):
        self.mi("exec-interrupt")
        return self.wait_stop(10)

    def step(self, kind):
        """kind：exec-step（ステップイン）、exec-next（オーバー）、exec-finish（アウト）"""
        self.do("%s --thread 1" % kind)
        return self.wait_stop(30)

    def evaluate(self, expression, frame=0):
        """IDE の「ウォッチ式」（cortex-debug は var-create で調べる）。frame は「コールスタック」で選んだ関数の番号"""
        r = self.do("var-create --thread 1 --frame %d - * \"%s\"" % (frame, expression))
        return re.search(r'value="([^"]*)"', r).group(1)

    def evaluate_all(self, expression, frame=0):
        """構造体と配列の、中身も含めた値（IDE では、「ウォッチ式」の中身を開いて見るもの）"""
        r = self.do('data-evaluate-expression --thread 1 --frame %d "%s"' % (frame, expression))
        return re.sub(r"\\(.)", r"\1", re.search(r'value="((?:[^"\\]|\\.)*)"', r).group(1))

    def assign(self, name, value):
        """変数の値を変える（IDE の「変数」で値を書き換えたとき）"""
        var = re.search(r'name="([^"]*)"', self.do('var-create - * "%s"' % name)).group(1)
        self.do('var-assign %s "%s"' % (var, value))

    def read_memory(self, address, size):
        """IDE のメモリの表示：16 進数の文字列"""
        r = self.do('data-read-memory-bytes "%s" %d' % (address, size))
        return re.search(r'contents="([0-9a-f]*)"', r).group(1)

    def registers(self):
        """IDE の「Registers」：{名前: 値}"""
        names = re.search(r"register-names=\[(.*)\]", self.do("data-list-register-names")).group(1)
        names = re.findall(r'"([^"]*)"', names)
        r = self.do("data-list-register-values --skip-unavailable x")
        return {names[int(n)]: int(v, 16) for n, v in
                re.findall(r'number="(\d+)",value="(0x[0-9a-f]+)"', r)}

    def locals(self):
        r = self.mi("stack-list-variables --thread 1 --frame 0 --simple-values") or ""
        return dict(re.findall(r'name="([^"]*)",(?:arg="1",)?type="[^"]*",value="([^"]*)"', r))

    def variables(self, path):
        """IDE の「変数」の Global と、path のファイルの Static（{名前: 値} を 2 つ）。
        cortex-debug（symbols.ts）と同じく、GDB と同じ場所の objdump の出力から名前を調べる"""
        objdump = os.path.join(self.conf["toolchainPath"], self.conf["toolchainPrefix"] + "-objdump")
        objdump += ".exe" if os.name == "nt" else ""
        # 環境変数は IDE と同じ（Windows の objdump は、LANG などの文字コードでパスを読む）
        out = subprocess.run([objdump, "--syms", "-C", "-h", "-w", self.conf["executable"]], env=self.env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True).stdout
        found, file = ({}, {}), None
        for line in out.decode("utf-8", "replace").splitlines():
            m = re.match(r"([0-9a-f]{8})\s([lg !])([w ])([C ])([W ])([I ])([dD ])([FfO ])\s(.*?)\t"
                         r"([0-9a-f]+)\s(.*)$", line)
            if not m:
                continue
            if m.group(7) == "d" and m.group(8) == "f":
                file = os.path.normcase(os.path.normpath(m.group(11).strip()))
            elif m.group(8) == "O" and (m.group(2) == "g" or file == os.path.normcase(path)):
                name = m.group(11).strip()
                value = re.search(r'value="([^"]*)"', self.mi("var-create - * %s" % name) or "")
                found[m.group(2) == "l"][name] = value.group(1) if value else None
        return found

    def frames(self):
        r = self.mi("stack-list-frames --thread 1") or ""
        return [(os.path.basename(f), int(l)) for f, l in re.findall(r'file="([^"]*)",fullname="[^"]*",line="(\d+)"', r)]

    def stack(self):
        """IDE の「コールスタック」：[(関数, ファイル名, 行)]"""
        r = self.do("stack-list-frames --thread 1")
        return [(func, os.path.basename(f), int(l)) for func, f, l in
                re.findall(r'func="([^"]*)",file="([^"]*)",fullname="[^"]*",line="(\d+)"', r)]

    def addresses(self):
        """「コールスタック」の、関数ごとの、実行している（呼び出した所に戻る）アドレス"""
        return [int(a, 16) for a in re.findall(r'addr="(0x[0-9a-f]+)"', self.do("stack-list-frames --thread 1"))]

    def all_locals(self, frame=0):
        """IDE の「変数」の Local：[(名前, 値)]。配列・構造体は中身も調べる。frame は「コールスタック」で選んだ関数の番号"""
        r = self.do("stack-list-variables --thread 1 --frame %d --all-values" % frame)
        return [(name, re.sub(r"\\(.)", r"\1", value)) for name, value in
                re.findall(r'name="([^"]*)"(?:,arg="1")?,value="((?:[^"\\]|\\.)*)"', r)]

    def types(self):
        """IDE の「変数」の Local の型：[(名前, 型)]"""
        r = self.do("stack-list-variables --thread 1 --frame 0 --simple-values")
        return re.findall(r'name="([^"]*)"(?:,arg="1")?,type="([^"]*)"', r)

    def restart(self, running):
        """再起動・Reset device（gdb.ts の restartRequest）。実行中なら止めてから。"""
        if running:
            self.mi("exec-interrupt")
            self.out.wait(lambda l: l.startswith("*stopped"), 10)
            self._flush()
        for c in self.conf.get("overrideRestartCommands") or []:
            self.do(self._command(c), 60)
        self.do("exec-continue --all")

    def stop(self, running):
        """停止ボタン（gdb.ts の disconnectRequest）。MAME と、起動したスクリプトがすべて終わることを
        確かめる。エラーの文字列か None を返す"""
        if running:
            self.mi("exec-interrupt")
            self.out.wait(lambda l: l.startswith("*stopped"), 10)
            self._flush()
        self.pids = _descendants(self.server.pid)
        if not any(self.pids.values()):
            return "MAME is not running before the stop"
        self.mi("break-delete")
        self.mi("target-disconnect")
        try:
            self.gdb.stdin.write(b"-gdb-exit\n")
            self.gdb.stdin.flush()
        except OSError:
            pass
        left = self._wait_end(self.pids)
        if left:
            return "MAME or its script is still running after the stop (PID: %s)" % left
        try:
            self.server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            return "the server script is still running after the stop"
        return None

    @staticmethod
    def _wait_end(pids, timeout=20):
        """プロセスが終わるのを待ち、残ったものの PID を返す"""
        deadline = time.monotonic() + timeout
        while True:
            left = sorted(set(pids) & set(processes()))
            if not left or time.monotonic() > deadline:
                return left
            time.sleep(0.2)

    def kill_mame(self):
        """MAME だけを終わらせる（ウィンドウを閉じる代わり）"""
        mames = [p for p, mame in _descendants(self.server.pid).items() if mame]
        if not mames:
            raise DebugError("MAME is not running")
        for p in mames:
            os.kill(p, 9)

    def kill_ide(self):
        """サーバーを起動した launcher だけを、急に終わらせ、残りも終わることを確かめる"""
        self.pids = _descendants(self.server.pid)
        if not any(self.pids.values()):
            return "MAME is not running before the IDE exits"
        self.server.kill()
        self.server.wait()
        left = self._wait_end(self.pids)
        return "MAME or its script is still running after the IDE exits (PID: %s)" % left if left else None

    def close(self):
        if self.gdb and self.gdb.poll() is None:
            self.gdb.kill()
        if self.server:
            kill_tree(self.server.pid, self.pids)
            self.server.wait()
            time.sleep(0.5)
            lines = list(self.srv_out.lines)
            for l in lines:
                self._log("server: " + l)
            self.logf.close()
            if sys.exc_info()[0] is None:        # ほかの失敗があれば、そちらを知らせる
                check_messages("MAME or its script", lines)
        self.logf.close()

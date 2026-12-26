# 追加の壊し方（mutate.py が読む）。id: (説明, [(ファイル, 前, 後)], 環境変数, 失敗すべき項目)
STEPS, OUT_, RUNTIME, EXPORT, EXIT = "デバッグ/1行ずつ", "デバッグ/ステップオーバーとステップアウト", "実行/Runtime", "エクスポート", "デバッグ/IDEが終わったとき"
P = T + 'cdb2elf.py'; G = T + 'mame-gdbserver.py'
UP = ["書き込み/BDOS/examples/HelloWorld", "書き込み/BDOS/examples/UserMain", "書き込み/multi_file-1"]
M.update({
 # デバッグを始めるたびに出る、GDB の警告
 'break-handler': ("_break_handler の名前がないという警告が出る", [(P, '[("_break_handler", 0x0008, 0, "none", False)]', '[]')], {}, ["デバッグ/コマンドライン", "デバッグ/操作"]),
 'tdesc': ("MAME のレジスタ定義を差し替えず、受け付けられないという警告が出る", [(G, "elif (self.request or b\"\").startswith(self.READ_DEFINITION):", "elif False:")], {}, ["デバッグ/操作"]),
 # 1 行ずつの実行・変数の値
 'unwinder': ("呼び出し元を GDB の推測に任せる", [(P, "gdb.unwinder.register_unwinder(None, Z80coreUnwinder(), replace=True)\n", "")], {}, [STEPS, OUT_]),
 'late-calls': ("掛け算などの呼び出しが、次の行に数えられる", [(P, "            if code.calls and i and self.codes[i - 1].sends:", "            if False:")], {}, [STEPS]),
 'djnz': ("GDB の djnz の取り違えを補わない", [(G, 'DJNZ, JP, CALL = b"10"', 'DJNZ, JP, CALL = b"xx"')], {}, [STEPS]),
 'tail-lib': ("末尾の標準ライブラリへの jp で、ソースのない所に止まる", [(G, "code.startswith(self.JP) and addr in self.tails", "False")], {}, [STEPS]),
 'pointer-call': ("ポインタで呼んだ関数にステップインで入れない", [(G, 'POINTERS = {b"e9": 3, b"dde9": 8, b"fde9": 9}', 'POINTERS = {}')], {}, [STEPS]),
 'stack-offset': ("スタックの変数の位置が 5 バイトずれる", [(P, "        return offset - (frame[0] if frame", "        return 5 + offset - (frame[0] if frame")], {}, [STEPS]),
 'arg-offset': ("スタックの引数の位置が 2 バイトずれる", [(P, "            return offset - 4 + (2 if self.big_return else 0)", "            return offset - 2 + (2 if self.big_return else 0)")], {}, [STEPS]),
 'cdb-offset': (".cdb のスタックの位置（SDCC が上書きした誤った値）を使う", [(P, 'self.info.stack.get(key, sym["offset"] if sym["offset"] > 0 else None)', 'sym["offset"]')], {}, [STEPS]),
 'spill': ("同じ場所を使い回す変数を区別しない", [(P, "            elif code.result == temp or self._cells(others) & self._cells(places):", "            elif code.result == temp:")], {}, [STEPS]),
 'loop-counter': ("while (--n) のカウンタを表示しない", [(P, "                looping[last] = state\n", "                pass\n")], {}, [STEPS]),
 'moved-copy': ("p++ の代入が最適化で消えた変数を表示しない", [(P, "                info.names[code.uses[0]] = info.names[code.result]\n", "                pass\n")], {}, [STEPS]),
 'inner-goto': ("ブロックの最後の行で、外側の同じ名前の変数を表示する", [(P, "                code.block = max(code.block, *blocks[code.line])\n", "                pass\n")], {}, [STEPS]),
 'blocks': ("ブロックの中の変数を、関数全体の変数にする", [(P, "            for block in sorted(b for b in declared if info and levels[b] > (1, 0)):", "            for block in ():")], {}, [STEPS]),
 'live': ("レジスタの変数を、別の値が入った後も表示する", [(P, "                elif regs[pair] & changed:\n                    keep = False\n", "")], {}, [STEPS]),
 'half': ("同じ組の別のレジスタが変わっただけで、変数の値を表示しない", [(P, "self._changed[addr] = {one} if one and pairs else {", "self._changed[addr] = {")], {}, [STEPS]),
 'late-scope': ("同じブロックの途中の宣言を、別のブロックとして扱う", [(P, "    return int(level), int(number or 0)", "    return int(level), 0")], {}, [STEPS]),
 'type-long': ("long を char として表示する", [(P, "        if base in BASE_TYPES:\n", "        base = 'SC' if base == 'SL' else base\n        if base in BASE_TYPES:\n")], {}, [STEPS]),
 'type-float': ("float を char として表示する", [(P, "        if base in BASE_TYPES:\n", "        base = 'SC' if base == 'SF' else base\n        if base in BASE_TYPES:\n")], {}, [STEPS]),
 'type-array': ("配列の要素数が 1 になる", [(P, "            count = int(head[2:-1])\n", "            count = 1\n")], {}, [STEPS]),
 'type-pointer': ("ポインタが void * になる", [(P, '            if not rest or rest.startswith("SV:"):\n                return self.die("voidptr", 2)', '            if True:\n                return self.die("voidptr", 2)')], {}, [STEPS]),
 'type-struct': ("構造体のメンバーの位置がずれる", [(P, "bytes([DW_OP_plus_uconst]) + uleb(offset)", "bytes([DW_OP_plus_uconst]) + uleb(offset + 1)")], {}, [STEPS]),
 'return-type': ("関数の戻り値の型を書く（ステップアウトで誤った戻り値が出る）", [('FUNCTYPE', '', '')], {}, [OUT_]),
 # プログラムの実行環境
 'sp': ("スタックを TPA の末尾に置かない", [(C, "\tld\tsp, (0x0006)\n", "\t; ld sp\n")], {}, [RUNTIME]),
 'ix': ("bdos() が IX を守らない", [(S + 'bdos.c', "        push ix\n", ""), (S + 'bdos.c', "        pop  ix\n", "")], {}, [RUNTIME]),
 # 成果物・書き込み
 'hex-empty': (".hex が空", [(T + 'sdcc.sh', '\tcp "$1" "$2"\n\t;;\nsize)', '\t: >"$2"\n\t;;\nsize)')], {}, [EXPORT]),
 'upload-noise': ("書き込みのときに、余計なエラーが表示される", [(T + 'run-cpm.sh', 'exec "$mame_cmd" rc2014pro \\\n', 'echo "ALSA lib: error" >&2\nexec "$mame_cmd" rc2014pro \\\n')], {}, UP),
 'midi': ("音の準備のエラーを防ぐ指定がない", [(T + 'run-cpm.sh', "\tset -- -midiprovider none \"$@\"\n", "\t:\n")], {}, UP),
 'alsa': ("OS の音の設定を使わない", [(T + 'run-cpm.sh', "\texport ALSA_CONFIG_DIR=/usr/share/alsa\n", "\t:\n")], {}, UP),
 # 開始と終了
 'parent': ("IDE が終わっても MAME が残る", [(G, "return not stopped.is_set() and parent.alive()", "return not stopped.is_set()"), (G, "            return os.getppid() == self.pid", "            return True")], {}, [EXIT]),
 'ipv6': ("GDB を IPv6 で待たない", [(G, '            self._listen(socket.AF_INET6, ("::1", port))\n', "            pass\n")], {}, ["デバッグ/ブレークポイントなし"]),
 # 取得の失敗
 'sha256': ("取得したツールの SHA256 を確かめない", [(T + 'fetch-tools.sh', '[ "$(sha256 "$tmp/dl/$name")" = "$hash" ] ||', 'true ||')], {}, ["取得の失敗/ツール"]),
 'tools-tmp': ("ツールの取得に失敗したとき、途中のファイルが残る", [(T + 'fetch-tools.sh', """trap 'chmod -R u+w "$tmp"; rm -rf "$tmp"' EXIT\n""", "")], {}, ["取得の失敗/ツール"]),
 'tools-ignore': ("ツールの取得の失敗を、成功にする", [(T + 'fetch-tools.sh', '|| die "ダウンロードできませんでした: ${package}（${url}）"', '|| exit 0')], {}, ["取得の失敗/ツール"]),
 'sha1': ("取得した ROM の SHA1 を確かめない", [(T + 'fetch-rc2014.sh', '\tcheck $rom_sha1 "$tmp/rom.bin" ||', '\ttrue ||')], {}, ["取得の失敗/ROM"]),
 'rom-tmp': ("ROM の取得の後、途中のファイルが残る", [(T + 'fetch-rc2014.sh', """trap 'rm -rf "$tmp"' EXIT\n""", "")], {}, ["取得の失敗/ROM"]),
 'rom-retry': ("サーバーが混んでいるとき、やり直さない", [(T + 'fetch-rc2014.sh', "--retry 6 ", "")], {}, ["取得の失敗/ROM"]),
 'rom-stop': ("ROM を取得できないとき、ビルドも失敗する", [(T + 'sdcc.sh', '\t\t\techo "sdcc.sh: 警告: ROM の取得に失敗しました: ${rom_dir}（書き込みのときに、もう一度取得します）" >&2\n', '\t\t\tdie "ROM の取得に失敗しました"\n')], {}, ["取得の失敗/ビルドと書き込み"]),
 'rom-silent': ("ROM を取得できないとき、何も表示しない", [(T + 'sdcc.sh', '\t\t\techo "sdcc.sh: 警告: ROM の取得に失敗しました: ${rom_dir}（書き込みのときに、もう一度取得します）" >&2\n', '\t\t\t:\n')], {}, ["取得の失敗/ビルドと書き込み"]),
 'disconnect': ("GDB を切断しても MAME が終わらない（hook-disconnect）", [(P, "define hook-disconnect\n  kill\nend\n", "")], {}, ["デバッグ/コマンドライン"]),
})
M['return-type'] = (M['return-type'][0], [
    (P, '    "func": (DW_TAG_subprogram, True,\n             [(DW_AT_name, DW_FORM_string),', '    "func": (DW_TAG_subprogram, True,\n             [(DW_AT_name, DW_FORM_string), (DW_AT_type, DW_FORM_ref4),'),
    (P, 'cu.die("func", name, fs, fe,', 'cu.die("func", name, cu.type_ref(rtype or "SV:S", 1), fs, fe,')], {}, [OUT_])
if not sys.platform.startswith('linux'):
    for k in ('midi', 'alsa'): del M[k]
if WIN:
    R1, S1, T1 = T + 'fetch-rc2014.ps1', T + 'sdcc.ps1', T + 'fetch-tools.ps1'
    warn = '                [Console]::Error.WriteLine("sdcc.ps1: warning: failed to download the ROM: $romdir (upload downloads it again)")\n'
    for k, e in {
        'hex-empty': [(S1, "Copy-Item -LiteralPath $rest[0] -Destination $rest[1] -Force\n        exit 0", "[IO.File]::WriteAllText($rest[1], '')\n        exit 0")],
        'upload-noise': [(T + 'run-cpm.ps1', "& $mame rc2014pro ", "[Console]::Error.WriteLine('sound: error')\n& $mame rc2014pro ")],
        'sha256': [(T1, '        throw "SHA256 does not match: $package ($url)"', '        $null = 1')],
        'tools-tmp': [(T1, "    if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force }", "    $null = 1")],
        'tools-ignore': [(T1, '            if ($i -ge 4) { throw "cannot download: $package ($url): $_" }', '            if ($i -ge 4) { exit 0 }')],
        'sha1': [(R1, 'if (-not (Test-Sha1 $t $romSha1)) { throw "SHA1 mismatch: 24886009.BIN" }', '')],
        'rom-tmp': [(R1, "} finally {\n    Remove-Item -LiteralPath $tmp -Recurse -Force\n}", "} finally {\n    $null = 1\n}")],
        'rom-retry': [(R1, "if ($i -gt 6 -or", "if ($true -or")],
        'rom-stop': [(S1, warn, "                exit 1\n")],
        'rom-silent': [(S1, warn, "                $null = 1\n")],
    }.items(): M[k] = (M[k][0], e) + M[k][2:]
    # Windows では、親のプロセスの終わりを別の方法で調べる
    M['parent'] = (M['parent'][0], [(G, "return not stopped.is_set() and parent.alive()", "return not stopped.is_set()")]) + M['parent'][2:]

R_, F_, X_, GS_ = T + "run-cpm.sh", T + "fetch-rc2014.sh", T + "mame-z80.xml", T + "mame-gdbserver.sh"
REG, SETL, SETR, SETM = "デバッグ/レジスタ", "設定/platform.local.txt", "設定/run-cpm", "設定/make"
M.update({
 # 1 行ずつの実行・変数の値（作り直した後のコード）
 'loop-copy': ("ループの前の代入が別の一時変数に写されると、変数の値を表示しない", [(P, "            if code.key in self.syncs:", "            if False:")], {}, [STEPS]),
 'incomplete': ("メモリーに書く命令が消えた代入の後も、古い値を表示する", [(P, "                    lost.add(code.key)\n", "                    pass\n")], {}, [STEPS]),
 'late-store': ("メモリーに書く命令が後ろに移ったとき、書く前から新しい値を表示する", [(P, "                    late.append((ranges[i][1], at))\n", "                    pass\n")], {}, [STEPS]),
 'dead-byte': ("使わないバイトの計算が消えたレジスタの値を表示する", [(P, "if state is fresh and not passed and not used <= self.alive(at) | written:", "if False:")], {}, [STEPS]),
 'narrow': ("上位のバイトの計算が消えた値を表示する", [(P, "            if self.info.sizes[temp] not in (None, sym[\"size\"]):\n                continue", "            if False:\n                continue")], {}, [STEPS]),
 'passed': ("使わない引数を表示しない", [(P, "passed = code.receives and not used & written", "passed = False and not used & written")], {}, ["デバッグ/操作"]),
 'passed-long': ("4 バイトの引数の、呼び出し元が入れないバイトを表示する", [(P, 'used <= set("ahlde") and len(used) <= 2', 'used <= set("ahlde")')], {}, [STEPS]),
 'overwrite': ("退避した場所に別の値が入った後も、古い値を表示する", [(P, "            lost, swap = overwritten(addr, insn), ", "            lost, swap = set(), ")], {}, [STEPS]),
 'merged': ("ループの先頭に戻る命令に、ループの後の行が付く", [(P, "        if self.merged is not None:\n            return self.merged\n", "        return []\n")], {}, [STEPS, "行の対応/Step", "行の対応/BdosInput"]),
 'endless': ("終わらないループの後の } で止まれない", [(P, "            if not any(gone & set(code.targets) for code in self.codes):\n                continue", "            if False:\n                continue")], {}, ["行の対応/HelloWorld"]),
 'stray': ("最適化で移った命令に、離れた行が付く", [(P, "            if kept[i]:\n                out.append(self.raw[order[i]])\n", "            if True:\n                out.append(code)\n")], {}, [STEPS, "行の対応/Step"]),
 'brace': ("文の後の宣言の変数が、関数の最後の } で消える", [(P, "found, end = levels[block][0] == 1, size", "found, end = False, size")], {}, [STEPS]),
 # 2026-12-26 に見つけた不具合
 'or-and': ("続けて書いた | の、途中の値を表示する", [(P, "            if state is fresh and self._combined(code, *r):", "            if False:")], {}, [STEPS]),
 'static-slot': ("初期値のある static 変数がある関数で、.cdb の誤った位置を使う", [(P, "            if any(not sym[\"onstack\"] and sym[\"space\"] != \"R\" for sym in self.symbols):", "            if False:")], {}, [STEPS]),
 'static-name': ("同じ名前の static 変数を区別しない", [(P, ' and not name.startswith("L") else name', ' else name')], {}, [STEPS]),
 'area-length': ("領域の長さを、関数の終わりの位置と取り違える", [(P, ' and not p[1].startswith("l__"):', ':')], {}, ["行の対応/LongArgs"]),
 'dump-order': ("中間コードを、ソースの順に並べない", [(P, "for _, line in sorted(part, key=lambda x: x[0])]", "for _, line in part]")], {}, [STEPS]),
 'unreachable': ("通らないコードを、前の関数のものとする", [(P, "if last is None or order < last or order == last != 0:", "if last is None or order == 1:")], {}, [STEPS]),
 'swap': ("レジスタを入れ替えた後の値を表示しない", [(P, '{"de": "hl", "hl": "de"} if insn[0] == 0xEB else {}', '{}')], {}, [STEPS]),
 'last-line': ("return や、最後の関数の呼び出しの行に止まらない", [(P, "            rows[end] = self.last_line(shown, ranges)\n", "            rows[end] = self.codes[-1].line\n")], {}, [STEPS, "デバッグ/末尾呼び出しの行"]),
 'block-end': ("ブロックが終わった後の if で、ブロックの変数がまだ見える", [(P, "if len(p) == 5 and p[4].isdigit() and read_level(p[3]) > (0, 0):", "if False:")], {}, [STEPS]),
 'block-range': ("文の後で宣言した変数が、内側のブロックで見えない", [(P, "        return range(block, last + 1)\n", "        return {code.block for code in self.raw if block <= code.block <= last}\n")], {}, [STEPS]),
 'jump-mark': ("ジャンプの前に集められた印の位置を直さない", [(P, "        info.move_marks()\n", "        pass\n")], {}, [STEPS]),
 'loop-entry': ("ジャンプ先が前と同じ行のとき、行をもう一度書かない", [(P, "        again |= {begin for code,", "        {begin for code,")], {}, [STEPS]),
 'late-memory': ("メモリーに置く変数への代入が終わる前に、次の行で止まる", [(P, "        self._move_marks_after_stores()\n", "")], {}, [STEPS]),
 'label-place': ("位置のないラベルの前では、条件が成り立たないときも if の中の行で止まる", [(P, "                known = next((j for j in range(end, len(self.codes)) if self.codes[j].key in self.addresses), end)\n", "                known = end\n")], {}, [STEPS, '行の対応/Step']),
 'join-line': ("ループを抜けた直後に、通っていない else の中の行で止まる", [(P, '            return code.label and (code.label not in loops or code.label.startswith(("_forcontinue_", "_docontinue_")))\n', "            return False\n")], {}, [STEPS, '行の対応/Step']),
 'pass-stop': ("ラベルの前に加わった命令で止まり、ラベルに来たときにブレークポイントで止まらない", [(P, "                    passing.add(begin)\n", "                    pass\n")], {}, ['デバッグ/ステップオーバーとステップアウト', '行の対応/Step']),
 'early-count': ("前の文の途中で ++ が終わっているときに、増えた後の値を表示する", [(P, "        for temp, begin, end in self.info.early.values():\n", "        for temp, begin, end in ():\n")], {}, [STEPS]),
 'shared-place': ("引数と同じ場所にあるほかの変数に代入した後も、引数の値を表示する", [(P, "or code.result in sharing if temp is None", "if temp is None")], {}, [STEPS]),
 'djnz-line': ("djnz で繰り返すループの行の、ジャンプを見ない", [(P, "(?:(?:djnz|j[pr])\\t", "(?:(?:j[pr])\\t")], {}, ['行の対応/Step']),
 'continue-line': ("for と do の、続きを実行しない所で、通っていない文の行で止まる", [(P, 'code.label.startswith(("_forcontinue_", "_docontinue_"))', "False")], {}, [STEPS, '行の対応/Step']),
 'merged-value': ("次の計算とまとめられた計算の後で、計算する前の値を表示する", [(P, "        if code.computes and begin == end and code.key not in self.info.early:\n", "        if False:\n")], {}, [STEPS]),
 'late-value': ("計算が終わる前に、スタックに残っている前の値を表示する", [(P, "return None if pending else at", "return at")], {}, [STEPS]),
 'static-old': ("関数の中の static 変数で、書かれなかった代入の後に、前の値を表示する", [(P, "for b, e in variables.fixed(sym)]", "for b, e in [(fs, fe)]]")], {}, [STEPS]),
 'inverted-jump': ("条件が逆のジャンプ 1 つになった if で、通っていない文の行で止まる", [(P, "            if code.targets and code.falls:\n                self._move_marks", "            if False:\n                self._move_marks")], {}, [STEPS, '行の対応/Step']),
 'removed-line': ("命令の消えた文のブレークポイントが、通っていない else の中に置かれる", [(P, "and not through and not leaves(i):", "and not through:")], {}, ['行の対応/Step']),
 'moved-code': ("ほかの所に移った計算の所で、違う行で止まる", [(P, "and self.raw[d].key not in here:", "and self.raw[d].key not in final:")], {}, [STEPS]),
 'loop-end': ("ループの最後のジャンプで、ブロックの変数が見えない", [(P, "zip(self.statements(), self.whole_ranges(size))", "zip(self.statements(), self.ranges())")], {}, [STEPS]),
 'djnz-value': ("djnz で繰り返すループの変数の値が見えない", [(P, "            if state is fresh and code.computes and r[0] == r[1]", "            if False and r[0] == r[1]")], {}, [STEPS]),
 'mixed-lines': ("2 つの文の命令が混ざった所で、前の文が終わる前に、後の文の行で止まる", [(P, "        early = self._early_parts(shown, ranges, entered)\n", "        early = set()\n")], {}, [STEPS, '行の対応/Step']),
 'user-level': ("変数を使っているブロックの深さを直さない", [(P, "                if user in marked and used in declared:", "                if False:")], {}, [STEPS]),
 'late-block': ("文の後の宣言の初期値を入れるコードを、その変数のブロックに入れない", [(P, "            while inner > block and i >= 0", "            while False and i >= 0")], {}, [STEPS]),
 'unused-block': ("コードのないブロックの変数も書く", [(P, "                if any(block == c.block or block in c.mentions for c in info.raw):", "                if True:")], {}, [STEPS]),
 'cast-copy': ("int の計算の結果をそのまま入れた変数を、次の行で表示しない", [(P, "(code.copies or code.casts)", "code.copies")], {}, [STEPS]),
 'self-copy': ("i = i; のある関数で、ビルドが終わらない", [(P, "if len(before_cast) == 1 and before_cast[0].key not in seen else None", "if len(before_cast) == 1 else None")], {}, ["ビルド/Step"]),
 # 型
 'schar': ("signed char の符号がない", [(P, '"SC": ("char", "unsigned char", DW_ATE_signed_char,', '"SC": ("char", "unsigned char", DW_ATE_unsigned_char,')], {}, [STEPS]),
 'bool': ("_Bool の型が違う", [(P, "            if size == 1 and not unsigned:\n", "            if False:\n")], {}, [STEPS]),
 'longlong': ("long long の型が違う", [(P, '        if base == "SI" and size == 8:', '        if False:')], {}, [STEPS]),
 'bitint': ("_BitInt の型が違う", [(P, '            return self._base("%s_BitInt(%d)" % ("unsigned " if unsigned else "", size * 8),', '            return self._base("%s_BitInt(%d)" % ("unsigned " if not unsigned else "", 8),')], {}, [STEPS]),
 # レジスタ
 'reg-swap': ("BC と DE が入れ替わる", [(X_, '<reg name="bc" ', '<reg name="xx" '), (X_, '<reg name="de" ', '<reg name="bc" '), (X_, '<reg name="xx" ', '<reg name="de" ')], {}, [REG]),
 'reg-shadow': ("BC' と DE' が入れ替わる", [(X_, "<reg name=\"bc'\" ", '<reg name="xx" '), (X_, "<reg name=\"de'\" ", "<reg name=\"bc'\" "), (X_, '<reg name="xx" ', "<reg name=\"de'\" ")], {}, [REG]),
 # 設定
 'set-romdir': ("platform.local.txt の ROM フォルダを使わない（書き込み）", [(R_, "\t--rom-dir=*) opt_rom_dir=${1#--rom-dir=} ;;", "\t--rom-dir=*) : ;;")], {}, [SETL]),
 'set-python': ("platform.local.txt の Python を使わない（書き込み）", [(R_, "\t--python=*) opt_python=${1#--python=} ;;", "\t--python=*) : ;;")], {}, [SETL]),
 'set-debug': ("platform.local.txt の MAME などを使わない（デバッグ）", [(GS_, "\t\t--mame=* | --rom-dir=* | --python=* | --default-mame=* | --default-python=*) opts=", "\t\t--default-mame=* | --default-python=*) opts=")], {}, [SETL]),
 'set-env': (".env の設定を make test に渡さない", [("Makefile", "export Z80CORE", "#export Z80CORE")], {}, [SETM]),
 'env-python': ("環境変数 Z80CORE_PYTHON を使わない", [(R_, "python=${opt_python:-${Z80CORE_PYTHON:-", "python=${opt_python:-${NONE:-")], {}, [SETR]),
 'env-mame': ("環境変数 Z80CORE_MAME を使わない", [(R_, "mame_cmd=${opt_mame:-${Z80CORE_MAME:-", "mame_cmd=${opt_mame:-${NONE:-")], {}, [SETR]),
 'env-romdir': ("環境変数 Z80CORE_ROM_DIR を使わない", [(R_, 'elif [ -n "${Z80CORE_ROM_DIR:-}" ]; then', 'elif false; then'), (F_, "default_dir=${Z80CORE_ROM_DIR:-$default_dir}", "")], {}, [SETR]),
 'env-first': ("オプションより環境変数を優先する", [(R_, "python=${opt_python:-${Z80CORE_PYTHON:-", "python=${Z80CORE_PYTHON:-${opt_python:-")], {}, [SETR]),
 'menu-debug': ("メニューの選択で、デバッグの設定が変わる", [("z80/boards.txt", "cpm.menu.mamedebug.builtin.upload.mame_flags=-debug\n", "cpm.menu.mamedebug.builtin.upload.mame_flags=-debug\ncpm.menu.mamedebug.builtin.debug.cortex-debug.custom.gdbTarget=localhost:1\n")], {}, ["設定/メニュー"]),
 'no-dump': ("中間コードをビルドフォルダに残さない", [("z80/platform.txt", "compiler.c.debug_flags=--debug --i-code-in-asm --dump-i-code", "compiler.c.debug_flags=--debug --i-code-in-asm")], {}, ["エクスポート"]),
 # 取得
 'both-sha': ("取得したディスクイメージの SHA1 を確かめない", [(F_, '\tcheck $systrack_sha1 "$tmp/systrack.bin" || {', '\ttrue || {'), (F_, '\tcheck $img_zip_sha1 "$tmp/img.zip" || {', '\ttrue || {')], {}, ["取得の失敗/ROM"]),
})

if WIN:
    N1 = T + 'run-cpm.ps1'
    for k, e in {
        'set-romdir': [(N1, "{ $optRomDir = $a.Substring(10) }", "{ $null = 1 }")],
        'set-python': [(N1, "{ $optPython = $a.Substring(9) }", "{ $null = 1 }")],
        'set-debug': [(T + 'mame-gdbserver.ps1', "$a.StartsWith('--mame=') -or $a.StartsWith('--rom-dir=') -or $a.StartsWith('--python=') -or", "")],
        'env-python': [(N1, "$python = @($env:Z80CORE_PYTHON)", "$python = @($defaultPython)")],
        'env-mame': [(N1, "$mame = $env:Z80CORE_MAME", "$mame = ''")],
        'env-romdir': [(N1, "    $romdir = $env:Z80CORE_ROM_DIR\n", "    $romdir = Join-Path $env:LOCALAPPDATA 'Z80Core\\roms'\n")],
        'env-first': [(N1, "if ($optPython) {\n", "if ($optPython -and -not $env:Z80CORE_PYTHON) {\n")],
        'both-sha': [(R1, 'if (-not (Test-Sha1 $zip $imgZipSha1)) { throw "SHA1 mismatch: CPM Inc Transient Apps SIO2.img.zip" }', ''),
                     (R1, 'if (-not (Test-Sha1 $t $systrackSha1)) { throw "SHA1 mismatch: CP/M system track" }', '')],
    }.items(): M[k] = (M[k][0], e) + M[k][2:]
    del M['set-env']

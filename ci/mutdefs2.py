# 追加の壊し方（mutate.py が読む）。id: (説明, [(ファイル, 前, 後)], 環境変数, 失敗すべき項目)
STEPS, OUT_, RUNTIME, EXPORT, EXIT = "デバッグ/1行ずつ", "デバッグ/ステップオーバーとステップアウト", "実行/Runtime", "エクスポート", "デバッグ/IDEが終わったとき"
P = T + 'cdb2elf.py'; G = T + 'mame-gdbserver.py'
UP = ["書き込み/BDOS/examples/HelloWorld", "書き込み/BDOS/examples/UserMain", "書き込み/multi_file-1"]
M.update({
 # 1 行ずつの実行・変数の値
 'unwinder': ("呼び出し元を GDB の推測に任せる", [(P, "gdb.unwinder.register_unwinder(None, Z80coreUnwinder(), replace=True)\n", "")], {}, [STEPS, OUT_]),
 'late-calls': ("掛け算などの呼び出しが、次の行に数えられる", [(P, "        for line, begin, end in info.late_calls() if info else ():", "        for line, begin, end in ():")], {}, [STEPS]),
 'djnz': ("GDB の djnz の取り違えを補わない", [(G, 'DJNZ, JP, CALL = b"10"', 'DJNZ, JP, CALL = b"xx"')], {}, [STEPS]),
 'tail-lib': ("末尾の標準ライブラリへの jp で、ソースのない所に止まる", [(G, "code.startswith(self.JP) and addr in self.tails", "False")], {}, [STEPS]),
 'pointer-call': ("ポインタで呼んだ関数にステップインで入れない", [(G, 'POINTERS = {b"e9": 3, b"dde9": 8, b"fde9": 9}', 'POINTERS = {}')], {}, [STEPS]),
 'stack-offset': ("スタックの変数の位置が 5 バイトずれる", [(P, "        return offset - (frame[0] if frame", "        return 5 + offset - (frame[0] if frame")], {}, [STEPS]),
 'arg-offset': ("スタックの引数の位置が 2 バイトずれる", [(P, "            return offset - 4 + (2 if self.big_return else 0)", "            return offset - 2 + (2 if self.big_return else 0)")], {}, [STEPS]),
 'cdb-offset': (".cdb のスタックの位置（SDCC が上書きした誤った値）を使う", [(P, 'self.info.stack.get(key, sym["offset"] if sym["offset"] > 0 else None)', 'sym["offset"]')], {}, [STEPS]),
 'spill': ("同じ場所を使い回す変数を区別しない", [(P, "                    self._cells(others) & self._cells(places):", "                    False:")], {}, [STEPS]),
 'loop-counter': ("while (--n) のカウンタを表示しない", [(P, "                looping[last] = state\n", "                pass\n")], {}, [STEPS]),
 'moved-copy': ("p++ の代入が最適化で消えた変数を表示しない", [(P, "                info.names[code.uses[0]] = info.names[code.result]\n", "                pass\n")], {}, [STEPS]),
 'inner-goto': ("ブロックの最後の行で、外側の同じ名前の変数を表示する", [(P, "                code.block = max(code.block, *blocks[code.line])\n", "                pass\n")], {}, [STEPS]),
 'blocks': ("ブロックの中の変数を、関数全体の変数にする", [(P, "                if info and sym[\"level\"] >= (2, 0):", "                if False:")], {}, [STEPS]),
 'live': ("レジスタの変数を、別の値が入った後も表示する", [(P, "                elif regs[pair] & changed:\n                    keep = False\n", "")], {}, [STEPS]),
 'half': ("同じ組の別のレジスタが変わっただけで、変数の値を表示しない", [(P, "self._changed[addr] = {one} if one and pairs else {", "self._changed[addr] = {")], {}, [STEPS]),
 'loop-copy': ("ループの前の代入が別の一時変数に写されると、ループの後で変数の値を表示しない", [(P, "copied.get((name, code.line), code.key)", "code.key")], {}, [STEPS]),
 'scope-level': ("途中で宣言した変数のブロックに入ると、外側の変数が一覧から消える", [(P, "                info.levels.update({sym[\"block\"]: sym[\"level\"] for sym in symbols if sym[\"block\"]})", "                pass")], {}, [STEPS]),
 'late-scope': ("同じブロックの途中の宣言を、別のブロックとして扱う", [(P, "    return int(level), int(number or 0)", "    return int(level), 0")], {}, [STEPS]),
 'stale-copy': ("変数の新しい値が別の場所に入った後も、古い場所を表示する", [(P, "            elif code.result in temps and others != places or code.result == temp or \\\n", "            elif code.result == temp or \\\n")], {}, [STEPS]),
 'incomplete': ("最適化で消えた代入の後も、古い値を表示する", [(P, " or not complete and addr not in needed:", ":")], {}, [STEPS]),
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

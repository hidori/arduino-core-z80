/*
 * HelloWorld
 *
 * setup() で文字列を表示する。
 * 文字列の表示は、basic.h が未実装のため BDOS（機能 9：文字列出力）を直接呼ぶ。
 * 引数 s（'$' 終端の文字列）は HL で渡され、DE に移して BDOS に渡す。
 *
 * 注意：SDCC はインラインアセンブラ内の非 ASCII 文字を正しく扱えないため、
 * __asm ～ __endasm の中にはコメントを含め ASCII 文字だけを書く。
 */

static void bdos_print(const char *s) __naked
{
    (void)s;
    __asm
        ex  de, hl
        ld  c, #9
        jp  5
    __endasm;
}

void setup(void)
{
    bdos_print("HELLO, CP/M!\r\n$");
}

void loop(void)
{
}

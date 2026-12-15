/*
 * UserMain
 *
 * スケッチで main() を定義した場合、Core のデフォルト main() は使われない。
 * main() から戻ると CP/M に戻る。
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

void main(void)
{
    bdos_print("USER MAIN\r\n$");
}

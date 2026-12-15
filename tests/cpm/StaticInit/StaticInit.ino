/*
 * StaticInit
 *
 * 静的変数の初期化（初期値あり・なし）を確認する。
 * 文字の出力は BDOS（機能 2：コンソール出力）を直接呼ぶ。引数 c は A で渡される。
 */

static void bdos_putc(char c) __naked
{
    (void)c;
    __asm
        ld  e, a
        ld  c, #2
        jp  5
    __endasm;
}

static void print(const char *s)
{
    while (*s) {
        bdos_putc(*s++);
    }
}

static int zero;
static int answer = 42;
static char buffer[16];

void main(void)
{
    print(zero == 0 ? "ZERO OK\r\n" : "ZERO NG\r\n");
    print(answer == 42 ? "INIT OK\r\n" : "INIT NG\r\n");
    print(buffer[15] == 0 ? "BUFFER OK\r\n" : "BUFFER NG\r\n");
}

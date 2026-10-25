/*
 * StaticInit
 *
 * 静的変数の初期化（初期値あり・なし）を確認する。
 *
 * メモリの中身がたまたま初期値と同じでも合格にならないように、変数を書き換えてから、
 * プログラムの先頭（0100h）に戻って、もう一度確認する。
 */

#include <bdos.h>

/* 2 回目かどうかの印。静的変数ではない場所（コマンド行の引数の文字数。引数がなければ 0）に置く */
#define AGAIN (*(volatile unsigned char *)0x0080)

static void print(const char *s)
{
    while (*s) {
        c_write(*s++);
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

    if (AGAIN == 0) {
        AGAIN = 1;
        print("AGAIN\r\n");
        zero = 1;
        answer = 1;
        buffer[15] = 1;
        ((void (*)(void))0x0100)();
    }
}

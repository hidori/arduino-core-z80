/*
 * LongArgs
 *
 * 引数を取り除いてから戻る（SDCC が終わりの印を付けない）、256 バイト以上の関数が、プログラムの終わりの近くにあるとき。
 *
 * リンカのシンボルのうち l__CODE は、アドレスではなくプログラムの長さで、終わりの 256 バイト手前（0100h から始まるため）の
 * アドレスと同じ値になる。これをアドレスと取り違えると、関数がその手前で終わっていることになる。
 */

#include <bdos.h>

static void line(const char *name, unsigned int value, unsigned char width, char end)
{
    char text[6] = "00000";
    unsigned char i = 5;

    while (*name) {
        c_write(*name++);
    }
    c_write('=');
    while (value) {
        i--;
        text[i] = '0' + value % 10;
        value /= 10;
    }
    if (width > 5) {
        width = 5;
    }
    for (i = 5 - width; i < 5; i++) {
        c_write(text[i]);
    }
    if (end) {
        c_write(end);
    }
    c_write('\r');
    c_write('\n');
}

void setup(void)
{
    line("ONE", 1, 1, 0);
    line("TWO", 65432, 9, '.');
    p_termcpm();
}

void loop(void)
{
}

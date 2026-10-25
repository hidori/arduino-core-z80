/*
 * BdosOutput
 *
 * bdos.h の出力系とシステム系の関数を確認する。
 *   c_write（機能 2）、c_writestr（機能 9）、c_rawio の出力（機能 6）、
 *   bdos（汎用の呼び出し）、s_bdosver（機能 12）
 */

#include <bdos.h>

static void print(const char *s)
{
    while (*s) {
        c_write(*s++);
    }
}

static void print_hex4(unsigned int v)
{
    static const char digits[] = "0123456789ABCDEF";
    c_write(digits[(v >> 12) & 15]);
    c_write(digits[(v >> 8) & 15]);
    c_write(digits[(v >> 4) & 15]);
    c_write(digits[v & 15]);
}

void main(void)
{
    print("WRITE OK\r\n");
    c_writestr("WRITESTR OK\r\n$");

    c_rawio('R');
    c_rawio('A');
    c_rawio('W');
    c_rawio('\r');
    c_rawio('\n');

    bdos(2, 'B');
    bdos(9, (unsigned int)"DOS OK\r\n$");

    print("VERSION=");
    print_hex4(s_bdosver());
    print("\r\n");
}

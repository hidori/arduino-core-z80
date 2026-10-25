/*
 * BdosInput
 *
 * bdos.h の入力系の関数を確認する。
 *   c_stat（機能 11）、c_rawio の入力（機能 6）、c_read（機能 1）、c_readstr（機能 10）
 *
 * テストは READY の表示を待ってから input.txt の内容を送る。
 * そのため READY を表示する前は、入力がない状態になっている。
 */

#include <bdos.h>

static void print(const char *s)
{
    while (*s) {
        c_write(*s++);
    }
}

void main(void)
{
    static unsigned char buf[2 + 10];
    char c;
    unsigned char i;

    print(c_stat() == 0 ? "STAT OK\r\n" : "STAT NG\r\n");
    print(c_rawio(0xFF) == 0 ? "RAWIO EMPTY OK\r\n" : "RAWIO EMPTY NG\r\n");
    print("READY\r\n");

    /* c_rawio：入力を待たず、入力がなければ 0 を返すので、0 以外になるまで繰り返す。 */
    while ((c = c_rawio(0xFF)) == 0) {
    }
    print("RAWIO=");
    c_write(c);
    print("\r\n");

    /*
     * c_stat で入力が来るまで待ってから、c_read で読む（入力した文字が表示される）。
     * c_stat は入力された文字を BDOS 内に先読みするため、続けて読むときは
     * c_rawio ではなく c_read を使う（c_rawio では先読みした文字を読めない）。
     */
    while (c_stat() == 0) {
    }
    c = c_read();
    print("\r\nREAD=");
    c_write(c);
    print("\r\n");

    /* c_readstr：最大 10 文字の行入力。 */
    buf[0] = 10;
    c_readstr(buf);
    print("\r\nLINE=");
    for (i = 0; i < buf[1]; i++) {
        c_write(buf[2 + i]);
    }
    print("\r\nLEN=");
    c_write('0' + buf[1]);
    print("\r\n");
}

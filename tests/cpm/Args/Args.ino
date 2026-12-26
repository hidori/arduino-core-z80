/*
 * Args
 *
 * コマンド行の引数。0080h に文字数、0081h から文字列がある（command.txt の引数で実行する）。
 */

#include <bdos.h>

void setup(void)
{
    const char *tail = (const char *)0x80;
    unsigned char n = *tail++;

    c_write('0' + n);
    c_write(':');
    while (n--) {
        c_write(*tail++);
    }
    c_writestr("\r\n$");
    p_termcpm();
}

void loop(void)
{
}

/*
 * Loop
 *
 * Core のデフォルト main() が、setup() を 1 回だけ呼び、その後 loop() を繰り返し呼ぶことを確認する。
 */

#include <bdos.h>

static char count = '0';

void setup(void)
{
    c_writestr("SETUP\r\n$");
}

void loop(void)
{
    count++;
    c_writestr("LOOP $");
    c_write(count);
    c_writestr("\r\n$");
    if (count == '3') {
        p_termcpm();
    }
}

/*
 * HelloWorld
 *
 * setup() で文字列を表示する（BDOS 機能 9：'$' で終わる文字列の出力）。
 */

#include <bdos.h>

void setup(void)
{
    c_writestr("HELLO, CP/M!\r\n$");
}

void loop(void)
{
}

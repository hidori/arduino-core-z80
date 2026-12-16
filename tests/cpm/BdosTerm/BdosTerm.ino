/*
 * BdosTerm
 *
 * p_termcpm（機能 0）でプログラムが終了し、CP/M に戻ることを確認する。
 */

#include <bdos.h>

void setup(void)
{
    c_writestr("TERM\r\n$");
    p_termcpm();
    c_writestr("NOT REACHED\r\n$");
}

void loop(void)
{
    c_writestr("LOOP\r\n$");
}

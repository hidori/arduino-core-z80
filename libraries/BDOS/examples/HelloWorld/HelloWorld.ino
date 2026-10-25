/*
 * HelloWorld（Generic CP/M）
 *
 * 文字列を表示して、CP/M に戻る。
 *
 * bdos.h の関数で、CP/M の BDOS（システムコール）を呼ぶ。
 *   c_writestr：'$' で終わる文字列を出力する（BDOS 機能 9）
 *   p_termcpm ：プログラムを終了して CP/M に戻る（BDOS 機能 0）
 */

#include <bdos.h>

void setup(void)
{
    c_writestr("HELLO, CP/M!\r\n$");
    p_termcpm();
}

void loop(void)
{
}

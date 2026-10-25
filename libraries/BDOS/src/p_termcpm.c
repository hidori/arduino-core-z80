/*
 * p_termcpm.c
 *
 * BDOS 機能 0：プログラムの終了。
 */

#include "bdos.h"

void p_termcpm(void)
{
    bdos(0, 0);
}

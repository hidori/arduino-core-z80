/*
 * c_writestr.c
 *
 * BDOS 機能 9：文字列の出力。
 */

#include "bdos.h"

void c_writestr(const char *s)
{
    bdos(9, (unsigned int)s);
}

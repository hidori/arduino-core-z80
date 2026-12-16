/*
 * c_write.c
 *
 * BDOS 機能 2：コンソール出力。
 */

#include "bdos.h"

void c_write(char c)
{
    bdos(2, (unsigned char)c);
}

/*
 * c_readstr.c
 *
 * BDOS 機能 10：行入力。
 */

#include "bdos.h"

void c_readstr(unsigned char *buf)
{
    bdos(10, (unsigned int)buf);
}

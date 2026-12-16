/*
 * c_read.c
 *
 * BDOS 機能 1：コンソール入力。
 */

#include "bdos.h"

char c_read(void)
{
    return (char)bdos(1, 0);
}

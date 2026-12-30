/*
 * s_bdosver.c
 *
 * BDOS 機能 12：バージョン番号。
 */

#include "bdos.h"

unsigned int s_bdosver(void)
{
    return bdos(12, 0);
}

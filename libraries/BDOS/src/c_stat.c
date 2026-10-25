/*
 * c_stat.c
 *
 * BDOS 機能 11：コンソールの入力状態。
 */

#include "bdos.h"

unsigned char c_stat(void)
{
    return (unsigned char)bdos(11, 0);
}

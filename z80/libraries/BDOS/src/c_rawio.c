/*
 * c_rawio.c
 *
 * BDOS 機能 6：コンソールの直接入出力。
 */

#include "bdos.h"

char c_rawio(unsigned char e)
{
    return (char)bdos(6, e);
}

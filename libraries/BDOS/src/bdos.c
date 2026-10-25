/*
 * bdos.c
 *
 * BDOS の汎用呼び出し。BDOS（0005h）を C = func、DE = de で呼ぶ。
 *
 * SDCC の呼び出し規約（sdcccall(1)）では、func は A、de は DE で渡され、
 * 16 ビットの戻り値は DE で返す。BDOS の結果は HL に入る。
 * BDOS や BIOS が IX・IY を変更しても困らないよう、呼び出しの前後で退避する。
 *
 * 注意：SDCC はインラインアセンブラ内の非 ASCII 文字を正しく扱えないため、
 * __asm ～ __endasm の中にはコメントを含め ASCII 文字だけを書く。
 */

#include "bdos.h"

unsigned int bdos(unsigned char func, unsigned int de) __naked
{
    (void)func;
    (void)de;
    __asm
        ld   c, a
        push ix
        push iy
        call 5
        pop  iy
        pop  ix
        ex   de, hl
        ret
    __endasm;
}

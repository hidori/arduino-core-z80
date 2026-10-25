/*
 * Registers
 *
 * すべてのレジスタに違う値を入れて check() を呼ぶ。デバッガの「Registers」で、レジスタの名前と値の対応を確かめる。
 *
 * インラインアセンブラの中には、ASCII 文字だけを書く。
 */

#include <bdos.h>

volatile unsigned char done;

void check(void)
{
    done = 1;
}

void load(void) __naked
{
    __asm
        push ix
        ld   hl, #0x1112
        push hl
        pop  af
        .db  0x08           ; ex af, af with the prime
        ld   bc, #0x2122
        ld   de, #0x3132
        ld   hl, #0x4142
        exx
        ld   hl, #0x5152
        push hl
        pop  af
        ld   bc, #0x6162
        ld   de, #0x7172
        ld   hl, #0x8182
        ld   ix, #0x9192
        ld   iy, #0xa1a2
        call _check
        pop  ix
        ret
    __endasm;
}

void setup(void)
{
    load();
    c_writestr(done ? "DONE\r\n$" : "NG\r\n$");
    p_termcpm();
}

void loop(void)
{
}

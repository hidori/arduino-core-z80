/*
 * Runtime
 *
 * スタートアップと bdos() の、ほかのテストでは違いが出ないことを確かめる。
 *
 * - スタックを TPA の上端に置く。CCP から渡されるスタックは小さく（8 段）、使うと CCP を壊すことがある。
 * - bdos() は、BDOS や BIOS が IX・IY を変えても、呼び出し元の値を保つ。テストに使う CP/M は IX・IY を
 *   変えないので、BDOS の入り口（0005h の jp）を、IX・IY を変えてから BDOS に飛ぶものに差し替えて確かめる。
 *
 * インラインアセンブラの中には、ASCII 文字だけを書く。
 */

#include <bdos.h>

#define BDOS_ENTRY (*(volatile unsigned int *)0x0006)

static unsigned int entry;

static void print(const char *s)
{
    while (*s) {
        c_write(*s++);
    }
}

/* 呼び出し元の SP */
static unsigned int stack_pointer(void) __naked
{
    __asm
        ld   hl, #2
        add  hl, sp
        ex   de, hl
        ret
    __endasm;
}

static void changing_bdos(void) __naked
{
    __asm
        ld   ix, #0
        ld   iy, #0
        ld   hl, (_entry)
        jp   (hl)
    __endasm;
}

/* IX・IY に値を入れて bdos(11, 0) を呼び、どちらかが変わっていれば 0 以外を返す */
static unsigned char changed(void) __naked
{
    __asm
        push ix
        ld   ix, #0x1234
        ld   iy, #0x5678
        ld   a, #11
        ld   de, #0
        call _bdos
        push ix
        pop  hl
        ld   bc, #0x1234
        or   a, a
        sbc  hl, bc
        jr   nz, 00001$
        push iy
        pop  hl
        ld   bc, #0x5678
        or   a, a
        sbc  hl, bc
    00001$:
        pop  ix
        ld   a, #0
        ret  z
        inc  a
        ret
    __endasm;
}

void main(void)
{
    unsigned int used = BDOS_ENTRY - stack_pointer();
    print(used < 64 ? "STACK OK\r\n" : "STACK NG\r\n");

    entry = BDOS_ENTRY;
    BDOS_ENTRY = (unsigned int)changing_bdos;
    print(changed() ? "IX IY NG\r\n" : "IX IY OK\r\n");
    BDOS_ENTRY = entry;
}

/*
 * unsigned int sum(unsigned char *data);
 * COUNT バイトの合計を返す。引数は HL、戻り値は DE（SDCC の呼び出し規約）
 */

#include <binary.h>		/* Core のヘッダー */
#include <iso646.h>		/* SDCC のヘッダー。and などのマクロ */
#include "values.h"

	.module	sum
	.globl	_sum
	.globl	_defined

	.area	_CODE

_sum::
	ld	de, #0		; アセンブラのコメント（don't のような ' があってもよい）
	ld	b, #COUNT	// C++ の形のコメント
1$:
	ld	a, e
	add	a, (hl)
	ld	e, a
	jr	nc, 2$
	inc	d
2$:
	inc	hl
	djnz	1$
	ret

/* SDCC と Core のマクロ */
_defined::
#if defined(__SDCC) and defined(__SDCC_z80) and defined(ARDUINO) and defined(ARDUINO_ARCH_Z80) \
	and defined(ARDUINO_CPM) and F_CPU == 7372800L
	.db	B1
#else
	.db	0
#endif

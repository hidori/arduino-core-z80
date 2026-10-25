/*
 * エラーは、このファイルの行で示される
 */
#include <binary.h>
#define VALUE B1

	.area	_CODE
_broken::
	ld	a, #VALUE
	nosuch	a
	ret

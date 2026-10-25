	.module	message
	.globl	_asm_message

	.area	_CODE
_asm_message::
	ld	de, #text
	ld	c, #9
	jp	0x0005
text:
	.ascii	"ASM OK"
	.db	13, 10
	.ascii	"$"

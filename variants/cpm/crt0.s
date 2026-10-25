;
; Generic CP/M 用スタートアップ（.COM）
;
; CP/M 2.2 では、.COM ファイルは TPA の先頭 0100h にロードされ、0100h から実行される。
; 0006h-0007h には BDOS のエントリアドレス（TPA の上端 + 1）が入っている。
; 0000h へのジャンプでウォームブートし、CCP に戻る。
;
; Arduino CLI が自動でコンパイルしないよう、拡張子は小文字の .s とし、
; platform.txt のリンク前フックでアセンブルする。
;
; 静的変数の初期化（_DATA を 0 で埋める処理と、_INITIALIZER のコピー）は、
; SDCC の device/lib/z80/crt0.s と同じ処理である。
;   Copyright (C) 2000, Michael Hope
;   Copyright 2026 Hiroaki SHIBUKI
; このファイルのライセンスは、SDCC の crt0.s と同じ GPL-2.0-or-later とリンク例外
; （GPL-2.0 の本文は、同じフォルダの COPYING）。
;   As a special exception, if you link this library with other files,
;   some of which are compiled with SDCC, to produce an executable,
;   this library does not by itself cause the resulting executable to
;   be covered by the GNU General Public License. This exception does
;   not however invalidate any other reasons why the executable file
;   might be covered by the GNU General Public License.
;
	.module	crt0
	.globl	_main

	; エリアの並び順を定める。
	; ファイルに含まれる部分（コードと初期値）を先に、RAM のみの部分を後に置く。
	; crt0 はリンク時に先頭に置かれるため、_CODE の先頭（0100h）がエントリになる。
	.area	_CODE
	.area	_HOME
	.area	_INITIALIZER
	.area	_GSINIT
	.area	_GSFINAL

	.area	_DATA
	.area	_INITIALIZED
	.area	_BSEG
	.area	_BSS
	.area	_HEAP

	.area	_CODE
init:
	; スタックを TPA の上端に置く。
	ld	sp, (0x0006)

	; 初期値なしの静的変数（_DATA）を 0 で埋める。
	; CP/M はロード時にメモリをクリアしないため。
	ld	bc, #l__DATA
	ld	a, b
	or	a, c
	jr	z, 1$
	ld	hl, #s__DATA
	ld	(hl), #0
	dec	bc
	ld	a, b
	or	a, c
	jr	z, 1$
	ld	e, l
	ld	d, h
	inc	de
	ldir
1$:
	; 初期値ありの静的変数（_INITIALIZED）へ初期値（_INITIALIZER）をコピーする。
	ld	bc, #l__INITIALIZER
	ld	a, b
	or	a, c
	jr	z, 2$
	ld	de, #s__INITIALIZED
	ld	hl, #s__INITIALIZER
	ldir
2$:
	call	gsinit
	call	_main
	; main() から戻ったら CP/M に戻る（ウォームブート）。
	jp	0x0000

	.area	_GSINIT
gsinit::
	.area	_GSFINAL
	ret

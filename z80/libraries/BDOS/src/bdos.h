/*
 * bdos.h
 *
 * CP/M 2.2 の BDOS（システムコール）を C から呼ぶための関数。
 * 関数名は、BDOS の機能の略称を小文字にしたもの。
 *
 * | 関数        | BDOS 機能                        |
 * |-------------|----------------------------------|
 * | bdos        | 任意の機能（汎用の呼び出し）     |
 * | p_termcpm   | 0：プログラムを終了して CP/M へ  |
 * | c_read      | 1：コンソール入力（エコーあり）  |
 * | c_write     | 2：コンソール出力                |
 * | c_rawio     | 6：コンソールの直接入出力        |
 * | c_writestr  | 9：'$' で終わる文字列の出力      |
 * | c_readstr   | 10：行入力（バッファ）           |
 * | c_stat      | 11：コンソールの入力状態         |
 * | s_bdosver   | 12：バージョン番号               |
 *
 * Core 同梱のライブラリ（BDOS）として、関数ごとにファイルを分けている。
 * ライブラリはアーカイブしてリンクされる（library.properties の dot_a_linkage）ため、
 * スケッチで使わない関数は .COM に含まれない。
 */

#ifndef bdos_h
#define bdos_h

#ifdef __cplusplus
extern "C" {
#endif

/*
 * BDOS の機能 func を呼ぶ。de は DE レジスタに渡す値。
 * 戻り値は BDOS が返した HL レジスタの値（下位 8 ビットは A と同じ）。
 */
unsigned int bdos(unsigned char func, unsigned int de);

/* 機能 0：プログラムを終了し、CP/M（CCP）に戻る。この関数からは戻らない。 */
void p_termcpm(void);

/* 機能 1：コンソールから 1 文字入力する（入力があるまで待つ。入力した文字は表示される）。 */
char c_read(void);

/* 機能 2：コンソールに 1 文字出力する。 */
void c_write(char c);

/*
 * 機能 6：コンソールの直接入出力。
 *   e = 0xFF：入力があればその文字を、なければ 0 を返す（待たない、表示しない）。
 *   e がそれ以外：e を文字として出力する（戻り値は使わない）。
 */
char c_rawio(unsigned char e);

/* 機能 9：文字列 s を '$' の直前まで出力する。 */
void c_writestr(const char *s);

/*
 * 機能 10：コンソールから 1 行入力する（行編集は CP/M が行う）。
 *   buf[0]：受け付ける最大文字数（呼ぶ前に設定する）
 *   buf[1]：入力された文字数（BDOS が設定する）
 *   buf[2] 以降：入力された文字（終端の NUL は付かない）
 */
void c_readstr(unsigned char *buf);

/*
 * 機能 11：コンソールに入力があれば 0 以外、なければ 0 を返す。
 * 入力があると、BDOS はその文字を先読みして内部に保持する。この文字は c_read や
 * c_readstr では読めるが、BIOS を直接呼ぶ c_rawio では読めない（MAME 上の
 * RomWBW の CP/M 2.2 で確認）。c_stat と c_rawio は組み合わせて使わない。
 */
unsigned char c_stat(void);

/* 機能 12：バージョン番号を返す（CP/M 2.2 なら 0x0022）。 */
unsigned int s_bdosver(void);

#ifdef __cplusplus
}
#endif

#endif /* bdos_h */

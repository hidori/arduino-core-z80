/*
 * Large
 *
 * .COM の最大サイズ（boards.txt の upload.maximum_size）に近い大きさのプログラムが、
 * 全部そろって読み込まれ、実行できることを確認する。
 */

#include <bdos.h>

/* table.S：どの要素の値も、その要素のアドレス */
extern const unsigned int table[];
extern const unsigned int table_end[];

void main(void)
{
    const unsigned int *p;

    for (p = table; p != table_end; p++) {
        if (*p != (unsigned int)p) {
            c_writestr("LARGE NG\r\n$");
            return;
        }
    }
    c_writestr("LARGE OK\r\n$");
}

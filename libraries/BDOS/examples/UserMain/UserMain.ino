/*
 * UserMain（Generic CP/M）
 *
 * setup() / loop() の代わりに、main() から始まるスケッチ。
 * 文字列を表示して、CP/M に戻る。
 *
 * main() を定義すると、setup() と loop() を呼ぶ Core の main() は使われない。
 * main() から戻ると、プログラムが終わって CP/M に戻る（戻り値は使われない）。
 */

#include <bdos.h>

int main(void)
{
    c_writestr("HELLO, USERMAIN!\r\n$");
    return 0;
}

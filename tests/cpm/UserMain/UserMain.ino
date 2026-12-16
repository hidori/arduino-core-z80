/*
 * UserMain
 *
 * スケッチで main() を定義した場合、Core のデフォルト main() は使われない。
 * main() から戻ると CP/M に戻る。
 */

#include <bdos.h>

void main(void)
{
    c_writestr("USER MAIN\r\n$");
}

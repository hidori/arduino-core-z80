#include <bdos.h>
#include "local.h"

unsigned char tab_count = 40;       /* IDE のデバッグ画面の「変数」の Global */
static unsigned int tab_calls;      /* 同じく Static */

void tab_message(void)
{
    c_writestr("TAB OK\r\n$");
    tab_count++;
    tab_calls += 2;
}

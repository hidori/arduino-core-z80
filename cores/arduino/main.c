/*
 * main.c
 *
 * デフォルトの main()。スケッチが main() を定義していれば、リンカはこのファイルのオブジェクトを取り込まない。
 */
#include "Arduino.h"

int main(void)
{
    init();
    initVariant();

    /* setup() を 1 回呼び、その後 loop() を繰り返し呼ぶ */
    setup();

    for (;;) {
        loop();
    }
}

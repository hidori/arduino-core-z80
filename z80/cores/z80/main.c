/*
 * main.c
 *
 * デフォルトの main()。setup() を 1 回呼び、その後 loop() を繰り返し呼ぶ。
 *
 * このファイルは独立したオブジェクトとして core.a に入る。
 * スケッチが main() を定義していれば、リンカはこのオブジェクトを取り込まない。
 */

#include "Arduino.h"

void main(void)
{
    setup();

    for (;;) {
        loop();
    }
}

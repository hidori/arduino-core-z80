/*
 * StdLib
 *
 * SDCC の標準ヘッダーと標準ライブラリを使えることを確認する。
 * 乗算・除算と浮動小数点の計算も、標準ライブラリの関数を呼び出す。
 */

#include <bdos.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static char line[40];

static void print_line(const char *s)
{
    while (*s) {
        c_write(*s++);
    }
    c_writestr("\r\n$");
}

void setup()
{
    volatile uint16_t a = 1234;
    volatile uint32_t b = 100000;
    volatile float f = 1.5f;

    strcpy(line, "STRING ");
    strcat(line, "OK");
    print_line(line);

    sprintf(line, "INT %u %u", a * 50, a / 7);
    print_line(line);

    sprintf(line, "LONG %lu %lu", b * 3, b / 7);
    print_line(line);

    sprintf(line, "FLOAT %d", (int)(f * 5.0f));
    print_line(line);

    sprintf(line, "ATOI %d", atoi("-321"));
    print_line(line);

    p_termcpm();
}

void loop()
{
}

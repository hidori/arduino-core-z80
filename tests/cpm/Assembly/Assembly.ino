/*
 * スケッチのアセンブリのファイル（.S）。C のファイルと同じヘッダーを読み込み、#ifdef やコメントを書ける。
 */

#include <bdos.h>
#include "values.h"

unsigned int sum(unsigned char *data);
extern const unsigned char defined;

unsigned char data[COUNT];

void show(const char *name, unsigned int value)
{
    char text[8];

    while (*name)
        c_write(*name++);
    utoa(value, text, 10);
    for (name = text; *name; name++)
        c_write(*name);
    c_writestr("\r\n$");
}

void setup(void)
{
    unsigned char i;

    for (i = 0; i < COUNT; i++)
        data[i] = 100 + i;
    show("sum ", sum(data));
    show("defined ", defined);
    p_termcpm();
}

void loop(void)
{
}

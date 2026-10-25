/*
 * 変数が、使えるメモリーの上限（boards.txt の upload.maximum_data_size）の近くまであっても動く。
 */

#include <bdos.h>

#ifndef SIZE
#define SIZE 53000
#endif

unsigned char data[SIZE];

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
    unsigned int i;
    unsigned int wrong = 0;

    /* 0100h から BDOS の入り口（0006h が示す）の前まで */
    show("available ", *(unsigned int *)0x0006 - 0x0100);
    for (i = 0; i < SIZE; i++) {
        if (data[i] != 0)
            wrong++;
    }
    show("not zero ", wrong);
    for (i = 0; i < SIZE; i++)
        data[i] = i ^ (i >> 8);
    for (i = 0; i < SIZE; i++) {
        if (data[i] != (unsigned char)(i ^ (i >> 8)))
            wrong++;
    }
    show("wrong ", wrong);
    p_termcpm();
}

void loop(void)
{
}

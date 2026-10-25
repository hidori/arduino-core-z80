/*
 * ultoa.c
 *
 * SDCC の __ultoa() は、10 以上の桁を大文字にするので、公式の Core と同じ小文字に直す。
 */

#include "Arduino.h"

char *ultoa(unsigned long value, char *str, int base)
{
    char *p;

    *str = '\0';
    if (base >= 2 && base <= 36)
        __ultoa(value, str, base);
    for (p = str; *p; p++)
        *p = tolower(*p);
    return str;
}

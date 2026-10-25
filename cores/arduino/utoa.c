/*
 * utoa.c
 *
 * SDCC の __uitoa() は、10 以上の桁を大文字にするので、公式の Core と同じ小文字に直す。
 */

#include "Arduino.h"

char *utoa(unsigned int value, char *str, int base)
{
    char *p;

    *str = '\0';
    if (base >= 2 && base <= 36)
        __uitoa(value, str, base);
    for (p = str; *p; p++)
        *p = tolower(*p);
    return str;
}

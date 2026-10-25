#include "Arduino.h"

char *itoa(int value, char *str, int base)
{
    char *p = str;

    if (value < 0 && base == 10) {
        *p++ = '-';
        value = -value;
    }
    utoa(value, p, base);
    return str;
}

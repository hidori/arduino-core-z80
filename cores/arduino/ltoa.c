#include "Arduino.h"

char *ltoa(long value, char *str, int base)
{
    char *p = str;

    if (value < 0 && base == 10) {
        *p++ = '-';
        value = -value;
    }
    ultoa(value, p, base);
    return str;
}

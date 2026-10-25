#include <bdos.h>
#include "report.h"

void report(int32_t n)
{
    char text[14];
    char *p = text + sizeof text;
    uint32_t u = n < 0 ? -(uint32_t)n : (uint32_t)n;
    *--p = '$';
    *--p = '\n';
    *--p = '\r';
    do {
        *--p = '0' + (char)(u % 10);
        u /= 10;
    } while (u);
    if (n < 0)
        c_write('-');
    c_writestr(p);
}

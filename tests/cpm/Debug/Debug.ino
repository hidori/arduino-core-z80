#include <bdos.h>
char next(char c, unsigned int n);
struct point {
    int x;
    int y;
};

struct point origin = { 3, 4 };
unsigned int total;

unsigned int add(unsigned int a, unsigned int b)
{
    unsigned int sum = a + b;
    return sum;
}

void setup(void)
{
    total = add(origin.x, origin.y);
    next('A', 2);
    c_writestr("DONE\r\n$");
    p_termcpm();
}

void loop(void)
{
}

char next(char c, unsigned int n)
{
    char d = c + (char)n;
    return d;
}

/*
 * random.c
 *
 * 乱数。SDCC の rand() は 15 ビットなので、32 ビットの xorshift で作る。
 */

#include "Arduino.h"

static uint32_t state = 1;

void randomSeed(unsigned long seed)
{
    if (seed != 0)
        state = seed;
}

long Arduino_random1(long howbig)
{
    if (howbig == 0)
        return 0;
    state ^= state << 13;
    state ^= state >> 17;
    state ^= state << 5;
    return (long)(state & 0x7fffffff) % howbig;
}

long Arduino_random2(long howsmall, long howbig)
{
    if (howsmall >= howbig)
        return howsmall;
    return Arduino_random1(howbig - howsmall) + howsmall;
}

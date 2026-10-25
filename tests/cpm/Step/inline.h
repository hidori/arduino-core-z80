/* ヘッダーに書いた static inline の関数は、呼び出した所に展開される。その行は、スケッチの行ではない */
#ifndef STEP_INLINE_H
#define STEP_INLINE_H

#include <stdint.h>

extern volatile uint8_t halves;

static inline uint8_t halve(uint8_t n)
{
    uint8_t h = n >> 1;
    halves++;
    return h;
}

static inline int16_t halved_down(int16_t x)
{
    halves++;
    int16_t y = x >> 1;
    if (y > 3)
        y -= 3;
    halves += 2;
    return y + 1;
}

static inline int16_t halved_twice(int16_t x)
{
    int16_t z = halved_down(x);
    halves++;
    return halved_down(z + 20);
}

/* 展開しない関数 */
static int16_t kept_whole(int16_t x)
{
    halves++;
    return x + 5;
}

#endif

/*
 * Arduino.h
 *
 * スケッチに自動でインクルードされるヘッダー。
 * スケッチは C 言語（SDCC）としてコンパイルされる。
 *
 * 公式の Core の Arduino.h にある型・定数・マクロ・関数のうち、機種に依存せず、C で書けるものがある
 * （pinMode() や Serial、delay() などはない）。使わない関数は、.COM に含まれない。
 */

#ifndef Arduino_h
#define Arduino_h

#include <stdlib.h>
#include <stdint.h>
#include <stdbool.h>
#include <string.h>
#include <math.h>

#include "binary.h"
#include "WCharacter.h"

#ifdef __cplusplus
extern "C" {
#endif

#define HIGH 0x1
#define LOW  0x0

/* SDCC の math.h にも PI などがある */
#undef PI
#undef HALF_PI
#undef TWO_PI
#define PI         3.1415926535897932384626433832795
#define HALF_PI    1.5707963267948966192313216916398
#define TWO_PI     6.283185307179586476925286766559
#define DEG_TO_RAD 0.017453292519943295769236907684886
#define RAD_TO_DEG 57.295779513082320876798154814105
#define EULER      2.718281828459045235360287471352

#define LSBFIRST 0
#define MSBFIRST 1

typedef unsigned int word;
typedef bool boolean;
typedef uint8_t byte;

#undef abs
#define min(a, b) ((a) < (b) ? (a) : (b))
#define max(a, b) ((a) > (b) ? (a) : (b))
#define abs(x) ((x) > 0 ? (x) : -(x))
#define constrain(amt, low, high) ((amt) < (low) ? (low) : ((amt) > (high) ? (high) : (amt)))
/* (x) - 0.5 と書くと、x が -n - 0.5 のような式のとき、SDCC（4.6.0 まで）が誤った命令を出す */
#define round(x) ((x) >= 0 ? (long)((x) + 0.5) : -(long)(0.5 - (x)))
#define radians(deg) ((deg) * DEG_TO_RAD)
#define degrees(rad) ((rad) * RAD_TO_DEG)
#define sq(x) ((x) * (x))

#define lowByte(w) ((uint8_t)((w) & 0xff))
#define highByte(w) ((uint8_t)((w) >> 8))

#define bit(b) (1UL << (b))
#define bitRead(value, bit) (((value) >> (bit)) & 0x01)
#define bitSet(value, bit) ((value) |= (1UL << (bit)))
#define bitClear(value, bit) ((value) &= ~(1UL << (bit)))
#define bitToggle(value, bit) ((value) ^= (1UL << (bit)))
#define bitWrite(value, bit, bitvalue) ((bitvalue) ? bitSet(value, bit) : bitClear(value, bit))

/* 割り込みの許可と禁止 */
#define interrupts() __asm__("ei")
#define noInterrupts() __asm__("di")
#define _NOP() __asm__("nop")

/* F_CPU は、ボードの CPU クロック（Hz） */
#define clockCyclesPerMicrosecond() (F_CPU / 1000000L)
#define clockCyclesToMicroseconds(a) ((a) / clockCyclesPerMicrosecond())
#define microsecondsToClockCycles(a) ((a) * clockCyclesPerMicrosecond())

/*
 * C では、同じ名前で引数の数が違う関数を作れないので、引数の数でマクロが選ぶ。
 *   word(w)、word(h, l)
 *   random(howbig)            0 以上 howbig 未満の乱数
 *   random(howsmall, howbig)  howsmall 以上 howbig 未満の乱数
 */
#define Arduino_select(a, b, name, ...) name
#define word(...) Arduino_select(__VA_ARGS__, Arduino_word2, Arduino_word1, 0)(__VA_ARGS__)
#define Arduino_word1(w) ((word)(w))
#define Arduino_word2(h, l) ((word)(((word)(h) << 8) | (uint8_t)(l)))
#define random(...) Arduino_select(__VA_ARGS__, Arduino_random2, Arduino_random1, 0)(__VA_ARGS__)
long Arduino_random1(long howbig);
long Arduino_random2(long howsmall, long howbig);
void randomSeed(unsigned long seed);

long map(long x, long in_min, long in_max, long out_min, long out_max);

/* 数を文字列にする。base は 2〜36（ほかの値では、空の文字列にする）。str を返す */
char *itoa(int value, char *str, int base);
char *utoa(unsigned int value, char *str, int base);
char *ltoa(long value, char *str, int base);
char *ultoa(unsigned long value, char *str, int base);

/*
 * main() が、setup() の前に init()、initVariant() の順に呼ぶ。どちらも、Core にあるものは何もしない。
 * スケッチやバリアントで同じ名前の関数を定義すると、代わりにそれを呼ぶ。
 */
void init(void);
void initVariant(void);

void setup(void);
void loop(void);

#ifdef __cplusplus
}
#endif

#endif /* Arduino_h */

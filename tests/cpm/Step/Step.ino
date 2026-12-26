/* デバッガで 1 行ずつ実行し、行・コールスタック・変数の値を確かめる（steps.txt）。
   関数の形（引数の数と渡し方、フレームポインタの有無、呼び出し規約）と、変数の種類・置き場所を変えてある。 */
#include <bdos.h>
#include <stdarg.h>
#include <stdint.h>
#include <string.h>
#include "report.h"

typedef struct { int16_t x, y; } point_t;
typedef struct { uint8_t tag; int32_t value; point_t at; char name[4]; } item_t;
typedef struct { unsigned int low : 3, mid : 5; int sign : 4; } bits_t;
typedef union { uint16_t word; uint8_t byte[2]; } both_t;
typedef int16_t (*op_t)(int16_t, int16_t);

volatile int16_t result;
int16_t grid[2][3];
static uint8_t calls;

/* 配列・構造体・long（フレームポインタを使う） */
int16_t arrays(uint8_t n)
{
    int16_t list[4] = {0, 0, 0, 0};
    item_t item = {'a', 100000, {-1, 2}, "abc"};
    int32_t big = 70000;
    int16_t *p = list;
    for (uint8_t i = 0; i < 2; i++) {
        *p = i * 7 + n;
        big += *p;
        p++;
    }
    item.value += big;
    item.at.x = list[1];
    result = (int16_t)(item.value / 1000);
    return item.at.x;
}

/* 引数が多く、呼ばれた関数が引数を取り除いて戻る */
int32_t many(int16_t a, int32_t b, uint8_t c, int16_t d)
{
    int32_t sum = b + a;
    sum += c;
    result = c;
    sum -= d;
    return sum;
}

/* フレームポインタを使わない */
int16_t leaf(int16_t a, int16_t b)
{
    int16_t m = a > b ? a : b;
    result = m;
    return m - 1;
}

/* float の引数と、標準ライブラリの呼び出しをまたぐ変数 */
int16_t area(float r, uint8_t n)
{
    float sum = 0;
    int16_t i;
    for (i = 1; i <= n; i++) {
        sum = sum + r * i;
        result = (int16_t)sum;
    }
    return result;
}

/* long long */
int64_t wide(int64_t a, int16_t k)
{
    int64_t t = a * 3;
    t -= k;
    result = (int16_t)t;
    return t;
}

/* ビットフィールド、共用体、初期値のある static 変数、スタックに退避する変数 */
int16_t fields(uint8_t v)
{
    static int16_t table[3] = {10, 20, 30};
    bits_t bits = {5, 9, -2};
    both_t both = {0x1234};
    int32_t sum = v;
    for (uint8_t i = 0; i < 3; i++)
        sum += table[i];
    bits.low = v;
    bits.sign++;
    both.byte[0] = bits.mid;
    table[1] += v;
    calls++;
    return both.word + (int16_t)sum;
}

/* 同じ名前の変数が、別のブロックにある */
int16_t blocks(int16_t n)
{
    int16_t t = n;
    if (n > 2) {
        int32_t t = n * 3L;
        result = (int16_t)t;
    } else {
        uint8_t t = 7;
        result = t + n;
    }
    return t;
}

/* 再帰 */
uint16_t fact(uint8_t n)
{
    uint16_t f = 1;
    if (n > 1)
        f = n * fact(n - 1);
    return f;
}

/* シフトとループ（djnz を使う） */
uint16_t shift(uint8_t n)
{
    uint16_t v = 1 << n;
    do {
        v++;
        result = v;
    } while (n--);
    return v;
}

void countdown(uint8_t n)
{
    do {
        result = n;
        result++;
    } while (--n);
    result = 100;
}

/* 引数をすべてスタックで渡す */
int16_t stacked(int16_t a, char b, int16_t c) __sdcccall(0)
{
    int16_t t = a - c;
    t += b;
    result = t;
    return t;
}

int16_t total(uint8_t n, ...)
{
    va_list ap;
    int16_t sum = 0;
    va_start(ap, n);
    while (n--)
        sum += va_arg(ap, int);
    va_end(ap);
    return sum;
}

/* 構造体を返す */
item_t make(int16_t x, int16_t y)
{
    item_t it = {0, 0, {0, 0}, ""};
    it.at.x = x;
    it.at.y = y;
    it.value = (int32_t)x * y;
    strcpy(it.name, "xy");
    return it;
}

int16_t fill(void)
{
    int16_t sum = 0;
    for (uint8_t i = 0; i < 2; i++)
        for (uint8_t j = 0; j < 3; j++) {
            grid[i][j] = i * 3 + j;
            sum += grid[i][j];
        }
    return sum;
}

int16_t subtract(int16_t a, int16_t b)
{
    int16_t r = a - b;
    return r;
}

/* ポインタの引数と、ソースのない関数への末尾呼び出し（剰余） */
int16_t pick(const int16_t *p, const char *s)
{
    int16_t n = *p;
    while (*s)
        n += *s++;
    return n % *p;
}

/* 変数と計算の途中の値が、スタックの同じ場所を順に使う */
uint32_t fold(uint32_t h, const uint8_t *p, uint8_t n, uint8_t shift)
{
    while (n) {
        uint32_t t = h << shift;
        h = t ^ (h >> 7) ^ *p;
        p++;
        n--;
    }
    return h;
}

/* 入れ子のループ。変数の値が、スタックとレジスタの間を移る */
void sort(uint8_t *a, uint8_t n)
{
    for (uint8_t i = 0; i < n - 1; i++) {
        uint8_t m = i;
        for (uint8_t j = i + 1; j < n; j++) {
            if (a[j] < a[m])
                m = j;
        }
        uint8_t t = a[i];
        a[i] = a[m];
        a[m] = t;
        result = t;
    }
}

/* 関数ポインタ */
int16_t apply(op_t f, int16_t a, int16_t b)
{
    int16_t r = f(a, b);
    r += a;
    return r;
}

/* 関数ポインタでの末尾呼び出し */
int16_t pass(op_t f, int16_t a, int16_t b)
{
    result = b;
    return f(a, b);
}

void setup(void)
{
    item_t it = {0, 0, {0, 0}, ""};
    int32_t n = 0;
    report(arrays(5));
    n = many(1, 100000, 2, 3);
    report(n);
    report(leaf(3, 9));
    report(area(1.5, 3));
    n = wide(5000000000LL, 7) / 1000;
    report(n);
    report(fields(6));
    report(blocks(4));
    report(blocks(1));
    report(fact(3));
    report(shift(0));
    report(shift(2));
    countdown(2);
    report(result);
    report(stacked(20, 'a', 5));
    report(total(2, 300, 40));
    it = make(300, 200);
    report(it.value);
    report(fill());
    report(pick(grid[1], "AZ"));
    report(fold(0x12345678, (const uint8_t *)"ab", 2, 3));
    strcpy(it.name, "cab");
    sort((uint8_t *)it.name, 3);
    report(it.name[0] - it.name[2]);
    report(apply(subtract, 9, 4));
    report(pass(leaf, 7, 8));
    report(calls);
    p_termcpm();
}

void loop(void)
{
}

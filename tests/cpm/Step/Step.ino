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
volatile int32_t wide_result;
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

/* 符号のある char・_Bool・_BitInt */
signed char kinds(signed char c, _Bool on, unsigned _BitInt(12) w)
{
    signed char d = c * 2;
    _Bool off = !on;
    _BitInt(20) big = w;
    big *= -100;
    result = off ? 1 : (int16_t)(big / 1000);
    result -= (int16_t)big;
    w -= 95;
    d -= w;
    return d;
}

/* 値の下位のバイトだけを使う（最適化で、上位のバイトの計算が消える） */
uint8_t low(uint32_t v, uint32_t w)
{
    uint32_t t = v * 3;
    result = (uint8_t)t;
    w += v;
    result += (uint8_t)w;
    return (uint8_t)(t >> 1);
}

/* 引数への代入。最適化で消える代入と、一部のバイトだけが変わる代入がある */
int16_t limit(int16_t n, uint32_t m, int16_t k)
{
    m |= 0x50;
    if (n > k)
        n = k;
    result = n + (int16_t)m;
    k = 0;
    n = result;
    m = 7;
    return n;
}

/* 終わったときの値が決まっているループ */
uint16_t delay(void)
{
    uint16_t n;
    for (n = 0; n < 5; n++)
        result++;
    uint8_t i = 0;
    while (i < 2)
        i++;
    result = i;
    return n;
}

/* 計算が標準ライブラリの呼び出しに変わる代入が、続けてある */
int32_t area2(int16_t w, int32_t h)
{
    int32_t a = w * h;
    int32_t b = a / 7;
    result = (int16_t)b;
    a = b % w;
    b = a * h;
    return a + b;
}

/* ループの後が、引数のない関数の呼び出しだけか、何もない（どちらも、条件付きの命令 1 つになる） */
void tick(void)
{
    calls++;
}

void last(uint8_t n)
{
    while (n--)
        result += n;
    tick();
}

void drain(uint8_t n)
{
    while (n--)
        result -= n;
}

/* スタックの引数を変えて、続けて渡す（メモリーに書く命令が、次の文の命令の後ろに移る） */
int8_t adjust(const uint8_t *p, uint16_t k, int16_t n)
{
    uint8_t list[4] = {1, 2, 3, 4};
    n += 968;
    report(n);
    n |= k;
    report(n);
    result = list[1] + *p;
    return n;
}

/* 退避した変数の場所に、後で別の変数の値が入る */
int8_t spill(void)
{
    uint16_t i = 0;
    result = 0;
    for (i = 0; i < 4; i++) {
        uint32_t t = 10;
        t ^= i;
    }
    wide_result = -(int32_t)i;
    uint16_t k = i + 2;
    k |= k ^ 12799;
    uint8_t m = i;
    k = (int32_t)k != 8L ? 16831 : 21970;
    wide_result = (int32_t)m ^ (int32_t)i ^ (int32_t)k;
    return (int8_t)(m + 1);
}

/* 引数の下位のバイトだけを使う（上位のバイトのレジスタには、別の値が入ることがある） */
uint8_t half(uint32_t v, uint32_t n)
{
    if ((uint8_t)n < (uint8_t)v)
        n++;
    wide_result = n;
    return n >> 3;
}

int16_t element(uint32_t i, int32_t n)
{
    int16_t list[8] = {1, 2, 3, 4, 5, 6, 7, 8};
    list[(uint8_t)i & 7] += n;
    result = (int16_t)i + list[5];
    return list[4];
}

/* 引数や、別のブロックの変数と、同じ名前の static 変数 */
int32_t tally(uint8_t step, uint8_t n)
{
    int32_t sum = step;
    for (uint8_t i = 0; i < 2; i++) {
        static int16_t n = 100;
        n += step;
        sum += n;
        report(sum);
    }
    result = n * step;
    return sum - n;
}

/* 同じ名前の変数が、並んだブロックにある。文の後の宣言と、命令のないブロックもある */
int16_t nested(int16_t n)
{
    int16_t sum = 0;
    for (uint8_t i = 0; i < 2; i++) {
        int16_t t = n * i;
        sum += t;
        report(sum);
    }
    for (int16_t i = 10; i < 12; i++) {
        int16_t t = i - n;
        sum -= t;
        report(sum);
    }
    if (n < 0) {
        char t[4] = "neg";
        report(t[0]);
    }
    int16_t twice = sum * 2;
    {
        uint8_t i = 0;
        for (i = 0; i < 2; i++) {
            int16_t t = twice + i;
            report(t);
        }
    }
    return sum + twice;
}

/* 関数に渡した後にも使う変数。通らない分岐がある */
int16_t both(int16_t a, int16_t b)
{
    int16_t sum = a + b;
    int16_t diff = a - b;
    report(sum);
    report(diff);
    if (sum < diff)
        result = a;
    else if (diff == b)
        result = b;
    else
        result = sum;
    return sum * 2 + diff;
}

/* 通らないコードには、命令がない */
#pragma save
#pragma disable_warning 126
int16_t early(int16_t n)
{
    result = n;
    if (sizeof(n) == 4) {
        while (n--) {
            uint8_t t = n;
            result += t;
        }
        return 0;
    }
    return n + 1;
}
#pragma restore

/* ループの条件を調べる命令と、ループの中の最初の文の命令がまとめられる */
uint8_t climb(uint8_t n)
{
    uint8_t i = 0;
    while (i < 3) {
        result = i * 10;
        i++;
    }
    return i + n;
}

/* 文の後で宣言した変数 */
int16_t later(uint8_t n)
{
    int16_t sum = 0;
    for (uint8_t i = 0; i < 2; i++) {
        if (n == i) {
            result = i;
            uint16_t x = 11580;
            uint8_t list[3] = {n, 5, 7};
        }
        uint16_t d[2] = {10, 20};
        if ((int32_t)d[0] == 16862L) {
            if (n > d[0])
                d[1] = n;
        } else {
            sum += n < i ? i : d[1];
        }
    }
    return sum;
}

/* 実行しないので、コードのないブロックの変数 */
int16_t gone(uint8_t n)
{
    if (sizeof(n) == 2) {
        uint8_t list[2] = {1, 2};
        result = list[n];
    } else {
        if (n > 3) {
            result = n;
        }
    }
    return n + 1;
}

/* 代入の途中から、次の文の命令とまとめられる変数 */
int16_t masked(uint8_t n)
{
    static int16_t z = 270;
    int32_t i = 5;
    z &= n;
    i = 0;
    int32_t *p = &i;
    *p += n;
    return z + i;
}

/* 値を入れていない変数を、自分に代入する */
#pragma save
#pragma disable_warning 84
uint8_t self(uint8_t n)
{
    uint8_t t;
    uint8_t k = t;
    t = k;
    result = n;
    return n;
}
#pragma restore

/* 続けて書いた |（1 つの計算にまとめられる） */
uint8_t mark(uint8_t n)
{
    uint8_t m = self(n) | 9;
    m |= 3;
    result = m;
    return m;
}

/* 条件が成り立たないとき、if の中の最初の for では止まらない */
int16_t inside(uint8_t a, uint8_t n)
{
    int16_t t = 0;
    uint8_t i;
    if ((a & 3) == 0) {
        for (i = 0; i < n; i++) {
            t += a;
        }
    }
    return t;
}

/* ループを抜けた後に、通らない else の中の行では止まらない */
int16_t left(uint8_t a, uint8_t n)
{
    uint8_t i = 0;
    if (a > 1) {
        while (i < 3) {
            result += a;
            i++;
        }
    } else {
        n = a;
    }
    return i + n;
}

/* result への代入の途中で、次の文の ++ が終わっている。++ の行で止まったときに、増えた後の値を表示しない */
int16_t ahead(void)
{
    int16_t i = 0;
    do {
        result = 98;
    } while (++i < 2);
    return i;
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
    report(kinds(-3, 1, 100));
    report(low(0x12345678, 0x01020304));
    report(limit(1000, 0x12340005, 300));
    report(delay());
    report(area2(12, 34567));
    last(2);
    drain(3);
    report(result);
    report(adjust((const uint8_t *)"A", 18, 7));
    report(spill());
    report(wide_result);
    report(half(344541L, 77777L));
    report(element(344541L, 77777L));
    report(tally(5, 3));
    report(nested(4));
    report(both(30, 10));
    report(early(8));
    report(climb(2));
    report(later(1));
    report(gone(5));
    report(masked(12));
    report(inside(6, 2));
    report(inside(4, 2));
    report(left(2, 5));
    report(left(1, 5));
    report(ahead());
    report(self(6));
    report(mark(64));
    p_termcpm();
}

void loop(void)
{
}

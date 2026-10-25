/* デバッガで 1 行ずつ実行し、行・コールスタック・変数の値を確かめる（steps.txt）。
   関数の形（引数の数と渡し方、フレームポインタの有無、呼び出し規約）と、変数の種類・置き場所を変えてある。 */
#include <bdos.h>
#include <stdarg.h>
#include <stdatomic.h>
#include <stdint.h>
#include <string.h>
#include "report.h"
#include "inline.h"
typedef struct { int16_t x, y; } point_t;
typedef struct { uint8_t tag; int32_t value; point_t at; char name[4]; } item_t;
typedef struct { unsigned int low : 3, mid : 5; int sign : 4; } bits_t;
typedef union { uint16_t word; uint8_t byte[2]; } both_t;
typedef struct { int16_t x; int32_t v; uint8_t t[2]; } cell_t;
typedef struct { uint8_t kind; union { int32_t whole; uint8_t part[4]; } u; point_t at[2]; } node_t;
typedef int16_t (*op_t)(int16_t, int16_t);

volatile int16_t result;
volatile int32_t wide_result;
int16_t grid[2][3];
static uint8_t calls;
const char title[] = "step";
const char *const names[3] = {"one", "two", "three"};
const point_t corners[2] = {{1, 2}, {3, 4}};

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

uint8_t buffer[8];
volatile uint8_t ticks;
uint8_t bytes[5] = {9, 8, 7, 6, 0};

#pragma save
#pragma disable_warning 110
/* 引数 len と hi が同じ場所にある。hi を書き換えた後は、len の値は残っていない */
int16_t search(uint8_t key, const int16_t *data, uint8_t len)
{
    uint8_t lo = 0, hi = len, tries = 0;
    int16_t found = -1;
    while (lo < hi) {
        uint8_t mid = (lo + hi) / 2;
        int16_t v = data[mid];
        tries++;
        if (v == key) {
            found = mid;
            break;
        }
        if (v < key) {
            lo = mid + 1;
        } else {
            hi = mid;
        }
        report(tries);
    }
    return found;
}

#pragma disable_warning 126
/* djnz で繰り返す for の後の、続きを実行しない for */
uint8_t skipped(int16_t n, uint8_t k)
{
    uint8_t i;
    for (i = 4; i > 0; i--) {
    }
    for (k = 0; k < 2; k++) {
        if (1) continue;
        result = n + 1;
    }
    return k;
}
#pragma restore

/* if の中の計算が、if の前に移る */
int16_t merge(uint16_t a, int16_t b)
{
    int8_t i = 0;
    if (a < 3) {
        b++;
    } else {
        b++;
        do {
            result = b;
        } while (++i < 2);
    }
    b = b >> 1;
    return b;
}

#pragma save
#pragma disable_warning 126
/* 真偽の計算の最後の命令が、次の文の命令とまとめられる */
int8_t flip(void)
{
    uint16_t i = 0;
    while (i < 4) {
        result = i;
        if (i <= i) break;
        i++;
    }
    _Bool b = (int16_t)i > (int16_t)i;
    uint8_t n = 3;
    while (n--) {
        b = (int16_t)n <= (int16_t)b;
        if ((int16_t)b >= (int16_t)b || (uint16_t)b < (uint16_t)n) {
            b = (uint8_t)b != (uint8_t)i;
            wide_result = i;
        } else if (i >= n) {
            b = (int8_t)b != 0;
        }
    }
    wide_result = b ^ n ^ i;
    return b;
}
#pragma restore

#pragma save
#pragma disable_warning 85
/* 続けて書いた足し算が、1 つの計算にまとめられる */
int16_t sums(uint8_t a, int8_t b, int16_t c)
{
    int16_t x = 1;
    ticks++;
    if (c != 2) {
        for (uint8_t k = 0; k < 1; k++) {
            x += (int16_t)(9);
            x += (int16_t)(3);
        }
    }
    buffer[6] = (uint8_t)(6);
    return (int16_t)x;
}
#pragma restore

/* すぐに上書きする代入は、static 変数でも、メモリーに書かれない */
uint8_t keep(uint8_t a, int8_t b, uint32_t c)
{
    static int16_t x = 1;
    x += b + a;
    x = 6;
    if (c == 0) {
        x = a + 3;
    }
    result = x;
    return a;
}

#pragma save
#pragma disable_warning 94
/* 小数の足し算（関数の呼び出しになる）の次の文の、途中の計算がループの外に移る */
int32_t grow(float r, uint8_t n)
{
    uint8_t d = 60;
    uint8_t i, j = 0;
    do {
        for (i = 0; i < 2; i++) {
            r = r + 0.5f;
            point_t p = {1917, 19};
            if (d >= 429446L) break;
        }
    } while (++j < n);
    result = i;
    return r;
}
#pragma restore

/* スタックに置いた変数への代入の最後の命令が、次の文の命令とまとめられる */
uint8_t mixer(uint16_t a, uint16_t b, int8_t c, int16_t d)
{
    wide_result = a ^ b ^ c ^ d;
    return d;
}

int16_t mixed(int16_t a, uint32_t b)
{
    uint16_t i = 0;
    b = (uint32_t)a >= 19 ? (uint32_t)a : b;
    uint8_t n = (uint8_t)((uint8_t)b * 10u) ^ (uint8_t)((uint8_t)a ^ (uint8_t)8);
    n = mixer(12, a, b, n) | (uint8_t)((uint8_t)b / 7);
    mixer(n, 11, n, b);
    wide_result = (int32_t)((int32_t)n & (int32_t)b) + (int32_t)(-6L & (int32_t)a);
    int16_t f = (int16_t)((int16_t)b ^ a) ^ (int16_t)n;
    while (i < 2) {
        result = a;
        i++;
    }
    return f;
}

/* 最後が、終わらないループの関数。ループの中の変数は、ループの最後のジャンプまで表示する */
uint8_t poll(void)
{
    for (;;) {
        uint8_t m = ++ticks;
        if (m > 3) return m;
        report(m);
    }
}

/* 2 つの文の命令が混ざる。後の文では、前の文が終わってから、1 回だけ止まる */
int16_t mix(uint16_t a, int16_t b)
{
    int16_t x = 1;
    uint8_t i;
    for (i = 0; i < 1; i++) {
        buffer[2] = (uint8_t)(a ^ b);
        x += (int16_t)(a >> 1);
    }
    return x + i;
}

/* IY で読み書きする volatile の変数 */
uint8_t bounce(void)
{
    volatile uint8_t t = ticks;
    uint8_t r = 0;
    t++;
    if (t > ticks) r = 1;
    result = t;
    return r;
}

/* 値が 0 かどうかを、inc と dec で調べる */
uint8_t bits_of(uint8_t v)
{
    uint8_t n = 0;
    while (v) {
        if (v & 1) n++;
        v >>= 1;
    }
    return n;
}

/* 計算とジャンプが、2 つの命令になっている */
uint32_t add_all(void)
{
    uint32_t sum = 0;
    const uint8_t *p = buffer;
    uint8_t n = sizeof(buffer);
    do {
        sum += *p++;
    } while (--n);
    return sum;
}

/* スタックの引数を、ループの中で変える */
int32_t raise(uint8_t x, int32_t b, uint8_t n)
{
    if (b > 3) {
        for (uint8_t i = 0; i < n; i++)
            b++;
    }
    wide_result = x ^ b;
    return b;
}

/* if と else の終わりで、変数を同じレジスタに写す */
int16_t choose(uint8_t a, uint8_t b, uint32_t c)
{
    static int16_t x = 1;
    uint8_t i, j;
    if (c > 100) {
        for (i = 2; i > 0; i--) {
            buffer[1] = a;
            x += b;
        }
    } else {
        b++;
    }
    wide_result = 2;
    if (b > 3) {
        for (j = 0; j < 3; j++)
            buffer[0] = b;
        x += a >> 1;
    } else {
        x += b;
    }
    return x;
}

/* const の変数 */
int16_t constants(uint8_t i)
{
    static const uint8_t table[3] = {10, 20, 30};
    static const point_t base = {5, -6};
    const char *name = names[i];
    result = table[i] + corners[i & 1].y + base.y;
    return name[0] + title[i];
}

/* 構造体のメンバーへの、続けて書く代入 */
void place(point_t *p, int16_t x, int8_t d)
{
    p->x = x;
    p->y = x - d;
    result = p->y;
}

void clear(point_t *p, uint8_t *q)
{
    p->x = 0;
    p->y = 0;
    *q = 0;
    result = *q;
}

/* switch の最後の break */
uint8_t kind(uint8_t c)
{
    uint8_t k = 0;
    switch (c) {
    case 'a': k = 1; break;
    case 'b':
        k = 2;
        result = c;
        break;
    default:
        k = 3;
        result = k;
        break;
    }
    return k + 1;
}

/* 最後が、条件付きで標準ライブラリに飛ぶ jp */
int16_t twice(int32_t v)
{
    if (v < 0)
        v = 0;
    return (int16_t)v;
}

/* 引数を取り除く関数の中で、呼び出し元の変数を見る */
int16_t taken(int16_t a, int16_t b, int16_t c, uint8_t d)
{
    result = a + b;
    return c - d;
}

int16_t giving(uint8_t a, uint8_t b)
{
    int16_t m = taken(a, b, 300, 4);
    result = a * 10 + b;
    m += taken(b, a, 200, b);
    return m + a;
}

/* 配列を続けて渡す */
uint8_t peek3(uint8_t *a, int16_t n, uint8_t *b, uint8_t m)
{
    a[0] = m;
    return b[1] + n;
}

uint8_t passing(uint8_t k)
{
    uint8_t list[4] = {1, 2, 3, 4};
    uint8_t s = peek3(list, 3, list, k);
    s += peek3(list, 4, list, k);
    peek3(list, s, list + 1, s);
    return s + list[0] + k;
}

uint8_t hanoi(uint8_t n, uint8_t a, uint8_t b, uint8_t c)
{
    uint8_t m;
    if (n == 0) return 0;
    m = hanoi(n - 1, a, c, b);
    result = a * 10 + b;
    return m + 1 + hanoi(n - 1, c, b, a);
}

/* 引数の、使わない上のバイトを、SDCC が引数の型から除く */
int16_t narrowed(int32_t a, int32_t b)
{
    b = a * 7;
    result = 13;
    if ((int8_t)b != (int8_t)a)
        return (int16_t)b;
    return (int16_t)b + 1;
}

int16_t report2(int32_t x, int16_t a, uint8_t b)
{
    return x + a + b;
}

/* 1 行で書いた関数 */
void sel(uint8_t a) { if (a) result = 1; else result = 2; }

uint8_t sum4(uint8_t a, uint8_t b) { uint8_t list[4] = {1, 2, 3, 4}; list[a & 3] = b; return list[0] + list[a] + list[3]; }

int16_t absx(int16_t v) { return v < 0 ? -v : v; }

/* 引数が、割り当てられたレジスタに入らない */
int16_t letter(uint8_t i)
{
    const char *name = names[i & 1];
    ticks++;
    return name[0];
}

/* 計算の結果の、上位と下位のレジスタを、次の文の途中で入れ替える */
int16_t scale(int16_t a, int16_t b)
{
    int32_t t = (int32_t)a * b;
    t += 128;
    return (int16_t)(t >> 8);
}

/* 引数を変える命令が、関数の先頭に移る */
int16_t bump(int16_t a, uint8_t b, _Bool c)
{
    ticks++;
    a++;
    int32_t x = (int32_t)c * 2;
    uint16_t i = 4;
    int32_t list[3] = {1, 2, 3};
    while (i--) {
        x += list[i & 1] + a;
        result = b;
    }
    wide_result = x;
    return a + report2(x, a, b) + a;
}

/* 10 進数の桁を、1 文字ずつ求める */
uint8_t digits(char *d, uint32_t v)
{
    char rev[11] = {0};
    uint8_t n = 0, i = 0;
    ticks++;
    do {
        rev[n++] = '0' + (uint8_t)(v % 10);
        v /= 10;
    } while (v);
    while (n)
        d[i++] = rev[--n];
    d[i] = 0;
    return i;
}

/* 前の代入に意味がなく、命令が消える */
int16_t reset(uint8_t a, uint16_t b, int16_t c)
{
    int16_t x = 1;
    uint8_t i = 0;
    if (b == 3) {
        for (uint8_t k = 0; k < 3; k++) {
            x += (int16_t)(8);
        }
    } else {
        i = 0;
        do {
            x = (int16_t)(7);
        } while (++i < 4);
    }
    return (int16_t)x;
}

/* 構造体に書く文の途中に、次の文の印がある */
int32_t members(void)
{
    uint16_t i = 0;
    cell_t y = {(int16_t)-4, (int32_t)530115L, {1, 2}};
    if ((uint8_t)y.v >= (uint8_t)y.v) {
        y.v = (int32_t)507259L;
    }
    y.v++;
    y.x = (int16_t)((int16_t)((int16_t)y.t[1] * 5) | (int16_t)-9);
    y.x = (int16_t)((int16_t)y.v ^ (int16_t)y.t[1]);
    int32_t z = (int32_t)((int32_t)((int32_t)y.t[1] | (int32_t)y.x) - (int32_t)((int32_t)y.x - (int32_t)y.v));
    for (i = 0; i < 2; i++) {
        result = (int16_t)z;
    }
    return z;
}

/* 代入の命令が消えて、文の前に、もう値が変わっている */
char *copy(char *d, const char *s)
{
    char *r = d;
    ticks++;
    while ((*d++ = *s++) != 0)
        ;
    return r;
}

/* ループの終わりの switch の、最後の break */
int16_t turns(uint16_t n)
{
    while (n--) {
        switch ((uint8_t)n % 3) {
        case 0:
            result = n;
            break;
        case 1:
            result = -5;
        case 2:
            result = n * 2;
            break;
        }
    }
    return result;
}

/* 計算の結果を、直接メモリーに書く */
int16_t direct(int16_t a)
{
    int16_t i = 0;
    a = a + a * 3;
    uint16_t g = a;
    g += a;
    while (i < 2) {
        int16_t k = i - (int16_t)g;
        result = k;
        i++;
    }
    g = 18;
    a -= (int16_t)g;
    return a;
}

/* 2 つの文の命令が混ざり、次の文の行で、前の文の変数の値がもう変わっている */
void counted(int8_t a, int16_t b, int16_t c, uint32_t d)
{
    uint16_t i = 0;
    ticks++;
    b--;
    for (i = 0; i < 3; i++) {
        b++;
        result = b;
        uint32_t n = d;
    }
    a = (int8_t)67 + (int8_t)((int8_t)b + (int8_t)18);
    if ((uint16_t)a >= (uint16_t)d) {
        wide_result = ((int32_t)i & (int32_t)b) & ((int32_t)b | (int32_t)c);
    }
}

/* 関数の戻り値が、割り当てたレジスタに入る前の行 */
int32_t arrived(int16_t a, int16_t b, uint8_t c)
{
    ticks++;
    float n = (float)b;
    int16_t t = -2;
    if ((uint16_t)c <= (uint16_t)t) {
        int8_t p = 7;
        if ((int8_t)b > (int8_t)c && (uint8_t)p > (uint8_t)p)
            return (int32_t)a + c;
    } else {
        c &= (uint8_t)a;
        for (int16_t i = 0; i < 4; i++) {
            uint8_t z = c;
        }
    }
    return (int32_t)n & ((int32_t)a + (int32_t)b);
}

/* 前の文の命令が終わる前に、次の文の命令がある */
uint32_t spread(int64_t a, int16_t b, int32_t c)
{
    ticks++;
    uint8_t i = 0;
    do {
        uint16_t y = i;
        int16_t b = (int16_t)c - ((int16_t)a | (int16_t)a);
    } while (++i < 3);
    int8_t m = c;
    switch (i % 5) {
    case 0:
        c = c | (int32_t)a;
        break;
    case 1:
        wide_result = ((int32_t)b + (int32_t)i) | ((int32_t)m & (int32_t)b);
    case 2:
        m--;
        wide_result = c;
        break;
    default:
        a = a;
    }
    wide_result = a ^ i ^ m ^ c;
    return c;
}

/* 繰り返す部分が長く、ループの終わりが djnz でなく、dec b と jp nz になる */
void distant(void)
{
    uint8_t i;
    for (i = 4; i > 0; i--) {
        wide_result = 100000;
        wide_result = 200000;
        wide_result = 300000;
        wide_result = 400000;
        wide_result = 500000;
        wide_result = 600000;
        wide_result = 700000;
        wide_result = 800000;
    }
    wide_result = i;
}

/* 引数を変える命令が、フレームポインタを用意する前に移る */
int32_t lower(uint16_t a, uint32_t b)
{
    a--;
    uint8_t x = (uint8_t)((uint8_t)a >> 2) + (uint8_t)a;
    int8_t m = (int8_t)a & ((int8_t)x | (int8_t)-47);
    wide_result = (int32_t)m * 5;
    return x;
}

/* 条件が定数で、消えるブロック */
void removed(void)
{
    uint8_t i = 0;
    ticks++;
    wide_result = spread(254658, 1973, 10695) & 16;
    switch (5 % 5) {
    case 0: {
        const int16_t v = -11967;
        ;
    }
    }
    if (19 <= -7) {
    } else {
        {
            for (i = 2; i > 0; i--) {
            }
        }
    }
}

/* 呼び出し元の変数の値が、呼び出しの引数を積む間に、別の場所に移る */
void three(uint16_t a, uint16_t b, uint32_t c)
{
    ticks++;
}

void shuffled(uint8_t a, uint16_t b, uint32_t c)
{
    three(0, c, 0);
}

int16_t few(int32_t a, int16_t b, int16_t c)
{
    ticks++;
    return b + c;
}

void pushing(int32_t a, int32_t b, uint8_t *c) __sdcccall(0)
{
    uint32_t list[4] = {9, 5, 1143480, 1};
    cell_t item = {19, 300494, {1, 2}};
    int16_t v = (int16_t)list[0] * 3;
    few(-857955, *c, v);
}

/* 64 ビットの変数の、一部のバイトだけを変える */
void widened(int16_t a, uint32_t b)
{
    int64_t v = 9 < 45 ? 9 : (int64_t)b;
    v |= (int64_t)b;
    result = v;
}

/* 呼び出しの間に退避した値を、次に割り当てたレジスタに取り出す */
void number(int16_t a, uint16_t b)
{
    ticks++;
}

uint16_t folded(void)
{
    uint16_t i;
    uint16_t wrong = 0;
    ticks++;
    for (i = 0; i < 4; i++) {
        if (bytes[i] != 0)
            wrong++;
    }
    number(result, wrong);
    for (i = 0; i < 4; i++)
        bytes[i] = i ^ (i >> 8);
    for (i = 0; i < 4; i++) {
        if (bytes[i] != (uint8_t)(i ^ (i >> 8)))
            wrong++;
    }
    return wrong;
}

/* 1 行に書いた関数の中の、ループの先頭 */
void insertion(uint8_t *a, uint8_t n) { ticks++; for (uint8_t i = 1; i < n; i++) { uint8_t v = a[i], j = i; while (j && a[j - 1] > v) { a[j] = a[j - 1]; j--; } a[j] = v; } }

/* 引数をそのまま使う文が、関数の先頭の行の命令にまとめられる */
void put(int16_t v)
{
    result = v;
}

/* 変数をずらす命令の繰り返しの途中に、次の文の印がある */
uint8_t shifted(int16_t a, int16_t b, int32_t c, uint32_t d)
{
    int16_t i = 0;
    b += a;
    while (i < 2) {
        b = c;
        i++;
    }
    d = d >> 3;
    for (i = 0; i < 4; i++) {
        d = (uint32_t)a >> 3 | (d & (uint32_t)b);
    }
    return d;
}

/* 1 つの文を複数の行に書く */
int16_t lines(int16_t a, int16_t b,
              int16_t c)
{
    int16_t x = a *
        b;
    if (a > 1 &&
        b < 9 &&
        c) {
        x += shifted(a,
                     b,
                     c,
                     8);
    }
    put(x);
    while (x >
           c)
        x = x /
            2
            - 1;
    return x +
        c;
}

/* ループの前の代入を、ループの中で使う一時変数に入れる */
int16_t climbs(int16_t n)
{
    int16_t sum = 0;
    for (uint8_t i = 0; i < 3; i++) {
        int16_t t = n * i;
        sum += t;
        put(sum);
    }
    for (int16_t i = 10; i < 13; i++) {
        int16_t t = i - n;
        sum -= t;
        put(sum);
    }
    return sum;
}

/* 計算の結果のレジスタを、次の計算でも使う */
void stored(int8_t a, int16_t b, uint8_t c)
{
    b++;
    buffer[7] = b + 1;
}

/* いつも成り立たない if */
void never(void)
{
    uint16_t i = 0;
    for (i = 4; i > 0; i--) {
        if ((int16_t)i < (int16_t)i) {
            float f = 1.5f * 0.5f;
        }
        int8_t table[2][3] = {{-23, 5, 77}, {87, 8, 19}};
    }
}

/* 命令が消えた代入・使わない変数・消えたブロック */
#pragma save
#pragma disable_warning 84
#pragma disable_warning 85
#pragma disable_warning 110
#pragma disable_warning 126
/* 代入の命令が、次の文の命令の後ろに移る */
uint8_t low_bits(uint8_t a, uint32_t b, uint16_t c, int16_t d)
{
    b ^= 19;
    int8_t low = (int8_t)b & 17;
    return (uint8_t)d - (uint8_t)low - (uint8_t)d;
}

/* レジスタで渡された引数を、次の文の命令の後ろでスタックに入れる */
void weigh(uint8_t *p, uint8_t *q, int8_t a, uint32_t b)
{
    *q += (uint8_t)20;
    result = (int16_t)((uint16_t)*p >= (uint16_t)a ? (int16_t)*q : (int16_t)*q) + (int16_t)*p;
    result = (int16_t)((int32_t)*p < (int32_t)*q ? (int16_t)b : (int16_t)a) | (int16_t)((int16_t)*p - (int16_t)b);
}

/* 引数の写しが、if の後のラベルの所にある */
uint8_t rounds(uint16_t a, uint16_t b, int8_t c, int16_t d)
{
    uint16_t i = 0;
    uint16_t k = 0;
    ticks++;
    b = (uint16_t)d;
    if ((uint16_t)2 <= a) {
        b += (uint16_t)11;
        i = 0;
        while (k < 3) {
            result = (int16_t)c;
            result = (int16_t)((int16_t)(d & (int16_t)k) | (int16_t)c);
            k++;
        }
    }
    wide_result = (int32_t)((int32_t)k ^ (int32_t)i ^ (int32_t)a ^ (int32_t)d ^ (int32_t)c ^ (int32_t)b);
    return (uint8_t)((int8_t)i > (int8_t)d ? (uint8_t)d : (uint8_t)d);
}

/* 値の変わらない代入の命令が消える */
int32_t same(int16_t a, uint8_t *p, uint8_t b, uint32_t c)
{
    b &= b;
    wide_result = (int32_t)b;
    return wide_result;
}

/* 命令のない文（x = 1）の後が、ほかの所に進むジャンプ */
uint8_t skips(uint8_t a, int8_t b, uint8_t c)
{
    int16_t x = 1;
    int8_t i = 0;
    if (a != 1) {
        for (uint8_t k = 0; k < 3; k++) {
            b++;
        }
    } else if (a < 1) {
        for (i = 0; i < 2; i++) {
            b++;
        }
        x += (int16_t)(x + b);
    } else {
        for (i = 0; i < 1; i++)
            x += (int16_t)(1);
    }
    b++;
    if (c != 1) {
    } else {
        if (a < 2) {
            buffer[3] = (uint8_t)(b);
        }
    }
    return a;
}

/* 使わない変数と、コードが全部消えた変数 */
void unused(int16_t a, int8_t b)
{
    uint16_t i = 0;
    i = 0;
    uint8_t g = (uint8_t)36;
    b = (int8_t)((int8_t)g == (int8_t)g ? b : (int8_t)g);
    int8_t list[4] = {(int8_t)-87, (int8_t)34, (int8_t)-3, (int8_t)13};
    int16_t r = (int16_t)((int16_t)-2984 * 5);
}

/* 命令のない代入（j = 0）の後に、ループの先頭のラベルがある */
uint8_t rejoin(uint8_t c)
{
    uint8_t j = 0;
    ticks++;
    if (c == 2) {
        j = 0;
        do {
        } while (++j < 4);
    }
    return c;
}

/* コードが全部消えたブロックの変数（w）は、一覧に出さない */
typedef struct { unsigned int a : 3, b : 5, c : 8; } parts_t;
uint32_t beside(int64_t q, int16_t a, int32_t b)
{
    uint8_t i = 0;
    int8_t m = (int8_t)((int32_t)q > (int32_t)q ? (int8_t)b : (int8_t)b);
    int16_t k = 0;
    ticks++;
    do {
        if ((int16_t)q != (int16_t)i) {
            static int32_t kept = -4;
            switch ((uint8_t)a % 5) {
            case 0:
                m = (int8_t)q;
                break;
            case 1:
                result = (int16_t)((int8_t)11 == (int8_t)q ? (int16_t)9171 : (int16_t)q);
                wide_result = (int32_t)((int32_t)m * 5) + (int32_t)((int8_t)-53 < (int8_t)i ? (int32_t)a : (int32_t)93719L);
                break;
            }
        } else if ((int16_t)b < k) {
            uint16_t w = 0;
            w = 0;
        }
        parts_t s = {6, 24, 71};
        int8_t p = (int8_t)((int8_t)s.c & (int8_t)((int8_t)s.b + (int8_t)a));
        if ((uint8_t)s.a == i) break;
    } while (++k < 2);
    wide_result = (int32_t)i ^ (int32_t)k ^ (int32_t)m ^ (int32_t)b ^ (int32_t)a ^ (int32_t)q;
    return (uint32_t)((uint32_t)m * 5u);
}
#pragma restore

/* スタックを使う関数を、jp で呼び出す */
int16_t summed(int16_t a, int16_t b)
{
    int16_t list[3] = {1, 2, 3};
    uint8_t i;
    for (i = 0; i < 3; i++)
        a += list[i] * b;
    return a;
}

int16_t forward(int16_t a, int16_t b)
{
    ticks++;
    return summed(b, a);
}

/* 値が 0 かどうかを、inc c ; dec c で調べる */
int16_t zero(uint8_t a, uint8_t b)
{
    uint8_t n = a;
    result = b;
    if (n)
        result = n;
    ticks = b;
    return n + b;
}

/* 条件が成り立つときの return が、条件付きの ret 1 つになる */
uint8_t leave(uint8_t n)
{
    ticks++;
    if (n == 0)
        return 0;
    n--;
    return n;
}

/* 外の if のジャンプの前に、中の if と return の印が集まる */
uint8_t inner_if(uint8_t a, uint8_t b)
{
    ticks++;
    if (a == 41) {
        if (b == 0)
            return 0;
        b--;
    }
    return b;
}

/* 計算と、その値の代入が、1 つの中間コードにまとまる */
int16_t assigned(int16_t a, uint8_t b)
{
    int16_t x = a + b;
    result = x;
    a += b;
    wide_result = a;
    result = a;
    return b;
}

/* ループの中の計算が、ループの前の文の後ろに移る */
int16_t hoisted(int16_t n, float f)
{
    int16_t i = 0;
    ticks++;
    float x = f * 0.5f;
    for (i = 0; i < 3; i++) {
        if ((int32_t)x <= (int32_t)n)
            break;
        n += 2;
    }
    return i;
}

/* 展開した関数。呼び出すたびに、同じ行の命令が別の場所にできる。inline.h の関数も同じ。inline.h を先頭で読み込むのは、
   ヘッダーの関数が最初にあっても、変数がヘッダーのものと表示されないことを確かめるため */
volatile uint8_t halves;

static inline void tick_twice(void)
{
    ticks++;
    buffer[0]++;
}

int16_t expanded(uint8_t n)
{
    int16_t y = 0;
    calls++;
    tick_twice();
    y = halve(n);
    buffer[1] = y;
    if (halve(y) > 3) {
        tick_twice();
        tick_twice();
    } else
        tick_twice();
    while (n > 1) {
        n = halve(n);
        if (n == 1) {
            tick_twice();
            break;
        }
        tick_twice();
    }
    {
        uint8_t *p = buffer;
        y += *p + halve(*p);
        p++;
        result = *p;
    }
    return y;
}

/* 同じ変数に、計算の結果を続けて入れる */
int16_t chained(int16_t a)
{
    ticks++;
    int16_t r = a + 5;
    r = r - 3;
    r = r * 3;
    r = r / 2;
    return r;
}

/* , でつないだ計算 */
int16_t commas(int16_t a, int16_t b)
{
    ticks++;
    int16_t r = (a++, a + b);
    result = r;
    r = (b += 2, a = b, a - 1);
    result = r;
    for (a = 0, b = 5; a < b; a++, b--)
        r += b;
    return r;
}

/* if の中身が、1 つずつの足し算になる */
int16_t compared(int16_t a, int16_t b)
{
    int16_t r = 0;
    ticks++;
    if (a > b) {
        result += 2;
    }
    if (a >= b)
        result += 3;
    else
        result += 4;
    if (a && b)
        r = 7;
    return r;
}

/* ポインターが指す関数の呼び出しと、共用体の値渡し */
int16_t called(int16_t x, op_t f)
{
    ticks++;
    int16_t y = f(x, 3);
    return y;
}

/* 1 行のループと、条件のないループ */
int16_t looped(uint8_t n)
{
    int16_t r = 0;
    ticks++;
    for (uint8_t i = 0; i < n;)
        r += i++;
    for (;;) {
        r += 3;
        if (r > 20)
            break;
    }
    while (1) {
        int16_t m = r + 1;
        r = m;
        if (m > 25) {
            int16_t m = 5;
            r += m;
            break;
        }
    }
    return r;
}

/* 指す先が long long や _Bool のポインター */
int64_t longs[3] = {-5000000000LL, 7, 12000000000LL};
_Bool flags[3] = {1, 0, 1};
int64_t *far = longs;
int16_t pointed(int64_t *p, _Bool *q)
{
    ticks++;
    int64_t v = *p;
    _Bool *r = &flags[1];
    if (*q)
        p++;
    r++;
    far++;
    q = r;
    return (int16_t)(v ^ *p) + *q;
}

/* ビットフィールド：_Bool と _BitInt、使わないメンバー、名前のないメンバー */
typedef struct { _Bool f : 1; unsigned int : 3; unsigned int g : 4; unsigned _BitInt(12) h : 10; } packed_t;
packed_t kept_bits;
int16_t packed(uint8_t v)
{
    ticks++;
    packed_t b = {0, 0, 0};
    b.f = v;
    b.g = v;
    b.h = 900;
    b.h += v;
    b.f = !b.f;
    b.g++;
    kept_bits = b;
    return b.h;
}

/* switch。値の並び方で、比べる命令になるか、番地の表になる */
int16_t tabled(int8_t n)
{
    int16_t r = 1;
    ticks++;
    switch (n) {
    case 0:
        r += 2;
        break;
    case 1:
        r += 4;
    case 2:
        r += 8;
        break;
    case 3:
        break;
    case 4:
        r = n;
        break;
    case 5:
        r--;
        break;
    default:
        r = 9;
    }
    switch (n) {
    case -3:
        r += 100;
        break;
    case 40:
        r += 200;
    }
    return r;
}

/* 戻り値の置き場所を、呼び出した側の変数と使い回す、展開した関数 */
static inline int16_t plus_one(int16_t x)
{
    int16_t y = x + 1;
    ticks++;
    return y;
}

static inline int16_t limited(int16_t x)
{
    ticks++;
    if (x > 5)
        return 2;
    return x + 1;
}

static inline int8_t early_s8(int8_t a, uint8_t k)
{
    int8_t b = a + 3;
    if (k)
        return b;
    b = b * 2;
    return b;
}

static inline uint8_t early_u8(uint8_t a, uint8_t k)
{
    uint8_t b = a + 3;
    if (k)
        return b;
    b = b * 2;
    return b;
}

static inline int16_t summed_up(uint8_t *p, uint8_t n)
{
    int16_t s = 0;
    while (n--)
        s += *p++;
    return s;
}

static inline int16_t moved(point_t *p, int16_t d)
{
    p->x += d;
    if (p->x > 6)
        p->y = 0;
    return p->x;
}

static inline point_t placed_at(point_t p, int16_t d)
{
    p.x += d;
    p.y = d;
    return p;
}

/* 展開した関数に、ポインターと構造体を渡す */
int16_t inlined_pointers(uint8_t *b, point_t *t, int16_t n)
{
    ticks++;
    int16_t r = summed_up(b, 3);
    result = r;
    r = moved(t, n);
    result = r;
    point_t s = placed_at(*t, n);
    result = s.x;
    *t = placed_at(s, 3);
    r = summed_up(b, 1);
    r += summed_up(b, r & 1);
    return s.x + s.y + r;
}

int16_t row[5] = {20, 7, 30, 9, 4};

/* ポインターを 1 つ進めて読む。inc hl などの途中では、p を表示しない */
int16_t walked(int16_t *p, uint8_t *b, uint8_t n)
{
    ticks++;
    int16_t r = n;
    p += 1;
    r ^= *p;
    p++;
    wide_result = *p;
    ++p;
    wide_result = *p;
    uint8_t *q = b + 1;
    result = *q;
    b++;
    result = *b;
    return r;
}

/* 中身が break だけになる case */
uint16_t broken(uint16_t n)
{
    ticks++;
    buffer[3] = 6;
    uint16_t v = 275 ^ n;
    switch ((uint8_t)n & 3) {
    case 3:
        v = v;
        break;
    case 2:
        buffer[1] += 3;
        break;
    default:
        buffer[3] = n;
        break;
    }
    return v;
}

/* if を書いたマクロの ( ) の中の宣言 */
#define WHEN(declaration, condition) declaration; if (condition)
int16_t macros(int16_t n)
{
    int16_t r = 0;
    ticks++;
    {
        WHEN(int16_t x = leaf(n, 3), x) {
            r += x;
        }
    }
    {
        WHEN(int16_t y = leaf(r, 5), y > 1) {
            r += y;
        }
    }
    return r;
}

/* 展開した関数の結果を、続けて使う */
int16_t inlined_results(int16_t v)
{
    ticks++;
    int16_t r = plus_one(5);
    r += plus_one(v) * 2;
    plus_one(7);
    r = plus_one(r) + plus_one(v);
    if (plus_one(v) > 3)
        r++;
    r ^= limited(plus_one(limited(v)));
    return plus_one(r);
}

/* 展開した関数の引数の中で、さらに展開する */
static inline int16_t mixed_up(uint8_t a, uint8_t b, uint16_t c)
{
    ticks++;
    buffer[2] ^= b;
    if ((int16_t)c < 101 && b > 97) {
        b ^= early_u8(early_u8(buffer[1], a), early_u8(b, b));
        a = a - (b - c);
    }
    return early_u8(c, early_u8(c, a));
}

int16_t nested_calls(uint16_t n)
{
    int16_t r = 0;
    ticks++;
    r = mixed_up(n, n + 98, n);
    r += mixed_up(r, n, r);
    return r;
}

/* 宣言の初期値で、展開した関数を呼ぶ */
static inline int16_t larger(int16_t a, int16_t b)
{
    ticks++;
    if (a > b)
        return a;
    return b;
}

static inline int16_t sum_of(const uint8_t *p, uint8_t n)
{
    int16_t s = 0;
    for (uint8_t i = 0; i < n; i++) {
        uint8_t v = p[i];
        s += v;
        ticks++;
    }
    return s;
}

static inline int16_t doubled(int16_t n)
{
    int16_t t = larger(n, 3);
    ticks++;
    return t * 2;
}

static inline int32_t lessened(int32_t a, uint8_t k)
{
    int32_t t;
    ticks++;
    t = a + k;
    t -= larger((int16_t)a, 2);
    ticks++;
    return t;
}

int16_t declared(int16_t x)
{
    uint8_t r = bytes[0];
    ticks++;
    int16_t y = larger(x, 7);
    buffer[0] = r;
    int16_t z = sum_of(bytes, 3), w = doubled(x);
    ticks++;
    if (y > 5) {
        int16_t q = larger(z, y) + 1;
        y += q;
    }
    for (int16_t i = larger(1, 2); i < 4; i++)
        y += i;
    wide_result = lessened(y, 3);
    y -= larger(x, x);
    return y + z + w;
}

/* switch を囲むループの continue と、中のループ。番地の表で飛ぶ */
int16_t stepped(uint8_t n)
{
    int16_t r = 0;
    ticks++;
    for (uint8_t i = 0; i < 7; i++) {
        switch (i) {
        case 0:
            do
                r += 2;
            while (r < 5);
            break;
        case 1: {
            int16_t t = r + n;
            result = t;
            break;
        }
        case 2:
            goto add;
        case 3:
            r++;
            continue;
        case 4:
            r += 10;
add:
            r += 20;
            break;
        case 5:
            r--;
            break;
        }
        result = r;
    }
    return r;
}

/* 代入のすぐ後に、値を返さない関数を呼ぶ */
static void ticking(void)
{
    ticks++;
}

void halved_sum(int16_t x, int16_t a)
{
    x += a >> 1;
    result = x;
    ticking();
}

/* 続く計算の間に、関数を呼ぶ */
int16_t between(int16_t n)
{
    ticks++;
    int16_t r = n;
    for (uint8_t i = 0; i < 4; i++) {
        if (i == 2) {
            break;
        }
        r += i;
    }
    switch (r & 3) {
    case 0:
        result = 1;
        break;
    case 1:
        result = 2;
        break;
    default:
        result = 3;
    }
    result = leaf(r, 5);
    r = plus_one(r);
    result = r;
    result = fact(4);
    ticking();
    if (r > 23) {
        goto end;
    }
    result = r;
end:
    return r;
}

/* 同じ形で、型だけが違う関数を展開する */
static volatile int8_t signed_byte = -7;
static volatile uint8_t unsigned_byte = 200;
int16_t alike_s8(uint8_t k)
{
    int8_t x = signed_byte;
    int8_t y = early_s8(x, k);
    y = y + x;
    signed_byte = y;
    return y;
}

int16_t alike_u8(uint8_t k)
{
    uint8_t x = unsigned_byte;
    uint8_t y = early_u8(x, k);
    y = y + x;
    unsigned_byte = y;
    return y;
}

/* ポインターを写してから進める */
int16_t run_ahead(uint8_t *p, uint8_t n)
{
    int16_t r = 0;
    ticks++;
    uint8_t *q = p + 1;
    result = *q;
    p++;
    wide_result = *p;
    ++p;
    r ^= *p;
    return r + n;
}

/* 使い終わった変数の場所を、呼び出す関数の引数に使う */
node_t nodes[2] = {{1, {70000}, {{1, 2}, {3, 4}}}, {2, {90000}, {{5, 6}, {7, 8}}}};
char line[12] = "abc";
static uint8_t count_of(const char *s, char c)
{
    uint8_t n = 0;
    ticks++;
    for (; *s; s++)
        if (*s == c)
            n++;
    return n;
}

int32_t lent(int32_t a, uint8_t n, int16_t b)
{
    int32_t r = 0;
    ticks++;
    uint8_t v = n;
    while (v--) {
        if (v == 2)
            continue;
        r += v;
    }
    result = nodes[0].at[n & 1].y;
    nodes[1] = nodes[0];
    nodes[1].kind = n;
    strcpy(line, n & 1 ? "banana" : "apple");
    r += count_of(line, 'a');
    line[1] = 'x';
    static int32_t kept = 1;
    kept += r;
    result = kept;
    r += subtract(12, n + 2);
    strcpy(line, n & 1 ? "banana" : "apple");
    r += count_of(line, 'a');
    line[1] = 'x';
    uint8_t w = 0;
    again:
    w++;
    if (w < 2)
        goto again;
    r -= w;
    return r;
}

int32_t total_long(uint8_t n, ...)
{
    va_list ap;
    int32_t s = 0;
    va_start(ap, n);
    while (n--)
        s += va_arg(ap, int32_t);
    va_end(ap);
    return s;
}

/* 構造体の代入の後の、引数の数が変わる関数の呼び出し */
int16_t structured(int16_t a, uint8_t n, int16_t b)
{
    int16_t r = b;
    ticks++;
    result = nodes[0].at[n & 1].y;
    nodes[1] = nodes[0];
    nodes[1].kind = n;
    wide_result = total_long(2, (int32_t)r, (int32_t)1000);
    int64_t v = (int64_t)a * 2;
    v <<= 3;
    wide_result = v >> 2;
    wide_result = total_long(2, (int32_t)r, (int32_t)1000);
    node_t *p = &nodes[n & 1];
    p->u.whole += 2;
    r ^= p->u.part[2];
    p->at[1].x = r;
    for (uint8_t i = 0; i < 2; i++)
        r += grid[i][n & 1];
    return r;
}

/* 使い終わった引数の場所を、別の値に使う */
int16_t reused(int16_t a, uint8_t n, int16_t b)
{
    int16_t r = b;
    ticks++;
    int64_t v = (int64_t)a * 2;
    v <<= 3;
    wide_result = v >> 2;
    point_t t = {a, b};
    r += t.x;
    result = t.y;
    op_t f = n > 2 ? leaf : subtract;
    r = f(r, b);
    op_t g = n > 3 ? leaf : subtract;
    r = g(r, b);
    for (uint8_t i = 0; i < 2; i++)
        r += grid[i][n & 1];
    node_t *p = &nodes[n & 1];
    p->u.whole += 1;
    r ^= p->u.part[1];
    p->at[1].x = r;
    return r;
}

/* ポインターを指すポインターで書き換える */
int16_t twice_pointed(uint8_t *p, node_t *c, uint8_t n)
{
    int16_t r = 0;
    ticks++;
    node_t *q = c + 1;
    r += q->at[0].x;
    q->at[0].y = r;
    ++p;
    r ^= *p;
    uint8_t *s = p, **t = &s;
    (*t)++;
    result = **t;
    uint8_t *u = p + 2;
    return r + n + *u;
}

/* 展開した関数の引数に、割り算の結果や定数を渡す */
static inline int16_t next_of(int16_t x)
{
    int16_t y = x + 1;
    return y;
}

static inline int32_t scaled(int32_t a, int16_t b)
{
    int32_t r = a * b;
    r += 4;
    return r;
}

int16_t quotients(int16_t a, int16_t b)
{
    static int16_t t = 2;
    t++;
    if (a * b > 20)
        result = next_of(a / b);
    result = next_of(a % 7);
    result = a * t;
    return a / b;
}

static inline uint8_t flagged(uint8_t k)
{
    if (k > 3)
        return 1;
    return 0;
}

int16_t with_constants(int16_t v)
{
    int16_t r = next_of(5);
    r += next_of(v) * 2;
    next_of(7);
    r = next_of(r) + next_of(v);
    if (next_of(v) > 3)
        r++;
    wide_result = scaled(v, 3);
    wide_result = scaled(100000, 2) - 9;
    r = flagged((uint8_t)v) + flagged(9);
    flagged((uint8_t)r);
    return next_of(r);
}

/* 展開した関数の結果を、関数の引数にする */
static inline int16_t ticked(int16_t x)
{
    ticks++;
    int16_t y = x + 1;
    return y;
}

int16_t passed_on(int16_t v)
{
    ticks++;
    v = leaf(ticked(v), 2);
    return v + 1;
}

/* 展開した関数の中で、さらに展開した関数を続けて使う */
static inline uint8_t second_of(uint8_t a, uint8_t b, uint8_t c)
{
    ticks++;
    return b;
}

static inline int16_t picked(uint8_t a, uint8_t b, uint16_t c)
{
    ticks++;
    buffer[2] ^= b;
    if ((int16_t)c < 101 && b > 97) {
        if (second_of(a, bytes[1], second_of(a, c, 4)) != 114 && a > 1) {
            b ^= second_of(second_of(bytes[0], a, c), second_of(b, b, b), 9);
            a = a - (b - c);
        }
    }
    return second_of(c, 9, second_of(c, a, 2));
}

static inline uint16_t filtered(uint16_t a, uint8_t b)
{
    ticks++;
    if (!((int16_t)a >= 130)) {
        for (uint8_t i = 4; i > 0; i--) {
            result = b;
            uint16_t v = i;
        }
    }
    return a & b;
}

static inline uint16_t filtered_twice(uint16_t a)
{
    ticks++;
    int16_t v = filtered(filtered(248, a), filtered(a, a));
    a = filtered(v, v);
    return v;
}

static inline uint16_t filtered_more(int16_t a, uint8_t b)
{
    ticks++;
    int16_t v = a;
    int16_t w = filtered_twice(b);
    uint8_t x = w ^ (uint8_t)(w - 5);
    return 282;
}

uint8_t layered(uint8_t a, int16_t b)
{
    ticks++;
    int16_t v = filtered(filtered_more(b, bytes[1]), b);
    if ((int16_t)filtered_more(filtered_more(-39, bytes[1]), b) < 131 && a >= 73) {
        uint16_t w = filtered_more(v, v);
        result = 197;
    } else {
        uint8_t x = b;
    }
    return filtered(filtered_more(v, v), b);
}

void branched(uint8_t a, int16_t b)
{
    int16_t v = (uint16_t)b >> 4;
    ticks++;
    int16_t w = filtered_twice(filtered_more(b, v));
    uint8_t x = w;
    switch (a & 3) {
    case 1:
        x = filtered(230, filtered_twice(w));
        break;
    case 3:
        v = w;
    default:
        buffer[2] += a;
        break;
    }
    int16_t y = filtered_twice(filtered_more(b, 2));
}

/* 使い回す引数の場所に、レジスタの値を退避する */
int32_t spilled(int16_t a)
{
    uint16_t i = 0;
    uint8_t f = (uint8_t)a ^ 15;
    uint32_t t = a;
    a = -10863;
    a &= 18;
    t = ((uint32_t)f >> 4) ^ 705145L;
    a = (a | (int16_t)t) - 6;
    for (i = 0; i < 3; i++) {
        a = a * 3;
        t = 2;
        result = (int16_t)((int16_t)i | 6) + (int16_t)(f & (int16_t)t);
    }
    return (int32_t)i * 10;
}

/* ブロックの途中の #if と #else、; のないマクロ、( のある __asm */
#define TICK() ticks++;
int16_t written(int16_t x)
{
    if (x > 4) {
        x++;
#if 1
    }
#else
        x++;
    }
#endif
    result = x +
        2;
    TICK()
    x += 2;
    __asm
    nop         ; (
    nop
    __endasm;
    ticks++;
    return x;
}

/* ほとんどの行が、ヘッダーの関数を展開したものになる */
int16_t borrowed(int16_t x)
{
    return halved_down(x);
}

int16_t borrowed_twice(int16_t x)
{
    return halved_twice(x) + kept_whole(x);
}

/* 使い終わった引数の場所に、push で書く */
point_t mirror(point_t p, int8_t k)
{
    point_t r = {0, 0};
    ticks++;
    r.x = p.y * k;
    r.y = p.x;
    return r;
}

uint8_t cut_short(uint8_t a, uint8_t n, int16_t b)
{
    uint8_t r = (uint8_t)b;
    ticks++;
    wide_result = total_long(2, (int32_t)r, (int32_t)2000);
    point_t t = {(int16_t)a, b};
    t = mirror(t, 3);
    r += t.x;
    result = t.y;
    strcpy(line, n & 1 ? "banana" : "apple");
    r += count_of(line, 'a');
    line[1] = 'x';
    float f = (float)b / 4;
    f += 0.5f;
    r += (uint8_t)f;
    return r;
}

/* 必ず成り立たない if。中の命令は、一部だけが残る */
uint8_t never_true(uint16_t q)
{
    int16_t i = 0;
    uint16_t j = 0;
    q = (uint16_t)leaf((int8_t)q, 3);
    wide_result = 6;
    q = (uint16_t)((uint16_t)(q ^ q) - (uint16_t)(q * 2u));
    if ((int32_t)q > (int32_t)q) {
        if ((int32_t)q < (int32_t)q) {
            q -= (uint16_t)18;
            q |= q;
        } else {
            uint8_t p = (uint8_t)((uint8_t)7 + (uint8_t)((uint8_t)15 & (uint8_t)q));
            if ((uint32_t)p < (uint32_t)q) {
                for (i = 0; i < 4; i++) {
                    if ((uint16_t)i < (uint16_t)i)
                        ticks++;
                    else
                        result = (int16_t)((int16_t)(i * 3) - (int16_t)((int16_t)q ^ i));
                    wide_result = (int32_t)q;
                }
            } else {
                p = (uint8_t)((uint8_t)q >> 1);
                j = 0;
                while (j < 2)
                    j++;
            }
        }
    }
    wide_result = (int32_t)((int32_t)i ^ (int32_t)q ^ (int32_t)j);
    return (uint8_t)8;
}

/* 使わない _Bool と _BitInt のビットフィールド、I/O ポート、SDCC のヘッダーの inline 関数 */
typedef struct { _Bool seen : 1; _Bool unseen : 1; unsigned int kind : 3; } marks_t;
typedef struct { _Bool on : 1; unsigned _BitInt(6) later : 4; } later_t;
marks_t marks;
later_t unsure;
__sfr __at(0xFE) port;
atomic_flag held = ATOMIC_FLAG_INIT;
void marked(uint8_t n)
{
    marks.seen = 1;
    marks.kind = n;
    unsure.on = 1;
    atomic_flag_clear(&held);
    ticks++;
}

/* ループの中の、消えた if の代入が、ループの後の同じ代入とまとまる */
void strided(void)
{
    uint8_t i = 0;
    for (i = 0; i < 4; i += 2) {
        if ((int32_t)i > 12L)
            continue;
        wide_result = (int32_t)i;
        result = i;
    }
    wide_result = (int32_t)i;
}

/* 消えたブロックの中の宣言の後に、文の後の宣言と、宣言のある for が続く */
void closed(uint8_t a, int16_t b)
{
    if ((int16_t)a <= b) {
        ticks++;
        return;
    } else {
        if ((int16_t)a > 99 || (int16_t)107 > 183) {
            uint16_t gone = 250;
        } else {
            buffer[2] ^= (uint8_t)(b + a);
        }
    }
    uint16_t v = a;
    for (uint8_t j = 0; j < 2; j++) {
        if ((int16_t)a < 134 || b == 38 || (int16_t)v >= 105) {
            v = v;
            return;
        }
    }
}

/* 同じ形の関数を、名前と逆の順に展開する */
static inline uint8_t twin_a(uint8_t x)
{
    ticks++;
    uint8_t y = x + 3;
    return y;
}

static inline uint8_t twin_b(uint8_t x)
{
    ticks++;
    uint8_t y = x + 3;
    return y;
}

uint8_t twins(uint8_t v)
{
    uint8_t p = twin_b(v);
    result = p;
    uint8_t q = twin_a(p);
    return p + q;
}

/* 割り込みの関数。最後は、ret でなく reti（__critical があれば、ei と reti） */
void interrupted(void) __critical __interrupt(0)
{
    ticks += 2;
    result = ticks;
}

void interrupted_too(void) __interrupt
{
    ticks += 3;
}

/* 初期値のある static 変数。SDCC は、.cdb に、ほかのローカル変数の、命令と違う位置を書く。値を入れる push の後も、a は残らない */
int16_t kept_below(int16_t a, uint8_t n, int16_t b)
{
    int16_t r = 0;
    ticks++;
    point_t t = {a, b};
    t = mirror(t, 3);
    for (uint8_t i = 0; i < 2; i++)
        r += grid[i][n & 1];
    static int16_t kept = 3;
    return r + kept;
}

/* r は、引数の b と同じ場所に置かれる */
int16_t kept_up(int16_t a, uint8_t n, int16_t b)
{
    int16_t r = b;
    ticks++;
    result = nodes[0].at[n & 1].y;
    nodes[1] = nodes[0];
    wide_result = (int32_t)(((int64_t)a * 2) >> 2);
    nodes[n & 1].at[1].x = r;
    for (uint8_t i = 0; i < 2; i++)
        r += nodes[i].at[n & 1].y;
    return r;
}

void setup(void)
{
    static const int16_t sorted[] = {1, 3, 5, 7, 9, 11};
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
    report(search(9, sorted, 6));
    report(search(1, sorted, 6));
    report(skipped(3, 1));
    report(merge(2, 9));
    report(merge(5, 9));
    report(flip());
    report(sums(1, 2, 3));
    report(keep(4, 2, 1));
    report(keep(4, 2, 0));
    report(grow(1, 2));
    report(mixed(14, 19));
    report(poll());
    report(mix(3, 2));
    report(self(6));
    report(mark(64));
    report(bounce());
    report(bits_of(5));
    report(add_all());
    report(raise(3, 100000, 2));
    report(choose(4, 6, 200));
    report(choose(4, 1, 2));
    report(constants(1));
    place(&it.at, 500, 3);
    clear(&it.at, buffer);
    report(kind('b'));
    report(kind('z'));
    report(twice(-5));
    report(twice(500));
    report(giving(3, 4));
    report(passing(2));
    report(hanoi(2, 1, 2, 3));
    report(narrowed(671291, 4));
    report(narrowed(1, 4));
    sel(1);
    sel(0);
    report(sum4(1, 7));
    report(absx(-3));
    report(absx(3));
    report(letter(1));
    report(scale(300, 700));
    report(bump(12, 3, 1));
    report(digits(it.name, 102));
    report(it.name[1]);
    report(reset(1, 2, 3));
    report(reset(1, 3, 3));
    report(members());
    report(copy(it.name, "HI")[1]);
    report(turns(3));
    report(direct(7));
    counted(3, 11, -4, 20);
    report(arrived(8, 20, 3));
    report(spread(-665024, 11, 207831));
    distant();
    report(lower(12408, 980877));
    removed();
    shuffled(1, 2, 3);
    pushing(-3, 1, bytes);
    widened(8, 1015050);
    report(result);
    insertion(bytes, 4);
    report(bytes[0]);
    report(folded());
    put(-6782);
    report(shifted(-6782, -2448, -767477, 10));
    report(lines(3, 4, 5));
    report(lines(3, 9, 5));
    report(climbs(4));
    stored(4, 2, 1);
    report(buffer[7]);
    never();
    report(low_bits(45, 751387, 17254, 11));
    weigh(bytes, bytes, 4, 7);
    report(result);
    report(rounds(9, 7261, 2, 7));
    report(same(1, bytes, 5, 9));
    report(skips(1, 2, 1));
    report(skips(3, 4, 5));
    unused(1, 2);
    report(rejoin(2));
    report(rejoin(1));
    report(beside(-665024, 11, 207831));
    report(beside(0, 1, -5));
    report(forward(3, 4));
    report(zero(0, 1));
    report(zero(4, 5));
    report(leave(0));
    report(leave(3));
    report(inner_if(1, 3));
    report(inner_if(41, 3));
    report(inner_if(41, 0));
    report(assigned(300, 9));
    report(hoisted(1, 9.0f));
    report(hoisted(1, 2.0f));
    report(expanded(40));
    report(expanded(9));
    report(chained(9));
    report(commas(4, 3));
    report(compared(3, 9));
    report(compared(9, 3));
    report(called(7, leaf));
    report(looped(3));
    report(pointed(longs, flags));
    report(packed(4));
    report(tabled(1));
    report(tabled(3));
    report(tabled(4));
    report(tabled(5));
    report(tabled(40));
    report(tabled(-3));
    report(inlined_pointers(bytes, &it.at, 4));
    report(walked(row, bytes, 5));
    report(broken(3));
    report(broken(6));
    report(broken(9));
    report(macros(8));
    report(macros(1));
    report(inlined_results(3));
    report(nested_calls(9));
    report(declared(4));
    report(stepped(5));
    halved_sum(5, 9);
    report(between(2));
    report(between(30));
    report(alike_s8(0));
    report(alike_s8(1));
    report(alike_u8(0));
    report(alike_u8(1));
    report(run_ahead(bytes, 1));
    report(lent(900, 5, 7));
    report(structured(-9, 1, 40));
    report(reused(900, 3, 7));
    report(twice_pointed(bytes, nodes, 1));
    report(quotients(45, 6));
    report(quotients(3, 2));
    report(with_constants(3));
    report(passed_on(4));
    report(picked(3, 9, 0));
    report(picked(255, 200, 9));
    report(layered(5, 200));
    branched(1, 700);
    branched(3, 40);
    report(spilled(6936));
    interrupted();
    interrupted_too();
    report(result);
    report(written(5));
    report(written(1));
    report(borrowed(9));
    report(borrowed(4));
    report(borrowed_twice(9));
    report(cut_short(60, 1, 12));
    report(cut_short(3, 4, 300));
    report(never_true(27556));
    marked(5);
    strided();
    closed(8, 5);
    closed(150, 5);
    report(twins(7));
    report(kept_below(60, 1, -5));
    report(kept_up(5, 1, 7));
    p_termcpm();
}

void loop(void)
{
}

/*
 * Arduino.h の型・定数・マクロ・関数。ヘッダーを読み込まずに使える。
 * expected.txt の値は、Arduino の言語リファレンスの説明から求めたもの。
 */

#include <bdos.h>

int initialized;
int initializedVariant;
int target = 3;
char text[34];

/* どちらも、Core の関数の代わりに、setup() の前にこの順に呼ばれる */
void init(void)
{
    initialized = 1;
}

void initVariant(void)
{
    initializedVariant = initialized + 1;
}

void print(const char *s)
{
    while (*s)
        c_write(*s++);
}

void show(const char *name, long value)
{
    char digits[12];

    print(name);
    print(" ");
    print(ltoa(value, digits, 10));
    print("\r\n");
}

/* 割り込みが許可されていれば 1 */
unsigned char interruptsEnabled(void) __naked
{
    __asm
        ld a, i
        ld a, #0
        ret po
        inc a
        ret
    __endasm;
}

void types(void)
{
    byte b = 255;
    word w = 65535;
    boolean yes = 5;
    bool no = false;
    uint8_t u8 = 200;
    int32_t i32 = -100000;

    b++;
    w++;
    show("byte", b);
    show("word", w);
    show("boolean", yes);
    show("bool", no);
    show("uint8_t", u8);
    show("int32_t", i32);
    show("HIGH", HIGH);
    show("LOW", LOW);
    show("LSBFIRST", LSBFIRST);
    show("MSBFIRST", MSBFIRST);
    show("B101", B101);
    show("B00000101", B00000101);
    show("B11111111", B11111111);
}

void calculation(void)
{
    show("min", min(target, 4));
    show("max", max(target, 4));
    show("abs", abs(target - 10));
    show("constrain low", constrain(target, 5, 9));
    show("constrain in", constrain(target, 1, 9));
    show("constrain high", constrain(target, 0, 2));
    show("round", round(target + 0.4));
    show("round up", round(target + 0.5));
    show("round negative", round(-target - 0.5));
    show("sq", sq(target));
    show("PI", (long)(PI * 10000));
    show("HALF_PI", (long)(HALF_PI * 10000));
    show("TWO_PI", (long)(TWO_PI * 10000));
    show("EULER", (long)(EULER * 10000));
    show("radians", (long)(radians(180.0) * 10000));
    show("degrees", round(degrees(PI)));
    show("map", map(5, 0, 10, 0, 100));
    show("map reverse", map(2, 0, 10, 100, 0));
    show("map negative", map(-5, 0, 10, 0, 100));
    show("map offset", map(7, 2, 12, 100, 300));
}

void bits(void)
{
    unsigned int v = 0x1234;

    show("lowByte", lowByte(v));
    show("highByte", highByte(v));
    show("word 2", word(0x12, 0x34));
    show("word 1", word(65536 + 7));
    show("bit", bit(20));
    show("bitRead 1", bitRead(v, 2));
    show("bitRead 0", bitRead(v, 3));
    bitSet(v, 0);
    show("bitSet", v);
    bitClear(v, 2);
    show("bitClear", v);
    bitToggle(v, 12);
    show("bitToggle", v);
    bitWrite(v, 3, 1);
    show("bitWrite 1", v);
    bitWrite(v, 9, 0);
    show("bitWrite 0", v);
}

void randomNumbers(void)
{
    unsigned int i;
    unsigned int seen = 0;
    unsigned int outside = 0;
    long first, second, value;

    for (i = 0; i < 300; i++) {
        value = random(10, 20);
        if (value < 10 || value >= 20)
            outside++;
        else
            bitSet(seen, value - 10);
        value = random(1000000);
        if (value < 0 || value >= 1000000)
            outside++;
    }
    show("random outside", outside);
    show("random seen", seen);
    show("random 0", random(0));
    show("random empty", random(7, 7));
    randomSeed(1234);
    first = random(1000000);
    second = random(1000000);
    show("random differs", first != second);
    randomSeed(1234);
    show("randomSeed", first == random(1000000) && second == random(1000000));
    randomSeed(1234);
    randomSeed(0);      /* 何もしない */
    show("randomSeed 0", first == random(1000000));
    randomSeed(4321);
    show("another seed", first != random(1000000));
}

void strings(void)
{
    print(itoa(-32768, text, 10));
    print(" ");
    print(itoa(-1, text, 16));
    print(" ");
    print(itoa(10, text, 2));
    print(" ");
    print(utoa(65535U, text, 10));
    print(" ");
    print(ltoa(-2147483647 - 1, text, 10));
    print(" ");
    print(ltoa(-2, text, 16));
    print(" ");
    print(ultoa(4294967295, text, 36));
    print(" [");
    print(utoa(1, text, 1));
    print("]\r\n");
    strcpy(text, "Ab1 \t\n");
    show("strlen", strlen(text));
    show("isAlpha", isAlpha(text[0]) + isAlpha(text[2]) * 10);
    show("isDigit", isDigit(text[2]) + isDigit(text[0]) * 10);
    show("isAlphaNumeric", isAlphaNumeric(text[2]) + isAlphaNumeric(text[3]) * 10);
    show("isHexadecimalDigit", isHexadecimalDigit(text[1]) + isHexadecimalDigit('g') * 10);
    show("isSpace", isSpace(text[3]) + isSpace(text[0]) * 10);
    show("isWhitespace", isWhitespace(text[4]) + isWhitespace(text[5]) * 10);
    show("isUpperCase", isUpperCase(text[0]) + isUpperCase(text[1]) * 10);
    show("isLowerCase", isLowerCase(text[1]) + isLowerCase(text[0]) * 10);
    show("isPunct", isPunct('!') + isPunct('a') * 10);
    show("isControl", isControl(text[5]) + isControl(text[1]) * 10);
    show("isGraph", isGraph(text[1]) + isGraph(text[3]) * 10);
    show("isPrintable", isPrintable(text[3]) + isPrintable(text[5]) * 10);
    show("isAscii", isAscii('a') + isAscii(0x80) * 10);
    show("toAscii", toAscii(0xC1));
    c_write(toUpperCase('q'));
    c_write(toLowerCase('Q'));
    print("\r\n");
}

void setup(void)
{
    show("init", initialized);
    show("initVariant", initializedVariant);
    types();
    calculation();
    bits();
    randomNumbers();
    strings();
    noInterrupts();
    show("noInterrupts", interruptsEnabled());
    interrupts();
    show("interrupts", interruptsEnabled());
    show("F_CPU", F_CPU);
    show("clockCyclesPerMicrosecond", clockCyclesPerMicrosecond());
    show("microsecondsToClockCycles", microsecondsToClockCycles(10));
    show("clockCyclesToMicroseconds", clockCyclesToMicroseconds(70));
    p_termcpm();
}

void loop(void)
{
}

/*
 * WCharacter.h
 *
 * 文字の種類を調べるマクロと、変換するマクロ。Arduino.h が読み込む。
 */

#ifndef WCharacter_h
#define WCharacter_h

#include <ctype.h>
#include <stdbool.h>

#define isAlphaNumeric(c) ((bool)isalnum(c))
#define isAlpha(c) ((bool)isalpha(c))
#define isAscii(c) (((c) & ~0x7f) == 0)
#define isWhitespace(c) ((bool)isblank(c))
#define isControl(c) ((bool)iscntrl(c))
#define isDigit(c) ((bool)isdigit(c))
#define isGraph(c) ((bool)isgraph(c))
#define isLowerCase(c) ((bool)islower(c))
#define isPrintable(c) ((bool)isprint(c))
#define isPunct(c) ((bool)ispunct(c))
#define isSpace(c) ((bool)isspace(c))
#define isUpperCase(c) ((bool)isupper(c))
#define isHexadecimalDigit(c) ((bool)isxdigit(c))
#define toAscii(c) ((c) & 0x7f)
#define toLowerCase(c) tolower(c)
#define toUpperCase(c) toupper(c)

#endif /* WCharacter_h */

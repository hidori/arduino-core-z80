/* コンパイル済みのライブラリ（tests/build-options/libraries/Precompiled/ から作る）を使うスケッチ */

#include <precompiled.h>

int value;

void setup(void)
{
    value = precompiled(5);
}

void loop(void)
{
}

/* 警告が出るスケッチ。「コンパイラの警告」の設定で、出る警告が変わる */

#include <bdos.h>

#warning from the preprocessor

void unusedArgument(int never_used)
{
}

void setup(void)
{
    unsigned char c = c_read();

    if (c < 1000)       /* いつも正しい比較。「詳細」と「全て」のときだけ警告になる */
        unusedArgument(c << -1);
}

void loop(void)
{
}

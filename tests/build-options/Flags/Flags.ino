/*
 * ビルドのオプションを足す設定が、ファイルの種類ごとに届くかを確かめるスケッチ。
 * 届くと、その名前の変数ができる。
 */

void setup(void)
{
}

void loop(void)
{
}

#ifdef FROM_CPP
char cpp_from_cpp;
#endif
#ifdef FROM_C
char cpp_from_c;
#endif
#ifdef FROM_S
char cpp_from_s;
#endif
#ifdef FROM_BUILD
char cpp_from_build;
#endif

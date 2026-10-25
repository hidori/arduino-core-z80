/* 変数が、使えるメモリーの上限（boards.txt の upload.maximum_data_size）を超えるスケッチ */

unsigned char data[55046];

void setup(void)
{
    data[0] = 1;
}

void loop(void)
{
}

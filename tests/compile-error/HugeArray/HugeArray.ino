/*
 * 1 つで 64 KB 以上の変数。SDCC はエラーにせず、大きさを 16 ビットに切り捨てる
 */

int data[200][200];

void setup(void)
{
    data[100][100] = 1;
}

void loop(void)
{
}

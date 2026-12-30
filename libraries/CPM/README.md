# CPM

CP/M 2.2 の BDOS（システムコール）を C から呼ぶためのライブラリです。
Arduino Core for Z80 PCs の「CP/M」で使います。

```c
#include <bdos.h>

void setup(void)
{
    c_writestr("HELLO, CP/M!\r\n$");
    p_termcpm();
}

void loop(void)
{
}
```

関数の一覧は、[Core の README](../../README.md#cpmbdoshcpm) と [`src/bdos.h`](src/bdos.h) のコメントにあります。
サンプルは [`examples/`](examples/) にあります。

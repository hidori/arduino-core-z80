/*
 * multi_file-1
 *
 * 複数のファイル（ヘッダー、.c、.S）のスケッチ。
 * スケッチ名には、Arduino で使える _ と - を入れている（SDCC は、デバッグ情報のファイル名の
 * - を _ に変える）。setup() と loop() は、IDE が作る新しいスケッチと同じ書き方にしている。
 */

#include <bdos.h>
#include "local.h"

void setup() {
  c_writestr(LOCAL_MESSAGE);
  tab_message();
  asm_message();
  p_termcpm();
}

void loop() {
}

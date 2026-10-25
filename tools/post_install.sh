#!/bin/sh
# Boards Manager でインストールした後に、Arduino IDE / CLI が実行する。
# 失敗しても、足りないツールは最初のビルドのときに sdcc.sh が取得する。
exec sh "$(dirname "$0")/fetch-tools.sh"

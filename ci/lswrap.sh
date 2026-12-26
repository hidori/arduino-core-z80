#!/bin/bash
# IDE の言語サーバーを、入出力と標準エラーを記録するものに置き換える
R="$(dirname "$1")/resources/app/lib/backend/resources"
mv "$R/arduino-language-server" "$R/als.real"
cat > "$R/arduino-language-server" <<'X'
#!/bin/bash
d=/tmp/lslog/$(date +%H%M%S)-$$; mkdir -p $d; printf '%s\n' "$@" > $d/args
"$(dirname "$0")/als.real" "$@" < <(exec tee $d/in) > >(exec tee $d/out) 2> $d/err
echo "$(date +%T) $?" > $d/exit
X
chmod +x "$R/arduino-language-server"

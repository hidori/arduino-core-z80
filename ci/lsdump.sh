for d in /tmp/lslog/*; do
  echo "LSLOG == $d exit=$(cat $d/exit 2>/dev/null)"; tr '\n' ' ' < $d/args; echo
  grep -ao '"method":"[^"]*"' $d/in | sort | uniq -c | sed 's/^/LSLOG in /'
  echo "LSLOG 最後の要求："; tail -c 900 $d/in; echo
  sed 's/\x1b\[[0-9;]*m//g' $d/err > $d/e2
  if grep -aq '^panic' $d/e2; then sed -n '/^panic/,$p' $d/e2 | head -40 | cut -c1-240; else tail -12 $d/e2 | cut -c1-400; fi
done

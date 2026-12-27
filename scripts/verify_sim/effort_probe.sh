#!/bin/bash
# Which --effort values does each model accept? One tiny call per combination (a person runs this: it calls claude).
# Usage: effort_probe.sh [out.tsv]     columns: model, effort, exit code, is_error, output tokens, first stderr/result text
# An accepted value is not proof that it changes anything: a model without effort may ignore the flag silently,
# so read the text column for a warning and compare the output tokens.
OUT="${1:-/Users/taejin/Project/tj_finance/logs/verify_sim/effort_probe.tsv}"
mkdir -p "$(dirname "$OUT")"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
printf 'model\teffort\trc\tis_error\toutput_tokens\ttext\n' > "$OUT"
for model in haiku sonnet opus; do
  for effort in none low medium high xhigh max; do
    flag=(); [ "$effort" != none ] && flag=(--effort "$effort")
    claude -p "17 * 23 - 19 * 21 의 값만 답한다." --model "$model" ${flag[@]+"${flag[@]}"} --max-turns 1 \
      --output-format json > "$TMP/o" 2> "$TMP/e" < /dev/null
    rc=$?
    printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$model" "$effort" "$rc" \
      "$(jq -r '.is_error // empty' "$TMP/o" 2>/dev/null)" "$(jq -r '.usage.output_tokens // empty' "$TMP/o" 2>/dev/null)" \
      "$( { head -c 200 "$TMP/e"; jq -r '.result // empty' "$TMP/o" 2>/dev/null | head -c 100; } | tr '\n\t' '  ')" >> "$OUT"
  done
done
cat "$OUT"

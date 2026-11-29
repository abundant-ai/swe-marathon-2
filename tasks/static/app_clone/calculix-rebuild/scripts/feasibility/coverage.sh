#!/usr/bin/env bash
# Line coverage of the gold by (1) CalculiX's bundled ccx test suite and (2) cgx's bundled
# examples in batch mode plus the GUI probe. Run in the PROFILE=ON image:
#   coverage.sh <out_dir>
set -uo pipefail
OUT=${1:?out}; mkdir -p "$OUT"; F=$(dirname "$0")
bash "$F/run_suite.sh" /tmp/suite 1 900 > "$OUT/suite.log" 2>&1
gcovr -j 8 -r /src/CalculiX/ccx_2.24/src /src/CalculiX/ccx_2.24/src --print-summary \
      --json-summary "$OUT/ccx.json" > "$OUT/ccx.txt" 2>&1
tail -3 "$OUT/ccx.txt"

# cgx: every bundled example's command files in batch mode (no window), then the GUI probe
EX=/src/CalculiX/cgx_2.24/examples; W=$(mktemp -d); cp -a "$EX"/. "$W"/
printf 'allow_sys\n' > ~/.cgx
export DISPLAY=:1; Xvfb :1 -screen 0 1600x900x24 >/dev/null 2>&1 & sleep 2
for f in $(cd "$W" && find . -name '*.fbl' -o -name '*.fbd' | sort); do
  d=$(dirname "$W/$f"); ( cd "$d" && timeout 120 cgx -bg "$(basename "$f")" > /dev/null 2>&1 ); echo "$? $f"
done > "$OUT/cgx_batch.txt"
( cd "$W" && timeout 60 cgx -bg result.frd >/dev/null 2>&1 )
pkill Xvfb; sleep 1
bash "$F/gui_probe.sh" "$OUT/gui" > "$OUT/gui.log" 2>&1
gcovr -j 8 -r /src/CalculiX/cgx_2.24/src /src/CalculiX/cgx_2.24/src --print-summary \
      --json-summary "$OUT/cgx.json" > "$OUT/cgx.txt" 2>&1
tail -3 "$OUT/cgx.txt"

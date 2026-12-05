#!/usr/bin/env bash
# Run CalculiX's bundled test suite with the gold ccx, as upstream's `compare` does
# (one directory, alphabetical order, the same .rfn.inp exclusions), and keep every output.
#
#   run_suite.sh <out_dir> [threads] [timeout_sec]
#
# Writes <out_dir>/<case>.{dat,frd,sta,cvg,out,rc,time} plus any other file a case wrote.
set -uo pipefail
OUT=${1:?out dir}; THREADS=${2:-1}; TMO=${3:-600}
SRC=/src/CalculiX/ccx_2.24/test
mkdir -p "$OUT"; WORK=$(mktemp -d); cp -a "$SRC"/. "$WORK"/; cd "$WORK"
skip=" circ10pcent.rfn circ10p.rfn circ11p.rfn segmentsmooth.rfn segmentsmooth2.rfn contact4tetrefine.rfn contact4bad.rfn contact4badnl.rfn "
export OMP_NUM_THREADS=$THREADS CCX_NPROC_EQUATION_SOLVER=$THREADS
for inp in *.inp; do
  c=${inp%.inp}
  case "$skip" in *" $c "*) continue;; esac
  before=$(mktemp); ls -1 > "$before"
  s=$(date +%s.%N)
  timeout "$TMO" ccx -i "$c" > "$OUT/$c.out" 2>&1; rc=$?
  e=$(date +%s.%N)
  echo $rc > "$OUT/$c.rc"; awk -v a="$s" -v b="$e" 'BEGIN{printf "%.3f\n", b-a}' > "$OUT/$c.time"
  # keep every file the case created or changed (new names only; inputs stay in $SRC)
  ls -1 | comm -13 "$before" - | while read -r f; do [ -f "$f" ] && cp "$f" "$OUT/$f"; done
  for ext in dat frd sta cvg mtx; do [ -f "$c.$ext" ] && cp "$c.$ext" "$OUT/"; done
  rm -f "$before"
done
cp "$SRC"/*.ref "$OUT"/ 2>/dev/null || true
echo "done: $(ls "$OUT"/*.rc | wc -l) cases in $OUT"

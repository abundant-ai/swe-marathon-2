#!/usr/bin/env bash
# Find every file each bundled test case reads, by running the suite in upstream's order (one
# directory, alphabetical) under strace. A case's inputs are the files it opens for reading that
# it did not write itself: its deck, included files, and outputs of earlier cases (restart files,
# view factors, global models for submodels, ...).
#   trace_inputs.sh <out_dir>        -> <out_dir>/<case>.opens (one "mode path" per line)
set -uo pipefail
OUT=${1:?out}; mkdir -p "$OUT"
SRC=/src/CalculiX/ccx_2.24/test
WORK=$(mktemp -d); cp -a "$SRC"/. "$WORK"/; cd "$WORK"
skip=" circ10pcent.rfn circ10p.rfn circ11p.rfn segmentsmooth.rfn segmentsmooth2.rfn contact4tetrefine.rfn contact4bad.rfn contact4badnl.rfn "
export OMP_NUM_THREADS=1
for inp in *.inp; do
  c=${inp%.inp}
  case "$skip" in *" $c "*) continue;; esac
  strace -f -qq -e trace=openat -o "$OUT/$c.strace" timeout 900 ccx -i "$c" > /dev/null 2>&1
  echo $? > "$OUT/$c.rc"
  # keep relative paths in the work dir: O_RDONLY opens are reads, O_WRONLY/O_RDWR|O_CREAT writes
  grep -v ENOENT "$OUT/$c.strace" | sed -nE 's/.*openat\(AT_FDCWD, "([^"/][^"]*)", ([A-Z_|]+).*/\2 \1/p' \
    | sort -u > "$OUT/$c.opens"
  rm -f "$OUT/$c.strace"
done
echo "traced $(ls "$OUT"/*.opens | wc -l) cases"

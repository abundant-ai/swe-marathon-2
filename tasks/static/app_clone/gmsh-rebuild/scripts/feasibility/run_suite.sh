#!/usr/bin/env bash
# Run Gmsh's own test material with a gold build and keep every output.
#
#   run_suite.sh <out_dir> <threads> <timeout_sec> <gmsh_prefix> [parallel_jobs]
#
# Cases: every .geo under tutorials/, examples/ and benchmarks/ (upstream's CTest runs these as
# `gmsh FILE -3 -nopopup -o tmp.msh`), plus every Python API script under tutorials/python/ and
# examples/api/ (run as `python3 FILE -nopopup`). Each case runs in a private copy of its own
# directory with a fresh HOME, so parallel cases can't mix outputs or share ~/.gmshrc.
# GMSH_WRAP (e.g. "setarch -R") is put in front of every command. SUITE_KINDS ("geo py" by
# default) selects the case kinds; GMSH_PY overrides the PYTHONPATH that provides gmsh.py (e.g.
# the gold API client in /opt/gold/python).
# Writes <out_dir>/<case_id>/{log,rc,time,files/...}; case_id is the path with / -> __.
set -uo pipefail
if [ "${1:-}" = __case ]; then
  # internal: one case.  __case <kind> <relpath> <out_dir> <threads> <timeout> <prefix>
  kind=$2 rel=$3 OUT=$4 T=$5 TMO=$6 P=$7
  id=${rel//\//__}; dst="$OUT/$id"; mkdir -p "$dst/files"
  # API scripts read data next to their folder (tutorials/python/t7.py opens ../t7_bgmesh.pos)
  base=$(dirname "$rel"); [ "$kind" = py ] && base=$(dirname "$base")
  tmp=$(mktemp -d); mkdir -p "$tmp/w/$base" "$tmp/home"
  cp -a "/src/gmsh/$base/." "$tmp/w/$base/"
  cd "$tmp/w/$(dirname "$rel")"; f=$(basename "$rel")
  touch -d '-1 second' "$tmp/marker"
  s=$(date +%s.%N)
  if [ "$kind" = geo ]; then
    HOME=$tmp/home OMP_NUM_THREADS=$T timeout -k 5 "$TMO" ${GMSH_WRAP:-} "$P/bin/gmsh" "$f" -3 -nopopup -nt "$T" \
      -o "${f%.geo}.case.msh" > "$dst/log" 2>&1 < /dev/null; rc=$?
  else
    HOME=$tmp/home OMP_NUM_THREADS=$T PYTHONPATH="${GMSH_PY:-$P/lib}" LD_LIBRARY_PATH="$P/lib" \
      timeout -k 5 "$TMO" ${GMSH_WRAP:-} python3 "$f" -nopopup > "$dst/log" 2>&1 < /dev/null; rc=$?
  fi
  e=$(date +%s.%N)
  echo $rc > "$dst/rc"; awk -v a="$s" -v b="$e" 'BEGIN{printf "%.3f\n", b-a}' > "$dst/time"
  # every file the case created or modified, anywhere under its working copy
  (cd "$tmp/w" && find . -type f -newer "$tmp/marker" ! -name '*.gcda' -print0 |
     while IFS= read -r -d '' x; do mkdir -p "$dst/files/$(dirname "$x")"; cp "$x" "$dst/files/$x"; done)
  cd /; rm -rf "$tmp"; exit 0
fi

OUT=${1:?out dir}; T=${2:-1}; TMO=${3:-300}; P=${4:-/opt/gmsh}; J=${5:-8}
mkdir -p "$OUT"; self=$(readlink -f "$0")
cd /src/gmsh
K=${SUITE_KINDS:-geo py}
{ [[ " $K " == *" geo "* ]] && find tutorials examples benchmarks -name '*.geo' | sort | sed 's/^/geo /'
  [[ " $K " == *" py "* ]] && find tutorials/python examples/api -name '*.py' | sort | sed 's/^/py /'; } > "$OUT/cases.txt"
echo "$(wc -l < "$OUT/cases.txt") cases, threads=$T timeout=$TMO prefix=$P jobs=$J"
# longest-first is unknown up front; put the *_large/speccpu dirs first so they don't straggle
{ grep -E '_large/|speccpu/' "$OUT/cases.txt"; grep -vE '_large/|speccpu/' "$OUT/cases.txt"; } |
  xargs -P "$J" -L 1 bash -c '"$0" __case "$1" "$2" "'"$OUT"'" "'"$T"'" "'"$TMO"'" "'"$P"'"' "$self"
echo "done: $(ls "$OUT" | grep -vc cases.txt) case dirs in $OUT"

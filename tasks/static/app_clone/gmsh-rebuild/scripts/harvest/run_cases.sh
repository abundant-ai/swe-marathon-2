#!/usr/bin/env bash
# Run generated harvest cases (gen_cases.py output) with a gold build and keep every output.
#
#   run_cases.sh <cases_dir> <out_dir> <gmsh_prefix> [jobs] [timeout_sec] [family ...]
#
# Each case runs in a private copy of its folder with a fresh HOME and one thread; `cmd` is run
# with bash, $GMSH pointing at <gmsh_prefix>/bin/gmsh and gmsh.py on PYTHONPATH (GMSH_PY
# overrides it). gui cases get one of <jobs> Xvfb displays (:110 ...), locked while in use.
# GMSH_WRAP (e.g. "setarch x86_64 -R") goes in front of every command.
# Writes <out_dir>/<family>__<id>/{log,rc,time,files/...}, the layout compare_runs.py reads.
set -uo pipefail
if [ "${1:-}" = __case ]; then
  c=$2 OUT=$3 P=$4 TMO=$5 J=$6
  fam=$(basename "$(dirname "$c")"); id="${fam}__$(basename "$c")"; dst="$OUT/$id"; mkdir -p "$dst/files"
  tmp=$(mktemp -d); mkdir -p "$tmp/w" "$tmp/home"; cp -a "$c/." "$tmp/w/"
  if [ -f "$c/tree" ]; then b=$(cat "$c/tree"); mkdir -p "$tmp/w/$b"; cp -a "${TREE:-/src/gmsh}/$b/." "$tmp/w/$b/"; fi
  kind=$(cat "$c/kind"); cd "$tmp/w"; rm -f cmd kind tree
  envs=(HOME="$tmp/home" TMPDIR="$tmp/home" OMP_NUM_THREADS=1 GMSH="$P/bin/gmsh"
        PYTHONPATH="${GMSH_PY:-$P/lib}" LD_LIBRARY_PATH="$P/lib" LIBGL_ALWAYS_SOFTWARE=1 PYTHONDONTWRITEBYTECODE=1)
  if [ "$kind" = gui ]; then
    for i in $(seq 0 $((J - 1))); do
      exec {lk}>"/tmp/xvfb-slot.$i"; flock -n $lk && { envs+=(DISPLAY=":$((110 + i))"); break; }
      exec {lk}>&-
    done
  fi
  touch -d '-1 second' "$tmp/marker"; s=$(date +%s.%N)
  env "${envs[@]}" timeout -k 5 "$TMO" ${GMSH_WRAP:-} bash -c "$(cat "$c/cmd")" > "$dst/log" 2>&1 < /dev/null; rc=$?
  e=$(date +%s.%N)
  echo $rc > "$dst/rc"; awk -v a="$s" -v b="$e" 'BEGIN{printf "%.3f\n", b-a}' > "$dst/time"
  find . -type f -newer "$tmp/marker" ! -name '*.gcda' -print0 |
    while IFS= read -r -d '' x; do mkdir -p "$dst/files/$(dirname "$x")"; cp "$x" "$dst/files/$x"; done
  cd /; rm -rf "$tmp"; exit 0
fi
CASES=${1:?cases}; OUT=${2:?out}; P=${3:?prefix}; J=${4:-8}; TMO=${5:-120}; shift 5 2>/dev/null || shift $#
mkdir -p "$OUT"; self=$(readlink -f "$0")
fams=("$@"); [ ${#fams[@]} -eq 0 ] && fams=($(ls "$CASES"))
for i in $(seq 0 $((J - 1))); do
  pgrep -f "Xvfb :$((110 + i)) " >/dev/null || { Xvfb ":$((110 + i))" -screen 0 1600x1000x24 -nolisten tcp > /dev/null 2>&1 & }
done
sleep 2
for f in "${fams[@]}"; do ls -d "$CASES/$f"/*/; done | sed 's:/$::' > "$OUT/cases.txt"
echo "$(wc -l < "$OUT/cases.txt") cases (${fams[*]}), prefix=$P jobs=$J timeout=$TMO"
xargs -P "$J" -I{} bash "$self" __case {} "$OUT" "$P" "$TMO" "$J" < "$OUT/cases.txt"
echo "done: $(ls -d "$OUT"/*/ | wc -l) case dirs in $OUT"

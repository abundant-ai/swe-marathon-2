#!/usr/bin/env bash
# Run generated Blender harvest cases in parallel, recording rc, time, log, and created files.
#
#   run_cases.sh <cases_dir> <out_dir> <blender_prefix> [jobs] [timeout_sec] [family ...]
set -uo pipefail

if [ "${1:-}" = __case ]; then
  c=$2 OUT=$3 P=$4 TMO=$5 J=$6
  fam=$(basename "$(dirname "$c")")
  id="${fam}__$(basename "$c")"
  dst="$OUT/$id"
  mkdir -p "$dst/files"

  tmp=$(mktemp -d)
  mkdir -p "$tmp/w" "$tmp/home"
  cp -a "$c/." "$tmp/w/"
  kind=$(cat "$c/kind")
  cd "$tmp/w"
  rm -f cmd kind

  envs=(
    HOME="$tmp/home"
    TMPDIR="$tmp/home"
    OMP_NUM_THREADS=1
    LP_NUM_THREADS=1
    LIBGL_ALWAYS_SOFTWARE=1
    PYTHONDONTWRITEBYTECODE=1
    BLENDER="$P/blender"
    SRC="${SRC:-/src/blender}"
    TESTDATA="${TESTDATA:-/data/blender-test-data}"
  )
  if [ "$kind" = gl ] || [ "$kind" = gui ]; then
    for i in $(seq 0 $((J - 1))); do
      exec {lk}>"/tmp/xvfb-slot.$i"
      if flock -n "$lk"; then
        envs+=(DISPLAY=":$((110 + i))")
        break
      fi
      exec {lk}>&-
    done
  fi

  touch -d '-1 second' "$tmp/marker"
  s=$(date +%s.%N)
  env "${envs[@]}" timeout -k 5 "$TMO" ${BLENDER_WRAP:-} bash -c "$(cat "$c/cmd")" > "$dst/log" 2>&1 < /dev/null
  rc=$?
  e=$(date +%s.%N)

  echo "$rc" > "$dst/rc"
  awk -v a="$s" -v b="$e" 'BEGIN{printf "%.3f\n", b-a}' > "$dst/time"
  find . -type f -newer "$tmp/marker" ! -name '*.gcda' ! -name '*.blend1' -print0 |
    while IFS= read -r -d '' x; do
      mkdir -p "$dst/files/$(dirname "$x")"
      cp "$x" "$dst/files/$x"
    done
  cd /
  rm -rf "$tmp"
  exit 0
fi

CASES=${1:?cases dir}
OUT=${2:?out dir}
P=${3:?blender prefix}
J=${4:-8}
TMO=${5:-180}
shift 5 2>/dev/null || shift $#

mkdir -p "$OUT"
self=$(readlink -f "$0")
fams=("$@")
[ ${#fams[@]} -eq 0 ] && mapfile -t fams < <(ls "$CASES")

for i in $(seq 0 $((J - 1))); do
  pgrep -f "Xvfb :$((110 + i)) " >/dev/null || {
    Xvfb ":$((110 + i))" -screen 0 1280x800x24 -nolisten tcp >/dev/null 2>&1 &
  }
done
sleep 2

: > "$OUT/cases.txt"
for f in "${fams[@]}"; do
  [ -d "$CASES/$f" ] || continue
  ls -d "$CASES/$f"/*/ 2>/dev/null | sed 's:/$::' >> "$OUT/cases.txt" || true
done

echo "$(wc -l < "$OUT/cases.txt") cases (${fams[*]}), prefix=$P jobs=$J timeout=$TMO"
xargs -P "$J" -I{} bash "$self" __case {} "$OUT" "$P" "$TMO" "$J" < "$OUT/cases.txt"
echo "done: $(find "$OUT" -mindepth 1 -maxdepth 1 -type d | wc -l) case dirs in $OUT"

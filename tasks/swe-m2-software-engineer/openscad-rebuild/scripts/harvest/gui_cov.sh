#!/bin/bash
# gui_cov.sh OUTDIR [BIN] [SESSION...]: play GUI sessions (4 at a time) and, with the gcov
# build, write gcovr line detail for them alone. Needs /g (generated inputs) mounted.
set -u
OUT=$1; BIN=${2:-/bc/openscad}; shift; shift || true
apt-get update -qq >/dev/null 2>&1; apt-get install -y -qq xdotool >/dev/null 2>&1
mkdir -p /share && ln -sfn /opt/openscad/share/openscad /share/openscad
mkdir -p $OUT
SESSIONS=${*:-$(python3 -c 'import sys; sys.path.insert(0,"/h"); from gui_sessions import SESSIONS; print(" ".join(SESSIONS))')}
[ "$BIN" = /bc/openscad ] && find /bc -name '*.gcda' -delete
i=0
for s in $SESSIONS; do
  [ "$s" = probe ] && continue
  i=$((i+1)); python3 /h/gui_driver.py $s $OUT/$s --openscad $BIN --gen /g --display :$((20+i)) >> $OUT/driver.log 2>&1 &
  [ $((i % 4)) = 0 ] && wait
done
wait
cat $OUT/driver.log
if [ "$BIN" = /bc/openscad ]; then
  /bc/v/bin/gcovr -r /src /bc --object-directory /bc --filter /src/src/ --exclude /src/src/ext/ \
    --exclude-throw-branches --gcov-ignore-errors=no_working_dir_found \
    --gcov-ignore-parse-errors=negative_hits.warn_once_per_file -j 8 \
    --json-summary $OUT/summary.json --json $OUT/detail.json > $OUT/gcovr.log 2>&1
fi

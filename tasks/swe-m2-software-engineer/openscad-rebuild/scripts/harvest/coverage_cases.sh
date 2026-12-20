#!/bin/bash
# coverage_cases.sh CASES OUTDIR [GUI_SESSIONS_DIR]
# Replay harvest cases once on the gcov build (/bc/openscad in the oscad-bc volume) and
# write gcovr summary + line detail for src/ (without src/ext/).
set -u
CASES=$1; OUT=$2; GEN=${GEN:-}
[ -x /bc/v/bin/gcovr ] || { echo "gcovr venv missing in /bc/v"; exit 1; }
# the gcov binary looks for its resources in ../share/openscad: use the release's
mkdir -p /share && ln -sfn /opt/openscad/share/openscad /share/openscad
[ "${KEEP_COUNTERS:-0}" = 1 ] || find /bc -name '*.gcda' -delete
Xvfb :8 -screen 0 1280x1024x24 >/dev/null 2>&1 & export DISPLAY=:8; sleep 2
mkdir -p $OUT
python3 /h/record.py "$CASES" $OUT/replay --openscad /bc/openscad --runs 1 --jobs 8 --extra-data /bc/tests/data ${GEN:+--gen $GEN} > $OUT/replay.log 2>&1
tail -1 $OUT/replay.log
if [ $# -ge 3 ]; then for s in "$3"/*.sh; do timeout 300 bash "$s" $OUT/gui/$(basename $s .sh) >> $OUT/gui.log 2>&1; done; fi
G="/bc/v/bin/gcovr -r /src /bc --object-directory /bc --filter /src/src/ --exclude /src/src/ext/ \
  --exclude-throw-branches --gcov-ignore-errors=no_working_dir_found \
  --gcov-ignore-parse-errors=negative_hits.warn_once_per_file -j 8"
$G --json-summary $OUT/summary.json --json $OUT/detail.json > $OUT/gcovr.log 2>&1
python3 - "$OUT" <<'PY'
import json, sys
d = json.load(open(sys.argv[1] + "/summary.json"))
print("lines %.1f%%  functions %.1f%%  branches %.1f%%" % (d["line_percent"], d["function_percent"], d["branch_percent"]))
PY
rm -rf $OUT/replay/files

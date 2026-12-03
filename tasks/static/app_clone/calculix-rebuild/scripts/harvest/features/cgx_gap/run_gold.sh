#!/bin/bash
# Throwaway Harbor task that records the cgx_gap cases on the gold (built with --coverage, cgx at
# -O0 like the coverage run behind GAPS.md) and measures the cgx line coverage they add on top of
# the graded batch cases + scripted GUI sessions (experiment/cua-controls/coverage/pull3/cov).
#   features/cgx_gap/run_gold.sh OUTDIR
#   oddish run OUTDIR/swe-m2_software-engineering_calculix-gap-cases -a nop --n-trials 1 --no-publish -b
#   oddish cancel <task-id> --qa -f
# Results in /logs/verifier: records.jsonl (two gold runs per case), stdout.tgz (r1 stdout, rc and
# output file sizes of every case), cov_mine_summary.json, cov_merged_summary.json,
# uncovered_after.json (merged; same shape as uncovered_lines.json), cov.log.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); H=$(cd "$here/../.." && pwd); task=$(cd "$H/../.." && pwd)
name=swe-m2_software-engineering_calculix-gap-cases
out=$1/$name
rm -rf "$out"; mkdir -p "$out/environment" "$out/solution" "$out/tests/harvest" "$out/tests/gap" "$out/tests/base"
# gold image, coverage build; cgx unoptimised so lines map to source as in the base traces
python3 - "$task/scripts/gold/Dockerfile" "$out/environment/Dockerfile" <<'PY'
import sys
s = open(sys.argv[1]).read()
a = "ARG PROFILE=OFF"; b = 's|^CFLAGS = -O2|CFLAGS = $COV -O2|'
assert s.count(a) == 1 and s.count(b) == 1
s = s.replace(a, "ARG PROFILE=ON").replace(b, 's|^CFLAGS = -O2|CFLAGS = $COV -O0 -fprofile-update=atomic|')
open(sys.argv[2], "w").write(s)
PY
printf '#!/bin/bash\ntrue\n' > "$out/solution/solve.sh"; chmod +x "$out/solution/solve.sh"
cp "$H/record.py" "$H/normalize.py" "$H/compare.py" "$out/tests/harvest/"
rsync -a --exclude 'records.jsonl' --exclude '*.json' --exclude 'NOTES.md' --exclude 'GAPS.md' \
  --exclude 'run_gold.sh' --exclude '__pycache__' --exclude 'dev' "$here/" "$out/tests/gap/"
base=$task/experiment/cua-controls/coverage/pull3/cov
gzip -c "$base/trace_batch.json" > "$out/tests/base/trace_batch.json.gz"
gzip -c "$base/trace_gui.json" > "$out/tests/base/trace_gui.json.gz"
cat > "$out/tests/test.sh" <<'SH'
#!/bin/bash
set -u
O=/logs/verifier; mkdir -p $O
SRC=/src/CalculiX/cgx_2.24/src
N=$(python3 -c 'import os; print(len(os.sched_getaffinity(0)))')
find $SRC -name '*.gcda' -delete
cd /tmp
python3 /tests/harvest/record.py /tests/gap/cases.jsonl /tests/gap /tmp/rec --jobs $N --timeout 150 --mem-gb 3 > $O/record.log 2>&1
cp /tmp/rec/records.jsonl $O/
( cd /tmp/rec && for d in */; do d=${d%/}; [ -d $d/r1 ] && ls -l $d/r1 > $d/r1/LISTING; done
  tar czf $O/stdout.tgz */r1/stdout */r1/rc */r1/LISTING */r2/stdout 2>/dev/null )
# small text outputs (for writing NOTES and debugging): every r1 file under 200 kB, max 20 MB in total
( cd /tmp/rec && find . -path '*/r1/*' -type f -size -200k | head -5000 | tar czf $O/outputs.tgz -T - 2>/dev/null )
gunzip -c /tests/base/trace_batch.json.gz > /tmp/tb.json; gunzip -c /tests/base/trace_gui.json.gz > /tmp/tg.json
cd $SRC
{ gcovr -r $SRC $SRC --gcov-ignore-parse-errors=all --gcov-ignore-errors=all --json /tmp/mine.json --json-summary $O/cov_mine_summary.json
  gcovr --add-tracefile /tmp/tb.json --add-tracefile /tmp/tg.json --json-summary /tmp/base_summary.json
  gcovr --add-tracefile /tmp/tb.json --add-tracefile /tmp/tg.json --add-tracefile /tmp/mine.json \
        --json-summary $O/cov_merged_summary.json --json /tmp/merged.json; } > $O/cov.log 2>&1
gzip -c /tmp/mine.json > $O/cov_mine.json.gz
python3 - >> $O/cov.log 2>&1 <<'PY'
import json
m = json.load(open("/tmp/merged.json"))
unc = {f["file"]: sorted(l["line_number"] for l in f["lines"] if l["count"] == 0) for f in m["files"]}
json.dump(unc, open("/logs/verifier/uncovered_after.json", "w"))
for n in ("/tmp/base_summary.json", "/logs/verifier/cov_mine_summary.json", "/logs/verifier/cov_merged_summary.json"):
    s = json.load(open(n)); print(n, s["line_covered"], s["line_total"], s["line_percent"])
PY
tail -2 $O/record.log >> $O/cov.log
echo 1 > $O/reward.txt
SH
chmod +x "$out/tests/test.sh"
echo "Gold recording + coverage of the cgx_gap cases. Run it with the nop agent." > "$out/instruction.md"
cat > "$out/task.toml" <<TOML
schema_version = "1.4"

[task]
name = "abundant/$name"
description = "Throwaway: records the calculix-rebuild cgx_gap cases on the coverage gold. nop agent only."

[metadata]
reward_type = "binary"

[agent]
timeout_sec = 600

[environment]
build_timeout_sec = 3600
cpus = 8
memory_mb = 16384
storage_mb = 20480
gpus = 0
network_mode = "no-network"

[verifier]
timeout_sec = 3600
user = "root"
network_mode = "no-network"
TOML
du -sh "$out"
echo "$out"

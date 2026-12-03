#!/bin/bash
# Assembles a throwaway Harbor task that records the whole dataset on Oddish (amd64, plain gold):
# builds the bundle (build_bundle.py), records every batch case three times (record.py: 1, 1 and 4
# threads), runs every GUI session twice (gui_sessions.py, features/gui/sessions_extra.py), and
# leaves the results in /out (rec.tgz, gui.tgz, summary.json).
#   scripts/harvest/make_record_task.sh OUTDIR [PRIOR_RECORDS.jsonl]   (prior records: those cases are not rerun)
#   oddish run OUTDIR/swe-m2_software-engineering_calculix-record -a oracle --n-trials 1 --artifact /out --no-publish --background
#   oddish cancel <task> --qa --force
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/../.." && pwd)
out=$1/swe-m2_software-engineering_calculix-record
rm -rf "$out"; mkdir -p "$out/environment" "$out/solution" "$out/tests"
cp "$task/scripts/gold/Dockerfile" "$out/environment/Dockerfile"
printf '**/.git\n' > "$out/environment/.dockerignore"
cat >> "$out/environment/Dockerfile" <<'DOCKER'
# Recording only: Debian BLAS/LAPACK for the alternative build, a folder for the results.
RUN apt-get update && apt-get install -y --no-install-recommends liblapack-dev libblas-dev \
    && rm -rf /var/lib/apt/lists/* && mkdir -p /out
DOCKER
cp "$task/solution/upstream-sources.tar.xz" "$task/solution/rebuild/compile.sh" "$out/solution/"
[ $# -ge 2 ] && cp "$2" "$out/solution/prior_records.jsonl"
# harvest scripts and feature decks, without coverage traces, run outputs and caches
rsync -a --exclude '__pycache__' --exclude '*trace*.json*' --exclude 'cov_mine*' --exclude '.mine_trace*' \
  --exclude 'features/gui/runs' --exclude 'features/gui/dev' --exclude 'records.jsonl' \
  "$here/" "$out/solution/harvest/"
du -sh "$out/solution/harvest"
cat > "$out/solution/solve.sh" <<'SH'
#!/bin/bash
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd); H=$here/harvest
N=$(python3 -c 'import os; print(len(os.sched_getaffinity(0)))')   # not nproc: it honours OMP_NUM_THREADS
{ ccx -v; uname -m; echo "workers $N"; date -u; } > /out/version.txt 2>&1
# Alternative build: CalculiX's own source, -O3 -march=native -ffp-contract=fast, Debian LAPACK.
mkdir -p /tmp/alt/rebuild && tar -xJf "$here/upstream-sources.tar.xz" -C /tmp/alt/rebuild && cp "$here/compile.sh" /tmp/alt/rebuild/
sed -i 's/-O2 -I/-O3 -march=native -ffp-contract=fast -I/; s/FFLAGS="-w -O2/FFLAGS="-w -O3 -march=native -ffp-contract=fast/' /tmp/alt/rebuild/compile.sh
( cd /tmp/alt/rebuild && bash compile.sh ) > /out/alt_build.log 2>&1
ls -l /tmp/alt/rebuild/bin >> /out/alt_build.log
python3 "$H/build_bundle.py" "$H" /tmp/bundle > /out/bundle.log 2>&1
cp /tmp/bundle/manifest.jsonl /out/manifest.jsonl
mkdir -p /tmp/rec && [ -f "$here/prior_records.jsonl" ] && cp "$here/prior_records.jsonl" /tmp/rec/records.jsonl
# up to three attempts: a case the recorder dies in is marked lost and skipped on the next one
for attempt in 1 2 3; do
  timeout 25000 python3 "$H/record.py" /tmp/bundle/manifest.jsonl /tmp/bundle /tmp/rec --resume \
    --jobs "$N" --timeout 200 --thread-check 4 --mem-gb 4 --discard --alt-bin /tmp/alt/rebuild/bin >> /out/record.log 2>&1 && break
  echo "attempt $attempt ended with $?" >> /out/record.log
done
cp /tmp/rec/records.jsonl /out/records.jsonl
python3 - > /out/summary.json <<'PY'
import json, collections
recs = [json.loads(l) for l in open("/out/records.jsonl")]
by = collections.defaultdict(lambda: {"cases": 0, "rc0": 0, "unstable": 0, "thread_tol_files": 0, "alt_tol_files": 0})
for r in recs:
    b = by[r["set"]]; b["cases"] += 1; b["rc0"] += r["rc"] == 0
    b["unstable"] += not all(r["stable"].values())
    b["thread_tol_files"] += sum(1 for k, v in r.get("threads_tol", {}).items() if not v and k != "rc")
    b["alt_tol_files"] += sum(1 for k, v in r.get("alt_tol", {}).items() if not v and k != "rc")
print(json.dumps({"cases": len(recs), "sets": by}, indent=1))
PY
ls -la /out; cat /out/version.txt /out/summary.json; tail -3 /out/record.log /out/alt_build.log
SH
chmod +x "$out/solution/solve.sh"
cat > "$out/tests/test.sh" <<'SH'
#!/bin/bash
mkdir -p /logs/verifier
if [ -s /out/summary.json ]; then echo 1; else echo 0; fi > /logs/verifier/reward.txt
cp /out/summary.json /out/version.txt /logs/verifier/ 2>/dev/null || true
SH
chmod +x "$out/tests/test.sh"
echo "Dataset recording. Run it with the oracle agent; solution/solve.sh does everything." > "$out/instruction.md"
cat > "$out/task.toml" <<'TOML'
schema_version = "1.4"
artifacts = ["/out"]

[task]
name = "abundant/swe-m2_software-engineering_calculix-record"
description = "Throwaway: records the calculix-rebuild dataset on the gold. Oracle agent only."

[metadata]
reward_type = "binary"

[agent]
timeout_sec = 28800
user = "root"
network_mode = "no-network"

[environment]
build_timeout_sec = 3600
cpus = 16
memory_mb = 65536
storage_mb = 102400
gpus = 0
workdir = "/out"
network_mode = "no-network"

[verifier]
timeout_sec = 600
network_mode = "no-network"
TOML
echo "$out"

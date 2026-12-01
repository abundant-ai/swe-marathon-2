#!/bin/bash
# Assembles a throwaway Harbor task that runs harvest round 1 on Oddish (amd64): the gold build
# with the coverage build (PROFILE=ON), then solution/solve.sh, which
#   1. generates the harvest cases (gen_cases.py) inside the container,
#   2. records them twice with the release gold (setarch -R, one thread) and compares the runs,
#   3. measures line coverage: upstream's suite alone, then adding one harvest family at a time.
# Results in /out. Round 3 adds the hand-written f_<group> families (features/). Round 2 added the guix family (interactive GUI sessions, gui_session.py).
#   scripts/harvest/make_harvest.sh SRC_DIR OUTDIR
#   oddish run OUTDIR/swe-m2_software-engineering_gmsh-harvest -a oracle --n-trials 1 --artifact /out
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/../.." && pwd)
src=$(cd "$1" && pwd); out=$2/swe-m2_software-engineering_gmsh-harvest
rm -rf "$out"; mkdir -p "$out/environment/src" "$out/solution" "$out/tests"
sed "s/^ARG PROFILE=OFF/ARG PROFILE=ON/" "$task/scripts/gold/Dockerfile" > "$out/environment/Dockerfile"
cp -r "$task/environment/api_rpc" "$out/environment/api_rpc"
cp "$src/gmsh-gmsh_4_15_2.tar.gz" "$src/mmg-5.8.0.tar.gz" "$out/environment/src/"
printf "**/.git\n" > "$out/environment/.dockerignore"
printf '# Harvest only: a folder for the results.\nRUN mkdir -p /out\n' >> "$out/environment/Dockerfile"
cp "$task/scripts/feasibility"/{run_suite.sh,compare_runs.py,cov_report.py} "$out/solution/"
cp "$here"/{gen_cases.py,run_cases.sh,gui_session.py} "$out/solution/"; cp -r "$here/api" "$out/solution/api"; cp -r "$here/features" "$out/solution/features"
rm -rf "$out/solution/api/__pycache__"
cat > "$out/solution/solve.sh" <<'SH'
#!/bin/bash
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
trap 'pkill Xvfb 2>/dev/null; true' EXIT
J=$(nproc); [ "$J" -gt 8 ] && J=8
t0=$(date +%s); stamp() { echo "$1: $(( $(date +%s) - t0 )) s" >> /out/timing.txt; }
{ /opt/gmsh/bin/gmsh -version; uname -m; nproc; } > /out/version.txt 2>&1
WRAP="setarch $(uname -m) -R"; $WRAP true || { echo "setarch -R not allowed" >> /out/version.txt; WRAP=""; }
python3 "$here/gen_cases.py" /src/gmsh /work/cases > /out/gen.txt 2>&1; stamp gen
# 1. gold recordings A and B
for r in A B; do
  GMSH_WRAP="$WRAP" bash "$here/run_cases.sh" /work/cases /work/$r /opt/gmsh $J 120 > /out/run$r.log 2>&1; stamp "record $r"
done
python3 "$here/compare_runs.py" /work/A /work/B --json /work/summary-AB.json > /out/compare-AB.txt 2>&1
python3 - > /out/determinism.json <<'PY'
import json
d = json.load(open("/work/summary-AB.json"))["pairs"]["repeat A-B"]
out = {c: {"status": e["status"], "rc": e["rc"][0],
           "bad": {n: v for n, v in e["files"].items() if not v.startswith("same")}} for c, e in d.items()}
print(json.dumps(out, indent=0, sort_keys=True))
PY
stamp compare
# keep run A (logs, rc, times; files when the whole run is small enough)
du -sh /work/A /work/B > /out/runs-size.txt
sz=$(du -sm /work/A | cut -f1)
if [ "$sz" -lt 1500 ]; then tar -C /work -czf /out/A.tgz A; else (cd /work && find A -name files -prune -o -type f -print | tar -czf /out/A-logs.tgz -T -); fi
rm -rf /work/B
# 2. coverage: suite alone, then one family at a time (cumulative)
cov() { gcovr -r /src/gmsh /b/cov -j $J --gcov-ignore-parse-errors=all --gcov-ignore-errors=no_working_dir_found \
          --json-summary-pretty -o /out/cov-$1.json > /out/gcovr-$1.log 2>&1
        { echo "== $1"; python3 "$here/cov_report.py" /out/cov-$1.json; } >> /out/coverage.txt; stamp "cov $1"; }
find /b/cov -name '*.gcda' -delete
SUITE_KINDS="geo py" bash "$here/run_suite.sh" /work/cs 1 300 /opt/gmsh-cov $J > /out/cov-suite-run.log 2>&1; rm -rf /work/cs
cov suite
for f in cli algo opt fmt post mutate gui guix api $(ls /work/cases | grep "^f_"); do
  bash "$here/run_cases.sh" /work/cases /work/c-$f /opt/gmsh-cov $J 900 $f > /out/cov-run-$f.log 2>&1; rm -rf /work/c-$f
  cov "+$f"
done
python3 - > /out/summary.json <<'PY'
import json, re
txt = open("/out/coverage.txt").read()
print(json.dumps({"done": True, "coverage_blocks": len(re.findall("^== ", txt, re.M))}))
PY
cat /out/version.txt /out/gen.txt /out/timing.txt; head -40 /out/compare-AB.txt; grep -E "^==|TOTAL|^ALL" /out/coverage.txt
SH
chmod +x "$out/solution/solve.sh"
cat > "$out/tests/test.sh" <<'SH'
#!/bin/bash
mkdir -p /logs/verifier
if [ -s /out/summary.json ]; then echo 1; else echo 0; fi > /logs/verifier/reward.txt
cp /out/compare-AB.txt /out/coverage.txt /out/timing.txt /out/gen.txt /logs/verifier/ 2>/dev/null || true
SH
chmod +x "$out/tests/test.sh"
cat > "$out/instruction.md" <<'MD'
Throwaway harvest task for the Gmsh rebuild: run the oracle only.
MD
cat > "$out/task.toml" <<'TOML'
schema_version = "1.4"
artifacts = ["/out"]

[task]
name = "abundant/swe-m2_software-engineering_gmsh-harvest"
description = "Throwaway: Gmsh harvest round 1 (gold recordings and coverage) on amd64. Oracle agent only."

[metadata]
reward_type = "binary"

[agent]
timeout_sec = 18000
user = "root"
network_mode = "no-network"

[environment]
build_timeout_sec = 7200
cpus = 8
memory_mb = 16384
storage_mb = 61440
gpus = 0
workdir = "/out"
network_mode = "no-network"

[verifier]
timeout_sec = 600
network_mode = "no-network"
TOML
echo "task in $out"

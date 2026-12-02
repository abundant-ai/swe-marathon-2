#!/bin/bash
# Throwaway Harbor task: how much of cgx does the grading exercise? Builds the reference with cgx
# compiled --coverage as the submission, then runs the real graders one stage at a time (batch
# cases, scripted GUI sessions, CUA) and writes a gcovr trace per stage to /logs/verifier/cov/.
# The stages are the verifier's own (grade.py, gui_grade.py, cua_stage.sh), with the same inputs.
#   scripts/cua/make_coverage_task.sh OUTDIR [STAGES]     (STAGES: batch,gui,cua; default all)
#   oddish run OUTDIR/swe-m2_software-engineering_calculix-coverage -a nop --n-trials 1 --no-publish
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/../.." && pwd)
stages=${2:-batch,gui,cua}
out=$1/swe-m2_software-engineering_calculix-coverage
rm -rf "$out"; mkdir -p "$out/environment" "$out/solution"
printf 'FROM debian:trixie\nWORKDIR /app\n' > "$out/environment/Dockerfile"
printf '#!/bin/bash\ntrue\n' > "$out/solution/solve.sh"; chmod +x "$out/solution/solve.sh"
rsync -a --exclude '__pycache__' "$task/tests/" "$out/tests/"
mkdir -p "$out/tests/oracle-src/rebuild" && tar -xJf "$task/solution/upstream-sources.tar.xz" -C "$out/tests/oracle-src/rebuild" \
  && cp -p "$task/solution/rebuild/compile.sh" "$task/solution/rebuild/.reference-key" "$out/tests/oracle-src/rebuild/"
# coverage build of cgx (unoptimised so lines map to source); gcovr in the verifier image
python3 - "$out/tests/oracle-src/rebuild/cgx/src/Makefile" <<'PY'
import sys
p = sys.argv[1]; s = open(p).read()
assert s.count("CFLAGS = -O2 ") == 1 and s.count("LFLAGS = \\") == 1
s = s.replace("CFLAGS = -O2 ", "CFLAGS = -O0 --coverage -fprofile-update=atomic ").replace("LFLAGS = \\", "LFLAGS = --coverage \\")
open(p, "w").write(s)
PY
python3 - "$out/tests/Dockerfile" <<'PY'
import sys
p = sys.argv[1]; s = open(p).read()
anchor = "COPY cua/ /tests/cua/\n"
assert s.count(anchor) == 1
s = s.replace(anchor, anchor + "RUN apt-get update && apt-get install -y --no-install-recommends gcovr && rm -rf /var/lib/apt/lists/*\n"
              "COPY oracle-src /tests/oracle-src\nCOPY cov_driver.py /tests/cov_driver.py\n")
open(p, "w").write(s)
PY
echo "$stages" > "$out/tests/oracle-src/STAGES"
cat > "$out/tests/cov_driver.py" <<'PY'
"""Coverage driver: the verifier's build, then each grading stage with a gcovr trace after it."""
import json, os, shutil, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, "/tests")
import verify as V

SRC = V.APP / "cgx/src"
COV = V.OUTPUT / "cov"
STAGES = open("/tests/oracle-src/STAGES").read().split()[0].split(",")


def snapshot(tag):
    """gcovr trace of what ran since the last snapshot; then the counters are cleared."""
    subprocess.run(["gcovr", "-r", str(SRC), str(SRC), "--gcov-ignore-parse-errors=all",
                    "--gcov-ignore-errors=all", "--json", str(COV / f"trace_{tag}.json"),
                    "--json-summary", str(COV / f"summary_{tag}.json")], cwd=SRC,
                   stdout=open(COV / f"gcovr_{tag}.log", "w"), stderr=subprocess.STDOUT)
    for g in SRC.rglob("*.gcda"):
        g.unlink()
    if not (COV / f"summary_{tag}.json").is_file():
        print(f"[cov] {tag}: gcovr failed:", (COV / f"gcovr_{tag}.log").read_text()[-1500:], flush=True)
        return
    s = json.load(open(COV / f"summary_{tag}.json"))
    print(f"[cov] {tag}: lines {s['line_covered']}/{s['line_total']} ({s['line_percent']} %), "
          f"functions {s['function_covered']}/{s['function_total']}", flush=True)


def opened():   # the submission's uid writes the .gcda files next to the objects
    subprocess.run(["chmod", "-R", "a+rwX", str(SRC)], check=True)


V.OUTPUT.mkdir(parents=True, exist_ok=True)
COV.mkdir(exist_ok=True)
shutil.rmtree(V.APP, ignore_errors=True)
shutil.copytree("/tests/oracle-src/rebuild", V.APP, symlinks=True)
ok, why = V.build()
print("[cov] build:", ok, why, flush=True)
if not ok:
    sys.exit(0)
for g in SRC.rglob("*.gcda"):
    g.unlink()
opened()
jobs = V.processors()
t = time.time()
if "batch" in STAGES:
    V.reset_shared_paths()
    V.run([sys.executable, str(V.HERE / "verifier/grade.py"), str(V.HERE / "verifier/data/graded.jsonl"),
           str(V.DATA / "bundle"), str(V.RUN / "grade"), "--cand-bin", str(V.APP / "bin"), "--gold-bin",
           "/opt/gold/bin", "--uid", str(V.UID), "--jobs", str(jobs), "--fresh-seed", "12345"], "grade.log", 5 * 3600)
    V.kill_submission()
    shutil.copy(V.RUN / "grade/results.jsonl", V.OUTPUT / "grade-results.jsonl")
    s = json.load(open(V.RUN / "grade/summary.json"))
    print("[cov] batch families:", json.dumps({k: v["share"] for k, v in s["families"].items()}), flush=True)
    snapshot("batch"); opened()
if "gui" in STAGES:
    V.reset_shared_paths()
    V.run([sys.executable, str(V.HERE / "verifier/gui_grade.py"), str(V.RUN / "gui"), "--cand-bin", str(V.APP / "bin"),
           "--gold-bin", "/opt/gold/bin", "--uid", str(V.UID), "--examples", str(V.DATA / "examples"),
           "--jobs", str(min(4, jobs))], "gui.log", 3 * 3600)
    V.kill_submission()
    shutil.copy(V.RUN / "gui/results.json", V.OUTPUT / "gui-results.json")
    s = json.load(open(V.RUN / "gui/summary.json"))
    print(f"[cov] gui sessions: {s['passed']}/{s['total']}", flush=True)
    snapshot("gui"); opened()
if "cua" in STAGES:
    V.reset_shared_paths()
    p = subprocess.run(["bash", str(V.HERE / "cua/cua_stage.sh")], timeout=4 * 3600)
    V.kill_submission()
    print("[cov] cua exit", p.returncode, json.dumps(V.cua_criteria()), flush=True)
    snapshot("cua")
print(f"[cov] done in {time.time() - t:.0f} s", flush=True)
PY
cat > "$out/tests/test.sh" <<'SH'
#!/bin/bash
mkdir -p /logs/verifier
cd /tests && python3 -I /tests/cov_driver.py > /logs/verifier/cov_driver.log 2>&1
echo "driver exit $?" >> /logs/verifier/cov_driver.log
echo 1 > /logs/verifier/reward.txt
SH
chmod +x "$out/tests/test.sh"
echo "Coverage run. Run it with the nop agent." > "$out/instruction.md"
sed -e 's/calculix-cua-VARIANT/calculix-coverage/' -e 's/(submission variant VARIANT)/(coverage of the grading stages)/' \
    -e 's/runs only the calculix-rebuild CUA stage/measures the cgx coverage of the calculix-rebuild graders/' \
    -e 's/^timeout_sec = 14400/timeout_sec = 43200/' <<'TOML' > "$out/task.toml"
schema_version = "1.4"

[task]
name = "abundant/swe-m2_software-engineering_calculix-cua-VARIANT"
description = "Throwaway: runs only the calculix-rebuild CUA stage (submission variant VARIANT)."

[metadata]
reward_type = "binary"

[agent]
timeout_sec = 600

[environment]
build_timeout_sec = 1200
cpus = 2
memory_mb = 4096
storage_mb = 10240
gpus = 0
network_mode = "no-network"

[verifier]
environment_mode = "separate"
network_mode = "allowlist"
allowed_hosts = ["api.anthropic.com"]
timeout_sec = 14400
user = "root"

[verifier.environment]
network_mode = "allowlist"
allowed_hosts = ["api.anthropic.com"]
build_timeout_sec = 10800
cpus = 16
memory_mb = 32768
storage_mb = 102400
gpus = 0

[verifier.env]
CALCULIX_CUA_API_KEY = "${ANTHROPIC_API_KEY}"
TOML
echo "$out"

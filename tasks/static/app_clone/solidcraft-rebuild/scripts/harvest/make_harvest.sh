#!/usr/bin/env bash
# Assemble a throwaway Harbor task to run SolidCraft v0.77.0 Harvest Round 1 on Oddish (amd64):
#   - Builds stock full-scope desktop+CLI gold (/opt/solidcraft), incrementally-linked hardened
#     agent gold (/opt/gold-hardened, tested at build time as dev), AND llvm-cov instrumented
#     build (/opt/solidcraft-cov, unified CLI + GUI coverage!).
#   - Generates full upstream + synthetic multi-domain cases via gen_cases.py.
#   - Runs stock gold twice (A vs B) under setarch -R to measure determinism & exit codes.
#   - Runs llvm-cov build cumulatively (upstream baseline first, then all harvested families)
#     and emits per-crate line/function coverage + top uncovered files.
#
# Usage:
#   bash scripts/harvest/make_harvest.sh /tmp/sc-harvest
#   oddish run /tmp/sc-harvest/swe-m2_software-engineering_solidcraft-harvest -a oracle --n-trials 1 --no-qa --artifact /out
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
task=$(cd "$here/../.." && pwd)
out=${1:?output dir}/swe-m2-software-engineering-solidcraft-harvest

rm -rf "$out"
mkdir -p "$out/environment" "$out/solution" "$out/tests"

sed "s/^ARG PROFILE=OFF/ARG PROFILE=ON/" \
  "$task/scripts/gold/Dockerfile" > "$out/environment/Dockerfile"
cp "$task/scripts/gold/hardened.c" "$task/scripts/gold/apply_hardening.py" "$out/environment/"
printf "**/.git\n" > "$out/environment/.dockerignore"

cp "$here"/{gen_cases.py,run_cases.py,compare_runs.py,cov_report.py} "$out/solution/"
cat > "$out/solution/solve.sh" <<'SH'
#!/usr/bin/env bash
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
J=$(nproc); [ "$J" -gt 8 ] && J=8
t0=$(date +%s)
stamp() { echo "$1: $(( $(date +%s) - t0 )) s" >> /out/timing.txt; }

{
  /opt/solidcraft/solidcraft-cli --version
  uname -a
  nproc
  cat /opt/solidcraft-build-time.txt 2>/dev/null || true
} > /out/version.txt 2>&1

# 1. Generate cases
python3 "$here/gen_cases.py" /src/solidcraft /work/cases > /out/gen.txt 2>&1
stamp gen

# 2. Determinism check: Stock gold A vs B
for r in A B; do
  python3 "$here/run_cases.py" /work/cases "/work/$r" /opt/solidcraft --jobs "$J" --timeout 240 > "/out/run${r}.log" 2>&1
  stamp "record_$r"
done
python3 "$here/compare_runs.py" /work/A /work/B --json /out/determinism.json > /out/compare-AB.txt 2>&1
stamp compare
rm -rf /work/A /work/B

# 3. LLVM source-based coverage on unified /opt/solidcraft-cov (CLI + GUI)
LLVM_PROFDATA=$(find /usr/local/rustup -name llvm-profdata | head -n 1)
LLVM_COV=$(find /usr/local/rustup -name llvm-cov | head -n 1)
rm -rf /work/profraw && mkdir -p /work/profraw

export_cov() {
  local tag=$1
  local extra=${2:-}
  find /work/profraw -name '*.profraw' > /work/profraw.list
  "$LLVM_PROFDATA" merge -sparse -f /work/profraw.list -o "/work/${tag}.profdata"
  "$LLVM_COV" export --summary-only \
    --instr-profile="/work/${tag}.profdata" \
    --ignore-filename-regex='(^/usr/local/cargo|^/rustc|/vendor/|/tests/|/benches/|/goldens/)' \
    /opt/solidcraft-cov/solidcraft > "/out/cov-${tag}.json"
  {
    echo "== $tag"
    python3 "$here/cov_report.py" "/out/cov-${tag}.json" $extra
  } >> /out/coverage.txt
  stamp "cov_${tag}"
}

UP_FAMS=$(ls /work/cases | grep -E '^(oracle_analytic|kc_|step_conformance_regressions|examples_and_action_matrix)$' | tr '\n' ' ')
OTHER_FAMS=$(ls /work/cases | grep -vE '^(oracle_analytic|kc_|step_conformance_regressions|examples_and_action_matrix|manifest\.json)$' | tr '\n' ' ')

python3 "$here/run_cases.py" /work/cases /work/c_up /opt/solidcraft-cov --jobs "$J" --timeout 300 --prof-dir /work/profraw --families $UP_FAMS > /out/cov-run-upstream.log 2>&1
rm -rf /work/c_up
export_cov upstream

python3 "$here/run_cases.py" /work/cases /work/c_harv /opt/solidcraft-cov --jobs "$J" --timeout 300 --prof-dir /work/profraw --families $OTHER_FAMS > /out/cov-run-harvest.log 2>&1
rm -rf /work/c_harv
export_cov all --gaps

python3 - > /out/summary.json <<'PY'
import json
from pathlib import Path

cov = json.loads(Path("/out/cov-all.json").read_text())["data"][0]["totals"]
det = json.loads(Path("/out/determinism.json").read_text())["summary"]
print(json.dumps({
    "done": True,
    "lines": cov["lines"],
    "functions": cov["functions"],
    "regions": cov["regions"],
    "determinism": det,
}, indent=2))
PY

cat /out/version.txt /out/gen.txt /out/timing.txt /out/compare-AB.txt
grep -E '^==|TOTAL' /out/coverage.txt || true
SH
chmod +x "$out/solution/solve.sh" "$out/solution"/*.py

cat > "$out/tests/test.sh" <<'SH'
#!/usr/bin/env bash
mkdir -p /logs/verifier
cp /out/*.txt /out/*.json /logs/verifier/ 2>/dev/null || true
if [ -s /out/summary.json ]; then echo 1; else echo 0; fi > /logs/verifier/reward.txt
SH
chmod +x "$out/tests/test.sh"

echo "Throwaway Harvest Round 1 + llvm-cov coverage probe for SolidCraft v0.77.0 on amd64. Oracle agent only." > "$out/instruction.md"

cat > "$out/task.toml" <<'TOML'
schema_version = "1.4"
artifacts = ["/out"]

[task]
name = "abundant/swe-m2-software-engineering-solidcraft-harvest"
description = "Throwaway: SolidCraft v0.77.0 Harvest Round 1 (full-scope desktop+CLI source build, hardened lockdown verification, A/B determinism, and unified llvm-cov coverage) on amd64. Oracle agent only."

[metadata]
reward_type = "binary"

[agent]
timeout_sec = 18000
user = "root"
network_mode = "no-network"

[environment]
build_timeout_sec = 7200
cpus = 16
memory_mb = 32768
storage_mb = 102400
gpus = 0
workdir = "/out"
network_mode = "no-network"

[verifier]
timeout_sec = 600
network_mode = "no-network"
TOML

echo "$out"

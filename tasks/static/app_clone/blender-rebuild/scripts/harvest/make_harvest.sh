#!/usr/bin/env bash
# Assemble a throwaway Harbor task to run Blender 4.3.2 Harvest Round 1 on Oddish (amd64):
#   - Builds Release gold (/opt/blender) AND coverage build (/opt/blender-cov, /b/cov)
#   - Sparse-clones in-scope upstream blender-test-data (tag v4.3.2) into /data/blender-test-data
#   - Generates 19 families via gen_cases.py
#   - Runs Release gold twice (A vs B) under setarch -R to measure determinism & exit codes
#   - Runs coverage build across all families and emits gcovr per-subsystem report + top gaps
#
#   scripts/harvest/make_harvest.sh OUTDIR
#   oddish run OUTDIR/swe-m2_software-engineering_blender-harvest -a oracle --n-trials 1 --no-qa --artifact /out
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
task=$(cd "$here/../.." && pwd)
out=${1:?output dir}/swe-m2_software-engineering_blender-harvest

rm -rf "$out"
mkdir -p "$out/environment/patches" "$out/solution" "$out/tests"

sed "s/^ARG PROFILE=OFF/ARG PROFILE=ON/" \
  "$task/scripts/gold/Dockerfile" > "$out/environment/Dockerfile"
cp "$task/scripts/gold/hardened.cc" "$task/scripts/gold/apply_hardening.py" "$out/environment/"
cp "$task/scripts/gold/patches/"*.patch "$out/environment/patches/"
printf "**/.git\n" > "$out/environment/.dockerignore"

# Add git-lfs + sparse upstream blender-test-data (v4.3.2) for in-scope subsystems only
cat >> "$out/environment/Dockerfile" <<'DOCKER'
RUN apt-get update && apt-get install -y --no-install-recommends git git-lfs \
    && rm -rf /var/lib/apt/lists/* \
    && git lfs install --skip-repo \
    && mkdir -p /data /out
# provenance-okay
RUN git clone --depth 1 --branch v4.3.2 --filter=blob:none --no-checkout \
         https://projects.blender.org/blender/blender-test-data.git /data/blender-test-data \
    && cd /data/blender-test-data \
    && git sparse-checkout set --cone \
         modeling modifier_stack animation constraints physics node_group \
         libraries_and_linking grease_pencil compositor sequence_editing \
         imbuf_io io_tests render/bsdf render/shader render/light render/camera \
         render/mesh render/hair render/volume render/integrator render/bake \
         render/motion_blur render/world \
    && git checkout v4.3.2 \
    && git lfs pull \
    && rm -rf /data/blender-test-data/.git \
    && du -sh /data/blender-test-data | tee /opt/testdata-size.txt
DOCKER

cp "$here"/{gen_cases.py,run_cases.sh,compare_runs.py,cov_report.py} "$out/solution/"
cat > "$out/solution/solve.sh" <<'SH'
#!/usr/bin/env bash
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
trap 'pkill Xvfb 2>/dev/null; true' EXIT
J=$(nproc); [ "$J" -gt 8 ] && J=8
t0=$(date +%s)
stamp() { echo "$1: $(( $(date +%s) - t0 )) s" >> /out/timing.txt; }

{
  /opt/blender/blender --version
  uname -a
  nproc
  cat /opt/blender-build-time.txt 2>/dev/null || true
  cat /opt/testdata-size.txt 2>/dev/null || true
} > /out/version.txt 2>&1

WRAP="setarch $(uname -m) -R"
$WRAP true 2>/dev/null || { echo "setarch -R not allowed" >> /out/version.txt; WRAP=""; }

# 1. Generate cases
python3 "$here/gen_cases.py" /src/blender /data/blender-test-data /work/cases > /out/gen.txt 2>&1
stamp gen

# 2. Determinism check: Release gold A vs B
for r in A B; do
  BLENDER_WRAP="$WRAP" bash "$here/run_cases.sh" /work/cases /work/$r /opt/blender "$J" 180 > /out/run${r}.log 2>&1
  stamp "record_$r"
done
python3 "$here/compare_runs.py" /work/A /work/B --json /out/determinism.json > /out/compare-AB.txt 2>&1
stamp compare

# Save failure logs for any unexpected non-zero or unstable cases
mkdir -p /out/fail_logs
python3 - <<'PY'
import json, shutil
from pathlib import Path
d = json.load(open("/out/determinism.json"))["cases"]
for cid, e in d.items():
    if e["status"] != "stable" or (e["rc"][0] != 0 and not cid.startswith(("cli__bad_", "cli__missing_", "mutate__"))):
        src = Path("/work/A") / cid / "log"
        if src.exists():
            shutil.copy2(src, Path("/out/fail_logs") / f"{cid}.log")
PY
rm -rf /work/A /work/B

# 3. Coverage run on /opt/blender-cov (cumulative: upstream first, then all harvested families)
find /b/cov -name '*.gcda' -delete
cov() {
  local tag=$1
  gcovr -r /src/blender /b/cov -j "$J" \
    --filter '/src/blender/source/' --filter '/src/blender/intern/' \
    --merge-mode-functions=separate \
    --gcov-ignore-parse-errors=all --gcov-ignore-errors=no_working_dir_found \
    --json-summary-pretty -o "/out/cov-${tag}.json" > "/out/gcovr-${tag}.log" 2>&1
  {
    echo "== $tag"
    python3 "$here/cov_report.py" "/out/cov-${tag}.json" "${2:-}"
  } >> /out/coverage.txt
  stamp "cov_${tag}"
}

# Run upstream suites first to measure upstream baseline coverage
UP_FAMS=($(ls /work/cases | grep '^upstream'))
bash "$here/run_cases.sh" /work/cases /work/c_up /opt/blender-cov "$J" 240 "${UP_FAMS[@]}" > /out/cov-run-upstream.log 2>&1
rm -rf /work/c_up
cov upstream

# Run all remaining harvested families
OTHER_FAMS=($(ls /work/cases | grep -v '^upstream'))
bash "$here/run_cases.sh" /work/cases /work/c_harv /opt/blender-cov "$J" 240 "${OTHER_FAMS[@]}" > /out/cov-run-harvest.log 2>&1
rm -rf /work/c_harv
cov all --gaps

python3 - > /out/summary.json <<'PY'
import json
cov = json.load(open("/out/cov-all.json"))
det = json.load(open("/out/determinism.json"))["summary"]
print(json.dumps({
    "done": True,
    "line_percent": cov.get("line_percent"),
    "line_covered": cov.get("line_covered"),
    "line_total": cov.get("line_total"),
    "determinism": det,
}, indent=2))
PY

cat /out/version.txt /out/gen.txt /out/timing.txt /out/compare-AB.txt
grep -E '^==|TOTAL|^ALL' /out/coverage.txt || true
SH
chmod +x "$out/solution/solve.sh" "$out/solution/run_cases.sh"

cat > "$out/tests/test.sh" <<'SH'
#!/usr/bin/env bash
mkdir -p /logs/verifier
cp /out/*.txt /out/*.json /logs/verifier/ 2>/dev/null || true
if [ -s /out/summary.json ]; then echo 1; else echo 0; fi > /logs/verifier/reward.txt
SH
chmod +x "$out/tests/test.sh"

echo "Throwaway Harvest Round 1 + Coverage probe for Blender 4.3.2 on amd64. Oracle agent only." > "$out/instruction.md"

cat > "$out/task.toml" <<'TOML'
schema_version = "1.4"
artifacts = ["/out"]

[task]
name = "abundant/swe-m2_software-engineering_blender-harvest"
description = "Throwaway: Blender 4.3.2 Harvest Round 1 (determinism + gcovr coverage across upstream tests and 18 harvested families) on amd64. Oracle agent only."

[metadata]
reward_type = "binary"

[agent]
timeout_sec = 18000
user = "root"
network_mode = "no-network"

[environment]
build_timeout_sec = 7200
cpus = 8
memory_mb = 32768
storage_mb = 61440
gpus = 0
workdir = "/out"
network_mode = "no-network"

[verifier]
timeout_sec = 600
network_mode = "no-network"
TOML

echo "$out"

#!/bin/bash
# Throwaway Harbor task that runs the CUA judge calibration on Oddish with the platform's
# Anthropic key (resolved at launch into OPENSCAD_CUA_API_KEY). Results: /logs/verifier/calibration.json.
#   scripts/cua/calibration/make_calib_task.sh OUTDIR
#   oddish run OUTDIR/swe-m2_software-engineering_openscad-judge-calibration -a oracle --n-trials 1
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/../../.." && pwd)
out=$1/swe-m2_software-engineering_openscad-judge-calibration
rm -rf "$out"; mkdir -p "$out/environment" "$out/solution" "$out/tests/cua"
cat > "$out/environment/Dockerfile" <<'D'
FROM python:3.13-slim
RUN pip install --no-cache-dir "pydantic-ai-slim[anthropic,logfire]==2.68.0"
WORKDIR /app
D
printf '#!/bin/bash\ntrue\n' > "$out/solution/solve.sh"; chmod +x "$out/solution/solve.sh"
cp "$task/tests/cua/"{cua_verifier.py,cua_config.json,rubric.json,judge_prompt.md} "$out/tests/cua/"
cp "$here/calibrate_judge.py" "$here/cases.json" "$out/tests/"
cat > "$out/tests/test.sh" <<'SH'
#!/bin/bash
mkdir -p /logs/verifier
python3 /tests/calibrate_judge.py /tests/cua /tests/cases.json /logs/verifier/calibration.json --repeats 2 > /logs/verifier/calibration.log 2>&1
rc=$?
cat /logs/verifier/calibration.log
[ $rc = 0 ] && echo 1 > /logs/verifier/reward.txt || echo 0 > /logs/verifier/reward.txt
SH
chmod +x "$out/tests/test.sh"
echo "Judge calibration. Oracle agent only." > "$out/instruction.md"
cat > "$out/task.toml" <<'TOML'
schema_version = "1.4"

[task]
name = "abundant/swe-m2_software-engineering_openscad-judge-calibration"
description = "Throwaway: calibrates the openscad-rebuild CUA judge. Oracle agent only."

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
timeout_sec = 3600
network_mode = "allowlist"
allowed_hosts = ["api.anthropic.com"]

[verifier.env]
OPENSCAD_CUA_API_KEY = "${ANTHROPIC_API_KEY}"
TOML
echo "$out"

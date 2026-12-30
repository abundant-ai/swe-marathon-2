#!/usr/bin/env bash
# Assembles a throwaway Harbor task to run the Blender 4.3.2 gold build, hardening/lockdown
# probe, amd64 determinism probe, GUI probe, and upstream Python test sample on Oddish.
#
#   scripts/feasibility/make_probe.sh OUTDIR
#   oddish run OUTDIR/swe-m2_software-engineering_blender-probe -a oracle --n-trials 1
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
task=$(cd "$here/../.." && pwd)
out=${1:?output dir}/swe-m2_software-engineering_blender-probe

rm -rf "$out"
mkdir -p "$out/environment/patches" "$out/solution" "$out/tests"

sed "s/^ARG PROFILE=OFF/ARG PROFILE=${PROFILE:-OFF}/" \
  "$task/scripts/gold/Dockerfile" > "$out/environment/Dockerfile"
cp "$task/scripts/gold/hardened.cc" "$task/scripts/gold/apply_hardening.py" "$out/environment/"
cp "$task/scripts/gold/patches/"*.patch "$out/environment/patches/"
printf "**/.git\n" > "$out/environment/.dockerignore"
cat >> "$out/environment/Dockerfile" <<'DOCKER'
RUN mkdir -p /out
DOCKER

cp "$here/lockdown_probe.sh" "$here/runtime_probe.sh" "$out/solution/"
cat > "$out/solution/solve.sh" <<'SH'
#!/usr/bin/env bash
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p /out

bash "$here/lockdown_probe.sh" /opt/blender > /out/lockdown.txt 2>&1
LOCK_RC=$?
bash "$here/runtime_probe.sh" /out /opt/blender > /out/runtime.log 2>&1
RUN_RC=$?

python3 - "$LOCK_RC" "$RUN_RC" > /out/summary.json <<'PY'
import json, sys
print(json.dumps({"lockdown_rc": int(sys.argv[1]), "runtime_rc": int(sys.argv[2])}))
PY

cat /out/version.txt /out/lockdown.txt /out/determinism.txt /out/gui.txt /out/upstream_py.txt
SH
chmod +x "$out/solution/solve.sh" "$out/solution/lockdown_probe.sh" "$out/solution/runtime_probe.sh"

cat > "$out/tests/test.sh" <<'SH'
#!/usr/bin/env bash
mkdir -p /logs/verifier
cp /out/*.txt /out/*.json /out/*.png /logs/verifier/ 2>/dev/null || true
if grep -q 'LOCKDOWN_SUMMARY.*fail=0' /out/lockdown.txt 2>/dev/null; then
  echo 1 > /logs/verifier/reward.txt
else
  echo 0 > /logs/verifier/reward.txt
fi
SH
chmod +x "$out/tests/test.sh"

echo "Feasibility probe for Blender 4.3.2 gold build, hardening lockdown, and amd64 determinism. Oracle agent only." > "$out/instruction.md"

cat > "$out/task.toml" <<'TOML'
schema_version = "1.4"
artifacts = ["/out"]

[task]
name = "abundant/swe-m2_software-engineering_blender-probe"
description = "Throwaway: Blender 4.3.2 hardened gold build, lockdown, determinism, GUI and upstream test probe on amd64. Oracle agent only."

[metadata]
reward_type = "binary"

[agent]
timeout_sec = 7200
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

#!/bin/bash
# Throwaway Harbor task that runs only the CUA stage, in the real verifier image, with the reference
# solution as the submission, and keeps everything it produces (report, verdicts, trajectory,
# screenshots) under /logs/verifier. For debugging the CUA stage and calibrating the agent end to end.
#   scripts/cua/make_cua_debug_task.sh OUTDIR
#   oddish run OUTDIR/swe-m2_software-engineering_calculix-cua-debug -a nop --n-trials 1 --no-publish
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/../.." && pwd)
out=$1/swe-m2_software-engineering_calculix-cua-debug
rm -rf "$out"; mkdir -p "$out/environment" "$out/solution"
printf 'FROM debian:trixie\nWORKDIR /app\n' > "$out/environment/Dockerfile"
printf '#!/bin/bash\ntrue\n' > "$out/solution/solve.sh"; chmod +x "$out/solution/solve.sh"
rsync -a --exclude '__pycache__' "$task/tests/" "$out/tests/"
mkdir -p "$out/tests/oracle-src/rebuild" && tar -xJf "$task/solution/upstream-sources.tar.xz" -C "$out/tests/oracle-src/rebuild" \
  && cp -p "$task/solution/rebuild/compile.sh" "$task/solution/rebuild/.reference-key" "$out/tests/oracle-src/rebuild/"
# the verifier image also gets the reference source, to build it as the submission
sed -i.bak 's|^COPY cua/ /tests/cua/$|COPY cua/ /tests/cua/\nCOPY oracle-src /tests/oracle-src|' "$out/tests/Dockerfile" && rm "$out/tests/Dockerfile.bak"
cat > "$out/tests/test.sh" <<'SH'
#!/bin/bash
set -uo pipefail
mkdir -p /logs/verifier/ux
cp -R /tests/oracle-src/rebuild/. /app/rebuild/
( cd /app/rebuild && bash compile.sh ) > /logs/verifier/build.log 2>&1
chmod -R a+rX /app/rebuild
bash /tests/cua/cua_stage.sh > /logs/verifier/cua_stage.log 2>&1
echo "cua_stage exit $?" >> /logs/verifier/cua_stage.log
cp /tmp/xephyr.log /tmp/xvfb-desktop.log /logs/verifier/ 2>/dev/null || true
ls -la /logs/verifier/ux > /logs/verifier/ux_listing.txt 2>&1
echo 1 > /logs/verifier/reward.txt
SH
chmod +x "$out/tests/test.sh"
echo "CUA stage debug run. Run it with the nop agent." > "$out/instruction.md"
cat > "$out/task.toml" <<'TOML'
schema_version = "1.4"

[task]
name = "abundant/swe-m2_software-engineering_calculix-cua-debug"
description = "Throwaway: runs only the calculix-rebuild CUA stage with the reference as the submission."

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
cpus = 8
memory_mb = 16384
storage_mb = 51200
gpus = 0

[verifier.env]
CALCULIX_CUA_API_KEY = "${ANTHROPIC_API_KEY}"
TOML
echo "$out"

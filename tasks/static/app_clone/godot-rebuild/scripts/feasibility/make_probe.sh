#!/usr/bin/env bash
# Assembles a throwaway Harbor task to run Godot 4.8-stable feasibility probe on Oddish (amd64).
#   PROFILE=ON VULKAN=ON scripts/feasibility/make_probe.sh SRC_DIR OUTDIR
#   oddish run OUTDIR/swe-m2_software-engineering_godot-probe -a oracle --n-trials 1 --no-qa --artifact /out --json
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
task=$(cd "$here/../.." && pwd)
src=$(cd "$1" && pwd)
out="$2/swe-m2_software-engineering_godot-probe"
rm -rf "$out"
mkdir -p "$out/environment/src" "$out/solution" "$out/tests"

sed -e "s/^ARG PROFILE=OFF/ARG PROFILE=${PROFILE:-ON}/" \
    -e "s/^ARG VULKAN=ON/ARG VULKAN=${VULKAN:-ON}/" \
    "$task/scripts/gold/Dockerfile" > "$out/environment/Dockerfile"
cp -c "$src/godot-4.8-stable.tar.gz" "$out/environment/src/godot-4.8-stable.tar.gz" 2>/dev/null || cp "$src/godot-4.8-stable.tar.gz" "$out/environment/src/godot-4.8-stable.tar.gz"
printf "**/.git\n" > "$out/environment/.dockerignore"
cat >> "$out/environment/Dockerfile" <<'DOCKER'
RUN mkdir -p /out
DOCKER

cp "$here"/{lockdown_probe.sh,gui_probe.sh,editor_cov_probe.sh,probe_all.sh} "$out/solution/"
mkdir -p "$out/solution/harvest"
cp "$task"/scripts/harvest/*.py "$out/solution/harvest/"
cat > "$out/solution/solve.sh" <<'SH'
#!/usr/bin/env bash
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
trap 'pkill -f "Xvfb" 2>/dev/null || true' EXIT
bash "$here/probe_all.sh" /out "$here"
SH
chmod +x "$out/solution/"*.sh

cat > "$out/tests/test.sh" <<'SH'
#!/usr/bin/env bash
mkdir -p /logs/verifier
if [ -s /out/summary.json ]; then echo 1; else echo 0; fi > /logs/verifier/reward.txt
cp /out/*.txt /out/*.json /logs/verifier/ 2>/dev/null || true
SH
chmod +x "$out/tests/test.sh"

echo "Feasibility probe for Godot 4.8-stable. Run with oracle agent only." > "$out/instruction.md"

cat > "$out/task.toml" <<'TOML'
schema_version = "1.4"
artifacts = ["/out"]

[task]
name = "abundant/swe-m2_software-engineering_godot-probe"
description = "Throwaway: Godot 4.8-stable feasibility probe on amd64 (Vulkan+GL3+lockdown+coverage). Oracle agent only."

[metadata]
reward_type = "binary"

[agent]
timeout_sec = 14400
user = "root"
network_mode = "no-network"

[environment]
build_timeout_sec = 7200
cpus = 8
memory_mb = 32768
storage_mb = 65536
gpus = 0
workdir = "/out"
network_mode = "no-network"

[verifier]
timeout_sec = 600
network_mode = "no-network"
TOML

echo "$out"

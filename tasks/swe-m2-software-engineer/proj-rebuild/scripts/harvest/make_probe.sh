#!/bin/bash
# Assembles a throwaway Harbor task that records tests on Oddish (amd64, many CPUs): the agent's
# image and an oracle that checks the lockdown, generates and records the cases and leaves the
# dataset in /out. Run it with the oracle agent only:
#   scripts/harvest/make_probe.sh OUTDIR [first|more] [PUBLISHED_DATASET_TAR]
# "first" (cases.py) is the harvest of steps 1-3; "more" (cases_more.py) the harvest of the step 2
# additions and steps 4 and 5, with the CDN folder, and, given the published dataset archive, a
# replay of it with this image's PROJ (replay_check.json).
#   oddish run OUTDIR/swe-m2_software-engineering_proj-harvest -a oracle --n-trials 1 --artifact /out
# then join the parts: cat dataset.tar.* | tar xf -
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/../.." && pwd)
mode=${2:-more}; published=${3:-}
out=$1/swe-m2_software-engineering_proj-harvest
rm -rf "$out"; mkdir -p "$out/solution" "$out/tests"
cp -a "$task/environment" "$out/environment"
cat >> "$out/environment/Dockerfile" <<'DOCKER'
# Harvest only: a folder for the dataset.
USER root
RUN mkdir -p /out && chown dev:dev /out
USER dev
DOCKER
cp "$here/cases.py" "$here/cases_more.py" "$here/record.py" "$here/replay_check.py" "$here/dummy.sh" \
   "$here/lockdown.sh" "$out/solution/"
cp -a "$task/steps/01-rebuild-proj/tests/verifier" "$out/solution/verifier"
find "$out/solution" -name __pycache__ -prune -exec rm -r {} +
echo "$mode" > "$out/solution/mode"
if [ -n "$published" ]; then cp "$published" "$out/solution/published.tar"; fi
cat > "$out/solution/solve.sh" <<'SH'
#!/bin/bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cd /tmp
bash "$here/lockdown.sh" > /out/lockdown.txt 2>&1 || true
if [ "$(cat "$here/mode")" = first ]; then
  python3 -I "$here/cases.py" /out/cases.jsonl ${CASE_ARGS:-} > /out/cases.log 2>&1
  python3 -I "$here/record.py" /out/cases.jsonl /out/dataset --tests "$here" --dummy "$here/dummy.sh" > /out/record.log 2>&1
else
  python3 "$here/cases_more.py" /out/cases.jsonl /out/cdn ${CASE_ARGS:-} > /out/cases.log 2>&1
  python3 "$here/record.py" /out/cases.jsonl /out/dataset --tests "$here" --dummy "$here/dummy.sh" --cdn /out/cdn > /out/record.log 2>&1
  cp -a /out/cdn /out/dataset/cdn && rm -rf /out/cdn
  if [ -f "$here/published.tar" ]; then
    mkdir -p /tmp/published && tar -xf "$here/published.tar" -C /tmp/published
    python3 "$here/replay_check.py" /tmp/published/dataset /out/replay_check.json --tests "$here" > /out/replay_check.log 2>&1 || true
  fi
fi
cp /out/dataset/summary.json /out/summary.json
# Artifacts larger than about 2 GB are dropped silently. The stored files are already gzip'd:
# one plain tar, split into 900 MB parts if it is larger.
gzip -1 /out/cases.jsonl
tar -cf - -C /out dataset | split -b 900M -d -a 3 - /out/dataset.tar.
rm -rf /out/dataset
ls -la /out; cat /out/summary.json
SH
chmod +x "$out/solution/solve.sh"
cat > "$out/tests/test.sh" <<'SH'
#!/bin/bash
mkdir -p /logs/verifier
if [ -s /out/summary.json ]; then echo 1; else echo 0; fi > /logs/verifier/reward.txt
cp /out/summary.json /out/record.log /out/lockdown.txt /out/replay_check.json /logs/verifier/ 2>/dev/null || true
SH
chmod +x "$out/tests/test.sh"
echo "Harvest probe. Run it with the oracle agent; solution/solve.sh does everything." > "$out/instruction.md"
cat > "$out/task.toml" <<'TOML'
schema_version = "1.4"
artifacts = ["/out"]

[task]
name = "abundant/swe-m2_software-engineering_proj-harvest"
description = "Throwaway: records proj-rebuild tests. Oracle agent only."

[metadata]
reward_type = "binary"

[agent]
timeout_sec = 14400
user = "dev"
network_mode = "no-network"

[environment]
build_timeout_sec = 3600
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

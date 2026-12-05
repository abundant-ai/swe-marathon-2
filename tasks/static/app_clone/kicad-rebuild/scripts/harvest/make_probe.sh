#!/bin/bash
# Assembles a throwaway Harbor task that records the tests on Oddish (amd64, many CPUs):
# the agent's image plus the template projects held back from it, and an oracle that runs
# cases.py and record.py and leaves the dataset in /out. Run it with the oracle agent only:
#   scripts/harvest/make_probe.sh OUTDIR
#   oddish run OUTDIR/swe-m2_software-engineering_kicad-harvest -a oracle --n-trials 1 --artifact /out
# then join the parts: cat dataset.tar.* | tar xf -
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/../.." && pwd)
out=$1/swe-m2_software-engineering_kicad-harvest
rm -rf "$out"; mkdir -p "$out/solution" "$out/tests"
cp -a "$task/environment" "$out/environment"
base=$(grep -m1 '^FROM kicad/kicad@' "$task/environment/Dockerfile" | cut -d' ' -f2)
cat >> "$out/environment/Dockerfile" <<DOCKER
# Harvest only: the template projects, which the agent's image leaves out.
USER root
COPY --from=$base /usr/share/kicad/template /harvest/templates
RUN find /harvest/templates -mindepth 1 -maxdepth 1 ! -type d -delete && mkdir -p /out && chown -R dev:dev /out /harvest
USER dev
DOCKER
# KiCad's own QA schematics at the release tag (hidden inputs).
curl -sSfL --retry 3 -o "$out/environment/kicad-qa-eeschema.tar.gz" \
    "https://gitlab.com/kicad/code/kicad/-/archive/10.0.8/kicad-10.0.8.tar.gz?path=qa/data/eeschema"
cat >> "$out/environment/Dockerfile" <<'DOCKER'
USER root
COPY kicad-qa-eeschema.tar.gz /tmp/qa.tar.gz
RUN mkdir -p /harvest/qa && tar xzf /tmp/qa.tar.gz -C /harvest/qa --strip-components=4 && rm /tmp/qa.tar.gz \
    && chown -R dev:dev /harvest
USER dev
DOCKER
# KiCad's own QA boards at the release tag (hidden inputs), with the importer test data and the
# legacy demos under plugins/ (inputs of `pcb import` and of the legacy-format cases).
curl -sSfL --retry 3 -o "$out/environment/kicad-qa-pcbnew.tar.gz" \
    "https://gitlab.com/kicad/code/kicad/-/archive/10.0.8/kicad-10.0.8.tar.gz?path=qa/data/pcbnew"
cat >> "$out/environment/Dockerfile" <<'DOCKER'
USER root
COPY kicad-qa-pcbnew.tar.gz /tmp/qa-pcb.tar.gz
RUN mkdir -p /harvest/qa-pcb && tar xzf /tmp/qa-pcb.tar.gz -C /harvest/qa-pcb --strip-components=4 \
        && rm /tmp/qa-pcb.tar.gz && chown -R dev:dev /harvest
USER dev
DOCKER
cp "$here/cases.py" "$here/cases_more.py" "$here/record.py" "$here/select_tests.py" "$here/dummy.sh" "$here/logo_sheet.kicad_wks" "$out/solution/"
cp -a "$task/tests/verifier" "$out/solution/verifier"
cat > "$out/solution/solve.sh" <<'SH'
#!/bin/bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
python3 -I "$here/cases.py" /out/cases.jsonl ${CASE_ARGS:-} > /out/cases.log 2>&1
python3 -I "$here/record.py" /out/cases.jsonl /out/dataset --tests "$here" --dummy "$here/dummy.sh" > /out/record.log 2>&1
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
cp /out/summary.json /out/record.log /logs/verifier/ 2>/dev/null || true
SH
chmod +x "$out/tests/test.sh"
echo "Harvest probe. Run it with the oracle agent; solution/solve.sh does everything." > "$out/instruction.md"
cat > "$out/task.toml" <<'TOML'
schema_version = "1.4"
artifacts = ["/out"]

[task]
name = "abundant/swe-m2_software-engineering_kicad-harvest"
description = "Throwaway: records the kicad-rebuild tests. Oracle agent only."

[metadata]
reward_type = "binary"

[agent]
timeout_sec = 28800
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

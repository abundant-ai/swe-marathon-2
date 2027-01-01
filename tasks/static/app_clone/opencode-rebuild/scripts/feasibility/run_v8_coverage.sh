#!/usr/bin/env bash
set -euo pipefail

python3 - <<'PY'
p = "/src/opencode/packages/cli/script/build-node.ts"
s = open(p).read()
assert "await resolveHostNode()" in s
open(p, "w").write(s.replace("await resolveHostNode()", '"/usr/local/bin/node"'))

rg = "/src/opencode/packages/cli/script/ripgrep.ts"
rgs = open(rg).read()
assert "if (await Bun.file(executable).exists()) return withHash(executable)" in rgs
open(rg, "w").write(rgs.replace(
    "if (await Bun.file(executable).exists()) return withHash(executable)",
    'return withHash("/usr/bin/rg")',
))

v = "/src/opencode/packages/cli/vite.node.config.ts"
vs = open(v).read()
assert "minify: true," in vs
open(v, "w").write(vs.replace("minify: true,", "minify: false,\n      sourcemap: true,", 1))
print("All 3 coverage-build edits applied cleanly.")
PY

T0=$(date +%s)
OPENCODE_CHANNEL=latest OPENCODE_VERSION=2.6.6 bun run --cwd /src/opencode/packages/cli script/build-node.ts --bundle-only --skip-install --skip-web-ui
T1=$(date +%s)
echo "=== UNMINIFIED NODE BUNDLE + SOURCEMAP BUILT IN $((T1-T0))s ==="
ls -lh /src/opencode/packages/cli/dist-node/opencode.mjs*

mkdir -p /tmp/v8cov
export NODE_V8_COVERAGE=/tmp/v8cov
export OPENCODE_NODE_ASSETS_DIR=/src/opencode/packages/cli/dist-node/assets
export OPENCODE_CMD_JSON='["node", "--no-warnings", "/src/opencode/packages/cli/dist-node/opencode.mjs"]'
python3 /scripts/probe_high_coverage_suite.py
echo "=== REAL MEASURED FIRST-PARTY TS LINE COVERAGE ==="
python3 /scripts/measure_v8_coverage.py /tmp/v8cov /src/opencode/packages/cli/dist-node/opencode.mjs

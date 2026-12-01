#!/bin/bash
# The gold build in environment/Dockerfile and tests/Dockerfile must be the same (the agent's gold
# and the verifier's gold have to behave identically): compare the two stages from FROM up to the
# API server step (the verifier has no API server or manual).
set -euo pipefail
task=$(cd "$(dirname "$0")/.." && pwd)
stage() { awk '/^FROM debian:trixie AS gold/{p=1} /^# The API server|^RUN rm -rf \/b\/rel/{p=0} p' "$1" | grep -v '^# The gold build\|^# (scripts/check_gold_stage\|^# Keep this stage'; }
diff <(stage "$task/environment/Dockerfile") <(stage "$task/tests/Dockerfile") && echo "gold stages match"

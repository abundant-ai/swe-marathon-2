#!/usr/bin/env bash
# Verify that the gold build stage in environment/Dockerfile and tests/Dockerfile are identical
# up to the split marker, and that environment/gold matches tests/gold.
set -euo pipefail
task=$(cd "$(dirname "$0")/.." && pwd)
stage() {
  awk '/^FROM debian:trixie AS gold/{p=1} /^# --- split:/{p=0} p' "$1"
}
diff -u <(stage "$task/environment/Dockerfile") <(stage "$task/tests/Dockerfile")
diff -ru "$task/environment/gold" "$task/tests/gold"
echo "gold stages and gold/ trees match"

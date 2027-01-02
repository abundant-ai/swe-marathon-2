#!/usr/bin/env bash
# Sync shared gold hardening sources and case generator into environment/ and tests/.
#   scripts/sync_tests.sh
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
task=$(cd "$here/.." && pwd)

# 1. Sync gold hardening sources + patches into both build contexts
for dst in "$task/environment/gold" "$task/tests/gold"; do
  rm -rf "$dst"
  mkdir -p "$dst/patches"
  cp "$here/gold/hardened.cc" "$here/gold/apply_hardening.py" "$dst/"
  cp "$here/gold/patches/"*.patch "$dst/patches/"
done

# 2. Sync case generator into tests/verifier/harvest (removed from final verifier image)
hdst="$task/tests/verifier/harvest"
rm -rf "$hdst"
mkdir -p "$hdst"
cp "$here/harvest/gen_cases.py" "$hdst/"

find "$task/environment/gold" "$task/tests/gold" "$hdst" \
  \( -name '__pycache__' -o -name '.DS_Store' \) -prune -exec rm -rf {} +
echo "synced gold sources and harvest/gen_cases.py"

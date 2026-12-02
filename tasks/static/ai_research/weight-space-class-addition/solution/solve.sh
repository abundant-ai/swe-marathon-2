#!/usr/bin/env bash
# Computes the five weight files in the sandbox from the starting weights and the increment files.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p /app/submission/code
cp "$here/solve.py" /app/submission/code/solve.py
python3 "$here/solve.py" /app/inputs /app/submission
python3 /app/tools/check_submission.py

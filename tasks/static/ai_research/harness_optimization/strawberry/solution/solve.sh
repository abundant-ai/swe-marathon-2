#!/usr/bin/env bash
set -euo pipefail
mkdir -p /app/strawberry
cp /solution/memory.py /app/strawberry/memory.py
# The reference solution's development record: notes only, no code.
cp -R /solution/dev /app/strawberry/dev

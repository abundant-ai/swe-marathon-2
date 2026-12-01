#!/usr/bin/env bash
# Thin adapter: verify.py writes the reward, or exits non-zero and writes none.
set -euo pipefail
export OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 PYTHONDONTWRITEBYTECODE=1
cd /tests
exec python3 -I -B /tests/verify.py

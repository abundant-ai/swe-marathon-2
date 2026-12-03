#!/usr/bin/env bash
# Thin adapter: verify.py writes the reward, or exits non-zero and writes none.
set -euo pipefail
cd /tests
exec python3 -B /tests/verify.py

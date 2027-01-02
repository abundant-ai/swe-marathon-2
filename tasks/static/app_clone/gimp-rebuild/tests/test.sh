#!/usr/bin/env bash
set -euo pipefail
export HOME=/root
export TMPDIR=/run/verifier/tmp
mkdir -p "$TMPDIR"
chmod 0700 "$TMPDIR"
cd /tests
exec /opt/cmp/bin/python -I /tests/verify.py

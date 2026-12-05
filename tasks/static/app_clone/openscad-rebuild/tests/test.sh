#!/usr/bin/env bash
set -euo pipefail
cd /tests
exec /opt/cmp/bin/python -I /tests/verify.py

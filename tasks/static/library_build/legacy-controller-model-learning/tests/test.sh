#!/usr/bin/env bash
set -euo pipefail
cd /tests
exec /usr/local/bin/python3 -I -B /tests/verify.py

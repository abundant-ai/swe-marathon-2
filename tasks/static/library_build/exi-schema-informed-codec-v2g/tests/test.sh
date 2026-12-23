#!/usr/bin/env bash
set -euo pipefail
cd /tests
exec /usr/bin/python3 -I -B /tests/verify.py

#!/usr/bin/env bash
set -euo pipefail
cd /tests
exec /opt/kit/py/bin/python -I -B /tests/verify.py

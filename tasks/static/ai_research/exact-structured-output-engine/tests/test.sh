#!/bin/bash
# Build the submitted engine from source and score it (verify.py says how).
set -uo pipefail
cd /
exec /usr/bin/python3 -I -B /tests/verify.py

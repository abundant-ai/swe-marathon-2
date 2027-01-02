#!/usr/bin/env bash
set -euo pipefail
exec python3 -u /tests/verify.py "$@"

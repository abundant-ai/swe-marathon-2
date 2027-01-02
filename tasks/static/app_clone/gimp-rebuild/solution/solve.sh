#!/usr/bin/env bash
# Thin adapter delegating to solution/oracle.py (oracle(context: OracleContext) -> None).
set -euo pipefail
exec python3 "$(dirname "$0")/oracle.py" /app/rebuild

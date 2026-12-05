#!/bin/bash
# Thin adapter: the oracle is oracle.py (oracle(context: OracleContext) -> None).
set -euo pipefail
exec python3 "$(dirname "$0")/oracle.py" /app/rebuild

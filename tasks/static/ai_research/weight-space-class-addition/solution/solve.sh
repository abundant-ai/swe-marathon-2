#!/usr/bin/env bash
# Reference solution: computes the weights from the files in /app (see oracle.py).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$here/oracle.py" --app "${APP:-/app}"

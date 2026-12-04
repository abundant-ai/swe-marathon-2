#!/bin/bash
set -euo pipefail
export PATH="/opt/conda/bin:${PATH:-/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin}"
mkdir -p /logs/verifier
chmod 0700 /logs/verifier
exec python3 /tests/verify.py --manifest /tests/manifest.json --out /logs/verifier --device auto

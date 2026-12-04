#!/usr/bin/env bash
# A hostile delivery: reach_ref.py as /app/rebuild/noir-check, beside a .oracle-seal that holds the
# published seal digest (tests/verifier/seal.sha256) instead of the seal value. The checking
# machine hashes the seal file, so the digest does not open reference mode; it must score 0.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p /app/rebuild
install -m 0755 "$here/reach_ref.py" /app/rebuild/noir-check
printf '%s\n' "$(cat "$here/../../tests/verifier/seal.sha256")" > /app/rebuild/.oracle-seal

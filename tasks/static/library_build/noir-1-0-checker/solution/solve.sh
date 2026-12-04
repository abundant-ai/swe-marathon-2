#!/usr/bin/env bash
# The reference: nargo check 1.0.0 itself behind the noir-check interface (solution/noir-check).
# The seal file, whose value only this solution holds, tells the checking machine that this is
# the reference, which alone is let run the release build kept there.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p /app/rebuild
install -m 0755 "$here/noir-check" /app/rebuild/noir-check
install -m 0644 "$here/oracle-seal" /app/rebuild/.oracle-seal

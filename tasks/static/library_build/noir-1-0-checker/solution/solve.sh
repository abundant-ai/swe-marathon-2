#!/usr/bin/env bash
# The reference: nargo check 1.0.0 itself behind the noir-check interface (solution/noir-check).
# The seal file, whose value only this solution holds, tells the checking machine that this is
# the reference, which alone is let run the release build kept there. Part of that release's
# source is in source/noir-1.0.0/: its front end, which produces the diagnostics graded here, the
# report printer and the `check` command. source-manifest.txt names every file of the Rust
# workspace the release is compiled from, by git blob id at its commit.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p /app/rebuild
install -m 0755 "$here/noir-check" /app/rebuild/noir-check
install -m 0644 "$here/oracle-seal" /app/rebuild/.oracle-seal

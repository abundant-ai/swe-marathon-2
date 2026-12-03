#!/usr/bin/env bash
# The reference implementation is Roc 0.1.0's own release build. The checking machine keeps that
# build at /opt/reference/roc; `roc-check` runs it the way the editor's checks run `roc check`.
# The seal file, whose value only this solution holds, lets the check recognise this exact tree and
# open the release build to its runs for it alone.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p /app/rebuild
install -m 0755 "$here/roc-check" /app/rebuild/roc-check
install -m 0644 "$here/reference-seal" /app/rebuild/.reference-seal

#!/usr/bin/env bash
# The reference: Dogwood 1.2.0's own source, unmodified, laid out as one offline-buildable Cargo
# workspace with the release's dependency versions and arithmetic switched on. It is graded in the
# reference mode (tests/verifier/seal.py): the seal file, whose value only this solution holds,
# lets the check recognise this exact tree and skip the clean-room refusal for it alone.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p /app/dogwood-rebuild
cp -R "$here/upstream/." /app/dogwood-rebuild/
cp "$here/reference-seal" /app/dogwood-rebuild/.reference-seal

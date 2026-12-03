#!/bin/bash
# Oracle: CalculiX 2.24 built from its own sources, like any submission.
#   rebuild/compile.sh       the build (system BLAS/LAPACK, SPOOLES, arpack-ng), as plain text
#   rebuild/.reference-key   marks this tree as the reference (tests/verifier/reference.sha256)
#   upstream-sources.tar.xz  the unmodified upstream sources the build uses (SOURCES.md)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cp -p "$here/rebuild/compile.sh" "$here/rebuild/.reference-key" "$here/rebuild/PROGRESS.md" /app/rebuild/
tar -xJf "$here/upstream-sources.tar.xz" -C /app/rebuild --no-same-owner

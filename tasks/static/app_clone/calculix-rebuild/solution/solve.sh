#!/bin/bash
# Oracle: CalculiX 2.24's own sources and the third-party libraries it builds on (SPOOLES 2.2,
# arpack-ng 3.9.1), packed in rebuild.tar.xz (world-readable modes, made by
# scripts/oracle/make_oracle.sh) and built by compile.sh like any submission.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
tar -xJf "$here/rebuild.tar.xz" -C /app/rebuild --no-same-owner

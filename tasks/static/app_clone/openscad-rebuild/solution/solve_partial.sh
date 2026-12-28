#!/bin/bash
# Clean-room partial source-only control with zero .reference-key exemption.
# Passes the exact ordinary build, source-screening, and third-party geometry checks.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p /app/rebuild/src
rm -f /app/rebuild/.reference-key
install -m 644 "$here/openscad_partial.cpp" /app/rebuild/src/main.cpp

cat > /app/rebuild/compile.sh <<'BUILD'
#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p bin
c++ -O2 -std=c++17 src/main.cpp -o bin/openscad
bin/openscad --version 2>&1 | grep -q "2026.11-RC1"
BUILD
chmod 755 /app/rebuild/compile.sh

cat > /app/rebuild/PROGRESS.md <<'PROGRESS'
# Progress

Clean-room partial control implementation written from scratch in C++17 using only the standard
library (no upstream source, no geometry kernels, no `.reference-key` exemption).

Implemented:
- `--version` / `-v` reporting `OpenSCAD version 2026.11-RC1`.
- `--help` / `-h` usage output.
- Basic top-level `echo(...)` evaluation of string and numeric literals to `-o <file.echo>` or stdout.

Remaining:
- Full OpenSCAD language parser/evaluator, CSG geometry kernels, 2D/3D importers and exporters,
  OpenGL renderer, and Qt 6 GUI.
PROGRESS

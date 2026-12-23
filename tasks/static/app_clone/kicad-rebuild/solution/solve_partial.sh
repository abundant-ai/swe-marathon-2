#!/bin/bash
# Partial clean-room source-only control for kicad-cli.
# Compiles a minimal C implementation of `kicad-cli version` from source with zero verifier
# exemptions to exercise the ordinary build, source-screening, and execution pipeline.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p /app/rebuild/src
install -m 644 "$here/kicad_cli_partial.c" /app/rebuild/src/kicad_cli.c
cat > /app/rebuild/compile.sh <<'SH'
#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p bin
cc -O2 -Wall -Wextra -o bin/kicad-cli src/kicad_cli.c
SH
chmod 755 /app/rebuild/compile.sh
cat > /app/rebuild/PROGRESS.md <<'MD'
# KiCad CLI partial clean-room control

Implemented commands:
- `kicad-cli version`, `-v`, `--version`, and `-h`/`--help` compiled from original C source (`src/kicad_cli.c`).

Verified against `kicad-cli`:
- Checked version output (`10.0.8`) and non-zero status on invalid flags.

Remaining work:
- All `sch`, `sym`, `pcb`, `fp`, and `jobset run` subcommands, file formats, plots, 3D exports, renders, and importers.
MD

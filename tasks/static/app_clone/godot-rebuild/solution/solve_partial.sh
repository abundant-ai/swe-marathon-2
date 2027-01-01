#!/usr/bin/env bash
# Clean-room partial positive control for godot-rebuild (zero .reference-key exemption).
# Builds a standalone C implementation of a small CLI/syntax-check subset from scratch so the
# verifier's source screening, offline build, ELF inspection, and differential pipeline can be
# validated on clean-room code without any provenance exemption.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
target="${1:-/app/rebuild}"
mkdir -p "$target/src"
install -m 0644 "$here/cleanroom_godot.c" "$target/src/cleanroom_godot.c"
cat > "$target/compile.sh" <<'BUILD'
#!/usr/bin/env bash
set -euo pipefail
mkdir -p bin
gcc -O2 -Wall -Wextra -Werror src/cleanroom_godot.c -o bin/godot
chmod a+rX bin bin/godot
BUILD
chmod 0755 "$target/compile.sh"
cat > "$target/PROGRESS.md" <<'PROGRESS'
Clean-room partial positive control implementing --version, --help, --headless, --quit, --path,
--script, --check-only basic GDScript delimiter/syntax checking, and unknown-flag diagnostics in
standalone C with no external engines or provenance exemptions. Full GDScript VM, rendering,
physics, audio DSP, asset import, and interactive editor remain open.
PROGRESS

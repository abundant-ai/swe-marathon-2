#!/bin/bash
# Partial source-only control for the foamDictionary CLI.
set -eu
mkdir -p /app/rebuild
install -m 644 "$(dirname "$0")/foam_dictionary.py" /app/rebuild/
cat > /app/rebuild/compile.sh <<'BUILD'
#!/bin/bash
set -eu
mkdir -p bin
install -m 755 foam_dictionary.py bin/foamDictionary
BUILD
chmod 755 /app/rebuild/compile.sh
cat > /app/rebuild/PROGRESS.md <<'PROGRESS'
The only implemented utility is foamDictionary. It reads, sets and removes top-level scalar entries in ASCII dictionaries. It uses an original Python parser and the standard library. Nested entries, include directives, full diagnostics and the other OpenFOAM programs remain open.
PROGRESS

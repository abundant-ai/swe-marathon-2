#!/usr/bin/env bash
# The reference: an EXI 1.0 (Second Edition) codec in Python 3.12, standard library only, written
# from the Recommendation (exicodec/). It is installed under /app with the launcher /app/exi.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p /app/codec
cp -R "$here/exicodec" /app/codec/
cat > /app/exi <<'LAUNCH'
#!/bin/sh
exec /usr/bin/python3 -I -B -c 'import sys; sys.path.insert(0, "/app/codec"); from exicodec.api import cli; sys.exit(cli(["exi"] + sys.argv[1:]))' "$@"
LAUNCH
chmod 0755 /app/exi

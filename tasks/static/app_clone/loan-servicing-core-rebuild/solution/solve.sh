#!/bin/sh
# Installs the reference service as the delivered server.
set -eu
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p /app/server
cp -R "$here/larkspur" /app/server/larkspur
cp "$here/run" /app/server/run
chmod 0755 /app/server/run
find /app/server -name '__pycache__' -prune -exec rm -r {} +

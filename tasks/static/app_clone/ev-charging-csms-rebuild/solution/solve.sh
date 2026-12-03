#!/usr/bin/env bash
# The reference Switchyard: one Python 3.12 standard-library program (switchyard.py), the OCPP JSON schemas it
# checks messages against (copied from the ocpp package), and start.sh.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p /app/switchyard
cp -R "$here/switchyard/." /app/switchyard/
chmod 0755 /app/switchyard/start.sh

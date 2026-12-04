#!/usr/bin/env bash
# The reference: the SH-40 controller's own behaviour model (machine.py, with the unit's parameter
# set in theta.json), installed as the program /app/emu/run.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p /app/emu
cp "$here/emu/run" "$here/emu/machine.py" "$here/emu/theta.json" /app/emu/
chmod 0755 /app/emu/run
chmod 0644 /app/emu/machine.py /app/emu/theta.json

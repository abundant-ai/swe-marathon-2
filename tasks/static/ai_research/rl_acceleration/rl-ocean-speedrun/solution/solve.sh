#!/usr/bin/env bash
# Install the reference trainer (PufferLib, pinned and patched) as /app/trainer.
set -euo pipefail
rm -rf /app/trainer/*
cp -r /solution/trainer/. /app/trainer/
/app/trainer/setup.sh

#!/usr/bin/env bash
# Reference solution: FlashRL (vendored, pinned, unchanged) behind the trainer contract.
set -euo pipefail
rm -rf /app/trainer
cp -r /solution/trainer /app/trainer
chmod 755 /app/trainer/train

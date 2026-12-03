#!/usr/bin/env bash
# Reference solution: the network trained on the full training set of all 100 classes, copied in. It uses
# data the candidate does not have and marks the top of the scale.
set -euo pipefail
mkdir -p /app/submission
cp "$(cd "$(dirname "$0")" && pwd)/model.pt" /app/submission/model.pt

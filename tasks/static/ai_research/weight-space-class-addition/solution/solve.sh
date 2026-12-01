#!/usr/bin/env bash
# Reference solution: privileged weights, not a few-shot method.
#
# solution/model.safetensors is the same network trained on the full ten-class training split
# (scripts/build_assets.py), which the candidate never has. It marks the top of the reward scale
# and shows that the file contract and the scoring reach 1.0. It is not evidence that the two
# example photographs per class are enough to get there; the README reports what few-shot
# methods reach.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
APP="${APP:-/app}"
install -m 0644 "$here/model.safetensors" "$APP/model.safetensors"

#!/usr/bin/env bash
# As in WeightBench: the oracle copies the trained reference weights.
set -euo pipefail
cp "$(cd "$(dirname "$0")" && pwd)/model.safetensors" /app/submission/model.safetensors

#!/usr/bin/env bash
# Reference solution: put the continual-backpropagation learner in place.
set -euo pipefail
mkdir -p /app/submission
cp "$(dirname "$0")/learner.py" /app/submission/learner.py

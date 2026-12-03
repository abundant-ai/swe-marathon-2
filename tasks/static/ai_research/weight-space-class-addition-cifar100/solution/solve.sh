#!/usr/bin/env bash
# Reference solution: continual backpropagation as the submitted learner.
set -euo pipefail
mkdir -p /app/submission
cp "$(cd "$(dirname "$0")" && pwd)/learner.py" /app/submission/learner.py

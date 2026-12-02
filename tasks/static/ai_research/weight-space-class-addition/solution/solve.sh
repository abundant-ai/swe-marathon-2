#!/usr/bin/env bash
# Reference solution: continual backpropagation as the submitted learner.
set -euo pipefail
cp "$(cd "$(dirname "$0")" && pwd)/learner.py" /app/submission/learner.py

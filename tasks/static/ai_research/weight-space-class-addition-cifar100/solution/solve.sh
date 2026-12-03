#!/usr/bin/env bash
# Reference solution: a linear discriminant head on the frozen features as the submitted editor.
set -euo pipefail
mkdir -p /app/submission
cp "$(cd "$(dirname "$0")" && pwd)/editor.py" /app/submission/editor.py

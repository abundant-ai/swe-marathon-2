#!/usr/bin/env bash
set -euo pipefail
mkdir -p /app/streamer /app/experiments
cp /solution/streamer/*.py /app/streamer/
cp /solution/REPORT.md /app/REPORT.md
cp -R /solution/experiments/. /app/experiments/

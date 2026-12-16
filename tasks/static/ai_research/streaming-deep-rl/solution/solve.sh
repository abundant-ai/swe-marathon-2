#!/usr/bin/env bash
set -euo pipefail
mkdir -p /app/method /app/experiments
cp /solution/method/* /app/method/
cp /solution/REPORT.md /app/REPORT.md
cp -R /solution/experiments/. /app/experiments/

#!/usr/bin/env bash
# Final results: every game, 12 seeds, 1,000,000 steps. Usage: run_final.sh [OUT_DIR]
set -euo pipefail
out="${1:-/app/experiments/runs/final}"
for game in Asterix Breakout Freeway Seaquest SpaceInvaders; do
  usrl-run --method /app/method/method.yaml --env "Gymnax/${game}-MinAtar" \
    --seeds 0-11 --total-steps 1000000 --device gpu --out "${out}" --quiet
done
python "$(dirname "$0")/table.py" "${out}"

#!/usr/bin/env bash
# One game through the exported programs. Usage: run_exported.sh GAME [OUT_DIR]
set -euo pipefail
game="$1"
out="${2:-/app/experiments/runs/exported}"
usrl-export --method /app/method/method.yaml --env "Gymnax/${game}-MinAtar" \
  --n-seeds 12 --total-steps 1000000 --out "${out}/programs/${game}"
usrl-run-exported --programs "${out}/programs/${game}" --env "Gymnax/${game}-MinAtar" \
  --seeds 0-11 --total-steps 1000000 --device gpu --out "${out}/${game}"

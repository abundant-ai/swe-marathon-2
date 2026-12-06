#!/usr/bin/env bash
# Reproduce every number in REPORT.md. Run from /app; takes about 33 full-length runs.
#   bash experiments/run_all.sh [parallel jobs]
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONPATH="/app:$PWD/variants${PYTHONPATH:+:$PYTHONPATH}"
jobs="${1:-$(nproc)}"
dev="InvertedPendulum InvertedDoublePendulum Hopper"
python -m runner run --learner streamer --tasks $dev --seeds 0 1 2 --jobs "$jobs" --out logs/streamer.json
python -m runner run --learner baseline --tasks $dev --seeds 0 1 2 --jobs "$jobs" --out logs/baseline.json
for variant in no_traces no_bounded_step no_observation_norm no_reward_scale long_traces; do
  python -m runner run --learner "$variant" --tasks Hopper --seeds 0 1 2 --jobs "$jobs" --out "logs/$variant.json"
done
gzip -f logs/*.json
python summarise.py

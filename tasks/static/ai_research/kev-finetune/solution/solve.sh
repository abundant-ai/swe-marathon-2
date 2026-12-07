#!/usr/bin/env bash
# Reference run: a delta fine-tune of Kev-0.8B on code-labelled rule and policy data, no teacher calls.
set -euo pipefail

export PATH="/opt/kev/.venv/bin:$PATH" HF_HOME="${HF_HOME:-/opt/hf}" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK=/scratch/oracle
BASE_REV=dc7cdfe2ee4154fa7e30f5b51ca41bfa40174e68
mkdir -p "$WORK" /app/model
cd /opt/kev
export PYTHONPATH=/opt/kev
python "$HERE/gen_data.py" --seed 1 --public /opt/task/domain.md --out "$WORK/train.jsonl"
python -m kev.train --data "$WORK/train.jsonl" --base Qwen/Qwen3.5-0.8B-Base --base_revision "$BASE_REV" \
  --init_from /opt/models/kev-0.8b --epochs 2 --lr 4e-5 --batch 8 --accum 1 --dtype bf16 \
  --max_state 1024 --device cuda --seed 0 --out "$WORK/run" 2>&1 | tee "$WORK/train.log"
cp "$WORK/run/adapter_config.json" "$WORK/run/adapter_model.safetensors" "$WORK/run/head.pt" /app/model/

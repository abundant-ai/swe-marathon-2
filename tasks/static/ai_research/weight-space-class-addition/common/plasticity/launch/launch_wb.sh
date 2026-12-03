#!/usr/bin/env bash
# Submits the Nature CIFAR-100 replication (Dohare et al. 2024) on Oddish, one A100 per run, with
# Weights & Biases logging. Needs WANDB_API_KEY in the environment (never printed) and the Oddish CLI
# (`uv tool install oddish`). Bundles are written to ../dist (not committed).
set -uo pipefail
cd "$(dirname "$0")"
export PATH=$HOME/.local/bin:$PATH ODDISH_API_KEY=${ODDISH_API_KEY:-proxy-injected}
[ -n "${WANDB_API_KEY:-}" ] || { echo "WANDB_API_KEY not visible in this session"; exit 3; }
P=$HOME/.local/share/uv/tools/oddish/bin/python
for a in base cbp sp; do python3 mkgpu.py lop-c100-wb-$a cifar100 jobs_c100_$a.json A100 86400 >/dev/null; done
for g in 0 1 2 3; do python3 mkgpu.py lop-c100-wb-scratch-p$g cifar100 jobs_c100_scratch_p$g.json A100 50400 >/dev/null; done
for b in lop-c100-wb-base lop-c100-wb-cbp lop-c100-wb-sp lop-c100-wb-scratch-p0 lop-c100-wb-scratch-p1 lop-c100-wb-scratch-p2 lop-c100-wb-scratch-p3; do
  $P oddish_pin.py run ../dist/$b -c sweep_oracle.yaml -E lop-replication --agent-env "WANDB_API_KEY=$WANDB_API_KEY" \
    --agent-env WANDB_PROJECT=lop-cifar100 --background 2>&1 | grep -E "Task ID" || echo "SUBMIT FAILED: $b"
done

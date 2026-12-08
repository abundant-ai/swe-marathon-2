# Experiments

Every number in `report/paper.md` comes from these commands, run from `/app` with
`PYTHONPATH=/app`. All runs use the standard budget (3,000 episodes, 64 copies)
and evaluate on 1,000 episodes. I ran them on the CPU, one core per run, with
`OPENBLAS_NUM_THREADS=OMP_NUM_THREADS=MKL_NUM_THREADS=1`.

```
# success map: 31 public instances x 3 seeds, twins for every run below 0.9
python experiments/run_instances.py --set map --seeds 0,1,2 --out experiments/out/map.jsonl
# ablations: 4 instances x 3 seeds per variant
for v in full no_optimism no_pooling one_event; do
  python experiments/run_instances.py --set ablation --seeds 0,1,2 --variant $v --out experiments/out/ablation.jsonl
done
# reference agents on small T-mazes, seed 0, CPU, no time limit
for r in ddqn_lstm ppo_gae; do
  DELAY_LAB_DEVICE=cpu python experiments/run_instances.py --set contrast --seeds 0 --reference $r --out experiments/out/contrast.jsonl
done
# results.json, figures, tables
python experiments/make_report.py
# one run under the per-run limits, with time and memory
python -m delay_lab.launch --agent delay_agent --instance delayed_tmaze/m1000-c2000-s0.5 --seed 0
```

`run_instances.py` resumes: it skips (instance, seed, variant) triples already in
its output file. Variants are defined in `VARIANTS` in that script:

| Variant | Change |
| --- | --- |
| `full` | the agent as submitted |
| `no_optimism` | no optimistic values at event states while exploring |
| `no_pooling` | every reward cell keeps its own mean (no z-gated pooling) |
| `one_event` | the memory keeps only the first event of an episode |

Outputs: `experiments/out/*.jsonl` (one record per run), `report/results.json`,
`report/figures/*.png`, `report/tables.md`.

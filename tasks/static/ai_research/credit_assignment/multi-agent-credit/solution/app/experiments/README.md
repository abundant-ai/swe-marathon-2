# Experiments

Every number in `report/paper.md` comes from the commands below. Run them from `/app` with
`PYTHONPATH=/app` (so that `team_credit` and `coop_lab` import) and one BLAS thread:

```bash
export PYTHONPATH=/app OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
```

Hardware: one core of a 4-core x86-64 container (shared with other jobs), 15 GB RAM, no GPU. The
learner never uses the GPU, and the instances here are small enough for the CPU solvers. Times are
wall-clock on that core.

| Command | Output | Wall-clock time (one core) |
| --- | --- | --- |
| `python -m pytest team_credit/tests -q` | Unit tests: closed-form coalition table against brute force, exact credit on a deterministic game, delivery-rule detection, prefix and purity contracts | 3–5 s |
| `python experiments/compare.py --out experiments/results/compare.json` | Errors of the learner, two ablations, and the references on eight public instances, 20,000 steps, three seeds | 5 min 40 s |
| `python experiments/summarize.py experiments/results/compare.json` | Tables in the paper and `report/figures/shapley_final.svg` | under 5 s |
| `python experiments/compare.py --steps 2000 --seeds 1 --learners oracle,oracle:no_prior,oracle:mean_fallback,tree_backup --out experiments/results/small.json` | The small-budget ablation quoted in the paper | 30 s |

`compare.py` uses `coop_lab.runner.run_evaluation` with probe windows drawn with seed 0, so all
learners on an instance are measured on the same windows. Seeds 1–3 change the behavior data.

## Reference tuning

References run at their default step sizes from `coop_lab.references`. We did not tune them per
instance, so each reference result is one configuration, not its best. This favors our method
where a reference's step size is badly matched to the instance; the paper says so next to the
tables.

## Ablations

- `oracle:no_prior` sets `team_credit.model.PAIR_SCALE = 1000`, which removes the additive prior in
  reward recovery (the minimum-norm solution then spreads unexplained reward across pairs).
- `oracle:mean_fallback` sets `team_credit.planning.FALLBACK_SCALE = 0`, which replaces the
  additive completion of unvisited joint actions by the state's mean over visited ones.

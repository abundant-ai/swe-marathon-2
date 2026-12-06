# Experiments

Scripts that reproduce every result in `/app/report/paper.md` from
`credit_lab`.  They need only NumPy, SciPy and pytest (the locked environment);
no plotting library is used — figures are written as SVG directly.

## Layout

| File | Purpose |
| --- | --- |
| `common.py` | Instances, the reference search grids, and a small multiprocessing harness. |
| `tune_references.py` | Tunes every reference on a selection seed; writes `results/tuning.json`. |
| `compare.py` | Runs our learner and every tuned reference on all families/features; writes `results/comparison.json`. |
| `stability.py` | Counterexample stability, including adversarial variants; writes `results/stability.json`. |
| `control.py` | Control experiments (greedy return relative to optimal/uniform); writes `results/control.json`. |
| `ablation.py` | One-change-at-a-time ablations; writes `results/ablation.json`. |
| `figures.py` | Turns the JSON results into the SVG figures under `/app/report/figures/`. |

All scripts write to `experiments/results/` and take `--budget`, `--seeds`,
`--out`.  They parallelise over the four CPU cores.

## Commands

Run from `/app` with `/app` and `/app/experiments` on `PYTHONPATH`:

```bash
export PYTHONPATH=/app:/app/experiments
cd /app/experiments

# 1. tune the references (selection seed 123)
python tune_references.py --budget 200000

# 2. main comparison (our learner vs the tuned references), 3 seeds
python compare.py --budget 200000 --seeds 3

# 3. counterexample stability (all reference settings reachable from tuning)
python stability.py --seeds 3

# 4. control
python control.py --budget 100000 --seeds 3

# 5. ablations
python ablation.py --budget 100000 --seeds 2

# 6. figures
python figures.py
```

The stored results are the compact aggregates
`results/comparison_agg.json`, `results/stability_agg.json`,
`results/control_agg.json`, `results/ablation_agg.json` (per-instance,
per-learner areas and divergence flags) and `results/tuning.json` (the tuned
reference settings), together with the human-readable `*_summary.txt`.  The
scripts regenerate the full per-checkpoint curves (which are large and are not
stored) on demand.

## Tuning protocol

`common.py::reference_grid` fixes a small grid per reference (step sizes and
trace parameters).  For each instance and reference we run the whole grid on a
single **selection seed** (123) and keep the setting with the lowest mean
excess error over the checkpoints.  This is the "best tuned reference" used in
the comparison; it is chosen on data disjoint from the compared seeds.
`results/tuning.json` records every setting tried and its score.  The LSTD
reference is only defined for `feature_dim <= 4096`; where it cannot run the
cell is recorded as a failure and the reference is excluded from that
instance's comparison.

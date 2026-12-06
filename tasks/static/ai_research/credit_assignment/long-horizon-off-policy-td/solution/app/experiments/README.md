# Experiments

Run from `/app` with `credit_lab` importable (the image sets `PYTHONPATH=/app`) and single-threaded
BLAS (`OMP_NUM_THREADS=1`).

| Command | Produces |
| --- | --- |
| `python -m pytest td_learner` | Unit tests |
| `python experiments/run.py --jobs 4` | `experiments/results/runs.jsonl` (every run's curve), `experiments/results/summary.json`, the tables printed at the end, and the SVG figures in `report/figures/` |
| `python experiments/fixed_point.py` | `experiments/results/fixed_point.json` and the β table in Section 6: β = ‖ΠL‖_μ, Theorem 2's constant C, and the exact tree-backup fixed point's error on the least-squares instances (a few seconds) |
| `python experiments/run.py --instances 0 2 --seeds 2 --steps 4000 --tune-steps 2000` | A quick check of the pipeline on two instances |

`run.py` works in three phases:

1. **Tuning.** Every reference runs each setting in its grid once on selection seed 1000, for
   `--tune-steps` steps (default 40,000). The selected setting is the one with the lowest mean
   excess error over the 20 checkpoints in evaluation, or the highest normalized final greedy
   return in control. Seed 1000 is not used for any reported number.
2. **Evaluation.** Our learner, its ablations, and each reference at its selected setting run on
   seeds 0 to 4 for `--steps` steps (default 100,000).
3. **Summary.** Tables, 95% t-intervals over seeds, and figures are rebuilt from the cache.

The grids:

| Learner | Grid |
| --- | --- |
| Q(λ), tree-backup, Retrace, truncated IS, RBIS | α ∈ {0.03, 0.1, 0.3} × λ ∈ {0.9, 0.99} |
| GQ(λ) | α = β ∈ {0.01, 0.05, 0.2} × λ ∈ {0.5, 0.9} |
| Emphatic TD(λ) | α ∈ {0.003, 0.01, 0.03} × λ ∈ {0.5, 0.9} |
| LSTD(λ) | λ ∈ {0.5, 0.9} |
| Target-network TD | α ∈ {0.2, 0.5, 1.0} × λ ∈ {0.9, 0.99} |

GQ and emphatic TD are skipped above d = 2,000, and LSTD above d = 4,096, because their dense
updates take too long there. Control uses public instances 0, 5, and 7. The ablations (λ ∈ {0, 0.5,
0.95}, TDC only, fixed η, one refinement) use the least-squares instances 0, 2, 3, 4, 5, 7, 9, 10,
and 12. Runs are cached, so an interrupted run resumes where it stopped.

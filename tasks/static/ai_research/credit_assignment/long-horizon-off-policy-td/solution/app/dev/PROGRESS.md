# Progress

## State

- Learner: tree-backup(λ = 0.8) traces. In evaluation with d ≤ 2,560 it solves the regularized
  least-squares system for the tree-backup fixed point (LSTD-TB). The relative regularization is
  η/n after the n-th batch, and each solve applies 4 iterated-Tikhonov refinements on one Cholesky
  factorization. Above d = 2,560, and always in control, it runs gradient tree-backup in TDC form
  with steps scaled by (1 − γλ)/max‖φ‖².
- Unit tests (`python -m pytest td_learner`) check four things: the forward-view statistics equal
  the backward-view sums, tabular convergence, determinism, and that the regularization bias
  vanishes.
- Experiments: `experiments/run.py` covers the tuned comparison, control, and ablations. The paper
  takes its numbers from `experiments/results/summary.json`.

## Decisions in force

- Tree-backup traces (c = λπ ≤ λ) are used because every statistic then has finite variance for
  any behavior policy. The cost is shorter traces when π is far from μ, which the paper reports.
- The statistics are accumulated in the forward view, z_s = u_s + c_{s+1} z_{s+1}. This costs
  O(k m) per step, against O(m · A k) for outer products of the backward trace.
- The regularization vanishes (η_n = η/n), so the solve converges to the unregularized tree-backup
  fixed point whenever that point exists. The `fixed eta` ablation measures what this choice does.
- TDC is kept for d > 2,560 and for control. Theorem 2 does not cover its constant step sizes;
  Section 3 of the paper states this as open.

## Known limitations

- β = ‖ΠL‖_μ ≥ 1 on 7 of the 10 public instances where it was computed, so Theorem 2's bound is
  vacuous there. On the two-state and random counterexamples the tree-backup fixed point has
  excess error 0.76 and 0.45. Section 6 reports the numbers.
- On the one-hot umbrella and sparse_random instances, the error at 100,000 steps is above 1%.
  Tuned LSTD shows the same, so the cause is the sample size, not a bias.
- Above d = 2,560, TDC is worse than tuned tree-backup and Retrace, and control returns are
  below the references'.
- Control has no convergence proof (Section 5 of the paper).

## To reproduce

From `/app`: `python -m pytest td_learner`, then `python experiments/run.py --jobs 4`.

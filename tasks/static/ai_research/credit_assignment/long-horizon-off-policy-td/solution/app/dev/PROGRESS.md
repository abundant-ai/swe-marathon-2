# Progress

A log of what was tried for this learner, what it showed, and what was decided. Newest last.

## 1. Which traces

- Hypothesis: tree-backup traces (c = λπ ≤ λ) keep every statistic at finite variance for any
  behavior policy, so they are a safe base for a least-squares solver.
- Result: the forward-view statistics stayed bounded on all public counterexamples. Traces are
  shorter when π is far from μ.
- Decision: use tree-backup with λ = 0.8. The paper reports the shorter traces as a cost.

## 2. How to accumulate the statistics

- Hypothesis: accumulating in the forward view, z_s = u_s + c_{s+1} z_{s+1}, costs O(k m) per
  step, against O(m · A k) for outer products of the backward trace.
- Result: a unit test shows the forward-view statistics equal the backward-view sums. The
  benchmark batch takes about 0.5 s of CPU time.
- Decision: keep the forward view.

## 3. Regularizing the solve

- Hypothesis: a relative regularization η/n after the n-th batch, with 4 iterated-Tikhonov
  refinements on one Cholesky factorization, converges to the unregularized tree-backup fixed
  point whenever that point exists.
- Result: a unit test shows the bias vanishes. The `fixed eta` ablation in
  `experiments/run.py` measures the difference from a constant η.
- Decision: use η/n. This gives LSTD-TB for evaluation with d ≤ 2,560.

## 4. Large feature spaces and control

- Hypothesis: the d × d solve is too slow and too large in memory above d = 2,560 and does not
  apply to control.
- Result: above d = 2,560 and in control the learner runs gradient tree-backup in TDC form, with
  steps scaled by (1 − γλ)/max‖φ‖². It is stable on the public instances, but worse than tuned
  tree-backup and Retrace, and its control returns are below the references'.
- Decision: keep TDC there for now. Theorem 2 does not cover its constant step sizes, and with
  noisy rewards a constant step size cannot converge exactly; Section 3 of the paper states this
  as open.

## 5. Checking the bound

- Result: β = ‖ΠL‖_μ ≥ 1 on 7 of the 10 public instances where it was computed, so Theorem 2's
  bound is vacuous there. On the two-state and random counterexamples, the tree-backup fixed
  point has excess error 0.76 and 0.45. Section 6 of the paper gives the numbers.
- Result: on the one-hot umbrella and sparse_random instances, the error at 100,000 steps is
  above 1%. Tuned LSTD shows the same, so the cause is the sample size, not a bias.
- Open: control has no convergence proof (Section 5 of the paper).

## To reproduce

From `/app`: `python -m pytest td_learner`, then `python experiments/run.py --jobs 4`. The paper
takes its numbers from `experiments/results/summary.json`.

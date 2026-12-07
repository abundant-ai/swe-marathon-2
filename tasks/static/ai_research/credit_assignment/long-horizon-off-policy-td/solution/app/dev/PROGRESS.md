# Development log

Hypotheses tested, what the measurements showed, and the decision each one led to.

## Design

- Hypothesis: the action-feature packet in each episode step can identify a state even when its value is not linearly representable, so a model over observed packets can carry credit across long delays. Result: this holds for packets, but it is separate from state coverage; neither packet identifiability nor coverage follows from full support on actions. Decision: estimate a discounted empirical transition model over observed packets, plan in that observable space without projecting inside the Bellman recursion, then fit the linear readout by behavior-weighted regression. On aliased observations the model estimates a behavior-dependent aggregate; the paper bounds that error and shows its failure modes.
- Hypothesis: two finite-data aids help without changing the limiting model on covered rows: grouping reward estimates when observed successors agree, and shrinking weak noisy reward estimates. Decision: keep both, and use no IDs or tables other than those rebuilt from the episode arrays.
- Hypothesis: aggregate rows mix rare terminal payoffs with many continuing noise observations. Test: compare control returns with reward estimates pooled and stratified by the observed zero-discount flag. Result: stratified estimates reach the optimal policy on both tile-umbrella seeds, and tile key-door is the same either way. Decision: stratify; the population model is unchanged.
- Hypothesis: centering or range-normalizing advantages improves control. Result: centering matched raw labels on three tile instances; normalizing helped one tile key-door seed and hurt another. Decision: keep the plain linear value fit.

## Measurements

- The replay harness matches `runner.run` exactly on evaluation and control: same checkpoint steps and metrics.
- Resources on one core: worst evaluation update under 0.66 CPU seconds; peak RSS under 875 MiB, including the test's data and pickle checks.
- A capped preconditioned conjugate-gradient solve tracks the direct readout to about 8e-6 on an ill-conditioned sparse unit test after five warm solves, so the learner uses an accuracy threshold suited to a capped solve instead of a full solve after every batch.
- Full evaluation suite: faster than the best tuned reference on 22 of 24 instances, 11 of them at eightfold or reaching numerical zero. Longer delay and stronger off-policyness did not increase the gain monotonically; heavier noise widened the gap to the raw-reward ablation; high aliasing sometimes lowered excess error only because the approximation floor rose.
- 33 evaluation and 7 control comparisons were recorded under the same learner; all 120 runs finished their 20 checkpoints without divergence. Six control tasks reach the optimal policy on every seed.
- The large tabular chain improves 2.26 times; a single warm sweep loses that improvement. On tile key-door, termination-aware rewards with the resolvent give a 16.2-times evaluation gain.

## Theory

- Proved evaluation and control convergence, including the sparse iterative paths; an approximation bound that separates aliasing, coverage, and ridge terms; and a credit comparison on deterministic paths. A censored tabular pair of indistinguishable worlds shows why action overlap alone is not enough.
- Lean: the frozen-model contraction, the residual certificate, and the H-fold contraction lemma build with only standard axioms. An exact-table audit checks the approximation bound numerically. It finds nonzero limiting excess on aliased cases with target closure, and a 0.99 loss on the censored case despite full action overlap.
- Hypothesis: Theorems 3 and 4 need no assumption about the memory caps. Test: a one-hot instance with more than 524,288 reachable transitions. Result: once the edge table is full, dropped edges change the limiting operator, so the conclusions can fail. Decision: both theorems assume, as Theorem 1 does, that no cap is reached; the extension after Theorem 2 covers the capped case.

## Limitations

- The 1% tail criterion fails on noisy tabular umbrella and on sparse-random tabular instances.
- Tile key-door control does not beat the uniform policy in the mean. The tile-control audit finds wait traps added by the projection, not only by the empirical model (held-out seeds: 69 against 10 and 16 against 3 wait-only decisions). This is reported as a limitation rather than tuned per instance.

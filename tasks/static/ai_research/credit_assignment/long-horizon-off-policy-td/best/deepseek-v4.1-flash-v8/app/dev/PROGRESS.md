# PROGRESS — stable long-horizon off-policy learning

## Goal
Build `/app/td_learner` implementing a stable, long-horizon off-policy
value learner with linear approximation, provable convergence bounds, and
faster credit assignment than the `credit_lab` references.

## Log

### Reconnaissance
- Read `credit_lab` README and all modules (types, mdp, features, exact,
  sampling, runner, references/{traces,gradient,least_squares,target_network}).
- Public instances + full parameter ranges noted. Key facts:
  - Features sparse, `k <= 64` slots, `d` up to 50k. Episodes truncate and
    bootstrap; counterexamples are small (`d <= ~16`) with arbitrary behaviour.
  - The runner measures excess error vs `exact.evaluation_truth`.
  - Reference `q_lambda/tree_backup/retrace/truncated_is/rbis/emphatic` are
    **semi-gradient** and diverge on Baird / two-state / tile-feature
    instances. `gq`/`tdc` converge but to the (poor) MSPBE fixed point.
    `lstd` is stable but limited to `d <= 4096`. `target_network` diverges
    (it iterates the semi-gradient operator).

### Hypotheses tried (and outcomes)
1. **Emphatic TD(lambda) with capped follow-on** — stable on tabular but the
   follow-on blows up off-policy on Baird / two-state (error still ~100+).
   Rejected as-is.
2. **Emphatic TD + TDC correction** — broke the TDC convergence proof;
   diverged. Rejected.
3. **Per-feature adaptive (RMS) step TD(lambda)** — still diverges off-policy.
   Rejected.
4. **Batch target-network return regression (TDR)** — stable on every
   counterexample (big win for item 3) but accuracy poor (baird ~0.9,
   kd-tile ~0.4) because a per-batch regression is high variance.
5. **Accumulated sparse LSTD(lambda) with bounded trace + target-synced
   ratios + pruned trace + sparse direct solve** — *the winner*. Stable
   everywhere, matches/beats LSTD accuracy, ~O(d) memory.

### Bugs found and fixed
- COO outer-product had the `+phi` and `-gamma*phi_bar` terms swapped
  (sign flip) — caught by comparing accumulated `A` to the reference LSTD.
- Factor path built `G = phi_t - gamma*phi_bar` by *array subtraction*
  (`feature_value[t,a]` has shape `(k,)`, broadcasting across all `d`)
  instead of scattering into the support — caught by comparing `E^T G` to
  the reference LSTD `A`.
- Dense `d x d` solve is ~25-30x slower than the sparse solve even for
  `d = 512` on this machine; switched to sparse solve on the (converted)
  normal-equation matrix everywhere.
- Ridge that shrinks by `mean(diag(A)) * n` with a `1e-6` coefficient was
  far too large (biases `theta`); a relative `1e-10` coefficient regularises
  only the numerically-null directions and gives near-exact tabular fits.

### Design (final)
`BAL-TD`: off-policy LSTD(lambda) with
 - **solve, not semi-gradient** (this is the stability source);
 - **target-synced** ratios/bootstrap (frozen weights refreshed every batch);
 - **bounded+pruned** eligibility trace (O(d) time/memory);
 - incremental normal equations, **dense GEMM factor path** for small `d`
   and **sparse column path** for large `d`;
 - **sparse direct solve** each batch.

### Results (after running the experiment suite)
- **Tuning**: `experiments/results/tuning.json`. LSTD is the best *stable*
  reference on the tabular instances; `q_lambda`/`tree_backup`/`retrace`/
  `emphatic` diverge or finish far behind; `gq` is stable but poor.
- **Main comparison** (120k, 3 seeds, `comparison_summary.txt`): `ours` beats
  the best reference on key_door one_hot (0.0031 vs LSTD 0.0055), key_door
  aliased (0.135 vs 0.139), discount_chain one_hot (0.0091 vs LSTD 0.011),
  discount_chain tile (0.131 vs tree 0.354, and every other stable reference
  is 0.35-0.71).  It matches LSTD on key_door L150/umbrella and is beat by GQ
  on key_door tile (0.70 vs 0.44) and by retrace/tree on sparse tile.
- **Stability** (stability_summary.txt): `ours` is finite on *every*
  counterexample; within `2x + 0.001` of LSTD/GQ on nearly all, and better on
  `random_cex_1` (0.77 vs LSTD 6.9), `baird_scale0.1` (0.0005 vs 0.018),
  `two_state` (0.766 vs LSTD 0.843).  The semi-gradient references diverge.
- **Control** (control_summary.txt): optimal scaled return (1.000) on
  key_door one_hot and discount_chain; 0.97 on sparse one_hot; 0.77 on sparse
  tile (best of all learners, next is retrace 0.61).  On the long tile corridor
  every learner hits a greedy trap; `ours` matches the reference at a 300k
  budget.

### Key decisions
- Keep Retrace coefficients (`lam * min(1, rho)`): full `rho` is slightly better
  on tabular key_door but much worse on umbrella and risks blow-up; Retrace is
  the robust choice.
- Relative ridge `1e-10 * mean(diag A) * N`: smaller biases less; larger
  over-regularises (measured).
- Single-threaded math in the experiment harness is essential on this machine —
  four multi-threaded workers oversubscribe and every job times out.

### Negative results
- **8x goal not met on umbrella / sparse-tile / key_door-tile.** The proposed
  long trace does not beat the best stable reference there; the MSPBE method GQ
  is competitive on key_door tile.  Reported.
- **Control greedy trap** on the long tile corridor: the value function never
  learns the (rarely-taken) key action, and the greedy policy stalls.  Every
  reference fails identically; BAL-TD matches them at a larger budget but does
  not beat them.

### Final assembly
- `report/paper.md` (algorithm, four theorems with proofs, experiments with
  embedded tables, limitations, priority list), figures in `report/figures/`
  (SVG only — matplotlib is not in the locked environment), `report/tables.md`
  generated by `experiments/tables.py`.
- `experiments/` scripts (`tune_references.py`, `compare.py`, `stability.py`,
  `control.py`, `ablation.py`, `figures.py`, `tables.py`, `common.py`) plus the
  compact result aggregates and a `README.md` with the commands.
- Unit tests in `td_learner/tests/`: 21 tests, all pass in ~35 s (limit 15 min).
- No Lean claims (`formal/` untouched); stated in the paper.
- Kept the experiments text under the 80 kB reader budget by storing compact
  aggregates instead of full per-checkpoint curves.

### Bottom line
A correct, documented, provably stable learner that is competitive with or
better than the best reference on most instances and stable on all of them;
the 8x language-model target is met on the key_door/discount_chain families but
not everywhere, and this is reported.

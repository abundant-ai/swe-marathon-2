# Progress

- Started from tree-backup traces (c = λπ ≤ λ), because their bounded traces make every statistic
  have finite variance whatever the behavior policy.
- TDC on the tree-backup system learned very slowly: one-hot key_door excess error 0.44 → 0.43 over
  100k steps with small steps, and larger steps diverged. TDRC (regularized correction) was much
  faster but diverged on the two-state counterexample and one random counterexample. Dropped it.
- Switched to least squares where it is affordable. The forward view of the statistics
  (z_s = u_s + c_{s+1} z_{s+1}) costs O(k m) per step, against O(m · A k) for outer products of the
  backward trace. Checked against the backward view in a unit test.
- A single ridge solve biased Baird toward zero (excess error 0.80 against 0.00 for the exact TD(0)
  fixed point), because Q = 100 there and the system is badly conditioned. An SVD solve was exact but
  took 2.7 s at d = 610. Settled on iterated Tikhonov with one Cholesky factorization: Baird exact,
  1.2 s at d = 2,560 on one core.
- Kept constant-step TDC for d > 2,560 and for control. Its step sizes are scaled by (1 − γλ)/max‖φ‖²
  because ‖e‖ ≤ ‖φ‖/(1 − γλ). It is stable on the public counterexamples but has no proof for these
  constants.
- Negative result: on one random counterexample the tree-backup fixed point is worse than the
  importance-sampling LSTD fixed point (excess error 1.59 against 0.20). The bound in Theorem 2
  does not apply there (β ≥ 1).

# Progress

## Day 1
- Hypothesis: GQ(λ) with Retrace traces is stable and fast. Result: stable, but needed α ≤ 0.005 on Baird;
  learning on corridors of 500 took 2M steps. Decision: look at least-squares methods.
- Reproduced all nine references on the public instances; Retrace matches the library's curves exactly.

## Day 2
- Tried LSTD(λ) with Retrace traces: diverges in the sense of an ill-conditioned A on 3 random
  counterexamples. Added the MSPBE-normal-equation form with a ridge. Fixed.
- Tree-backup instead of Retrace traces: bounded traces (Prop. 3), but 2.5× worse on long tile corridors.
  Kept tree-backup for the bound; recorded the loss as a negative result.

## Day 3
- Proofs of Theorems 1–2 written; Theorem 4 only covers eventually-constant greedy policies.
- Control cycling seen on sparse_random (4/10 seeds). Not fixed.

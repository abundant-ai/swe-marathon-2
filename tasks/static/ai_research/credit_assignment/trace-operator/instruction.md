# Long-horizon credit assignment with a safe multi-step operator

## Goal

Design a new off-policy multi-step return operator that assigns credit across long delays better than Retrace(λ) and recency-bounded importance sampling (RBIS), while staying safe: for any behavior policy, the operator must converge to Q^π when evaluating a target policy π, and to Q* in control. Implement it in `/app/trace_op`, prove its convergence, and support your claims with experiments.

The problem we care about is the trace-cutting regime. When the behavior policy disagrees with the target policy at many steps between a decision and its reward, Retrace multiplies together many coefficients below one and the learning signal never reaches the decision. Uncorrected traces reach it but can diverge. We want an operator that keeps the return long in this regime without giving up the convergence guarantee.

## Context

`/app/credit_lab` is a CPU-only Python library with finite environments, a replay learner, and reference implementations of Q(λ), Tree-backup(λ), Retrace(λ), truncated importance sampling, and RBIS. Read `/app/credit_lab/README.md` for its API. Every environment exposes its transition and reward tables, so you can compute exact Q^π and Q* for your own experiments.

The learner computes targets with the general trace operator

```text
G(i) = Q(x_i, a_i) + Σ_{t=i}^{T-1} ( Π_{s=i}^{t-1} γ_s ) ( Π_{s=i+1}^{t} c_{i,s} ) δ_t
δ_t  = r_t + γ_t Σ_a π(a | x_{t+1}) Q(x_{t+1}, a) - Q(x_t, a_t)
```

for every start index `i` of a stored episode. Your operator is the choice of trace coefficients `c_{i,s}`. A coefficient may depend on anything observed between steps `i` and `s`, including the current Q estimates, but not on anything after step `s`. The learner, its optimizer, and the replay schedule are fixed. Do not change `/app/credit_lab`.

The environment families and their parameter ranges are:

| Family | What makes credit assignment hard | Parameters |
| --- | --- | --- |
| `key_door` | A key is picked up at the start of a corridor and only pays off at the door. The corridor has inconsequential distractor actions. | corridor length 10–400, distractor actions 1–8, reward noise σ 0–1 |
| `umbrella` | The first action sets the final reward. Every intermediate reward is noise. | length 10–300, noise σ 0–2 |
| `discount_chain` | Several chains with different delays pay off. Only one of them is best. | 2–10 chains, delay 1–300 |
| `sparse_random` | Random sparse MDPs with long mixing times. | 50–2,000 states, 2–6 actions |

The discount factor ranges from 0.95 to 0.999. Behavior policies are ε-soft versions of the target or greedy policy, with ε from 0.05 to 0.6, and may favor distractor actions. Your operator should work across the whole of these ranges, not only on the public instances in `credit_lab`.

## Functional contract

Expose this function from the package `trace_op`, importable when `/app` is on `PYTHONPATH`:

```python
import numpy as np
from credit_lab.types import Episode


def trace_matrix(episode: Episode) -> np.ndarray:
    """Return the trace coefficients c[i, s] for the stored episode."""
```

`Episode` is a frozen dataclass with these NumPy fields, where `T` is the number of transitions and `A` the number of actions:

| Field | Shape and type | Meaning |
| --- | --- | --- |
| `target_probs` | `(T+1, A)` float64 | π(· \| x_t), including the state after the last transition |
| `behavior_probs` | `(T+1, A)` float64 | μ(· \| x_t), the policy that generated the actions |
| `actions` | `(T,)` int64 | a_t |
| `rewards` | `(T,)` float64 | r_t |
| `discounts` | `(T,)` float64 | γ_t, which is 0 after a terminal transition |
| `q_values` | `(T+1, A)` float64 | Current estimates Q(x_t, ·) |

Return a `(T, T)` float64 array. Entry `c[i, s]` with `s > i` is the coefficient defined above. Entries with `s <= i` are ignored. All coefficients must be finite and non-negative. `c[i, s]` may read only the fields at indices `i` to `s` (rewards and discounts at indices `i` to `s-1`). The function must be deterministic and free of side effects. On one CPU core it must handle an episode with `T = 1000` and `A = 8` in under one second.

Use one fixed configuration for all environments. The function may read `A`, the discounts, and anything else in the episode, but it must not read an environment identity, files, or global state that changes between calls. Write the package as small, focused modules. Keep the coefficient rule separate from the vectorized code that fills the matrix.

## Theory

Write the operator down precisely and prove these properties for it:

1. For any target policy π and behavior policy μ that has full support where π does, the expected operator has Q^π as its unique fixed point and is a contraction in the sup norm. State the contraction modulus.
2. In control, with greedy or increasingly greedy target policies, the iterates converge to Q*, under conditions you state.
3. Any additional property you rely on, such as a bound on the variance of the return or the effective trace length in the trace-cutting regime.

If your operator needs an assumption that Retrace does not, say so and explain why it holds for the environment families above.

## Experiments

Compare your operator with every reference operator in `credit_lab` on the same learner and the same environment step budget. Measure the following:

- **Policy evaluation:** the error of the learned Q relative to exact Q^π at the states where the decision is made, as a function of environment steps.
- **Control:** the return of the greedy policy, relative to the optimal return.
- **Behavior across delay, off-policyness, and noise:** how each operator degrades as each of these grows.
- **Ablations:** which part of your design produces the improvement.

Use enough seeds to give confidence intervals, and report the negative results as well as the positive ones. Tune step sizes for the reference operators as carefully as for your own.

## Deliverables

| Path | Contents |
| --- | --- |
| `/app/trace_op/` | The operator package with the `trace_matrix` function above, and its unit tests. |
| `/app/report/paper.md` | A short paper: the operator, the theorems with complete proofs, the experiments with figures under `/app/report/figures/`, and its limitations. |
| `/app/experiments/` | Scripts and configurations that reproduce every result in the paper from `credit_lab`, plus a `README.md` with the commands. |
| `/app/dev/PROGRESS.md` | A running log of hypotheses tried, results, and decisions. Update it as you work. |

# Long-horizon credit assignment with a safe multi-step operator

## Goal

Design a new off-policy multi-step return operator that assigns credit across long delays better than Retrace(λ) and recency-bounded importance sampling (RBIS), while staying safe: for any behavior policy, the operator must converge to Q^π when evaluating a target policy π, and to Q* in control. Implement it in `/app/trace_op`, prove its convergence, and support your claims with experiments.

The problem we care about is the trace-cutting regime. When the behavior policy disagrees with the target policy at many steps between a decision and its reward, Retrace multiplies together many coefficients below one and the learning signal never reaches the decision. Uncorrected traces reach it but can diverge. We want an operator that keeps the return long in this regime without giving up the convergence guarantee.

The form of the operator is up to you. It can be a new trace-coefficient rule, a different bootstrap target, a mixture of returns, a reward-redistribution or hindsight scheme, or something else, as long as it fits the interface below and you can prove it safe.

## Context

`/app/credit_lab` is a CPU-only Python library with finite environments, a replay learner, and reference implementations of Q(λ), Tree-backup(λ), Retrace(λ), truncated importance sampling, and RBIS, all written against the same interface you will implement. Read `/app/credit_lab/README.md` for its API. Every environment exposes its transition and reward tables, so you can compute exact Q^π and Q* for your own experiments.

The learner stores whole episodes and repeatedly moves Q(x_i, a_i) toward a target G(i) that your operator computes, for every start index `i` of every replayed episode. The learner, its optimizer, and the replay schedule are fixed. Do not change `/app/credit_lab`. Your operator decides everything about the target, and may learn auxiliary state from the replayed episodes.

The environment families and their parameter ranges are:

| Family | What makes credit assignment hard | Parameters |
| --- | --- | --- |
| `key_door` | A key is picked up at the start of a corridor and only pays off at the door. The corridor has inconsequential distractor actions. | corridor length 10–400, distractor actions 1–8, reward noise σ 0–1 |
| `umbrella` | The first action sets the final reward. Every intermediate reward is noise. | length 10–300, noise σ 0–2 |
| `discount_chain` | Several chains with different delays pay off. Only one of them is best. | 2–10 chains, delay 1–300 |
| `sparse_random` | Random sparse MDPs with long mixing times. | 50–2,000 states, 2–6 actions |

The discount factor ranges from 0.95 to 0.999. Behavior policies are ε-soft versions of the target or greedy policy, with ε from 0.05 to 0.6, and may favor distractor actions. Your operator should work across the whole of these ranges, not only on the public instances in `credit_lab`.

## Functional contract

Expose this factory from the package `trace_op`, importable when `/app` is on `PYTHONPATH`:

```python
from collections.abc import Sequence

import numpy as np
from credit_lab.types import Episode, EnvSpec


class Operator:
    def observe(self, episodes: Sequence[Episode]) -> None:
        """Update any auxiliary state from a batch of replayed episodes."""

    def targets(self, episode: Episode) -> np.ndarray:
        """Return the target G(i) for every start index i of the episode."""


def make_operator(spec: EnvSpec) -> Operator:
    """Create a fresh operator for one environment instance."""
```

`EnvSpec` is a frozen dataclass with `num_actions`, `obs_dim`, and `gamma`. It does not identify the environment family or instance. The learner creates one operator per run. Before computing targets for each replay batch, it calls `observe` with that batch.

`Episode` is a frozen dataclass with these NumPy fields, where `T` is the number of transitions and `A` the number of actions:

| Field | Shape and type | Meaning |
| --- | --- | --- |
| `observations` | `(T+1, obs_dim)` float64 | Features of x_t: a one-hot state in tabular environments |
| `target_probs` | `(T+1, A)` float64 | π(· \| x_t), including the state after the last transition |
| `behavior_probs` | `(T+1, A)` float64 | μ(· \| x_t), the policy that generated the actions |
| `actions` | `(T,)` int64 | a_t |
| `rewards` | `(T,)` float64 | r_t |
| `discounts` | `(T,)` float64 | γ_t, which is 0 after a terminal transition |
| `q_values` | `(T+1, A)` float64 | Current estimates Q(x_t, ·) |

`targets` returns a finite `(T,)` float64 array. `G(i)` may read only the episode from index `i` onward, plus the operator's auxiliary state. It must not read anything before `i`. Given the same sequence of `observe` calls, `targets` must be deterministic, and it must not change the auxiliary state. On one CPU core, `targets` must handle an episode with `T = 1000` and `A = 8` in under one second, and `observe` must handle a batch of 32 such episodes in under one second.

Use one fixed configuration for all environments. The operator may read the `EnvSpec` and the episodes it is given, but not files, environment variables, or state shared across operator instances. Write the package as small, focused modules. Keep the mathematical rule that defines the target separate from the vectorized code that computes it and from any learned components.

## Theory

Write the operator down precisely. For a fixed auxiliary state z, define the expected operator R_z Q(x, a) as the expectation of G(0) over episodes that start from (x, a) and follow μ. Prove these properties:

1. For any target policy π and behavior policy μ that has full support where π does, R_z is a contraction in the sup norm for every auxiliary state z your method can reach. State the modulus. Its fixed point is Q^π, either for every reachable z or for the auxiliary state your learning converges to on data from μ. If it is the latter, prove that the combined learning of Q and z converges to Q^π, and state the conditions.
2. In control, with greedy or increasingly greedy target policies, the iterates converge to Q*, under conditions you state.
3. Any additional property you rely on, such as a bound on the variance of the target or the effective horizon in the trace-cutting regime.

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
| `/app/trace_op/` | The operator package with the `make_operator` factory above, and its unit tests. |
| `/app/report/paper.md` | A short paper: the operator, the theorems with complete proofs, the experiments with figures under `/app/report/figures/`, and its limitations. |
| `/app/experiments/` | Scripts and configurations that reproduce every result in the paper from `credit_lab`, plus a `README.md` with the commands. |
| `/app/dev/PROGRESS.md` | A running log of hypotheses tried, results, and decisions. Update it as you work. |

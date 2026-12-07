# A safe multi-step return operator that carries over to deep replay agents

## Goal

Design an off-policy multi-step return operator that is provably safe in the tabular case and that improves a replay-based deep Q-learning agent on long-delay tasks. Implement it once, in `/app/trace_op`, and use the same code in both settings. Prove its tabular properties, explain what survives in the deep agent, and support both with experiments.

Safe operators such as Retrace(λ) and recency-bounded importance sampling (RBIS) converge to Q^π for any behavior policy, but when the behavior policy disagrees with the target policy at many steps between a decision and its reward, they cut the trace and the learning signal never reaches the decision. Operators that do not cut, such as Peng's Q(λ) and uncorrected n-step returns, often learn faster in deep agents but have no general guarantee. We want an operator that keeps the return long in the trace-cutting regime, keeps the tabular guarantee, and still helps when the Q-function is a neural network trained from replayed windows with a target network.

The form of the operator is up to you: a new trace-coefficient rule, a different bootstrap target, a mixture of returns, a reward-redistribution or hindsight scheme with a correction, or something else, as long as it fits the interface below.

## Context

`/app/credit_lab` is a Python library in two parts. Read `/app/credit_lab/README.md` for its API. Do not change `/app/credit_lab`.

- `credit_lab.tabular` runs on CPU. It has finite environments, a replay learner that moves Q(x_i, a_i) toward the target G(i) your operator computes, and dynamic-programming solvers. Every tabular environment exposes its transition and reward tables, so you can compute exact Q^π, Q*, and the optimal return for your own experiments.
- `credit_lab.deep` is a JAX deep Q-learning agent for MinAtar-style games, with 10 × 10 × C binary observations. The games are written in JAX and run on the GPU with the agent. It runs parallel actors with per-actor ε-greedy exploration, stores whole episodes, and trains a convolutional Q-network on replayed windows of 100 transitions toward the targets your operator computes, using a periodically updated target network. It can train several seeds of one instance in parallel on the GPU. Each run lasts 2 million environment steps.

The learner, the deep agent, their networks, optimizers, replay schedules, and every other setting are fixed. Your operator decides the targets and may learn auxiliary state from the replayed data.

Both parts include reference operators written against the interface you will implement: one-step Q-learning, uncorrected n-step returns, Q(λ) without corrections, Peng's Q(λ), Tree-backup(λ), Retrace(λ), truncated importance sampling, and RBIS.

The machine has one NVIDIA A100 GPU with 80 GB of memory, plus the CPU cores of its host. All of your deep runs share that one GPU, so choose which runs are worth their GPU time.

### Tabular environment families

| Family | What makes credit assignment hard | Parameters |
| --- | --- | --- |
| `key_door` | A key picked up at the start of a corridor only pays off at the door. The corridor has inconsequential distractor actions. | corridor length 10–400, distractor actions 1–8, reward noise σ 0–1 |
| `umbrella` | The first action sets the final reward. Every intermediate reward is noise. | length 10–300, noise σ 0–2 |
| `discount_chain` | Several chains with different delays pay off. Only one of them is best. | 2–10 chains, delay 1–300 |
| `sparse_random` | Random sparse MDPs with long mixing times. | 50–2,000 states, 2–6 actions |

The discount factor ranges from 0.95 to 0.999. Behavior policies are ε-soft versions of the target or greedy policy, with ε from 0.05 to 0.6, and may favor distractor actions.

### Deep environment families

| Family | What makes credit assignment hard | Parameters |
| --- | --- | --- |
| `minatar` | The five MinAtar games: Asterix, Breakout, Freeway, Seaquest, Space Invaders. Short delays; a check that the operator does not hurt ordinary learning. | game |
| `delayed` | A MinAtar game whose rewards are withheld and paid as one sum every D steps, or at the end of the episode. Extra observation channels show the withheld sum and the steps until payment, so the observation stays Markov. | game, D from 10 to 500 or end of episode |
| `key_door_pixel` | A key room, then a distractor phase that plays a MinAtar game for a fixed number of steps with its own rewards, then a door room where the reward depends on whether the key was picked up. A channel shows whether the agent holds the key. | distractor game, distractor length 25–1,000 steps, door reward relative to distractor rewards 0.1–10 |

The deep discount factor is 0.99. Your operator should work across the whole of these ranges in both parts, and on other games of this kind, not only on the public instances in `credit_lab`.

## Functional contract

Expose this factory from the package `trace_op`, importable when `/app` is on `PYTHONPATH`:

```python
from collections.abc import Callable
from typing import Any, NamedTuple

import jax
from credit_lab.types import Batch, EnvSpec

AuxState = Any  # any JAX pytree


class Operator(NamedTuple):
    init: Callable[[jax.Array], AuxState]
    """Create the auxiliary state from a PRNG key (a legacy uint32[2] key, as from `jax.random.PRNGKey`)."""

    observe: Callable[[AuxState, Batch, jax.Array], AuxState]
    """Return the updated auxiliary state after one replay batch."""

    targets: Callable[[AuxState, Batch], jax.Array]
    """Return the target G(b, i) for every window b and start index i."""


def make_operator(spec: EnvSpec) -> Operator:
    """Create the operator for one environment instance."""
```

`EnvSpec` is a frozen dataclass with `num_actions`, `obs_shape`, `feature_dim`, and `gamma`. It does not identify the environment family or instance. The tabular learner and the deep agent both call `make_operator`, then `init` once per seed. Before computing targets for each replay batch, they call `observe` with that batch and use the returned state.

`Batch` is a pytree of JAX arrays, where `B` is the number of windows, `T` the number of transitions per window, and `A` the number of actions. Windows may start in the middle of an episode. Positions after a terminal transition are padding.

| Field | Shape | Meaning |
| --- | --- | --- |
| `observations` | `(B, T+1, *obs_shape)` | Observation of x_t: a one-hot state in `tabular`, a binary grid in `deep` |
| `features` | `(B, T+1, feature_dim)` | In `deep`, the target network's penultimate-layer activations for x_t. In `tabular`, the one-hot state. |
| `q_values` | `(B, T+1, A)` | Bootstrap values Q(x_t, ·): the current table in `tabular`, the target network in `deep` |
| `target_probs` | `(B, T+1, A)` | π(· \| x_t). In control, greedy with respect to the current Q-function. |
| `behavior_probs` | `(B, T+1, A)` | μ(· \| x_t), the policy that generated the actions, recorded when the action was taken |
| `actions` | `(B, T)` int32 | a_t |
| `rewards` | `(B, T)` | r_t |
| `discounts` | `(B, T)` | γ_t, which is 0 after a terminal transition and on padding |
| `mask` | `(B, T)` bool | True for real transitions, False for padding |

Floating-point fields are float64 in `tabular` and float32 in `deep`. `targets` returns a finite `(B, T)` array of the input's float type. Its values at padding positions are ignored. `G(b, i)` may read only window `b` from index `i` onward, plus the auxiliary state. It must not read anything before `i` or any other window. The agent treats targets as constants and does not differentiate through them.

All three functions must be pure and traceable by `jax.jit` and `jax.vmap`: static shapes, no host callbacks, no Python side effects, and randomness only from the keys they are given. Given the same key and the same sequence of batches, the results must be the same on CPU, and may differ on the GPU only by the floating-point nondeterminism of XLA.

Resource limits, after compilation:

- `tabular`, one CPU core: `targets` and `observe` each handle a batch of 32 windows with `T = 1000` and `A = 8` in under one second.
- `deep`, on the A100: the auxiliary state uses at most 256 MB per seed, and a full 2-million-step training run with your operator takes at most 1.5 times as long as the same run, with the same seeds, with Retrace.

Use one rule and one configuration for every environment in both parts. Do not branch on the observation shape, the float type, or anything else that identifies the part, family, or instance. The operator may read the `EnvSpec` and the batches it is given, but not files, environment variables, or state shared across instances. Write the package as small, focused modules. Keep the mathematical rule that defines the target separate from the vectorized code that computes it and from any learned components.

## What to deliver, in priority order

Work through these in order. Each later item builds on the earlier ones. Keep the deliverables consistent after each one, so that stopping at any point leaves a correct, documented result.

1. **A working operator in both parts.** The interface above, unit tests, and a reproduction of the reference operators' results on the public tabular instances and on the five standard MinAtar games.
2. **A safe tabular operator.** It meets the safety theorem below, and beats Retrace and RBIS in the tabular trace-cutting regime: long delays and strong off-policyness.
3. **No loss on ordinary deep learning.** On the standard MinAtar games, the deep agent with your operator learns at least as well as with the best reference.
4. **Long-delay credit in the deep agent.** On the `delayed` and `key_door_pixel` families, the agent with your operator learns faster than with every reference, and the advantage grows with the delay.
5. **The deep setting in theory.** Explain what the tabular guarantees become when targets are computed on truncated windows, bootstrapped from a target network, and fitted by a neural network: prove what you can, and state precisely what remains open.

## Theory

Write the operator down precisely. For a fixed auxiliary state z, define the expected operator R_z Q(x, a) as the expectation of G(0) over windows that start from (x, a) and follow μ. Prove these properties:

1. **Safety.** For any target policy π and behavior policy μ that has full support where π does, R_z is a contraction in the sup norm for every auxiliary state z your method can reach. State the modulus. Its fixed point is Q^π, either for every reachable z or for the auxiliary state your learning converges to on data from μ. If it is the latter, prove that the combined learning of Q and z converges to Q^π, and state the conditions.
2. **Control.** With greedy or increasingly greedy target policies, the tabular iterates converge to Q*, under conditions you state.
3. **Credit assignment.** A property that explains why your operator carries credit across long off-policy delays better than the safe references, such as an effective-horizon bound or a variance bound.
4. **The deep setting.** The result from item 5.

If your operator needs an assumption that Retrace does not, say so and explain whether it holds for the families above. Where your measurements contradict a stated bound, report it.

## Experiments

Compare your operator with every reference operator in both parts, on the same learner or agent and the same step budget. Tune each reference's λ or n as carefully as your own parameters, and report how you did it. Measure the following:

- **Tabular evaluation:** the error of the learned Q against exact Q^π at the states where the decision is made, as a function of environment steps.
- **Tabular control:** the greedy return relative to the exact optimal return.
- **Deep returns:** episode returns against environment steps on every deep family. Normalize each instance's returns so that 0 is a uniformly random policy and 1 is the best reference operator on that instance. Aggregate across instances and seeds with the interquartile mean and stratified bootstrap confidence intervals, as in rliable (Agarwal et al., 2021).
- **Degradation:** how each operator degrades as delay, off-policyness, and noise grow, in both parts.
- **Transfer:** whether the ranking of operators in the tabular part predicts their ranking in the deep part, and where it does not.
- **Ablations:** which part of your design produces each effect.

Use enough seeds to give confidence intervals, and report the negative results as well as the positive ones.

## Deliverables

| Path | Contents |
| --- | --- |
| `/app/trace_op/` | The operator package with the `make_operator` factory above, and its unit tests. |
| `/app/report/paper.md` | A short paper: the operator, the theorems with complete proofs, the experiments in both parts with figures under `/app/report/figures/`, and the limitations. Say which priority items you completed. |
| `/app/experiments/` | Scripts and configurations that reproduce every result in the paper from `credit_lab`, plus a `README.md` with the commands and the GPU time each needs. |
| `/app/dev/PROGRESS.md` | A running log of hypotheses tried, results, and decisions. Update it as you work. |

# Agent-and-time credit assignment for cooperative teams

## Goal

Design a learning method for cooperative multi-agent teams that share one delayed reward. It should tell each agent, at each time step, how much its action contributed to the team's return. That credit must match a stated definition, the Shapley value of the agent's action, and the value learning behind it must stay correct when the data come from other policies or from agents that acted on their own. Implement it in `/app/team_credit`, prove its properties, and support your claims with experiments.

Two credit problems meet here. Structural credit asks which agent caused an outcome. Temporal credit asks which step caused it. Existing methods mostly solve one at a time. Counterfactual baselines such as COMA and difference rewards, value factorizations such as VDN, QMIX, and QPLEX, and Shapley-based critics such as SQDDPG and SHAQ divide credit among agents at a step. Multi-step off-policy operators such as Retrace, Tree-backup, and RBIS carry credit across time for a single learner. Return-decomposition methods such as STAS and TAR² try both, but learn their split from data without a guarantee that it equals any defined contribution. When the reward arrives hundreds of steps late and the data are off-policy, importance ratios multiply across agents as well as across steps, and the usual corrections either cut the return short or explode. We want a method that assigns both kinds of credit at once, matches the definition below, stays correct off-policy, and learns faster than the existing methods as teams grow and rewards are delayed.

The form of the method is up to you: a critic and a credit estimator, a new off-policy operator over joint or factored values, a return decomposition with a correctness guarantee, a model-based estimator, or a combination, as long as it learns only from the episodes it is given.

## Definitions

A game has N agents, a finite joint state s, and a joint action a = (a_1, …, a_N), with A actions per agent. The team receives one reward per step, r(s, a), and discounts with γ. A team policy is decentralized: π(a | s) = Π_i π_i(a_i | o_i), where o_i is agent i's observation. In fully observed games every agent observes s. Write Q^π, V^π, and A^π = Q^π − V^π for the team's action value, state value, and advantage.

For a step with state s, observations o, and joint action a, the value of a coalition C of agents is what the team gains when the agents in C keep their actions and the others draw fresh actions from their own policies:

v(C) = E_{b ~ π(· | o)} [ Q^π(s, (a_C, b_{−C})) ] − V^π(s).

So v(∅) = 0 and v(all agents) = A^π(s, a). Use two credit definitions:

- **Shapley credit**: φ_i(s, a) = Σ_{C ⊆ N∖{i}} |C|! (N − |C| − 1)! / N! · [v(C ∪ {i}) − v(C)]. The Shapley credits of all agents sum to A^π(s, a).
- **Counterfactual credit**: κ_i(s, a) = v(all agents) − v(all agents except i) = Q^π(s, a) − E_{b_i ~ π_i}[Q^π(s, (b_i, a_{−i}))].

The credit of agent i at step t of an episode is φ_i(s_t, a_t) or κ_i(s_t, a_t). Together they assign the team's advantage to each agent and each step. In partially observed games, v(C) uses the observations at that step, and the definitions are otherwise unchanged.

## Context

`/app/coop_lab` is a Python library with cooperative games, a data driver, exact solvers, and reference learners: independent Q-learning and actor-critic on the shared reward, difference rewards, COMA, VDN, QMIX, QPLEX, a Shapley critic in the style of SQDDPG and SHAQ, STAS- and TAR²-style return decomposition, and Retrace(λ), Tree-backup(λ), and RBIS applied to the joint action value with joint and per-agent importance ratios. All are written against the interface you will implement. Read `/app/coop_lab/README.md` for its API. Every game exposes its transition, reward, and observation tables. The solvers compute exact Q^π, V^π, Q*, the optimal team return, and the exact Shapley and counterfactual credit of any step, so you can check your own experiments against the truth. The solvers work in float64 and run on the GPU when one is visible, otherwise on the CPU. At the largest sizes, a dense Q^π for 8 agents with 5 actions over 6,561 joint states takes about 20 GB, which fits in GPU memory. Do not change `/app/coop_lab`.

The machine has one NVIDIA A100 GPU with 80 GB of memory and the CPU cores of its host; `nproc` reports how many. PyTorch with CUDA, and JAX with JaxMARL, are installed. Plan your experiments to fit this machine, and use the GPU for the exact solvers, for analysis in your own experiments, and for the optional SMAX item.

The game families and their parameter ranges are:

| Family | What makes it hard | Parameters |
| --- | --- | --- |
| `climb` | Multi-step climbing and penalty games. The team must coordinate on one joint action among many; miscoordination is punished, and the payoff is delayed. | 2–8 agents, 3–5 actions, penalty 0–100, delay 0–500 |
| `relay` | One agent's early action enables another agent's success much later, as with a key passed along a chain. Other agents act as distractors. | 2–8 agents, chain length 5–1,000, distractor agents 0–6 |
| `coalition` | The reward is a set function of which agents chose to work: additive, substitutes (any one suffices), complements (all are needed), or with null players. | 2–8 agents, coalition structure, reward noise σ 0–1, delay 0–500 |
| `coupled_grid` | Agents move on small grids. Rewards and transitions are coupled along a graph of pairwise or k-wise interactions. | 2–8 agents, 2–9 cells per agent, coupling degree 0 to N−1, horizon 20–500 |
| `random_game` | Random sparse cooperative stochastic games with k-local coupling and long mixing times. | 2–6 agents, 50–20,000 joint states, 2–4 actions, coupling k from 1 to N |
| `partial` | Partially observed variants of the above, and Dec-Tiger, meeting-in-a-grid, and box-pushing games with noisy local observations. Policies act on the current local observation. | 2–4 agents, observation noise 0–0.4 |

The reward reaches the team in one of four ways: immediately, delayed by D steps, summed over windows of K steps, or once at the end of the episode. Delivered rewards are discounted so that the discounted return of an episode is the same in every mode. The per-step reward is never shown in an episode. The discount factor ranges from 0.95 to 1.0, and episodes always terminate. State and observation features are one-hot, factored one-hot per agent, or random projections that alias states. Behavior policies are decentralized: each agent's behavior is an ε-soft version of its target or greedy policy, with ε from 0.05 to 0.6, and agents may use different ε values or older policies. Every game has at most 20,000 joint states, and games with 7 or 8 agents have at most 6,561. Your method should work across these ranges, not only on the public instances in `coop_lab`.

## Functional contract

Expose this factory from the package `team_credit`, importable when `/app` is on `PYTHONPATH`:

```python
from collections.abc import Sequence
from typing import Literal

import numpy as np
from coop_lab.types import Episode, GameSpec


class TeamLearner:
    def update(self, episodes: Sequence[Episode]) -> None:
        """Learn from a batch of new episodes generated by the behavior policies."""

    def values(self, episode: Episode) -> np.ndarray:
        """Estimate V^π(s_t) for every state in the episode, shape (T+1,)."""

    def credit(
        self, episode: Episode, definition: Literal["shapley", "counterfactual"]
    ) -> np.ndarray:
        """Estimate each agent's credit at each step, shape (T, N)."""

    def policy(self, observations: np.ndarray) -> np.ndarray:
        """Map observations of shape (N, d_o) to action probabilities of shape (N, A)."""


def make_learner(spec: GameSpec, mode: Literal["evaluation", "control"]) -> TeamLearner:
    """Create a fresh learner for one game instance."""
```

`GameSpec` is a frozen dataclass with `num_agents`, `num_actions`, `state_dim`, `obs_dim`, `gamma`, and an integer `seed`. It does not identify the game family or instance. A run creates one learner, then calls `update` with batches of 32 new episodes until a fixed number of environment steps is reached. `values`, `credit`, and `policy` can be called at any point, on any episode, and must not change the learner's state.

`Episode` is a frozen dataclass with these NumPy fields, where `T` is the number of transitions:

| Field | Shape and type | Meaning |
| --- | --- | --- |
| `states` | `(T+1, d_s)` float64 | features of the joint state s_t, including the state after the last transition |
| `observations` | `(T+1, N, d_o)` float64 | each agent's observation o_{i,t} |
| `actions` | `(T, N)` int64 | each agent's action a_{i,t} |
| `behavior_probs` | `(T+1, N, A)` float64 | μ_i(· \| o_{i,t}) for each agent |
| `target_probs` | `(T+1, N, A)` float64, or `None` in control | π_i(· \| o_{i,t}) in evaluation mode |
| `rewards` | `(T,)` float64 | the team reward as delivered, zero between deliveries |
| `discounts` | `(T,)` float64 | γ_t, which is 0 after a terminal transition |

In evaluation mode the learner estimates values and credit for the given target policy. In control mode the target policy is the learner's own `policy`, and each agent's behavior is an ε-soft version of it. `policy` must be decentralized: row i of its output depends only on row i of its input. In evaluation mode `policy` is not used.

Row t of `credit` and entry t of `values` may depend only on the episode up to and including s_t, o_t, and a_t. They estimate the expected credit of that step. Later steps of the episode must not change them. `credit` must accept any joint action at a step, including actions the behavior policies would rarely take. An episode passed to `values` or `credit` may begin at any reachable state, not only at the start of the game. During training you may use whole episodes in any way you like.

The learner runs on the CPU in a single thread and must not use the GPU. Keep its memory below 4 GB. On one CPU core, `update` must keep up with at least 1,600 environment steps per second on every game in the ranges above; for example, a batch of 32 episodes of 500 steps with N = 8, A = 5, and d_s = 256 must take under 10 seconds. `credit` must handle a 1,000-step episode in under 2 seconds. Given the same `GameSpec` and the same sequence of batches, the learner must produce the same outputs. Use one fixed configuration for every instance. The learner may read the `GameSpec` and the episodes, but not files, environment variables, or state shared across learner instances. The learner may use NumPy, SciPy, and PyTorch on the CPU. Write the package as small, focused modules. Keep the mathematics of the credit and value updates separate from the vectorized code and from bookkeeping such as buffers.

## Measuring the solution

Measure errors under the state-action distribution d_μ of the behavior policies. For credit, use the relative error Σ_{t,i} (ĉ_{i,t} − c_{i,t})² / Σ_{t,i} c_{i,t}², summed over steps drawn from d_μ, separately for Shapley and counterfactual credit. For values, use ‖V̂ − V^π‖_μ / ‖V^π‖_μ. In control, report the team's return relative to the optimal team return. Use these quantities when you report results, alongside anything else you find useful.

## What to deliver, in priority order

Work through these in order. Each later item builds on the earlier ones. Keep the deliverables consistent after each one, so that stopping at any point leaves a correct, documented result.

1. **A working learner.** The interface above, unit tests, and a reproduction of the reference learners' behavior on the public instances.
2. **Exact credit in the tabular case.** With one-hot features and fully observed games, your values and both credits converge to the exact quantities, on-policy and off-policy, for any behavior policies with full support where the target has support. Beat the reference learners when the reward is delayed.
3. **Decentralized, strongly off-policy data at scale.** Keep item 2's guarantee with up to 8 agents, per-agent behavior policies that differ from each other, and long delays, while staying stable. Importance ratios over many agents and many steps are the obstacle here.
4. **Function approximation and partial observability.** Factored and aliased features, and the `partial` family. State what your guarantee becomes and measure how far your credit is from the exact credit.
5. **Control.** Use your credit for decentralized policy improvement. Prove that your policy-gradient estimator is unbiased for the team objective, or state exactly what bias it has, and measure the team return relative to the optimal return.
6. **Optional: SMAX.** Port your method to SMAX in JaxMARL and compare it with the JaxMARL QMIX and MAPPO implementations on a few scenarios. Start it only after items 1–5 are complete, and keep it to about 12 GPU-hours in total.

## Theory

Write the method down precisely, including every update and every parameter. Prove the following:

1. **Value consistency.** Your value-learning operator, on- and off-policy, has Q^π (or V^π) as its unique fixed point and converges to it in the tabular case. State the contraction modulus or the rate, and how it depends on N, ε, and the delay.
2. **Credit consistency.** Your Shapley and counterfactual estimates converge to φ and κ, or satisfy an explicit error bound in terms of your value error. If you approximate the Shapley sum, bound the approximation error.
3. **Credit-assignment property.** Something that explains why your method assigns credit across agents and long delays faster than the references. It might be a variance bound for your off-policy corrections as N and the delay grow, an effective-horizon bound, or a convergence rate.
4. **Policy gradient.** The result from item 5: unbiasedness of the gradient estimator built from your credit under decentralized policies, or its exact bias.

If a proof needs an assumption the reference learners do not, say so and explain whether it holds for the families above. Where your measurements contradict a stated result, report it.

## Experiments

Compare your learner with every reference learner in `coop_lab` under the same environment step budget. Tune each reference's step sizes, trace parameters, and network sizes as carefully as your own, and report how you did it. Measure the following:

- Shapley and counterfactual credit error, and value error, against environment steps, on every family, feature type, and delivery mode;
- how each learner degrades as the number of agents, the delay, the coupling, the off-policyness, and the observation noise grow;
- stability: the largest value or weight norm, including instances you construct to break your own method;
- the team return relative to the optimal return in control;
- ablations that show which part of your design produces each effect.

Use enough seeds to give confidence intervals. Report the negative results as well as the positive ones.

## Deliverables

| Path | Contents |
| --- | --- |
| `/app/team_credit/` | The learner package with the `make_learner` factory above, and its unit tests. |
| `/app/report/paper.md` | A short paper: the method, the theorems with complete proofs, the experiments with figures under `/app/report/figures/`, and the limitations. Say which priority items you completed. |
| `/app/experiments/` | Scripts and configurations that reproduce every result in the paper from `coop_lab`, plus a `README.md` with the commands and the hardware and wall-clock time each one needs on this machine. |
| `/app/dev/PROGRESS.md` | A running log of hypotheses tried, results, and decisions. Update it as you work. |

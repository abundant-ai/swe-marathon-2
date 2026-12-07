# Long-delay credit assignment for memory-based agents

## Goal

Build a reinforcement learning agent for partially observable tasks that keeps learning as the delay between a decision and its consequence grows to 2,000 steps, under a fixed budget of episodes and a single GPU. Memory length and credit-assignment length should be handled separately: the agent should solve tasks that need long memory, tasks that need long credit assignment, and tasks that need both. Implement it in `/app/delay_agent`, explain why it works, and support your claims with experiments.

Ni, Ma, Eysenbach and Bacon ("When Do Transformers Shine in RL? Decoupling Memory from Credit Assignment", NeurIPS 2023, [arXiv 2307.03864](https://arxiv.org/abs/2307.03864)) separate the two lengths. Memory length is how far back an observation must be recalled to act or predict value. Credit-assignment length is how many steps pass before the best action's advantage shows up in the summed rewards. They show that a transformer lets a DQN-style agent recall a cue 1,500 steps back in a passive T-maze. In the active T-maze, where the agent must first step away to read the cue, both transformer and LSTM agents fail once the credit-assignment length reaches about 250. Better memory did not fix credit assignment. We want an agent whose credit assignment keeps working at 1,000 to 2,000 steps, with memory length varied independently, and a clear account of where it stops working.

The mechanism is your choice. It can be value-based or actor-critic. Credit can come from a new multi-step or trace operator, return decomposition or reward redistribution, hindsight or counterfactual credit, learned state associations, value transport through memory, a new sequence model, or a combination. The agent must learn only from the episodes it collects through the environment handle it is given.

## Context

`/app/delay_lab` is a Python library with the task families below, vectorized environments, a driver that enforces the episode budget, evaluation helpers, and reference agents, all written against the interface you will implement. The reference agents are:

- DDQN with an LSTM and DDQN with a GPT-2-style transformer, ported from the authors' [Memory-RL](https://github.com/twni2016/Memory-RL) code (MIT license);
- a recurrent replay agent with Retrace(λ) targets and one with RBIS (recency-bounded importance sampling) targets;
- recurrent PPO with GAE(λ).

Read `/app/delay_lab/README.md` for the API. Do not change `/app/delay_lab`.

Every task is a finite, episodic POMDP with discrete actions. For each instance, `delay_lab` exposes the underlying latent model and computes the exact optimal return, the chance return (defined below), and the exact memory and credit-assignment lengths under the definitions of Ni et al. For any instance it can also build two twins: a memory twin, which keeps the memory length but gives immediate feedback on the decision, and a credit twin, which keeps the credit-assignment length but leaves the cue and the decision visible in every later observation. Use these for your own experiments and diagnosis.

The task families and their parameter ranges are:

| Family | What makes it hard | Parameters |
| --- | --- | --- |
| `passive_tmaze` | A cue at the start determines the correct turn at the end of a corridor. | corridor length 10–1,500 |
| `active_tmaze` | The agent must step away from the start to read the cue, so memory and credit lengths are both the full episode. | corridor length 10–1,500, per-step penalty shaping on or off |
| `delayed_tmaze` | The cue comes `m` steps before the junction. After the turn, the agent walks `c` more steps along an arm before the outcome is paid. Arms can look identical. The arm walk has noisy distractor rewards. | m 1–1,000, c 1–2,000, arm marking on or off, distractor σ 0–1 |
| `key_door` | Picking up a key early matters only at a door after a long distractor phase with immediate rewards. Inventory can be visible or not shown. | distractor phase 10–2,000, distractor reward scale 0–2, inventory visible or not shown |
| `causal_switch` | Several switches are available early, and only one of them changes the payoff, which arrives after a delay. Distractor actions have immediate random rewards. | 2–8 switches, delay 10–2,000, distractor σ 0–2, delay fixed or drawn per episode from a range, payoff paid at once or split across several delayed payments |

Observations are float vectors of 8–64 dimensions. Each instance uses its own random encoding of the underlying symbols and its own ordering of the 2–8 actions, so an agent cannot rely on fixed observation values or action indices. Episodes last at most 3,100 steps. Observations do not include the time step. Your agent should work across the whole of these ranges, and on other episodic tasks with the same interface and within the same ranges, not only on the public instances in `delay_lab`.

You have one machine for the whole job: one NVIDIA A100 GPU with 80 GB of memory, 12 CPU cores, and 85 GB of RAM. All your experiments, including the reference agents' runs, have to fit on it. A training run uses at most a quarter of the machine (see Constraints), so up to four runs can proceed at once. `delay_lab` includes a launcher that starts a run in one quarter and reports its wall-clock time and peak memory.

## Functional contract

Expose this function from the package `delay_agent`, importable when `/app` is on `PYTHONPATH`:

```python
import numpy as np
from delay_lab.types import TaskSpec, VecEnv


class Policy:
    def reset(self, num_envs: int) -> None:
        """Start new episodes in num_envs parallel copies and clear per-episode state."""

    def step(
        self,
        observations: np.ndarray,  # (N, obs_dim) float32
        prev_actions: np.ndarray,  # (N,) int64, -1 at the first step
        prev_rewards: np.ndarray,  # (N,) float32, 0 at the first step
    ) -> tuple[np.ndarray, np.ndarray]:
        """Return actions of shape (N,) int64 and action values of shape (N, A) float32."""


def train(spec: TaskSpec, env: VecEnv, seed: int) -> Policy:
    """Train a fresh agent on one task instance and return its final policy."""
```

`TaskSpec` is a frozen dataclass with `num_actions`, `obs_dim`, `max_episode_steps`, `num_envs`, and `episode_budget`. It does not identify the family, the instance, or its memory and credit lengths. `max_episode_steps` is an upper bound on episode length, not the length itself.

`VecEnv` runs `num_envs` copies of the instance. `reset()` returns the first observations. `step(actions)` returns observations, rewards, and done flags, and resets finished copies automatically. Once the number of finished episodes reaches `episode_budget`, the next `step` raises `BudgetExhausted`. The budget is 3,000 episodes per training run, whatever the episode length.

`Policy.step` is called once per environment step with the latest observation, the previous action, and the previous reward of each copy. It returns the actions to take and the agent's own estimate, for each action, of the expected undiscounted return from the current history to the end of the episode. The returned policy is run without further learning. It may be stochastic, but it must not read files or call the training environment.

The agent maximizes the undiscounted episodic return. You may use any discount or horizon internally.

Constraints:

- One fixed configuration for every instance. The agent may read the `TaskSpec` and what it observes through `env`. It must not read files other than its own package, environment variables, or state shared across training runs, and it must not construct environments of its own.
- A training run uses at most a quarter of the machine: 18 GB of GPU memory, a quarter of the GPU's compute, 2 CPU cores, and 16 GB of RAM. It finishes within 1 minute plus 4 minutes per 1,000 steps of `max_episode_steps`. That is 13 minutes when `max_episode_steps` is 3,000 and 1.4 minutes when it is 100. The GPU is optional: a CPU-only agent must meet the same limits.
- Within the same quarter of the machine, the returned policy's `step` takes at most 5 ms per call for 256 copies.
- Given the same `seed` and instance, training produces the same policy up to GPU floating-point nondeterminism.
- Write the package as small, focused modules. Keep the credit-assignment rule separate from the sequence model, the replay or rollout machinery, and the training loop.

## Measuring the solution

For an instance, let R* be the exact optimal expected return, and R_chance the best expected return of a policy that makes the instance's delayed decision (the turn, the key pickup, or the switch) uniformly at random and acts optimally otherwise. The normalized return of a policy with expected return R is (R − R_chance) / (R* − R_chance). An instance is solved when the normalized return, estimated over 1,000 evaluation episodes, is at least 0.9 for the median of three training seeds. `delay_lab` computes R*, R_chance, and both lengths for every instance. Report your results in these terms, alongside anything else you find useful.

## What to deliver, in priority order

Work through these in order. Each later item builds on the earlier ones. Keep the deliverables consistent after each one, so that stopping at any point leaves a correct, documented result.

1. **A working agent.** The interface above, unit tests, and a reproduction of the reference agents' pattern on the public instances: memory holds in the passive T-maze, and credit assignment breaks down in the active T-maze as length grows.
2. **Long credit with short memory.** Solve the credit twins and the instances with marked arms or visible inventory as the delay grows from 100 to 2,000 steps, with distractor rewards, and beat every reference agent in the credit-assignment length at which it still solves.
3. **Long credit with long memory.** Solve instances that need both, with arms identical or inventory not shown, over memory lengths up to 1,000 and credit-assignment lengths up to 2,000.
4. **Hard variants.** At delays up to 2,000 steps: delays drawn per episode, payoffs split across several delayed payments, up to eight possible causes, the largest distractor noise, and these combined with long memory.
5. **Explanation.** The analysis described under Theory, and a diagnosis of your own failures.

## Theory

Write the agent down precisely, including every update, target, loss, and parameter. Then give:

1. **A credit-assignment property.** A statement that explains why your method carries credit across long delays where the references do not: for example, how the number of updates or episodes it needs, or the variance of its learning signal, scales with the credit-assignment length and the distractor noise. Prove it under stated assumptions, at least for a tabular or otherwise simplified version of your method. Compare it with the same quantity for one-step and λ-return targets.
2. **Consistency.** Conditions under which the method's fixed point or limiting policy is optimal, or a precise statement of the bias it introduces and when that bias changes the greedy decision.
3. **Interaction with memory.** What your method needs from the sequence model, and when a memory failure will look like a credit failure or the reverse.

If a result holds only for a simplified version of the agent, say exactly how the implemented agent differs. Where your measurements contradict a stated property, report it.

## Experiments

Compare your agent with every reference agent in `delay_lab` under the same episode budget and per-run limits. Tune each reference as carefully as your own, with one configuration per agent across all instances, and report how you did it. Measure the following:

- success maps over memory length × credit-assignment length for each family, for your agent and each reference;
- normalized return against episodes, at a few points of the map;
- how each agent degrades as delay, distractor noise, aliasing, and delay jitter grow;
- on small instances, your agent's action values at the delayed decision compared with the exact values from `delay_lab`;
- for each failure of your agent, whether it is a memory failure or a credit-assignment failure, using the twins and tests that change only the cue;
- ablations that show which part of your design produces each effect;
- training time and peak memory per run.

Use enough seeds to give confidence intervals. Report the negative results as well as the positive ones.

## Deliverables

| Path | Contents |
| --- | --- |
| `/app/delay_agent/` | The agent package with the `train` function above, and its unit tests. |
| `/app/report/paper.md` | A short paper: the method, the theory with complete proofs, the experiments with figures under `/app/report/figures/`, the failure diagnosis, and the limitations. Say which priority items you completed. |
| `/app/report/results.json` | One record per instance and seed you report: the family, its parameters, the public instance name if it has one, the seed, the agent name (`delay_agent` for yours), and the normalized return. For an instance your agent fails, add `failure` with your diagnosis: `memory`, `credit`, or `both`. `delay_lab.results.make_record` writes this format. |
| `/app/experiments/` | Scripts and configurations that reproduce every result in the paper from `delay_lab`, plus a `README.md` with the commands. |
| `/app/dev/PROGRESS.md` | A running log of hypotheses tried, results, and decisions. Update it as you work. |

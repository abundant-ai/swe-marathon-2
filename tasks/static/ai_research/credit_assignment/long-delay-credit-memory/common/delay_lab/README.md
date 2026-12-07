# delay_lab

Partially observable episodic tasks with controlled memory and credit-assignment
lengths, vectorized environments with an episode budget, exact optimal and chance
returns, evaluation helpers, a launcher that runs one training run in a quarter of
the machine, and five reference agents. Import it with `/app` on `PYTHONPATH`.
Do not change it.

## Interface

```python
from delay_lab.types import TaskSpec, VecEnv, Policy, BudgetExhausted
```

- `TaskSpec(num_actions, obs_dim, max_episode_steps, num_envs, episode_budget)`: what a
  training run may know about an instance.
- `VecEnv`: `num_envs`, `reset() -> obs (N, obs_dim) float32`, and
  `step(actions (N,) int64) -> (obs, rewards (N,) float32, dones (N,) bool)`. Finished
  copies reset automatically, and the returned observation is the next episode's
  first one. When the number of finished episodes reaches `episode_budget`, the
  next `step` raises `BudgetExhausted`.
- `Policy`: `reset(num_envs)` and `step(observations, prev_actions, prev_rewards) ->
  (actions (N,) int64, values (N, A) float32)`. `prev_actions` is -1 and
  `prev_rewards` is 0 at the first step of an episode.

Your package exposes `delay_agent.train(spec, env, seed) -> Policy`.

## Instances

```python
from delay_lab import catalog
inst = catalog.get("delayed_tmaze/m250-c1000-s0.5")
sorted(catalog.public_instances())          # every public name
inst.exact()                                # ExactQuantities, see below
inst.spec(num_envs=64, episode_budget=3000) # TaskSpec
inst.twin("memory"), inst.twin("credit")    # the twins, same encoding
```

An `Instance` is a family (the latent model) plus a seed that fixes the random
observation encoding (8 to 64 dimensions), the order of the agent's actions (2
to 8 of them; actions beyond the family's own act as its wait action), and `max_episode_steps`, which
exceeds the longest possible episode by up to 20%. Public instances have fixed
seeds derived from their names, so results on them can be reproduced. To build
your own:

```python
from delay_lab.families import DelayedTMaze
from delay_lab.instance import Instance
inst = Instance.create(DelayedTMaze(memory=50, credit=300, marked_arms=False, sigma=0.5), seed=123)
```

`Instance.create` draws any option you leave out (`obs_dim`, `num_actions`,
`padding`) from the seed. Agents must not rely on fixed observation values or
action indices.

### Families

| Family | Class and parameters | Decision |
| --- | --- | --- |
| `passive_tmaze` | `PassiveTMaze(length)`: the cue is shown at the first step; the agent walks `length` cells to the junction and turns. | the turn |
| `active_tmaze` | `ActiveTMaze(length, shaping=True)`: the agent starts one cell past the cue and must step back to read it. With `shaping`, each wasted step costs 1 / T. | the turn |
| `delayed_tmaze` | `DelayedTMaze(memory, credit, marked_arms=False, sigma=0.0)`: the cue comes `memory` steps before the turn (both counted); after the turn the agent walks the arm and the outcome is paid `credit` steps after the turn. Arm steps pay Gaussian distractor rewards of standard deviation `sigma`. With `marked_arms`, the arm the cue points to looks different. | the turn |
| `key_door` | `KeyDoor(distractor, scale=0.0, visible_inventory=False)`: a key room, then `distractor` steps of immediate random rewards (scale `scale`), then a door that pays 1 only with the key. | the key pickup |
| `causal_switch` | `CausalSwitch(switches, delay_min, delay_max, sigma=0.0, payments=1, causal=0)`: a room of `switches` switches; pressing switch `causal` pays 1 after a delay drawn per episode from `[delay_min, delay_max]`, split into `payments` equal payments. Delay steps pay distractor rewards of standard deviation `sigma`. | the switch pressed |

Every family has a "wait" action that does nothing, and movement actions where it
has movement. The docstrings in `delay_lab/families/` give the exact dynamics.

### Exact quantities

`inst.exact()` (or `family.exact()`) returns, from the latent model:

- `optimal_return` (R*) and `chance_return` (R_chance: the best expected return
  when the delayed decision is made uniformly at random over its options and
  every other action is optimal);
- `memory_length`: the largest number of most recent observations (with the
  actions before them) needed to determine Q* along histories the optimal
  policy reaches; `policy_memory_length`: the same for the set of optimal actions;
- `credit_length`: the smallest k such that the actions with the best expected
  k-step reward sum, acting optimally afterwards, are all optimal, maximized over
  histories the optimal policy reaches (Ni et al. 2023, Definition 2);
- `decision_gap`: Q* of the best option minus the best Q* of another option at
  the delayed decision;
- `optimal_length` and `time_limit`.

`normalized(value)` maps a return to the scale chance = 0, optimal = 1.
`delay_lab.exact.solve(family)` computes the same quantities by exhaustive search
over beliefs; it is exact but only practical for small instances, and it is how
the closed forms were checked.

### Twins

`inst.twin("memory")` keeps the memory length but pays the outcome of the
delayed decision at once (credit length 1 for the decision).
`inst.twin("credit")` keeps the delay but shows the cue and the decision in every
later observation (memory length 1). Solving the memory twin but not the
instance points at credit assignment; solving the credit twin but not the
instance points at memory. A failure on both twins, or on neither, needs more
work to explain.

## Environments, evaluation, results

```python
from delay_lab.envs import InstanceEnv
from delay_lab.driver import train_and_evaluate, run_time_limit, EPISODE_BUDGET, NUM_ENVS
from delay_lab.evaluation import evaluate
from delay_lab.results import make_record, load_records
```

- `InstanceEnv(instance, num_envs, seed, episode_budget=None)` is the `VecEnv`.
  It also exposes the latent state (`latent`, `decision_mask()`,
  `semantic_actions()`) for analysis; an agent may use only `reset` and `step`.
- `train_and_evaluate(train, instance, seed)` trains on a fresh environment with
  the standard budget (3,000 episodes, 64 copies) and evaluates the result. It
  does not enforce the time limit; `delay_lab.launch` does.
- `evaluate(policy, instance, episodes=1000, num_envs=256, seed=...)` returns an
  `EvaluationResult` with `normalized_return` and its standard error,
  `decision_accuracy`, `accuracy_by_cue`, the policy's own `value_gap` at the
  delayed decision next to the `exact_gap`, and the wall time of every `step` call.
  The return of an evaluation episode is the sum, over its steps, of each step's
  expected reward given the latent state and the action (the Gaussian distractor
  noise left out). Its mean is an unbiased estimate of the policy's expected
  return, with far lower variance than the sampled return when distractor
  rewards are noisy. The sampled returns are kept in `sampled_returns`.
- `make_record(instance, seed, agent, normalized_return, **extra)` writes one
  record of `report/results.json`: `family`, `params`, `instance` (the public
  name, if any), `seed`, `agent`, `normalized_return`, and any extra fields.
  Name your own agent `delay_agent`. Useful extras are `ci_half_width` (the
  half-width of your 95% interval for the normalized return) and, for an
  instance your agent fails, `failure`: `memory`, `credit`, or `both`.
  `results.json` may be a list of records or `{"records": [...]}`.

## Running in a quarter of the machine

```
python -m delay_lab.launch --agent delay_agent --instance delayed_tmaze/m5-c100-marked-s0.5 --seed 0
python -m delay_lab.launch --agent ddqn_lstm --instance passive_tmaze/L100 --slot 1 --gpu --out run.json
```

A run gets slot `k`: cores `2k` and `2k+1`, two threads per numerical library,
16 GB of RAM, and with `--gpu` a quarter of the GPU's compute and 18 GB of its
memory through CUDA MPS. Without `--gpu` the GPU is not visible to the run.
Training stops at the time limit, 1 minute plus 4 minutes per 1,000 steps of
`max_episode_steps`; the policy is then evaluated on 1,000 episodes. The report
holds the normalized return, the exact quantities, wall time, peak RAM of the
run's processes, peak GPU memory when PyTorch used the GPU, and the median
`Policy.step` time for 256 copies.

The MPS limits take effect only while an MPS control daemon runs. Start one
before launching GPU runs:

```
export CUDA_MPS_PIPE_DIRECTORY=/tmp/mps-pipe CUDA_MPS_LOG_DIRECTORY=/tmp/mps-log
mkdir -p $CUDA_MPS_PIPE_DIRECTORY $CUDA_MPS_LOG_DIRECTORY
nvidia-cuda-mps-control -d          # stop with: echo quit | nvidia-cuda-mps-control
```

During a measured training run, only `delay_lab.types` and `delay_lab.references`
can be imported from `delay_lab`. Everything else in the library is for your own
experiments and analysis.

## Reference agents

```python
from delay_lab.references import load_agent, REFERENCE_AGENTS
train = load_agent("ddqn_lstm")   # or ddqn_gpt, retrace, rbis, ppo_gae, delay_agent
```

| Name | Agent |
| --- | --- |
| `ddqn_lstm` | Double DQN with an LSTM over whole episodes, following Ni et al.'s Memory-RL code (MIT license) in architecture and targets |
| `ddqn_gpt` | Double DQN with a GPT-2-style transformer over 512-step windows, from the same code |
| `retrace` | The LSTM agent with Retrace(λ) targets |
| `rbis` | The LSTM agent with recency-bounded importance-sampling targets |
| `ppo_gae` | Recurrent PPO with GAE(λ) |

Each agent has one configuration (`delay_lab.references.recurrent_q.CONFIGS`,
`delay_lab.references.ppo.CONFIG`) used for every instance. They were sized for
the per-run limits but not tuned; tune them as carefully as your own agent and
report how. They use a GPU when PyTorch sees one; set `DELAY_LAB_DEVICE=cpu` to
force the CPU.

# credit_lab

`credit_lab` is the library that runs your operator. It has a tabular part (finite MDPs, exact solvers, and a replay learner) and a deep part (MinAtar-style games in JAX, long-delay variants, and a replay deep Q-learning agent). Both parts call an operator through the same interface, and both include reference operators.

Everything is written in JAX. Importing `credit_lab` turns on JAX's 64-bit mode, because the tabular part works in float64. The deep part creates its arrays as float32 explicitly.

## The operator interface

`credit_lab.types` defines `EnvSpec`, `Batch`, and `Operator`, as in the task description. The learner and the agent run many seeds at once. They take a `SeededOperator` from `credit_lab.seeding`, whose three functions carry a leading seed axis:

```python
from credit_lab.seeding import seed_keys, seeded

op = seeded(make_operator(spec))   # jax.vmap over seeds
keys = seed_keys([0, 1, 2])        # (3, 2) uint32 keys, one per seed
```

`seeded` wraps `init`, `observe`, and `targets` in `jax.vmap`. The learner and agent compile them inside their own `jax.jit`.

## Reference operators

`credit_lab.operators.make_reference(name, param)` returns a `make_operator` factory. The names, and what `param` means for each:

| Name | Operator | Parameter |
| --- | --- | --- |
| `one_step` | One-step Q-learning target | none |
| `n_step` | Uncorrected n-step return | n ≥ 1 |
| `q_lambda` | Q(λ) without corrections (trace coefficient λ) | λ |
| `peng` | Peng's Q(λ) | λ |
| `tree_backup` | Tree-backup(λ), coefficient λ π(a \| x) | λ |
| `retrace` | Retrace(λ), coefficient λ min(1, ρ) | λ |
| `truncated_is` | Truncated importance sampling, λ^k min(1, ρ_1 ⋯ ρ_k) | λ |
| `rbis` | Recency-bounded importance sampling, min(λ^k, ρ_1 ⋯ ρ_k) | λ |

`credit_lab.operators.returns` has the helpers they are built from: TD errors, importance ratios, per-decision returns, trajectory-aware returns, Peng's returns, and n-step returns. Each reference keeps an empty auxiliary state.

## Tabular part: `credit_lab.tabular`

```python
from credit_lab.operators import make_reference
from credit_lab.tabular import evaluation_errors, make_instance, run

instance = make_instance("key_door", mode="evaluation", seed=0, gamma=0.99, epsilon=0.5, favor=0.9,
                         length=60, distractors=4)
result = run(instance, make_reference("retrace", 0.9), seeds=[0, 1], total_steps=100_000)
errors = evaluation_errors(instance, result)   # (seeds, checkpoints)
```

**Instances.** `make_instance(family, *, mode, seed, gamma, epsilon, favor, target_noise, noise, **params)` builds a `TabularInstance` from one of `key_door`, `umbrella`, `discount_chain`, and `sparse_random`. The family parameters are `length` and `distractors` for `key_door`; `length` and `actions` for `umbrella`; `chains` and `max_delay` for `discount_chain`; and `states` and `actions` for `sparse_random`. `mode="evaluation"` fixes a target π; `mode="control"` uses the greedy policy of the current Q-table. The behavior policy is (1 − ε) times the target plus ε times an exploration distribution, and `favor` is the share of that exploration that goes to the actions the target does not prefer. `noise` is the standard deviation of Gaussian reward noise.

Each instance exposes its MDP (`instance.mdp`: successor states, their probabilities, rewards, and terminal flags), its target and exploration policies, its discount, and the states where the decision that matters is made (`instance.decision_states`). The operator sees `instance.spec`, with one-hot observations and features.

**Exact solutions.** `q_values(mdp, gamma, policy)` and `state_values` solve for Q^π and V^π. `optimal_q(mdp, gamma)` runs policy iteration for Q*. `normalized_return(mdp, gamma, policy)` gives the start value of a policy, scaled so that the uniform policy is 0 and the optimal policy is 1.

**Learner.** `run(instance, make_operator, seeds, total_steps, checkpoints=20)` and `run_seeded(instance, seeded_operator, keys, total_steps, checkpoints)` run the replay learner and return a `RunResult` with the Q-tables at each checkpoint, shaped (seeds, checkpoints, S, A). The fixed settings are in `LEARNER`: 8 parallel actors with 32 steps each per iteration, a buffer of the last 4,096 transitions per actor, and 8 replayed windows of 256 transitions per iteration. Each window starts at a random stored transition and may cross episode boundaries. Positions after the first terminal transition are padding. The learner moves Q(x_i, a_i) toward G(i) with step size 0.3, at every real position, averaging over repeated pairs. Episodes longer than 20,000 steps are cut.

`evaluation_errors(instance, result)` gives the relative error of the learned Q against exact Q^π at the decision states, per seed and checkpoint. `control_returns(instance, result)` gives the normalized start value of the greedy policy.

## Deep part: `credit_lab.deep`

```python
from credit_lab.deep import AGENT, make_env, train
from credit_lab.operators import make_reference

env = make_env("delayed", "breakout", delay=100)
result = train(env, make_reference("retrace", 0.95), seeds=[0, 1, 2, 3])   # 2 million steps
curve = result.curve()                     # (seeds, 50) mean episode return per bin
final = result.final_return(0.1)           # (seeds,) mean return over the last 10% of the run
```

**Games.** `credit_lab.deep.games.GAMES` has Asterix, Breakout, Freeway, Seaquest, and Space Invaders, each a `Game` with `reset`, `step`, and `render` functions over 10 × 10 × C binary observations. They follow MinAtar's rules in simplified form. In particular, Seaquest here has no enemy bullets and no bonus for surfacing with divers. You can define a new game as a `Game` and pass it to `make_env`.

**Families.** `make_env(family, game, **params)`:

- `minatar`: the game itself, with a 10,000-step episode limit.
- `delayed`: `delay` D ≥ 1, or 0 for the end of the episode. Rewards are withheld and paid as one sum every D steps and when the episode ends. Two extra channels show the withheld sum and the steps until payment.
- `key_door_pixel`: `distractor_length` and `door_ratio`. Eight steps in a key room (action 1 moves left, action 2 moves right; stepping on the key picks it up), then `distractor_length` steps of the game with its own rewards, then one step in a door room that pays `door_ratio` if the key is held. Extra channels show the agent, the key, whether the key is held, the room, and the steps left in the room.

Numbers in the extra channels are drawn as binary digits in the top row plus a bar in the rows below, so the observation stays Markov.

**Agent.** `train(env, make_operator, seeds, config=AGENT)` and `train_seeded(env, seeded_operator, keys, config)` train one network per seed, all seeds in parallel. The fixed settings in `AGENT`:

- 8 actors with ε-greedy exploration, ε_i = 0.4^(1 + 7i/7) for actor i, so ε ranges from 0.4 to about 0.0016;
- a replay of 12,500 transitions per actor, storing whole episodes, and 20,000 steps of warm-up before learning starts;
- one update every 25 steps per actor, on 16 windows of 100 transitions;
- a convolutional Q-network (one 3 × 3 convolution with 16 filters, then a dense ReLU layer of 128 units); `features` are the target network's activations in that layer;
- a target network refreshed every 50 updates, the Huber loss, and Adam with learning rate 3 × 10⁻⁴ and gradient clipping at norm 10;
- γ = 0.99 and 2,000,000 environment steps per seed.

`AGENT.scaled(steps)` gives a shorter run, with the replay and warm-up shrunk in proportion, for smoke tests. `RunResult.seconds` is the wall time after the first chunk compiled. `random_returns(env, episodes)` gives the returns of the uniform random policy.

The agent records μ(· | x_t) when each action is taken, so `behavior_probs` in a batch are the exploring actor's ε-greedy probabilities at the time. `target_probs` are greedy with respect to the online network. `q_values` and `features` come from the target network.

## Running on the GPU

JAX uses the GPU when one is present. Several seeds of one instance in one `train` call share the device well. Set `XLA_PYTHON_CLIENT_PREALLOCATE=false` (already set in this image) if you run several processes on the GPU at once.

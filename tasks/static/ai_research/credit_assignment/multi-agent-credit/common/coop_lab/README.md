# coop_lab

Cooperative team games with exact solvers, a data driver, and reference
learners. Everything is NumPy and SciPy, plus an optional PyTorch path for the
solvers. Put the folder that contains `coop_lab` on `PYTHONPATH` and import
modules directly, for example `from coop_lab.instances import public_instance`.

## Modules

| Module | Contents |
| --- | --- |
| `types` | `GameSpec`, `Episode`, the `TeamLearner` protocol, `Mode`, `CreditDefinition` |
| `game` | `TeamGame` and its factored tables; state encoding helpers |
| `families` | `make_game(family, **params)` and one builder per family |
| `features` | State and observation feature tables |
| `policies` | Random, uniform, greedy, ε-soft, and mixed policy tables |
| `delivery` | The four reward delivery modes |
| `sampling` | Batched episode simulation and conversion to `Episode` |
| `instances` | `Instance`, `materialize`, `PUBLIC_INSTANCES`, `public_instance` |
| `exact` | Exact V^π, Q^π, V*, optimal team return, and exact credit |
| `backend` | NumPy or PyTorch (GPU) array backend for `exact` |
| `runner` | Probe windows, error measurement, training loops for both modes |
| `references` | Fifteen reference learners behind `make_reference` |

## Games

A `TeamGame` has N agents with A actions each and a joint state made of
factors. The joint state id is a mixed-radix number over `factor_sizes`,
factor 0 most significant (`game.decode`, `game.encode`).

- `factors[m]` is a `Factor(scope, table)`. Its `table` has shape
  `(S, A**len(scope), factor_sizes[m])`: the distribution of factor m's next
  value given the current joint state and the actions of the agents in
  `scope` (agent order within the scope, first agent most significant).
  Factors are independent given (s, a).
- `rewards` is a list of `RewardTerm(scope, table)` with tables of shape
  `(S, A**len(scope))`. The mean team reward r(s, a) is their sum
  (`game.mean_reward`). Sampled rewards add Gaussian noise of standard
  deviation `reward_noise`.
- After each transition from s, the episode ends with probability
  `end_prob[s]`, or when it enters a state with `terminal` set. Terminal
  states have value 0.
- `start` is the start distribution, `gamma` the discount.
- `observations` is an `(S, N)` table of observation ids: agent i observes
  id `observations[s, i]`, one of `num_observations`. In fully observed games
  the observation id is the state id. Noisy observations are modelled as
  state factors, so observations stay a function of the state and Q^π(s, a)
  stays defined on the joint state.

`make_game(family, **params)` builds a game. The families and their main
parameters:

| Family | Builder | Parameters |
| --- | --- | --- |
| `climb` | `make_climb` | `num_agents`, `num_actions` (3–5), `penalty`, `stages`, `variant` (`climbing` or `penalty`), `gamma`, `seed` |
| `relay` | `make_relay` | `num_agents`, `length`, `distractors`, `num_actions` (2 or 3), `cost`, `gamma`, `seed` |
| `coalition` | `make_coalition` | `num_agents`, `structure` (`additive`, `substitutes`, `complements`, `null`), `rounds`, `num_actions`, `noise`, `gamma`, `seed` |
| `coupled_grid` | `make_coupled_grid` | `num_agents`, `cells`, `degree`, `horizon`, `interaction` (`pairwise` or `kwise`), `layout` (`line` or `board`), `slip`, `gamma`, `seed` |
| `random_game` | `make_random_game` | `num_agents`, `values`, `num_actions`, `coupling`, `horizon`, `stickiness`, `density`, `gamma`, `seed` |
| `partial` | `make_partial` | `variant` (`meeting`, `goals`, `dec_tiger`, `box_pushing`) and that variant's parameters, including `noise` |

Each builder's docstring documents its parameters and defaults.

## Features, policies, delivery

`make_features(game, state_kind, obs_kind, dim, obs_dim, alias, seed)` returns
`FeatureMaps(states (S, d_s), observations (N, O, d_o))`. State kinds are
`one_hot` (at most 1,024 states), `factored` (one indicator per factor), and
`aliased` (random projections; a fraction `alias` of states copy another
state's row). In fully observed games each agent's observation features are
the state features; otherwise they are `one_hot` or `random`.

Policy tables have shape `(N, O, A)`: `table[i, o]` is π_i(· | o).
`epsilon_soft(table, eps)` mixes each agent's row with the uniform
distribution, with one ε per agent if `eps` is an array.

`Delivery(mode, delay, window)` with mode `immediate`, `delayed`, `windowed`,
or `episodic`. A reward earned at step t and delivered at step t' ≥ t is
multiplied by γ^(t − t'), so the discounted return is the same in every mode.

## Instances and data

`Instance` describes a run: family and parameters, feature kinds, delivery,
per-agent ε, the behavior source (`target`, or `older` for an ε-soft mix of
the target with another random policy), and a seed. `materialize(instance)`
returns `Materialized(instance, game, features, target, behavior, epsilon,
spec)`. `PUBLIC_INSTANCES` has eighteen named instances that cover every
family, feature kind, and delivery mode; `public_instance(name)` builds one.

`sample_trajectories(game, behavior, count, rng)` simulates episodes as state
ids, actions, per-step rewards, and discounts. `to_episode(trajectory, game,
features, behavior, target, delivery)` turns one into the `Episode` a learner
sees, with features, behavior and target distributions, and delivered
rewards.

## Exact solvers

All in float64.

| Function | Returns |
| --- | --- |
| `policy_probs(game, table)` | `(S, N, A)` per-state distributions of a policy table |
| `evaluate_policy(game, probs, settings)` | `(S,)` V^π |
| `q_tensors(game, V, states)` | `(n,) + (A,) * N` Q^π(s, ·) at the given states |
| `optimal_values(game, settings)` | `(S,)` V* by value iteration over joint actions |
| `start_value(game, V)` | expected value under `start`, for example the optimal team return |
| `coalition_values(q, actions, probs)` | `(n,) + (2,) * N` table of E_b Q(s, (a_C, b_{−C})) |
| `credit_from_coalitions(table)` | Shapley credit, counterfactual credit, and advantage |
| `step_truth(game, V, probs, states, actions)` | `StepTruth(values, advantage, shapley, counterfactual)` at any steps |
| `relative_credit_error`, `relative_value_error` | the error measures below |

Coalition tables use one axis per agent: index 0 keeps the step's action and
index 1 redraws from π_i. Games with at most 3,000 states are solved with a
dense linear system; larger games iterate with einsum sweeps.
`SolverSettings(device=...)` picks the backend: `None` uses a GPU when
PyTorch sees one and NumPy otherwise, `"cpu"` forces NumPy, `"cuda"` requires
a GPU. Q^π tensors grow as S · A^N; pass a few states at a time at N = 8.

## Measuring a learner

`coop_lab.runner` measures a learner the way the brief describes:

- `make_probes(inst, seed, windows=256, length=8, probe_fraction=0.5)` cuts
  short windows from fresh behavior episodes. In each window, each agent's
  last action is replaced by a uniformly random one with probability
  `probe_fraction`. Exact values and credit at every window step come with
  the set.
- `measure(learner, probes)` returns the relative Shapley error, the relative
  counterfactual error (Σ (ĉ − c)² / Σ c²), and the relative value error
  (‖V̂ − V^π‖ / ‖V^π‖) over the probe steps.
- `run_evaluation(learner, inst, steps, checkpoints, probes, seed)` trains on
  batches of 32 behavior episodes and measures at each checkpoint.
- `run_control(learner, inst, steps, checkpoints, seed)` trains in control
  mode, with behavior the ε-soft version of the learner's current policy, and
  reports the exact team return and its normalized value: 0 for the uniform
  policy, 1 for the optimal team return.

## Reference learners

`make_reference(name, spec, mode, **overrides)` returns a learner with the
same interface as yours. `REFERENCES` holds each default configuration
(`ReferenceConfig`); overrides replace its fields, such as `alpha`, `lam`,
`beta`, or `trace`. `CONTROL_REFERENCES` lists the names that learn a policy.
The docstring of `coop_lab.references` has a table of critics, traces, and
credit read-outs. Defaults are untuned starting points.

# credit_lab

`credit_lab` is a CPU-only library for research on off-policy multi-step value learning with linear function approximation. Every environment is a finite MDP with exposed tables, so for any instance you can compute exact action values, the best linear fit, and optimal returns.

It needs NumPy and SciPy.

## Quick start

```python
from credit_lab import envs, exact, runner
from credit_lab.references import reference

inst = envs.key_door(length=200, n_distractors=4, noise=0.5, gamma=0.995,
                     epsilon=0.5, feature="tile", seed=1)
result = runner.run(inst, reference("retrace", lam=0.95), "evaluation",
                    step_budget=500_000, seed=0)
print(result.steps, result.metric)  # excess error at each checkpoint
```

To run your own learner, pass `td_learner.make_learner` (or any callable `(spec, mode) -> Learner`) as the factory.

## Modules

| Module | Contents |
| --- | --- |
| `credit_lab.types` | `Episode`, `EnvSpec`, the `Learner` protocol, and `sparse_dot`. |
| `credit_lab.mdp` | `FiniteMDP`, `FeatureMap`, and `Instance`. |
| `credit_lab.envs` | Family builders and `public_instances()`. |
| `credit_lab.features` | One-hot, tile-coded, random, and aliased feature constructions. |
| `credit_lab.exact` | Exact Q^π, Q*, greedy policies, the behavior occupancy, the best linear fit, the off-policy TD(0) system, and excess error. |
| `credit_lab.sampling` | `sample_episodes`, which generates episodes from an instance and a behavior policy. |
| `credit_lab.runner` | `run`, which trains a fresh learner and records its learning curve at 20 evenly spaced checkpoints, and `divergent`, its divergence rule. |
| `credit_lab.references` | Reference learners behind the same interface. |

A run stops as divergent when the learner's values on the feature map become non-finite, or when, after any `update`, the largest |Q| exceeds 10^6 times the value scale: max(‖Q^π‖_μ, 1) in evaluation, and the largest of 1 and the absolute optimal and uniform-policy returns in control. The values before the first update may be any finite numbers.

## Features

Features are sparse. The feature vector of a state-action pair is the sum over `k` slots of `value * e_index`, and unused slots have value 0. An `Episode` carries `feature_index` and `feature_value` arrays of shape `(T+1, A, k)`. `EnvSpec` gives the dimension `d` (`feature_dim`) and `k` (`max_active`). Your learner's `q_values(feature_index, feature_value)` receives the same layout with any leading shape. `credit_lab.types.sparse_dot` evaluates φ·θ in this format.

Most families build state features ψ(s) and place them in one block per action, so `d = A × d_state`. The kinds are:

| Kind | ψ(s) | Active slots |
| --- | --- | --- |
| `one_hot` | e_s, the tabular case | 1 |
| `tile` | tile coding of the state's coordinates (8 tilings by default) | number of tilings |
| `random` | a unit-length Gaussian vector of up to 64 dimensions | the dimension |
| `aliased` | one-hot over groups of states that share a feature | 1 |

The counterexample family builds its own dense features.

## Families

| Builder | Description |
| --- | --- |
| `key_door(length, n_distractors, noise, gamma, epsilon, feature, seed, ...)` | A key is taken at a cost at the start and pays off at a door after a corridor. Distractor actions behave like moving forward, but the target policy rarely uses them. |
| `umbrella(length, n_distractors, noise, gamma, epsilon, feature, seed, ...)` | The first action decides the final ±1 reward; every reward in between is noise. |
| `discount_chain(n_chains, max_delay, noise, gamma, epsilon, feature, seed, ...)` | Chains with different delays and rewards; which one is best depends on γ. |
| `sparse_random(num_states, num_actions, ..., horizon, policy_classes)` | A random MDP on a ring with local transitions and sparse rewards. It has no terminal states; episodes are truncated. |
| `baird(spokes, gamma, scale, horizon, reward)` | Baird's star as action values. |
| `two_state(gamma, leave, behavior_target, horizon, reward)` | The Tsitsiklis–Van Roy "θ → 2θ" example as action values. |
| `kolter(gamma, ratio, start_weight, horizon)` | Two nearly aliased states whose off-policy TD fixed point depends on the data weighting. |
| `random_counterexample(seed, gamma)` | A small random instance on which off-policy semi-gradient TD(0) diverges. |

`with_exogenous(instance, num_states, active, stay, fanout, pool, seed)` extends any instance with an exogenous process: the product of the instance with an independent sticky Markov chain that ignores the actions and never affects rewards or policies, started at its stationary distribution. Each chain state switches on `active` features of its own in every action's row, with the instance's most common feature magnitude as their value, and one random permutation mixes all feature indices. Each row lists its entries in order of index, unused slots last. State `(s, e)` has index `s * num_states + e`, so Q^π of the product depends on `s` only.

`with_sensor_noise(instance, sigma)` makes an instance with random-projection features report its states through a noisy sensor. `sample_episodes` draws, at every time step, one vector ξ ~ N(0, σ²/k I_k) for the k slots of the state's unit-length embedding and adds it to every action's row, so the same state never shows the same features twice; terminal rows stay zero. The MDP, the policies and the feature map do not change, and everything in `credit_lab.exact` uses the noise-free features. On sparse random instances, `policy_classes=m` gives the target policy only m distinct rows, shared among the states.

Each builder's docstring describes its layout, the target policy, and the exploration policy. In evaluation mode the behavior policy is `(1 - epsilon) * target + epsilon * explore`. In control mode it is the same mixture with the learner's greedy policy in place of the target. `envs.semi_gradient_unstable(instance)` tells you whether expected off-policy semi-gradient TD(0) diverges on an instance.

## Episodes

`sample_episodes` starts each episode from the MDP's start distribution and follows the behavior policy. An episode stops at a terminal state, where the last discount is 0 and the final state's features are zero, or after `instance.horizon` steps, where the last discount stays γ and you should bootstrap. In control mode, `target_probs` is `None`.

## Exact quantities

- `exact.q_pi(mdp, policy, gamma)` and `exact.q_star(mdp, gamma)` give action values.
- `exact.policy_return(mdp, policy, gamma)` gives a policy's expected return from the start distribution.
- `exact.occupancy(mdp, behavior, horizon)` gives d_μ, the distribution of state-action pairs in the data.
- `exact.best_fit(features, weights, target)` gives θ̄ = argmin ‖Φθ − target‖ in that weighting.
- `exact.evaluation_truth(instance)` and `exact.excess_error(estimate, truth)` give the excess error used throughout: (‖Q − Q^π‖_μ − ‖Φθ̄ − Q^π‖_μ) / max(‖Q^π‖_μ, 1).
- `exact.semi_gradient_system(instance, policy, behavior)` returns the matrix M and vector b of expected off-policy TD(0). `exact.td_fixed_point` solves it.

## Reference learners

`references.reference(name, **settings)` returns a factory. The names, with defaults in `references.REFERENCES`, are:

| Name | Method |
| --- | --- |
| `q_lambda` | Q(λ) with uncorrected traces (Harutyunyan et al., 2016); `lam=0` gives one-step expected-target TD. |
| `tree_backup` | Tree-backup(λ) (Precup et al., 2000). |
| `retrace` | Retrace(λ) (Munos et al., 2016). |
| `truncated_is` | Per-decision importance sampling truncated at 2. |
| `rbis` | Recency-bounded importance sampling (Daley et al., 2023). |
| `gq` | GQ(λ) (Maei and Sutton, 2010); `lam=0` gives TDC. |
| `emphatic` | Emphatic Q(λ), an action-value adaptation of emphatic TD(λ). |
| `lstd` | Off-policy LSTD(λ), for `feature_dim <= 4096`. |
| `target_network` | Batch regression onto Retrace targets from periodically synchronized weights, with L2 regularization. |

All references start from θ = 0 and are deterministic given the data. The trace learners update online along each episode with the backward view. They are semi-gradient methods, so they can diverge off-policy with general features.

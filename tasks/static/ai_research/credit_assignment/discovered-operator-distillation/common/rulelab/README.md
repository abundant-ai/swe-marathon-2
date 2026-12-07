# rulelab

`rulelab` holds the environments, the fixed tabular learner, exact solvers, reference target rules, and the
expression language for closed-form rules. It needs NumPy and SciPy; `rulelab.jax` also needs JAX.

```python
from rulelab import envs, exact, learner, references
from rulelab.symbolic import Rule

inst = envs.key_door(length=200, n_distractors=4, noise=0.2, gamma=0.999, epsilon=0.5, seed=0)
truth = exact.truth(inst, "evaluation")              # Q^pi, d_mu, optimal and uniform returns
rule = references.reference("retrace", lam=0.9)
result = learner.run(inst, rule, "evaluation", step_budget=500_000, seed=1, reference=truth)
print(result.area, result.error[-1])
```

## Modules

| Module | Contents |
| --- | --- |
| `rulelab.types` | `StepInputs` (fields `r g pi mu q v u m`, bootstrap values `v_end u_end m_end`, `mask`, `lengths`, `to_arrays`/`from_arrays`), the `TargetRule` protocol, and `EpisodeBatch`. |
| `rulelab.mdp` | `FiniteMDP` (sparse transition slots with next state −1 for termination), `from_dense(P, R, gamma, ...)` with `P` of shape S × A × (S + 1), `greedy`, `epsilon_soft`, and `Instance` (an MDP with a target policy, an exploration distribution `base`, and `epsilon`). |
| `rulelab.envs` | The training families `key_door`, `umbrella`, `discount_chain`, `distractor_corridor`, `sparse_random`, each taking its size parameters plus `gamma`, `epsilon`, `favor` (how much exploration prefers one action) and `seed`; `make(family, **params)`; `FAMILIES`. |
| `rulelab.sampling` | `sample_episodes(mdp, behavior, n, rng)` and `step_inputs(batch, Q, pi, mu)`. |
| `rulelab.learner` | The fixed learner: `run(instance, rule, mode, step_budget, seed, reference=None, observer=None)` → `RunResult(steps, error, area, q, greedy_return)`; `check_outputs`; `normalized_return(value, truth)`. |
| `rulelab.exact` | `q_pi`, `q_star`, `v_pi`, `occupancy`, `relative_error`, `truth`; exact expected operators on acyclic MDPs: `enumerate_paths`, `expected_operator`, `apply_operator`, `fixed_point_residual`, `distance_ratio`; counterexamples: `parse_case`, `check_case`. |
| `rulelab.references` | `reference(name, **params)` (Python rules) and `symbolic_reference(name, **params)` (the same rules as `Rule`s). Names: `n_step`, `q_lambda`, `tree_backup`, `retrace`, `truncated_is`, `vtrace`, `rbis`; `DEFAULTS` lists the parameters. |
| `rulelab.symbolic` | The expression language and `Rule`. |
| `rulelab.jax` | JAX mirrors for batched meta-training: `tables`, `sample_batch`, `step_inputs`, `compile_rule`, `update`, `lifetime`. |

## The learner

`learner.run` starts from Q = 0. Each iteration samples 16 episodes with the behavior policy, builds
`StepInputs` with Q frozen, calls `rule.targets`, checks the outputs (shape, finite, weights in [0, 1]), and
updates every visited pair:

Q(x, a) ← Q(x, a) + α_k (Σ w G / Σ w − Q(x, a)), with α_k = (1 + k)^−0.6

where the sums run over the pair's visits in the batch and k counts the pair's previous updates. A pair whose
weights sum to 0 is not updated and its count does not advance. The run stops after the batch in which the
cumulative number of environment steps reaches the budget.

`RunResult.error[k]` is ‖Q − Q_ref‖_μ / ‖Q_ref‖_μ after k batches, with Q_ref = Q^π in evaluation and Q* in
control and the norm weighted by the behavior occupancy d_μ of the target (evaluation) or of the optimal
policy's ε-soft behavior (control). `RunResult.area` is Σ_k error[k−1] · n_k / N, where n_k is the number of
steps in batch k and N the total. In control, π = greedy(Q) with ties split evenly, μ is its ε-soft mixture with
`base`, and `greedy_return` is the start-state return of the final greedy policy. `normalized_return` maps it to
(J − J_uniform) / (J* − J_uniform).

## Step inputs

For an episode of T steps, step t has `r` = r_t, `g` = γ_t (0 after a terminal transition), `pi` and `mu` the
probabilities of the taken action, `q` = Q(x_t, a_t), and `v`, `u`, `m` the expectations of Q(x_t, ·) under π and μ
and its maximum. `v_end`, `u_end`, `m_end` are the same values at the state after the last transition, and are 0
when that state is terminal. Episodes are right-padded to a common length; `mask` marks real steps.

## The expression language

A closed-form rule is a backward recurrence with up to four carries `c0`–`c3`:

```python
Rule.parse(target, weight="1", init=(), update=(), name="")
```

- `init`: one expression per carry, using only `v`, `u` and `m`; it gives the carry at t = T.
- `update`: one expression per carry, giving the carry at t from the step-t inputs and the carries at t + 1.
- `target` and `weight`: G_t and w_t from the step-t inputs and the carries at t + 1.

Inside `update`, `target` and `weight`, the names `c0`–`c3` mean the carries at t + 1. The carries reset to `init`
at each episode's end. Retrace(λ), for example, is

```python
Rule.parse("r + g * c0", "1", ["v"], ["v + 0.9 * min(1, pi / mu) * (r + g * c0 - q)"])
```

Expressions use the step inputs, the carries, numbers, `+ - * /`, unary minus, `min(a, b)`, `max(a, b)`,
`clip(x, lo, hi)`, `abs`, `exp`, `log` and `sqrt`. The operations are protected: `a / b` is 0 when |b| < 1e−9,
`log(a)` is log(max(|a|, 1e−9)), `sqrt(a)` is sqrt(|a|), and `exp(a)` is exp(min(a, 50)). A rule may have at most
80 expression nodes over all its expressions and at most 16 numeric constants. A negative number such as `-0.5` is
one node and one constant. `Rule.validate()` checks the limits; `Rule.to_json()` and `Rule.from_json()` round-trip.

RBIS depends on the whole remaining trajectory through products of ratios and has no expression form; neither
does an n-step return with n > 4, which needs more than four carries. `symbolic_reference` raises `ValueError` for
those.

## Safety claims

A claim is a JSON object `{"regions": [...]}`. Each region has `mode` (`"evaluation"` or `"control"`),
`gamma_max`, `min_behavior_prob`, `max_ratio` (a number or `null`), `reward_bound`, and `modulus`, an expression
in `g_max` and `ratio_max`. An instance lies in a region when its discount is at most `gamma_max`, its rewards are
bounded by `reward_bound`, and its policies meet the two bounds:

- evaluation: the smallest μ(a | x) over actions with π(a | x) > 0, and the largest π(a | x) / μ(a | x);
- control: the same quantities for the worst greedy policy, that is min over x of (1 − ε)/A + ε min_a base(a | x)
  for the first and max over x of 1 / (1 − ε + ε min_a base(a | x)) for the second.

The modulus is evaluated at `g_max` = the instance's γ and `ratio_max` = its largest ratio. When several regions
cover an instance, the smallest modulus applies.

## Counterexamples

`safety/counterexamples.json` is `{"cases": [...]}` with at most 50 entries in the format that
`rulelab.exact.parse_case` documents:

- `rule` (`"learned"`, `"faithful"` or `"safe"`), `kind` (`"bias"`, `"expansion"` or `"zero_weight"`), `mode`;
- `gamma` in [0.9, 0.999];
- `transitions` and `rewards`, each S × A × (S + 1) with the last column for termination, S ≤ 6, 2 ≤ A ≤ 3;
  the MDP must be acyclic (every transition goes to a higher-numbered state or terminates) and rewards are
  deterministic, in [−10, 10];
- evaluation: `pi` and `mu`, with μ positive everywhere; control: `epsilon` and `base`, with `base` positive;
- `q` for `zero_weight` and `expansion`, and `q2` for `expansion`.

`rulelab.exact.check_case(parse_case(entry), rule)` recomputes the case exactly. A bias case holds when
max |T_R Q_ref − Q_ref| exceeds 1e−6 (1 + max |Q_ref|); an expansion case when the distance ratio exceeds
1 + 1e−6; a zero-weight case when E[w_0] = 0 for some pair.

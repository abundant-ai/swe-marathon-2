# Discover a value-update rule, distill it, and prove where it is safe

## Goal

Meta-learn a value-update target rule for off-policy credit assignment on a distribution of finite MDPs, distill the learned rule into a short closed-form operator, and work out whether that operator is safe: whether it converges to Q^π for any behavior policy and to Q* in control. Implement the rules in `/app/rule_discovery`, prove what you can about them, and show how well they transfer to finite MDPs they were not trained on.

DeepMind's DiscoRL ([Oh et al., Nature 2025](https://doi.org/10.1038/s41586-025-09761-x)) meta-learned an RL update rule at very large scale that matches or beats hand-designed algorithms. Learned rules like it, and earlier ones such as Learned Policy Gradient and meta-gradient returns, are black boxes. Nobody can say what they compute or whether they converge. We want to know whether a small-scale version of this research loop, run on one machine, can find a rule for multi-step off-policy value targets that beats Retrace, tree-backup, and their relatives on long delays and strong off-policyness, and whether that rule can be written down and analyzed like a hand-designed operator. If the learned rule is unsafe, or cannot be distilled faithfully, we want to know precisely why.

The method is up to you: meta-gradients through learner lifetimes, evolution strategies, population search, symbolic regression, or a combination. The learned rule must come from meta-training on the training families described below. You may meta-train on any distribution over their parameter ranges, including only the small end of them, but the rule you submit is used unchanged across the full ranges.

## Context

`/app/rulelab` is a Python library with finite episodic environments, a fixed tabular learner, exact dynamic-programming solvers, reference target rules, and a small expression language for closed-form rules. `rulelab.jax` mirrors the environments and the learner in JAX so you can run thousands of learner lifetimes in parallel for meta-training. Read `/app/rulelab/README.md` for the API. Every environment exposes its transition and reward tables, so you can compute Q^π, Q*, and optimal returns exactly. Do not change `/app/rulelab`.

The machine has one NVIDIA A100 GPU with 80 GB of memory, at least 8 CPU cores, and at least 64 GB of RAM. Meta-training, evaluation, and every other experiment share this one GPU, so plan your runs to fit it and report the compute each result used. The meta-training that produced the learned rule you submit must be reproducible from scratch on this machine in at most 24 hours.

The reference rules are n-step returns, Q(λ), Tree-backup(λ), Retrace(λ), RBIS, truncated importance sampling, and V-trace. Each is written as a Python rule against the interfaces below, and all but RBIS and n-step returns with n > 4 are also written in the expression language.

The training environment families and their parameter ranges are:

| Family | What makes it hard | Parameters |
| --- | --- | --- |
| `key_door` | A key picked up at the start of a corridor only pays off at the door. The corridor has inconsequential distractor actions. | corridor length 10–1,000, distractor actions 1–6, reward noise σ 0–1 |
| `umbrella` | The first action sets the final reward. Every intermediate reward is noise. | length 10–1,000, noise σ 0–2 |
| `discount_chain` | Several chains with different delays pay off. Only one of them is best. | 2–8 chains, delay 1–1,000 |
| `distractor_corridor` | Many actions in each state lead to the same next state, so the behavior policy's choice among them carries no information. | length 10–1,000, 2–8 actions |
| `sparse_random` | Random sparse MDPs with long mixing times. | 20–1,000 states, 2–6 actions |

Your rules should work on finite episodic MDPs in general, not only on these families. That means any MDP with up to 2,000 states and 2–8 actions, rewards in [−10, 10] with Gaussian noise of σ up to 2, discount γ from 0.9 to 0.999, and episodes of up to 1,500 steps. Behavior policies are ε-soft versions of the target or greedy policy, with ε from 0.05 to 0.6, and may favor some actions over others.

## Functional contract

### The learner

A run applies one target rule to one environment instance. The learner keeps a table Q(x, a), initialized to zero. It collects batches of 16 episodes with the behavior policy μ, computes a target G_t and a weight w_t for every step of every episode with Q frozen, then moves each Q(x, a) toward the w-weighted mean of the targets at its visits in the batch, with a step size from a fixed schedule. The run stops at a fixed number of environment steps. In evaluation mode, the target policy π is given. In control mode, π is greedy with respect to the current Q (ties split evenly), and μ is an ε-soft version of it. The learner, its step sizes, and the episode schedule are fixed. Your work is the rule.

### Step inputs

A rule sees each episode only as a sequence of scalar step inputs. For t = 0, …, T−1:

| Field | Meaning |
| --- | --- |
| `r` | reward r_t |
| `g` | discount γ_t, which is 0 after a terminal transition |
| `pi` | π(a_t \| x_t) |
| `mu` | μ(a_t \| x_t) |
| `q` | Q(x_t, a_t) |
| `v` | Σ_a π(a \| x_t) Q(x_t, a) |
| `u` | Σ_a μ(a \| x_t) Q(x_t, a) |
| `m` | max_a Q(x_t, a) |

At t = T, the state after the last transition, only `v`, `u`, and `m` are defined. Rules see no state identities, no environment parameters, and no episode index.

### Rules

```python
from typing import Protocol

import numpy as np
from rulelab.types import StepInputs


class TargetRule(Protocol):
    def targets(self, steps: StepInputs) -> tuple[np.ndarray, np.ndarray]:
        """Return targets G and weights w, each of shape (B, T), for a batch of B episodes."""
```

`StepInputs` holds one float64 array of shape `(B, T)` per field above, the bootstrap fields at T, and a mask for episodes of different lengths. The target G_t and the weight w_t may depend only on the step inputs of the same episode from t to T. They must not depend on earlier steps or on other episodes in the batch. Weights must lie in [0, 1]. Given the same inputs, a rule returns the same outputs.

You submit three rules:

1. **The learned rule.** A parametric model with at least 1,000 meta-learned parameters, such as a neural network that runs backward over the episode. It is the direct output of your meta-training. It may use any Python package installed in the image, and must run on one CPU core. It must not call or reproduce the other two rules by construction.
2. **The faithful operator.** A closed-form distillation of the learned rule, written in the `rulelab.symbolic` expression language. It should reproduce the learned rule's targets, weights, and learning behavior as closely as the language allows.
3. **The safe operator.** A closed-form operator, also in `rulelab.symbolic`, that you claim is safe over a stated region (see below). It is the faithful operator if that one is already safe. Otherwise it is your best safe modification of it.

A closed-form operator in `rulelab.symbolic` is a backward recurrence with at most four scalar carries. It has an initial carry computed from the bootstrap fields at T, a carry update c_t = F(z_t, c_{t+1}), a target G_t = H(z_t, c_{t+1}), and a weight w_t = W(z_t, c_{t+1}), where z_t are the step inputs. Expressions use the step inputs, the carries, numeric constants, `+`, `−`, `×`, protected division, `min`, `max`, `clip`, `abs`, `exp`, protected `log`, and `sqrt`. Each operator may have at most 80 expression nodes in total and at most 16 numeric constants.

On one CPU core, each rule must process 16 episodes of 1,000 steps in under two seconds and use less than 2 GB of memory. The learned rule's parameters must load from files inside `/app/rule_discovery` and take less than 200 MB. A rule may not read other files, environment variables, the network, or state shared between calls.

## Safety

For a rule R, define its expected target operator on a finite MDP. For each state-action pair (x, a), start an episode at x, take a, then follow μ until termination, and apply R to the episode with a fixed table Q. Then

(T_R Q)(x, a) = E[w_0 G_0] / E[w_0].

Because the rule only reads the episode from t onward, this is the fixed point the learner's expected update moves toward at every visit of (x, a). In evaluation mode, call R safe for an MDP, a pair (π, μ), and a discount if three things hold. E[w_0] > 0 for every (x, a). T_R Q^π = Q^π. And for some β < 1, ‖T_R Q − T_R Q′‖_∞ ≤ β ‖Q − Q′‖_∞ for all tables Q and Q′. In control mode, π is the greedy policy of the Q being mapped, and the conditions apply with Q* in place of Q^π.

Record your safety claim for the safe operator in `/app/rule_discovery/safety/claim.json`:

```json
{
  "regions": [
    {
      "mode": "evaluation",
      "gamma_max": 0.999,
      "min_behavior_prob": 0.0,
      "max_ratio": null,
      "reward_bound": 10.0,
      "modulus": "g_max"
    }
  ]
}
```

Each region is one mode (`"evaluation"` or `"control"`) and a set of conditions. `gamma_max` bounds the discount. `min_behavior_prob` bounds μ(a | x) from below for every action with π(a | x) > 0. `max_ratio` bounds π(a | x) / μ(a | x), or is `null` for no bound. `reward_bound` bounds |r|. `modulus` is a `rulelab.symbolic` expression in `g_max` and `ratio_max` that bounds β. The claim says that the safe operator is safe for every finite episodic MDP and policy pair inside some listed region. Claim as much of the stated ranges as you can prove, and no more.

Record what you found about unsafety in `/app/rule_discovery/safety/counterexamples.json`. List at most 50 cases where the learned rule, the faithful operator, or the safe operator outside its claim is biased (T_R Q^π ≠ Q^π) or expands distances. Each case is an acyclic finite episodic MDP with at most 6 states and 3 actions and deterministic rewards, with its tables, γ, π, μ, the rule, and the table Q (or the pair Q, Q′) that shows the violation. Write the file as `{"cases": [...]}` in the format that `/app/rulelab/README.md` describes. The violation must be reproducible by computing T_R exactly with `rulelab.exact.check_case`.

## Measuring the solution

Measure error in the norm of the behavior data: for the state-action distribution d_μ of the behavior policy, ‖Q‖_μ = (Σ d_μ(x, a) Q(x, a)²)^½. The relative error of a learner is ‖Q − Q^π‖_μ / ‖Q^π‖_μ. Compare rules by the area under the relative-error curve over environment steps, and, in control, by the greedy return relative to the optimal return. Use these quantities when you report results, alongside anything else you find useful.

## What to deliver, in priority order

Work through these in order. Each later item builds on the earlier ones. Keep the deliverables consistent after each one, so that stopping at any point leaves a correct, documented result.

1. **A working pipeline.** The three rule interfaces, unit tests, a reproduction of the reference rules' behavior on the training families, and a meta-training loop that improves a parametric rule on them. At this stage the faithful and safe operators may be reference rules.
2. **A learned rule that beats the references.** One learned rule, used unchanged everywhere, that learns faster than the best-tuned reference on the hard end of the training ranges: long delays, strong off-policyness, many distractor actions, and heavy noise.
3. **Generalization.** The learned rule keeps its advantage on finite MDP families that you build yourself and never train on, within the ranges above. Report where it stops transferring.
4. **Distillation.** A faithful operator that keeps most of the learned rule's advantage, and an explanation of what the learned rule computes: which inputs matter, what plays the role of a trace, a correction, or a bootstrap.
5. **Safety.** A safe operator with a claim as broad as you can prove, and a precise account of where the learned rule and the faithful operator are unsafe, backed by counterexamples. If making the operator safe costs performance, measure the cost.
6. **Control.** Prove convergence of the safe operator in control, or show precisely which conditions it needs and where it fails, and measure the greedy return relative to the optimal return.

## Theory

Write each closed-form operator down precisely. Prove the following for the safe operator:

1. **Fixed point.** T_R Q^π = Q^π in every claimed evaluation region.
2. **Contraction.** The modulus bound you claim, in terms of γ, the policies, and the operator's constants.
3. **Convergence of the learner.** That the fixed learner with your operator converges to Q^π, under conditions you state on step sizes and coverage.
4. **Credit assignment.** Something that explains why the operator propagates credit across long off-policy delays faster than the references. It might be an effective-horizon bound, a variance bound, or a convergence rate.
5. **Control.** The result from priority item 6, or a precise statement of what remains open.

For the learned rule and the faithful operator, characterize their bias and expansion where they are unsafe. Explain any gap between what the faithful operator does and what the learned rule does. Where your measurements contradict a stated result, report it.

## Experiments

Compare your rules with every reference rule in `rulelab` under the same environment step budget. Tune each reference's trace and truncation parameters as carefully as your own rule's meta-training, and report how you did it. Measure the following:

- relative error against environment steps, on every training family and on your held-out families;
- how each rule degrades as delay, off-policyness, distractor count, noise, and γ grow;
- how closely the faithful operator matches the learned rule, in targets, weights, and learning curves;
- the measured fixed-point bias and contraction modulus of all three rules on small MDPs, compared with your claims;
- the greedy return relative to the optimal return in control;
- how the learned rule's quality depends on meta-training compute and on the training distribution;
- ablations that show which part of the safe operator produces each effect.

Use enough seeds to give confidence intervals. Report the negative results as well as the positive ones.

## Deliverables

| Path | Contents |
| --- | --- |
| `/app/rule_discovery/` | A package exposing `make_learned_rule()` returning a `TargetRule`, and `faithful_operator()` and `safe_operator()` each returning a `rulelab.symbolic.Rule`; the learned rule's parameter files; and unit tests. Keep the meta-training code, the rule definitions, and the evaluation code in separate, focused modules. |
| `/app/rule_discovery/safety/` | `claim.json` and `counterexamples.json` as described above. |
| `/app/report/paper.md` | A short paper: the meta-learning method, what the learned rule computes, the closed-form operators, the theorems with complete proofs, the experiments with figures under `/app/report/figures/`, and the limitations. Say which priority items you completed. |
| `/app/experiments/` | Scripts and configurations that reproduce every result in the paper, including meta-training from scratch, plus a `README.md` with the commands and the compute each one needs. Include a short meta-training command that finishes in under 15 minutes on this machine and shows the meta-loss going down. |
| `/app/dev/PROGRESS.md` | A running log of hypotheses tried, results, and decisions. Update it as you work. |

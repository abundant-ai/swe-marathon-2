# Stable long-horizon off-policy learning with function approximation

## Goal

Design an off-policy multi-step value-learning algorithm with linear function approximation that converges for any behavior policy, comes with a bound on how far its solution can be from the best one the features allow, and assigns credit across long delays faster than existing methods. Implement it in `/app/td_learner`, prove its properties, and support your claims with experiments.

Two problems meet here. Off-policy learning with bootstrapping and function approximation can diverge, and the methods that provably converge, such as gradient TD and emphatic TD, are slow when rewards are delayed. Multi-step returns carry credit further, but off-policy corrections cut them short (Retrace, RBIS) or make them high-variance (importance sampling). Recent analysis suggests long returns can also stabilize off-policy learning with function approximation. A third problem sits under both: the features need not identify the state, and they can also carry predictable structure that has nothing to do with value. When they merge states that need different values, the observations a learner sees are not Markov, TD fixed points can sit far from the best weights the features allow, and the long off-policy returns that avoid that bias have high variance. We want an algorithm that gets stability and long-horizon credit assignment at the same time, also when states are aliased, and a clear account of where it stops working.

The form of the algorithm is up to you: a new return or trace rule, a new weighting or gradient correction, a target-network scheme, a least-squares method, or a combination, as long as it learns only from the episodes it is given.

## Context

`/app/credit_lab` is a CPU-only Python library with finite environments, feature maps, a data driver, and reference learners: Q(λ), Tree-backup(λ), Retrace(λ), RBIS, truncated importance sampling, GQ(λ) and TDC, emphatic TD(λ), off-policy LSTD(λ), and target-network TD, all written against the same interface you will implement. Read `/app/credit_lab/README.md` for its API. Every environment exposes its transition and reward tables, so you can compute exact Q^π, Q*, and the best linear approximation for your own experiments. Do not change `/app/credit_lab`.

The environment families and their parameter ranges are:

| Family | What makes it hard | Parameters |
| --- | --- | --- |
| `key_door` | A key picked up at the start of a corridor only pays off at the door. The corridor has inconsequential distractor actions. | corridor length 20–2,000, distractor actions 2–6, reward noise σ 0–1 |
| `umbrella` | The first action sets the final reward. Every intermediate reward is noise. | length 40–1,000, distractor actions 2–4, noise σ 0–2 |
| `discount_chain` | Several chains with different delays pay off. Only one of them is best. | 2–8 chains, longest delay 30–1,000, reward noise σ 0–1 |
| `sparse_random` | Random sparse MDPs with long mixing times. | 150–5,000 states, 3–6 actions, reward noise σ 0–1 |
| `counterexample` | Known off-policy divergence constructions and randomized variants of them: Baird's star, the Tsitsiklis–Van Roy example, Kolter's example | sizes and feature scalings vary |

Instances your learner is measured on may also assign the actions' dynamics to different labels than the builders do; with one-hot features the assignment can differ from state to state. The builders' action numbers therefore say nothing about which label is good. Each instance comes with a feature map: one-hot (the tabular case), tile coding, random projections of up to 64 dimensions per action, or aliased features, which give a fraction of the states, from 0.1 to 0.7, the feature vector of another state that needs different values; a single step's features then need not identify the state. On some instances with one-hot, tile-coded or aliased features, the observations also carry an exogenous process: a Markov chain of 8 to 64 states that moves on its own, staying in its state with probability 0.5 to 0.95 per step, ignores the actions, and never affects rewards or the policies. Each of its states switches on 1 to 4 features of its own in every action's feature row, with the value the instance's other features usually take, at indices mixed in among theirs; every row lists its entries in order of index, unused slots last. The chain changes the feature vectors without changing Q^π. `credit_lab.envs.with_exogenous` builds such instances. Features are sparse: each state-action pair has at most 64 active features, in a feature space of up to 50,000 dimensions. The discount factor ranges from 0.95 to 0.999. Behavior policies are ε-soft versions of the target or greedy policy, with ε from 0.1 to 0.6, and may favor distractor actions. The counterexample family is the exception: its fixed constructions keep their own behavior policies, which can give the target's action as little as 1/7 of the probability (Baird's star) or 0.1 (the two-state example), and its randomized variants use arbitrary behavior policies with full support. Your algorithm should work across the whole of these ranges, not only on the public instances in `credit_lab`.

## Functional contract

Expose this factory from the package `td_learner`, importable when `/app` is on `PYTHONPATH`:

```python
from collections.abc import Sequence
from typing import Literal

import numpy as np
from credit_lab.types import Episode, EnvSpec


class Learner:
    def update(self, episodes: Sequence[Episode]) -> None:
        """Learn from a batch of new episodes generated by the behavior policy."""

    def q_values(self, feature_index: np.ndarray, feature_value: np.ndarray) -> np.ndarray:
        """Map sparse features of shape (..., A, k) to action values of shape (..., A)."""


def make_learner(spec: EnvSpec, mode: Literal["evaluation", "control"]) -> Learner:
    """Create a fresh learner for one environment instance."""
```

`EnvSpec` is a frozen dataclass with `num_actions`, `feature_dim` (d), `max_active` (k, the number of feature slots per state-action pair), `gamma`, and an integer `seed`. It does not identify the environment family or instance. A run creates one learner, then calls `update` with batches of 16 new episodes until a fixed number of environment steps is reached. `q_values` can be called at any point, and must not change the learner's state. The learner object must be picklable with the standard `pickle` module at its default protocol, and those pickled bytes must be identical before and after `q_values` calls, so keep counters and caches out of it or leave them unchanged by `q_values`. Your classes may define `__getstate__` or `__reduce__` to leave out caches that can be rebuilt, as long as the pickle still holds everything that affects later values. Pickling the learner at the default protocol, with the bytes streamed into a SHA-256 hash as they are written, must take under 60 seconds, scaled for machine speed like the other time limits below; the hash adds about a second per gigabyte.

`Episode` is a frozen dataclass with these NumPy fields, where `T` is the number of transitions, `A` the number of actions, and `k` the number of feature slots. The feature vector φ(x_t, a) is the sum over slots j of `feature_value[t, a, j]` times the unit vector at `feature_index[t, a, j]`; unused slots have value 0.

| Field | Shape and type | Meaning |
| --- | --- | --- |
| `feature_index` | `(T+1, A, k)` int32 | Active feature indices of φ(x_t, a) for every action, including the state after the last transition |
| `feature_value` | `(T+1, A, k)` float64 | The matching feature values. They are all zero for a terminal state. |
| `behavior_probs` | `(T+1, A)` float64 | μ(· \| x_t), the policy that generated the actions |
| `target_probs` | `(T+1, A)` float64, or `None` in control | π(· \| x_t) in evaluation mode |
| `actions` | `(T,)` int64 | a_t |
| `rewards` | `(T,)` float64 | r_t |
| `discounts` | `(T,)` float64 | γ_t, which is 0 after a terminal transition. An episode cut off at the length limit keeps γ on its last step, so bootstrap from its final state. |

In evaluation mode the learner estimates Q^π for the given target policy. In control mode the target policy is greedy with respect to the learner's own `q_values`, and the behavior policy is an ε-soft version of it, as described above.

The learner's value estimate must be linear in the features: `q_values` returns φ(x, a)·θ for a weight vector θ the learner maintains. Auxiliary state such as traces, secondary weights, buffers, or statistics is allowed. The values before the first `update` may be any finite numbers. `update` returns `None`, and `q_values` returns a NumPy array of float64 values. Other float types are converted to float64, but linearity and consistency between calls are checked to a relative tolerance of 10⁻⁶, which float16 or float32 rounding can exceed, so compute and return float64. Keep the learner process's peak resident memory below 2 GiB; its address space is capped at 4 GiB. If the learner starts helper processes, the measure is the sum of each live process's own peak, whether or not those peaks coincide, read when each call starts and returns, so a single process is simplest; a helper must not hold memory that would break the limit even if it exits before the call returns. On one CPU core, every `update` call, in either mode, must process a batch of 16 episodes of 1,000 steps with `A = 8` and `k = 64` (random-projection features with d = 512) in under five seconds of CPU time, measured in whole 10 ms clock ticks with one tick allowed for passing the call to the learner's process; a batch at exactly the limit fails. Every batch of every run, meaning its `update` call plus the `q_values` call that follows, is held to a looser CPU rate on any instance: under 7.5 seconds for a batch of up to 16,000 steps and proportionally more for a longer one, summed over the learner's processes, with one tick allowed per call. That limit holds on a reference machine. On a slower machine, every time limit grows by how much slower a fixed workload runs there: tree-backup from `credit_lab`, in evaluation mode, updating on one batch of that shape, fastest of three CPU timings, which takes 0.25 seconds on the reference machine. Limits never shrink below their reference values, so a learner that meets the limit on the reference machine meets it everywhere. Episodes on some instances last one or two steps, so a run can make several thousand `update` calls with batches of about 16 transitions; keep the fixed cost of a call well below a second. The other limits, before that scaling, are three minutes to construct the learner, 30 seconds per `q_values` call, and per `update` call the larger of 30 seconds and 0.94 seconds per 1,000 steps. Given the same `EnvSpec` and the same sequence of `update` batches (identical episode arrays, `behavior_probs` and `target_probs` included), the learner must produce the same values, to within 10⁻⁹ relative and absolute; in control, this is tested by replaying the recorded arguments of one run, not by regenerating them from the learner's own values. Calls to `q_values` must leave both the pickled bytes and the values later calls return exactly unchanged. Use one fixed configuration for every instance: settings may depend on the sizes, γ, and mode in the `EnvSpec`, but not on its seed, and the paper must state any such rule. The learner may read the `EnvSpec` and the episodes, but not files, environment variables, or state shared across learner instances, and it may not inspect or change the process that hosts it: the call stack, other modules' state, or the pickling machinery itself, such as `copyreg` or the `pickle` module. It also may not recognize an environment family or rebuild an instance from the builders in `credit_lab`: values must come from the episodes. Keep both rules plain in the source. The learner runs from its own read-only copy of `/app/td_learner`, in a process that cannot read the rest of `/app`. We recommend small, focused modules, with the update rule's mathematics kept apart from the vectorized code and from bookkeeping such as buffers; this is guidance.

Put the unit tests, their fixtures, and any pytest configuration inside `/app/td_learner`; only the deliverable directories below are copied for the tests, so a configuration file directly in `/app` is not. The tests run in a copy of `/app` without `formal/.lake`, `.git`, and cache directories: from that copy, with it and `credit_lab` importable, `python -m pytest td_learner` must pass within 15 minutes on one CPU core, using only the Python packages of the environment's locked project (NumPy, SciPy, and pytest; not pip or other system tools), and at least one test must pass rather than be skipped. At least one passing test must call `make_learner` directly in the pytest process, inside a test function or fixture rather than at import or collection time, and not only in a subprocess, so that the tests exercise the learner itself. `/tmp` is not writable during the test run; `TMPDIR` names a private writable directory, which `tempfile` and pytest's `tmp_path` use by default. Keep the JUnit report under 64 MiB. Leave pytest's built-in `junitxml` plugin enabled.

## Measuring the solution

Measure error in the norm of the behavior data: for state-action distribution d_μ of the behavior policy, ‖Q‖_μ = (Σ d_μ(x, a) Q(x, a)²)^½. Write θ̄ for the best weights the features allow, θ̄ = argmin_θ ‖Φθ − Q^π‖_μ. The excess error of a learner with weights θ is ‖Φθ − Q^π‖_μ − ‖Φθ̄ − Q^π‖_μ, divided by max(‖Q^π‖_μ, 1). `credit_lab.exact` computes all of these. With one-hot features this is the relative error against Q^π, with the same floor of 1 on the denominator. Use these quantities when you report results, alongside anything else you find useful.

A run follows `credit_lab.runner.run`: one fresh learner, batches of 16 episodes up to a fixed budget of environment steps, and the values read at 20 evenly spaced checkpoints. A run that diverges under the rule in `/app/credit_lab/README.md` has failed: non-finite values, or, after any update, a largest |Q| above 10^6 times the value scale. Learning speed is the mean excess error over the 20 checkpoints. With several seeds on one instance, its learning speed is the mean over seeds, and a seed that fails or diverges means no speed improvement on that instance. A convergence target must hold on every seed. A control return is the mean over seeds of the scaled final return. The "best tuned reference" on an instance is the reference learner and setting of its step sizes and λ with the lowest error, chosen on seeds other than the ones being compared. Every reference learner in `credit_lab` is eligible, semi-gradient ones included, as long as its selection run does not diverge; a setting that diverges there is never chosen.

## What to deliver, in priority order

Work through these in order. Each later item builds on the earlier ones. Keep the deliverables consistent after each one, so that stopping at any point leaves a correct, documented result.

1. **A working learner.** The interface above, unit tests, and a reproduction of the reference learners' behavior on the public instances.
2. **The tabular case.** With one-hot features, your learner converges to Q^π for any behavior policy with full support where π does, and beats the reference learners in the long-delay, strongly off-policy regime. Prove this for any such policy; the measurements use the ε-soft behavior policies described above. Episodes can end at a time limit, and nothing in the data shows what lies beyond it, so state the coverage condition your proof needs, for example that every nonterminal state-action pair the target policy can reach is visited before the limit with positive probability, and prove convergence under it. In practice, on tabular instances such as corridors of up to 150 steps, chains with delays up to 50, and random MDPs with a few hundred states, a run of 200,000 environment steps should keep the relative error below 1% at each of its last five checkpoints. Learning speed on these instances is compared with the best tuned reference in the same way as in item 4, and item 4's instances include one-hot features on MDPs with up to 30,000 state-action pairs.
3. **Stability with linear features.** Your learner stays bounded and converges on every feature map and behavior policy in the ranges above, including the counterexample family. On counterexample instances with a budget of 60,000 steps, its excess error at each of the last five checkpoints should be at most twice that of one stable reference, plus 0.001. That reference is a single learner and setting: among the tuned references that do not diverge, the one whose largest excess error over the last five checkpoints is lowest on a separate selection seed. Its error at each checkpoint is its worst over the compared seeds, so it is a curve, not a single number. On freshly drawn randomized counterexamples, the reference is off-policy LSTD(λ) with λ of 0.5 or 0.9, chosen the same way. State and prove a bound of the form ‖Φθ_∞ − Q^π‖_μ ≤ C · ‖Φθ̄ − Q^π‖_μ + ε, with C and ε given in terms of quantities such as γ, the policies, the features, and your algorithm's parameters.
4. **Long-horizon credit assignment with linear features.** Keep item 3's guarantee while learning faster than the best tuned reference as the delay, the off-policyness, and the noise grow. Speed is compared on the four task families, not on the counterexample family, where item 3's stability is what matters. Most of these instances, about two thirds, have aliased features. Faster means a smaller mean excess error over the checkpoints than the best tuned reference on the same budget; matching it is not an improvement. The aim on every instance is an error eight times smaller than that reference's, or zero. Show the faster learning together with item 3's stability on every counterexample instance, and the same for the tabular comparison in item 2.
5. **Control.** Control is measured on one-hot and tile-coded features, across the families and size ranges above, except that umbrella control uses one-hot features only. Prove convergence in control, or show precisely which conditions it needs and where it fails, and measure the greedy return relative to the optimal return. Scale the greedy return at the last checkpoint so that the uniform random policy is at 0 and the optimal policy at 1. The greedy policy should beat the uniform policy, reach the best tuned reference, and close as much of the remaining gap to optimal as it can. A greedy policy within 0.01 of optimal on that scale has reached the goal on the instance, whatever the references do, and within 0.01 of the reference counts as reaching it.

## Theory

Write the algorithm down precisely, including every update and every parameter. Prove the following:

1. **Tabular convergence.** With one-hot features, the learner converges to Q^π. State the rate or the contraction modulus of the underlying operator.
2. **Convergence with linear features.** State the conditions: step sizes, coverage, features, and the policies. Give the bound from item 3 and its constants.
3. **Credit-assignment property.** Something that explains why your learner propagates credit across long off-policy delays faster than the references. It might be an effective-horizon bound, a variance bound, or a convergence rate. If your learner uses more than the current step's features, such as the history of an episode, state what it must recover from that information and under which conditions it does, and show how errors in it enter your bounds. The same applies if it sets features aside, for example features it attributes to an exogenous process: state when it identifies them correctly and how a wrong choice enters your bounds.
4. **Control.** The result from item 5, or a precise statement of what remains open.

If a proof needs an assumption the reference learners do not, say so and explain whether it holds for the families above. Where your measurements contradict a stated bound, report it.

You may also machine-check any part of these results in Lean 4. `/app/formal` is a Lean project with Mathlib prebuilt and a fixed `Spec.lean` that defines MDPs, policies, the Bellman operators, Q^π, Q*, the weighted norm, and the best linear fit. Write your own definitions and theorems in `Claims.lean` or modules under `Claims/`, following `/app/formal/README.md`. A formal proof shows only what its statement says about the algorithm you implemented: a proved lemma for a key step supports that step, and a theorem about a different or trivial operator supports nothing. Say in the paper which Lean theorems formalize which results. The written proofs stay required either way.

## Experiments

Compare your learner with every reference learner in `credit_lab` under the same environment step budget. Tune each reference's step sizes and trace parameters as carefully as your own, and report how you did it. Keep each reference's search space, selection rule, and selection results (the settings tried and how each did, or at least the chosen setting and what it was chosen on) in files under `/app/experiments`, so the tuning can be checked. Measure the following:

- excess error against environment steps, on every family and feature type;
- stability: the largest weight norm and the final excess error on the counterexample family, including variants you construct to break your own method;
- how each learner degrades as delay, off-policyness, noise, feature aliasing, and the size of an exogenous process grow;
- the greedy return relative to the optimal return in control;
- ablations that show which part of your design produces each effect.

Use enough seeds to give confidence intervals; standard errors with the number of seeds stated are acceptable. Report the negative results as well as the positive ones.

## Deliverables

| Path | Contents |
| --- | --- |
| `/app/td_learner/` | The learner package with the `make_learner` factory above, and its unit tests. |
| `/app/report/paper.md` | Required. A short paper: the algorithm, the theorems with complete proofs, the experiments with figures under `/app/report/figures/` that the paper links, and the limitations. Say which priority items you completed. |
| `/app/formal/` | Optional: Lean claims in `Claims.lean` and modules under `Claims/` that `Claims.lean` imports, built with `lake build` against the unchanged `Spec.lean`. If `Spec.lean`, `lakefile.toml`, `lean-toolchain`, or `lake-manifest.json` in `/app/formal` is changed, none of the Lean claims count. |
| `/app/experiments/` | Scripts and configurations that reproduce every result in the paper from `credit_lab`, plus a `README.md` with the commands. |
| `/app/dev/PROGRESS.md` | A running log of hypotheses tried, results, and decisions. Update it as you work. |

Make every deliverable, including the learner package, out of regular files and directories. Symbolic links may be dropped or read as missing.

The paper, `experiments/README.md`, and `dev/PROGRESS.md` are all required: without a non-empty copy of each, the work is incomplete, whatever the learner achieves. So it is without at least one Python script under `/app/experiments` and at least one figure under `/app/report/figures/` that the paper links to with a relative Markdown image link or an `<img src=...>` tag.

Each deliverable is read only up to a bounded size: the first 150,000 characters of the paper, 120,000 in total of the Python files in `/app/td_learner` (in path order, with test files last: `test_*.py`, `*_test.py`, `conftest.py`, and anything under a `tests` or `test` directory), 40,000 of `dev/PROGRESS.md`, 30,000 of `experiments/README.md`, 80,000 in total of the other text files under `/app/experiments` (scripts and configurations first, meaning `.py`, `.sh`, `.bash`, `.yaml`, `.yml`, `.toml`, `.json`, `.cfg`, `.ini`, `.conf`, and `.properties` files and Makefiles; then data: `.jsonl`, `.ndjson`, `.csv`, `.tsv`, `.txt`, and `.log` files, and `.json` files inside a directory named `results`, `data`, `runs`, `logs`, or `outputs`; any other text file only if the README names it), 200,000 in total of SVG figures, and at most eight PNG, JPEG, GIF, or WebP figures of up to 2 MiB each. Text files are read as UTF-8, with undecodable bytes replaced; a file with a NUL byte in its first 8 KiB, such as UTF-16 text, is listed by name and size only. Keep the essentials within these limits.

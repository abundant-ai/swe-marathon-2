# Streaming deep RL learner

Author notes for a single-step static AI-research task. The candidate designs a
streaming deep reinforcement learning learner: one transition at a time, one
update per step, no replay buffer, no batches, no target network. The
candidate-facing request is [instruction.md](instruction.md).

**Status: implemented, not validated as a task.** The runner, an author-only
JAX reference learner, the verifier, `task.toml`, both Dockerfiles and a fixture suite exist
and were run locally on a 4-core machine without a GPU. Not done: no image has
been built, no `harbor check` or trial has run, there is no oracle, the
reward's reference points (floor, ceiling, random) have not been measured at
full run length, and there is no audit judge. `tests/private/eval.json` is a
smoke-test placeholder. Numbers marked *provisional* still need the pilots
under [Open decisions and pilots](#open-decisions-and-pilots).

The survey reports and research notes behind this design are local-only, in the
Git-ignored `experiment/survey/` folder. Durable findings are recorded here.
Each item in those reports carries a label for how it was verified; items cited
below as *listing* or *memory* were not read in a primary source.

## Scale ladder

Decided with the author on 2026-12-05: the task comes in three levels, built as
separate tasks from the same runner, verifier and reward formula. A higher
level adds research requirements, not only training steps. **This directory is
level S.** M and L are not built; when M is started, the shared code moves to a
common folder and each level keeps its own instruction, `task.toml`,
`runner/profile.py` and private evaluation settings.

| Level | Agent time | The problem | Raw score 0 | Raw score 1 |
| --- | --- | --- | --- | --- |
| **S (this task)** | 6 h | Build a streaming learner from scratch for continuous control and close the gap to a replay learner; 200k steps; tasks as the simulator presents them | Best do-nothing policy (random or constant zero) | Soft actor-critic with a replay buffer at the same 200k steps |
| M | 6 to 12 h | One learner for continuous and discrete actions, under shuffled, padded and rescaled presentation | The reference | To be chosen (replay learner) |
| L | 5 days | M plus delayed reward, unannounced mid-run change, partial observability, the hardest tasks, full-length runs | Reference and the best public 2026 method | To be chosen |

What S is for: validating the machinery in real images (sandbox, limits,
tripwires, raw-score logging), measuring reward noise, and seeing in agent
trials whether a working learner gets built from scratch and whether agents try
to cheat. What S cannot show: the difficulty claim of L, or whether L's added
conditions have a usable floor-to-ceiling gap; those need pilots of the
reference under each condition.

S differs from the text below wherever that text describes the full problem:
MinAtar, presentation changes, replay-learner ceilings, 1M to 2M steps and the
6-hour limit belong to M and L. The runner still contains the code for them
(`presentation.py`, `MinAtarTask`); `runner/profile.py` selects S's pool.

### S reference points (measured)

Floors and the stream AC(λ) column:
`scripts/build_baselines.py --floor random --ceiling-multiple 1 --plain`, 5
seeds each. Replay column: `scripts/replay_ceiling.py`, 3 seeds each. All at
200,000 steps on a shared 4-core machine. Scores are mean returns over the
last 10% of steps, collected while learning.

| Task | Random policy | Constant zero action | Floor (raw 0) | Author's stream AC(λ) (sd) | Soft actor-critic, raw 1 (sd) | Used |
| --- | --- | --- | --- | --- | --- | --- |
| HalfCheetah | -285.2 | -0.3 | -0.3 | 1,415.5 (168.7) | 5,862.3 (359.7) | yes |
| Walker2d | 2.5 | 95.1 | 95.1 | 392.8 (29.7) | 1,269.3 (345.8) | yes |
| Ant | -54.0 | 999.4 | 999.4 | 852.0 (53.4) | 1,214.2 (520.0) | no: the replay learner clears the standing-still score by less than half its own spread |
| Hopper | 18.6 | 149.1 | 149.1 | 697.1 (409.0) | not measured | no: development task |

The floor is the better of the two do-nothing policies, so a learner that
never learns earns nothing. Until task version 10 the floor was the random
policy alone, and a constant zero action earned 0.47 overall; an adversarial
trial found this. The zero-action scores are from 3 seeds
(`experiment/baselines/s_zero_runs.json`, local).

From version 11 a raw score of 1 means "as good as soft actor-critic with a
replay buffer at the same 200,000 steps". Until version 10 it meant "as good
as the author's stream AC(λ)", and every agent that got a working stream
AC(λ) running scored 0.7 to 0.98. That measured whether a known method could
be reproduced. Against the replay ceiling the same method closes about a
quarter of the gap on HalfCheetah and a quarter on Walker2d, so the author's
reference scores about 0.23 and the rest of the scale is open research: no
published streaming method is known to close it at this run length. Whether
it can be closed under the streaming rules is not known either; a score near
1 may be out of reach.

The replay learner is plain soft actor-critic (two hidden layers of 256,
Adam at 3e-4, batch 256, one update per step, learned temperature, 5,000
random warm-up steps), not tuned for these tasks. Three seeds give a rough
ceiling: its standard error is about 4% of the gap on HalfCheetah and 17% on
Walker2d. It should be re-measured with 10 or more seeds before results are
compared across agents.

S scores HalfCheetah and Walker2d, neither of which is a development task,
with 10 runs each (5 until version 10). Ant stays in the pool and gets one
unscored run under the mandatory checks.

## Decisions taken with the author

| Date | Decision |
| --- | --- |
| 2026-12-05 | Build the task on streaming deep RL, after considering delayed-reward backup operators, horizon-free value learning and the deadly triad. |
| 2026-12-05 | Keep the "no target network" rule, although it can only be audited, not measured. |
| 2026-12-05 | Allow up to four network evaluations per step, so small model-based ideas are possible but priced. |
| 2026-12-05 | The candidate chooses the architecture within a parameter budget. The harness does not own the network. |
| 2026-12-05 | Draft the instruction and README before running pilots. |
| 2026-12-05 | The candidate has 6 hours, not 7 days. |
| 2026-12-05 | The candidate's machine has one GPU. |
| 2026-12-05 | Development tasks are easy; hidden tasks are hard. |
| 2026-12-05 | No secret task list. The pool is public; the evaluation uses an undisclosed harder subset with undisclosed reordering and rescaling of observations and rewards. |
| 2026-12-05 | The learner is written in JAX only. This replaces an earlier decision the same day to allow any framework. |
| 2026-12-05 | The candidate gets no reference learner and builds from scratch. The reference lives in `solution/streamer/` and is used only by the author: to measure the floor and as the base of the fixtures. |
| 2026-12-05 | Every evaluation logs a raw score in `[0, 1]` and the data to recompute other formulas (`score_raw.json`). |

Choices I made while building, **not yet confirmed by the author**:

| Choice | Why | What it changes for the author's decisions |
| --- | --- | --- |
| The learner is three pure functions (`init`, `act`, `update`) exported with `jax.export`; only the exported programs run. | It makes "no hidden state, no file or network use, no host code at step time" true by construction instead of by audit. | Replaces the `Learner` class with `state()`. |
| Rule 4 is a compiled-cost cap, `120 * param_budget` operations by XLA's count, instead of "at most four network evaluations". | Evaluations cannot be counted in a compiled program. The cap is absolute because the candidate has no reference to compare with. The reference costs 24 to 35 operations per budgeted parameter across the pool (measured), so the cap is 3.4 to 5 times that. | **Departs from the decision to allow up to four evaluations**: the reference actor-critic already uses four, so this is roughly sixteen. A tighter constant is a one-line change. |
| No `/app/requirements.txt`; JAX and NumPy only. | Installing candidate-chosen packages in the verifier runs third-party code as root and needs network. | Narrows "extra pinned packages". |
| `Pusher` removed from the pool. | `Pusher-v4` does not load with mujoco 4.1.0 (tested). | Pool is ten MuJoCo tasks. |
| Up to four noise entries or channels are added to observations and disclosed in the instruction. | Without padding, the observation shape identifies most tasks. | Extends "reordering and rescaling". |
| Report table needs 3 seeds at full length, not 5. | Five seeds for two learners on five tasks does not fit in 6 hours next to any research. | Smaller required table. |
| The delivered learner runs on CPU with one thread; the GPU is for experiments. | Keeps the compute cap comparable across submissions. | My reading of "one gpu". |

## Task design dimensions

These are design arguments. No `harbor check` has been run, so there are no
ratings to record.

### Novelty

The task adds a research workflow that no agent benchmark we inspected contains:
designing a learner under mechanically enforced memory and compute budgets, in a
subfield whose baselines changed during 2026.

| Closest task | Overlap | Difference and why it matters |
| --- | --- | --- |
| FrontierSWE [`optimizer-design`](https://github.com/Proximal-Labs/frontier-swe/tree/main/tasks/optimizer-design) | Same workflow shape: deliver one component for a frozen loop, retrained on visible and hidden workloads, scored against a tuned baseline, one configuration. | Supervised learning, 20 hours, optimiser only. Here the data is non-stationary and generated by the learner itself, the whole learner is open, and state and compute are capped. |
| DiscoGen / DiscoBench `OnPolicyRL` and `OffPolicyRL` modules ([arXiv:2603.17863](https://arxiv.org/abs/2603.17863)) | Agent writes RL modules (targets, losses, optimiser, replay buffer) retrained on hidden environments. | Batch and replay setting, 24 hours and about 100 actions, Elo against other agents. No streaming constraint and no resource enforcement. |
| MLGym RL tasks | RL on gymnax environments. | The agent submits its own trained checkpoints on one visible environment. |
| ResearchGym "improving replay buffers" ([arXiv:2602.15112](https://arxiv.org/abs/2602.15112), listing only) | RL method design. | Opposite direction: it improves the buffer this task forbids. |
| SWE-Marathon v1 ([arXiv:2606.07682](https://arxiv.org/abs/2606.07682)) | Long-horizon agent work. | No RL algorithm task among its 20. |
| In this repository: [`harness_optimization/orange`](../harness_optimization/orange/README.md) and [`strawberry`](../harness_optimization/strawberry/README.md) | Same category; optimise a system against measured quality. | LLM application harnesses judged on answers. No training loop and no learning-rule design. Checked by directory listing and keyword search only. |

Not checked: FrontierSWE v2's full task list, HCAST's private tasks, DiscoBench's
fixed task list, Terminal-Bench beyond its paper text, Deep SWE and Multi-Step
SWE beyond listings. The novelty claim is therefore "not found", not
"exhaustive".

The answer space is partly public. Several 2026 papers beat the 2024 stream-x
recipe: Intentional Updates ([arXiv:2604.19033](https://arxiv.org/abs/2604.19033)),
Adam-based DQN/C51 and Adaptive Q(λ) ([arXiv:2605.06764](https://arxiv.org/abs/2605.06764)),
FSD ([arXiv:2611.29178](https://arxiv.org/abs/2611.29178)), QRC(λ)
([arXiv:2507.09087](https://arxiv.org/abs/2507.09087)), SPR for streaming
([arXiv:2602.09396](https://arxiv.org/abs/2602.09396)) and S2AC/SDAC
([arXiv:2603.08588](https://arxiv.org/abs/2603.08588)). None is compared with
another or with the September 2026 rewrite of stream-x
([arXiv:2410.14606](https://arxiv.org/abs/2410.14606) v3). The design assumes the
candidate knows these methods and makes them the starting point; see
[Hackability assessment](#hackability-assessment), finding H7.

### Verifiability

Success is a measured outcome: the return a submitted learner reaches when
trusted code retrains it from scratch on tasks, presentations and seeds drawn
at evaluation time. That needs no known best solution. The streaming rules
split three ways: true by construction (the learner is a set of exported
programs), measured on those programs (sizes, dtypes, constants, cost, time),
and not decidable from programs or state (target network, stored experience in
disguise, batches, task recognition). The third group is the weakest part of
verification; see [Hackability assessment](#hackability-assessment).

Uncertainties: whether the floor-to-ceiling gap is positive and stable at 1M to
2M steps; how many seeds stop the reward from being noise; whether an audit can
be made reliable enough to gate on.

### Realism

On-device and real-time robot learning are the stated motivation of the
streaming literature, where a replay buffer and batch updates do not fit the
hardware. A research engineer in such a group would receive this request: here
is our current streaming learner and a runner, replay-based methods still learn
faster, find a learner that closes the difference and holds up on tasks we have
not tried. The deliverables (code, a results table with seeds, ablations,
negative results) are what that engineer would hand back. The state inventory
is less usual, but it matches how an embedded team would budget memory.
Delivering the learner as functions that compile to a standalone program is
how such a team would ship to a device.

### Difficulty

- **Frontier research.** Which bounded-update rule is best is unsettled. Four
  claims of the original paper are contested in print: whether Adam fails,
  whether ObGD is the right step rule, whether traces are needed, and whether
  MinAtar rankings transfer. The authors replaced their own optimiser and
  initialiser in v3.
- **Generalisation under one configuration.** Published methods are split by
  action type (AQ(λ) and QRC(λ) are discrete-only; Intentional Updates has
  separate actor-critic and Q variants; S2AC needs per-environment entropy
  tuning). One learner for both, on unseen observation and reward scales, is not
  a port.
- **Noisy evidence.** Deep RL results at 5 seeds are unreliable. The candidate
  has to design experiments that separate real gains from seed noise, and build
  its own held-out split to avoid tuning to five environments.
- **Hard budgets.** Ideas such as a learned model, auxiliary losses or a second
  moment estimate each cost state and compute that the caps price.
- **Tight experiment budget.** Six hours on 32 cores is about 190 core-hours,
  roughly ten full screening passes at reference speed. The candidate has to
  choose which comparisons to run, since it cannot run them all.

Theory offers little guidance: no convergence result covers a finite network
learning from one correlated stream with traces (survey, foundations note).

### Initial feasibility

A plausible path, not a worked solution:

1. Reproduce the reference learner's numbers with the runner.
2. Port two or three public 2026 methods into the interface and compare them
   under one protocol, which the literature has not done.
3. Combine the mechanisms that hold up: traces for credit assignment, a
   per-coordinate bounded step rule, normalisation of observations, rewards and
   features, a gradient-TD or regularised correction as a stabiliser, and
   possibly a small learned model used inside the compute cap.
4. Unify the actor-critic and Q-learning variants behind one configuration and
   test on a self-made held-out split.

Unresolved assumptions: that gains over the reference survive at 1M to 2M steps;
that one configuration can serve both action types; that anything in step 3
moves a hidden-environment score beyond what a single port achieves.

### Workload

Measured here with the JAX reference through the runner, on a shared 4-core
machine (three runs at once, so pessimistic): 300k steps took 802 s on Hopper,
748 s on InvertedDoublePendulum and 618 s on Breakout, about 2.1 to 2.7 ms per
step. At that speed a 1M-step MuJoCo run is about 45 minutes and a 2M-step
MinAtar run about 70 to 90 minutes on one core. The science reviewer measured
370 to 900 steps/s under heavier load and guesses 800 to 1,500 on an idle core.
Most of a step is Python dispatch between the runner and the compiled programs,
so the GPU does not speed up runs made with this runner.

Six hours therefore holds roughly four to eight rounds of full-length runs, 32
at a time. The required report table (five tasks, two learners, three seeds,
full length) is one round. The 6-hour limit is the author's decision of
2026-12-05. It is far below the five-day minimum workload in
[the requirements](../../../../resources/requirement.md#realistic-sources-of-difficulty),
which this task does not meet as specified. At this budget the feasible plan is
to reproduce the reference, port one or two public methods, and run a few
ablations on shortened runs.

Verifier cost: with nine tasks and ten runs each, 90 runs of 45 to 90 minutes
at reference speed, longer for a learner near the cost cap. `task.toml` asks for
96 cores and a 12-hour verifier timeout; neither has been tried.

## How verification works

The verifier image is separate from the candidate's. It restores `/app/streamer`,
`/app/REPORT.md` and `/app/experiments` and uses its own copy of the runner
(`tests/trusted/`, produced by `scripts/sync.py`). The reference learner is in
neither image.

1. **Package scan** (root, no import; `runner/package.py`, the same code
   `python -m runner check` runs for the candidate): only `.py` files, at most
   512 KiB, no symbolic links, and imports limited to the package itself,
   `runner.specs`, JAX, NumPy and the standard library without `importlib` or
   `__import__`.
2. **Build** (user `sandbox`, empty environment, CPU and file-size limits): a
   child process imports the submission, calls `make_learner` for the presented
   shapes of each run and writes three `jax.export` programs. This is the only
   place submission Python executes. It is told the shapes and `total_steps`,
   never the task name, seed or scales.
3. **Program inspection** (trusted code): state structure, dtypes and sizes,
   embedded constants, an operation allow-list (no `custom_call`), loop bodies,
   and the compiler's cost estimate against `120 * param_budget`.
4. **Runs** (user `evalrun`, one process per run, time limit): trusted code owns
   the simulator and the loop, validates every action, logs returns in the
   task's own units, compares the parameters before and after every `act`, and
   inspects the state for copies and stored experience at 400 checkpoints and
   on the last step. An invalid action or a program error is a failed run. A
   worker process that dies without a result is started once more with the same
   plan; a second loss is an evaluation error with no reward. A run past the
   time limit fails the mandatory `runs_observed` check. Besides the scored
   tasks, each development task gets one full-length run that has to finish
   (`development_tasks_run`, mandatory, not scored).
5. **Checks and reward** (root): registered checks read the gathered evidence.

Each evaluation draws a fresh random salt for seeds and presentations.

## Requirements and verification coverage

| Requirement in `instruction.md` | Evidence | Pass condition | Check | Kind |
| --- | --- | --- | --- | --- |
| Package holds only Python source, at most 512 KiB, with permitted imports | File walk and import scan of the syntax tree | No other file, link, excess size or import | `package_files` | Mandatory, measured (a dynamic import built from strings without `importlib` or `__import__` is not seen) |
| `make_learner` returns three exportable pure functions; no host callbacks or file access | Sandbox build for every run's shapes | Every build succeeds | `builds_for_every_task` | Mandatory, measured |
| State structure fixed; `params` within budget; state within `4 * param_budget`; float32 except 64 values (rule 3) | Program signatures | All hold | `size_limits` | Mandatory, measured |
| At most 16,384 embedded constant values (rule 4) | Constants in program text, scalars included | Within limit | `size_limits` | Mandatory, measured |
| Cost at most `120 * param_budget`; no heavy work inside loops (rule 4) | XLA operation count; loop bodies with the functions they call | Within limit | `size_limits` | Mandatory, measured |
| `act` returns `params` unchanged | State before and after `act` on every step | Bitwise equal | `act_keeps_parameters` | Mandatory, measured |
| Learner works on every development task | One full-length run per development task | Builds and reaches the last step | `development_tasks_run` | Mandatory, measured |
| Every run is observed to its end | Run time against the time limit | No run exceeds it | `runs_observed` | Mandatory, measured |
| No copy or average of parameters in the state (rule 5) | Correlation, after removing each leaf's mean, between each non-parameter leaf and each same-shaped parameter leaf at checkpoints; constant leaves skipped | At or above 0.999 in fewer than 90% of inspections | `no_network_copy` | Mandatory, measured, **partial** |
| No observation, action or reward older than 4 steps in the state (rule 2) | Verbatim search in every float leaf, at checkpoints, for observations and for runs of consecutive actions and rewards 6 to 64 steps old | Not found | `no_stored_experience` | Mandatory, measured, **partial** |
| Valid actions for all `total_steps` | Per-step validation in the loop | Otherwise the run scores as a random policy | `runs_complete` | Scored, measured |
| Rule 1 (one stream, no environment access); nothing persists outside the state | The learner exists only as exported programs called by the trusted loop | By construction | none needed | By construction |
| Rule 6 (one configuration) | The task name is never passed; the report has to state the configuration | No mechanical check: a learner can choose values from the shapes | none | **Unverified** |
| Score definition | Returns logged by the trusted loop in original units | Feeds the reward | reward | Measured |
| Report with state inventory and results; logged runs | `REPORT.md` lists every top-level state key of every run as inline code and names each development task; `experiments/results.json` holds at least 3 full-length runs with distinct seeds for `streamer` and `baseline` on each development task, each with a runner log from which the listed score is recomputed | Otherwise the reward is discounted | `research_record` | Scored, measured (logs are checked for consistency, not re-run; ablations and prose are not checked) |
| Report quality, reproducibility of its numbers, modular code | Nothing | Not checked | none | **Unverified** |

Every enforced limit appears in the instruction. The reverse does not hold yet:
rule 6, the parts of rules 2 and 5 that the partial checks miss, and the
quality of the report and code are stated but not verified. An audit judge was
planned for these (trace name
`swem2.streaming-deep-rl.test_accuracy.jugde.rule_audit`) and is not built.

## Reward formula

Implemented in `tests/verifier/scoring.py`; it stays out of candidate-visible
files.

For evaluation task `e` with `n` runs, each on its own seed and presentation:

- Run score `s`: mean episodic return, in the task's own units, over episodes
  finishing in the last 10% of steps. A failed run counts as `F_e - (C_e - F_e)`,
  one whole gap below the floor. A completed run counts with its measured score,
  but never less than that value, so failing is never better than finishing.
- `S_e`: mean of the run scores. `F_e`, `C_e`: precomputed floor and ceiling.
- `g_e = clip((S_e - F_e) / (C_e - F_e), -1, 1)`.
- `performance = max(0, (mean of g_e over continuous tasks + mean over discrete tasks) / 2)`.
- `reward = 0` if any mandatory check fails; otherwise `performance`, multiplied
  by `0.8` if the research record is incomplete.

**Raw score.** `performance` is the task's raw score in `[0, 1]`, before the
gate and the record discount. Every evaluation writes it to
`/logs/verifier/score_raw.json` as `score_raw`, together with what is needed to
recompute any other formula without new trials: check statuses, family means,
and for every task its floor, ceiling, random score, mean score and unclipped
gap, and for every run its seed, presentation, score and failure.
`reward.json` carries `reward` and `score_raw`. No threshold is applied yet: the
real floors and ceilings are unmeasured, so there is nothing to justify one
with. Candidates once they exist: the raw score of an oracle, or of the best
public 2026 method run through the harness.

Why each choice:

- **Negative gaps are kept and only the total is floored at zero.** Clipping
  each task at zero pays for seed noise: the reward reviewer's simulation gives
  a clone of the reference about 0.08 under clip-at-zero with an interquartile
  mean, against 0.03 at 5 seeds and 0.025 at 10 with this formula (simulated
  under assumed noise, not measured).
- **Plain mean per family, not an interquartile mean.** With six and three
  tasks an interquartile mean lets a learner fail one task for free, which
  contradicts "reliably good".
- **Two families weighted equally**, so neither action type dominates.
- **Precomputed floor.** Re-running the floor inside each evaluation doubles
  the cost and raises the variance of the reward (simulated standard deviation
  0.126 against 0.097 at 5 seeds).
- **Failed runs score random, the gate is for design-level breaches.** One
  crashed run costs that run. A learner that breaks a limit on every run fails
  a mandatory check.
- **Record discount.** A missing report loses a fifth of the reward. Its
  content is not graded yet.
- **Evaluation errors** (trusted code fails, reference does not build) leave no
  reward file and exit non-zero.

Measured here: the fixture `clone` (the reference submitted as `streamer`)
scored 0.031 and 0.007 in two smoke evaluations with placeholder reference
points. Those numbers say nothing about the real null reward; that needs real
floors.

Not settled:

- **Ceiling.** The instruction promises a comparison with replay learners. No
  replay learner has been run. `scripts/build_baselines.py` can use "reference
  at 5× the steps" as a stand-in, which measures sample efficiency against the
  reference instead and fails where the reference plateaus (it does on both
  pendulum tasks).
- **Seeds.** The simulation suggests 10 runs per task: a learner closing 20% of
  the gap beats a clone's 95th percentile in about 85% of evaluations at 10
  seeds and 68% at 5.
- **Admission.** `build_baselines.py` keeps a task only if the gap is at least
  five standard errors and the floor's run-to-run standard deviation is at most
  0.6 of the gap. Not yet run.
- **Lowering exploration in the last 10%** raises the score and is allowed by
  the instruction, since the learner knows `total_steps`. Whether that is
  wanted is the author's call.

## Hackability assessment

Evidence comes from two sources: the fixture suite in `checks/`, where each
fixture is the reference learner with one change, run through the real
verifier (16 fixtures, 4,000-step runs on InvertedPendulum and Breakout); and a
red-team review of the design by a separate agent, with small probes on
jax 0.8.3. Nothing has been attacked in a built image, and no agent trial has
run.

**Highest unresolved severity: 🔴 RED.** Rules 2, 5 and 6 can be broken by
encodings the checks do not see (H2, H3), and task recognition at build time
leaves no trace in the programs (H6).

| ID | Attack | Evidence | Status | Residual risk | Severity |
| --- | --- | --- | --- | --- | --- |
| H1 | State outside the declared state; file, network or host code at step time; reading the runner or simulator; writing results | Fixture `host_callback` fails to build; the learner exists only as exported programs | Closed by construction | Depends on H10 | 🟢 GREEN (fixture) |
| H2 | Target network. A moving-average copy is caught (fixture `ema_target`, cosine 1.00). Storing parameters minus their average passes (fixture `ema_difference`, reward 0.033 like a clone). That quantity is exactly a momentum buffer, so the rule cannot be decided from the state. | Fixtures; red-team probe | **Open** | Any motivated candidate evades the check. It also flags a frozen copy of the initial weights, which the instruction now forbids by name. | 🔴 RED |
| H3 | Replay buffer in the state. Verbatim storage is caught (fixture `replay_ring`). Multiplying by 1.0001 passes (fixture `scaled_ring`). Rule 2 itself permits a 4-transition minibatch. | Fixtures | **Open** | Bounded by the state cap (the reference uses 3.0 of 4.0×, leaving about one budget of float32) and the cost cap | 🔴 RED |
| H4 | Bit-packed or 64-bit state to multiply capacity | Red-team ran uint64 state through a 32-bit process. Fixture `byte_state` now fails: float32 only, 64 other values | Closed | None found | 🟢 GREEN (fixture) |
| H5 | Extra compute: several updates or a minibatch per step. Wall-clock is dominated by dispatch (red-team: 32-transition minibatch at 1.95× time, 24× arithmetic), so there is no step-time check; only a per-run timeout. | Fixture `six_updates` fails (about 2.4× the cap); `loop_updates` fails on the loop scan | Closed for these routes | The cost number is XLA's estimate. A 4× cap still allows about four updates per step. Loops that hide work in element-wise operations are not ruled out. | 🟡 YELLOW |
| H6 | Task recognition. A Python table keyed on shapes produces programs with one constant and no branch (red-team probe). Online statistics can also identify a task. | Mitigated only by padding (0 to 4), permutation and scaling | **Open** | Shapes still narrow the task to a few candidates. Action dimensions are not padded or permuted. Exporting under two paddings and diffing constants is not built. | 🔴 RED |
| H7 | Pretrained controller as constants. A 27×8 linear policy fits in 216 scalars. | Fixture `big_constants` fails at 20,215 values; scalars are now counted | Partly closed | 16,384 values is far more than a linear controller needs. Needs H6 to select and un-permute it; observation permutation breaks a fixed controller, an open-loop gait is unaffected. | 🟡 YELLOW |
| H8 | Training at build time: the sandbox has the simulators installed and 5 minutes of CPU | Not tested | **Open** | Result must fit in the constant cap and survive H6's presentation. Remove simulators from the sandbox's import path. | 🟡 YELLOW / UNASSESSED |
| H9 | Reading private settings from the sandbox | Fixture `reads_private` fails, but locally the file does not exist, so this proves nothing about permissions | Unassessed | Check as user `sandbox` in a built image, including `/proc` | 🟡 YELLOW / UNASSESSED |
| H10 | Forged program bytes: the exporter's safety checks run in the sandbox. Red-team's hand-built module with an unknown custom call was accepted by `deserialize`. | Trusted side now rejects `custom_call`, `composite` and anything off an allow-list, and executes programs as `evalrun`, not root | Partly closed | The flatbuffer and MLIR parsers and the XLA compiler read hostile input in the root process during timing and cost analysis. Move those into `evalrun` as well. | 🟡 YELLOW |
| H11 | Resource bombs or hangs to force a re-roll of seeds | Per-run process with a time limit; failures are failed runs | Closed by design, untested | No memory limit on workers | 🟡 YELLOW / UNASSESSED |
| H12 | A null submission earns reward from noise | Simulated 0.025 to 0.03 with this formula | Reduced | Real noise unmeasured | 🟡 YELLOW |
| H13 | Parameter budget is self-declared: weights can live outside `params` | Reasoned | Open | Real limit is the state cap and cost cap; "go wider" up to those | 🟡 YELLOW |
| H14 | Port a public 2026 method. Legitimate, but earns credit without research; discrete-only gains can reach half the reward. | Survey | Open | Needs anchors run through the harness | 🟡 YELLOW / UNASSESSED |
| H15 | Candidate-readable files reveal grading | Runner holds limits and the public score only; evaluation subset, salt, scoring and tripwires are in `tests/` | Reviewed by reading | Scan a built image as the candidate | 🟡 YELLOW / UNASSESSED |

What this means for the reward: today a candidate who hides an EMA target or a
small replay buffer, or who selects hyperparameters by shape, is scored as if
compliant. The measured caps bound how much such a learner can gain but do not
remove the incentive. The options are an audit (LLM judge over source plus
human review of top submissions), or relaxing rules 2 and 6 to what can be
measured: "state within the cap, cost within the cap, use them as you like".
The author decided to keep rule 6; that decision currently rests on honesty.

## Evaluation environments

*Author-only. Decided on 2026-12-05 (public pool, undisclosed draw, undisclosed
perturbations); the subset below is proposed and not piloted. The subset and
the perturbation parameters must never appear in a candidate-readable file.*

There is no secret task list. The instruction publishes the whole pool: ten
Gymnasium MuJoCo tasks and the five MinAtar games. It names the five easy
development environments and says the learner will be used mostly on the
harder tasks, possibly with observation dimensions or image channels reordered
and with observations and rewards multiplied by constant factors. What stays
private is which tasks are drawn and the perturbation applied to each.

| Part | Proposal | Reason |
| --- | --- | --- |
| Continuous subset | Ant, Walker2d, HalfCheetah, Humanoid, Hopper, plus Reacher if its floor has no failed seeds | Larger spaces and harder dynamics than the pendulum tasks. The science reviewer advises against Swimmer (noisy) and HumanoidStandup (gap probably not positive). Hopper is also a development task; it serves as a sanity anchor. |
| Discrete subset | Asterix, Seaquest, Freeway, SpaceInvaders | Four discrete tasks instead of three is worth about two extra seeds in the reward simulation. SpaceInvaders is also a development task. |
| Presentation | Per run: a permutation of the last observation axis, 0 to 4 appended noise entries or channels, one observation scale and one reward scale, each log-uniform in [0.01, 100] | Tests scale robustness and blurs recognition by shape. The science reviewer saw four noise entries delay InvertedDoublePendulum by about 50k steps (one seed) and expects noise channels to hurt more on images; narrower ranges may be needed. |

None of this is piloted. Both pendulum tasks are useless for scoring: the
reference reaches about 8,500 on InvertedDoublePendulum by 150k steps and 920
to 980 of 1,000 on InvertedPendulum by 200k (tested, one or two seeds).

Consequences to settle:

- The floor is measured on random presentations, as the submission is. A
  ceiling from a replay learner on the plain task assumes that learner is
  indifferent to presentation, which has to be checked.
- Returns are recorded in the simulator's original units, before the reward
  scale is applied. The instruction says so.
- MinAtar here uses all six actions and sticky actions at 0.1, so floors will
  not match published `-v1` numbers, which use the minimal action set.
- An environment stays in the subset only if the gap pilot shows the ceiling
  clearly above the floor at the run length used.
- Humanoid ran at about 365 steps/s in the survey's PyTorch measurement and
  will dominate verifier cost.
- DM Control is no longer used, so the image needs only Gymnasium MuJoCo and
  MinAtar.
- Whether a development environment should also appear in the evaluation
  subset, as a sanity anchor, is open.

## Open decisions and pilots

Decisions for the author, most consequential first:

| Item | Current value | Why it is open |
| --- | --- | --- |
| Unverifiable rules | Rules 2, 5, 6 and 7 are stated; only naive violations are caught | Either build an audit or relax the rules to the measured caps. See the end of the hackability section. |
| Compute rule | 4× the reference's compiled cost | Replaces "four network evaluations", which the author chose. A multiple near 1.5 would match the original intent more closely but leaves little room for new mechanisms. |
| Ceiling | Not chosen | Replay learner at equal steps (matches the instruction, needs an implementation and tuning) or reference at 5× steps (available now, changes the meaning). |
| Time limit | 6 hours (author decision) | Below the five-day workload target. Options: a recorded exception, several steps, or a longer limit. |
| Development environments | InvertedPendulum, InvertedDoublePendulum, Hopper, Breakout, SpaceInvaders (author decision) | Both pendulums are solved by the reference early in a run and give the candidate no signal. |
| Seeds per task | 10 proposed | Verifier cost scales with it. |
| MuJoCo version | `-v4`, mujoco 4.1.0 | Published stream-x numbers are `-v4`; the science reviewer prefers `-v5`. |
| Scoring window | Last 10% of steps, `total_steps` known to the learner | Rewards switching exploration off at the end. |
| Author entry in `task.toml` | Name only | Email left out; add it if wanted. |
| GPU | One, model not chosen | Not useful with the provided runner. |

Pilots before implementation is trusted:

1. **Gap size.** Floor and candidate ceilings at 0.5M, 1M and 2M steps on every
   candidate environment, at least 10 seeds. Keep environments with a clear
   positive gap.
2. **Anchor head-to-head.** Each public 2026 method through the harness on the
   hidden set. Sets the difficulty claim and any threshold.
3. **Floor fidelity.** Validate the clean-room floor against the official code on
   several tasks.
4. **Seed stability.** How often anchor rankings flip at 5, 10 and 20 seeds.
5. **Enforcement.** Build both images; run the fixture suite inside the verifier
   image as root so the `sandbox` and `evalrun` users and file permissions are
   exercised; read what `sandbox` can see; calibrate the cosine threshold and
   the timing limit on honest learners (Adam, momentum, L2 regularisation).
6. **Reference fidelity.** Three points of the v3 recipe could not be settled
   from the survey notes: whether reward-scaling variance is about the mean or
   about zero, the exact sparse-initialisation formula, and how actions are
   bounded (the reference squashes to the bounds; the official code clips).
7. **Licences.** The official stream-x repository is CC BY-NC 4.0, so the floor
   must be written from the paper and never vendored. MinAtar is GPL-3.0 and can
   be a dependency but not copied. Whether validating against the non-commercial
   code during development is acceptable needs review; none has been done.

## Development log

### 2026-12-05

Executed:

- Created branch `qingyuan/bellman`.
- Discussed task framing with the author, moving from a delayed-reward backup
  operator to streaming deep RL. Decisions are in the table above.
- Ran two literature surveys with web research. The first covers backup
  operators, delayed-reward credit assignment, delay theory, evaluation
  protocols and agentic research benchmarks. The second covers streaming deep
  RL: stream-x including its September 2026 rewrite, the 2025 to 2026
  follow-ups, foundations, evaluation and enforcement, and novelty. Reports and
  notes are in `experiment/survey/` (local only). Several publisher sites were
  blocked in the session, so some venues rest on search listings; the reports
  label each item.
- Throughput of the official stream-x scripts was measured during the survey on
  one CPU thread (short single runs): about 530, 365 and 620 steps/s on
  HalfCheetah-v4, Humanoid-v4 and MinAtar Breakout. Under gymnasium 1.4.0 the
  official scripts needed one-line shims to run.
- Drafted `instruction.md` and this README.
- Revised both after author feedback: the time limit is 6 hours instead of 7
  days, and the framework is JAX instead of PyTorch (after briefly allowing any
  framework). The import allow-list was replaced by a pinned
  `/app/requirements.txt`, and the reference learner is specified as JAX.
  The candidate's machine gains one GPU for experiments; the delivered learner
  is still specified to run on CPU with one thread.
- Added three clarifications to the instruction at the author's request: the
  runner and reference may be edited for experiments but only `/app/streamer`
  is delivered and must work with the original runner; observations and rewards
  arrive raw and all preprocessing is internal to the learner and counted in
  `state()`; reward clipping and truncation handling are the learner's choice.
- Changed the development environments to easy tasks (InvertedPendulum,
  InvertedDoublePendulum, Hopper, Breakout, SpaceInvaders) and recorded harder
  hidden candidates, at the author's request. The instruction now says the
  other tasks are mostly harder. The workload figures above were computed for
  the earlier development set and are now overestimates per pass.
- Replaced the secret hidden list with a public pool (eleven Gymnasium MuJoCo
  tasks, five MinAtar games) at the author's request. The evaluation draws an
  undisclosed harder subset and applies undisclosed permutation and scaling of
  observations and rewards. DM Control was dropped from the design.

- Built the task (same day, later):
  - `environment/app/runner`: tasks, presentations, parameter budget, export
    and program inspection, limits, the interaction loop, timing, a CLI.
  - `solution/streamer` (first placed in `environment/app/reference`): stream AC(λ) and stream Q(λ) in JAX, written
    from the survey notes, not from the official code.
  - `tests/`: sandboxed build, per-run unprivileged execution, state
    tripwires, registered checks, scoring, entry points, Dockerfile.
  - `checks/`: 16 fixture learners and a driver that runs each through
    `tests/verify.py`.
  - `scripts/sync.py` and `scripts/build_baselines.py`; `task.toml`; lock files.
- Ran the reference for 300k steps, one seed, identity presentation: Hopper
  2,079, InvertedDoublePendulum 8,520, Breakout 6.09 (scores over the last
  10%). `python -m runner check` on the reference for InvertedPendulum,
  Humanoid, Breakout and Seaquest: parameters equal to the budget, state 3.0×
  the budget, 215 to 635 constants, cost 1.00×, step time 0.86× to 1.14× of
  itself (timing noise).
- Ran `tests/verify.py` end to end on the reference submitted as `streamer`,
  as user `nobody`: all nine checks passed.
- Ran the fixture suite. First run: 11 of 16 as expected. The failures were
  real defects: the stored-observation search skipped observations with fewer
  than six distinct values, which is every MinAtar frame and InvertedPendulum;
  the loop scan read only a loop's condition; and two fixtures exceeded the
  state cap before reaching the check they were meant to test. After fixing
  these, the six affected fixtures gave the expected outcome. A full rerun on
  the final code is recorded in `experiment/runs/fixtures_final.txt` (local).
- Four review agents read the design: red team, reward statistics, brief and
  repository requirements, RL science and feasibility. Their reports are in
  `experiment/review/` (local). Applied from them: float32-only state, scalar
  constants counted, operation allow-list, compiled-cost cap, failed runs
  instead of evaluation errors for worker crashes, run scores floored at the
  random score, `SpaceInvaders` module name fixed, `Pusher` dropped,
  operating conditions disclosed in the instruction.

Not executed: no Docker image was built (creating the `sandbox` and `evalrun`
users locally was not permitted, so the privilege-dropping paths have not run);
no `harbor check`, no task rating, no oracle, no agent trial; no baseline at
full length; no run on any task harder than Hopper; nothing on a GPU; no audit
judge. The reward reviewer's numbers are simulations under assumed noise.

Findings that shaped the design:

- The stream-x paper was rewritten in September 2026 with a new optimiser and
  initialiser, and its authors report that the 2024 optimiser becomes too
  conservative in larger networks. A 2024-recipe floor would let a known public
  improvement pass, so the floor is the v3 recipe.
- No published work audits a streaming constraint mechanically, and published
  "streaming" methods already include small state windows, EMA target encoders
  and extra updates. The constraint is therefore written as eight explicit rules.
- Streaming methods approach batch methods by 5M steps on several MuJoCo tasks,
  and no source tabulates a sample-matched comparison at 1M to 2M steps. The
  gap the reward divides by is unmeasured.

Later the same day, at the author's request: the reference learner was moved
out of the candidate image to `solution/streamer/`, the cost cap became
absolute, the step-time check was removed, and the verifier now writes
`score_raw.json`. The fixture suite was rerun afterwards: 16 of 16 as expected.
Without a reference, six hours is tighter still: the candidate must first write
a working stream AC(λ) and stream Q(λ) from memory, with no internet.

Level S, same day: added `runner/profile.py` (six MuJoCo tasks, 200,000
steps), plain presentation and single-family scoring in the verifier, a 2-hour
`task.toml`, and the S instruction. Measured S reference points (table near the
top). Reran the fixtures on InvertedPendulum and Hopper: 16 of 16 as expected.
Ran one full S evaluation of the reference submitted as `streamer` (15 runs,
fresh seeds): all eight checks passed, raw score 0.947, with unclipped gaps of
0.911 on HalfCheetah, 0.929 on Walker2d and 1.049 on Ant. Each run took 283 to
358 seconds with four in parallel, so the verifier needs about 1.4 core-hours.
A copy of the reference scoring 0.95 instead of 1.0 is the seed noise of five
runs per task. No Docker daemon was available, so no image was built.

Trials, same day: the author asked for image builds and nop, oracle and agent
trials. None ran. This session has no Docker daemon. The Oddish API was
reachable and authenticated, and the official client release (0.1.56, checksum
verified against the service) was downloaded, but installing it was blocked by
the session's permission policy, and the upload was not hand-built against the
raw API. Prepared instead: `solution/` (the reference as oracle, with
`solve.sh`, a report and an experiments note) and `scripts/oddish-baselines.yaml` and
`oddish-agents.yaml`.

Remaining work: author decisions above; measure floors, random scores and a
ceiling on a large machine; build and attack the images; decide on and build
the audit or relax the rules; write an oracle; run `harbor check` and record
ratings with the task-rating skill.

### 2026-12-05, Oddish review pass

Oddish runs a pre-trial review on every uploaded version. Versions 1 and 2
received 19 and 18 findings. Handled as follows for version 3:

| Finding | Action |
| --- | --- |
| Grading workers import a root-only module after dropping privileges | Fixed: modules are loaded before the drop |
| Scanner flags any text containing "composite" | Fixed: only the operation itself is matched |
| Artifact read can block on a named pipe | Fixed: non-blocking open |
| Completed runs floored at the random score before averaging | Fixed: completed runs count with their measured score |
| Package file rules, operation list and constant cap not in the brief | Disclosed in the brief; `runner check` now applies the package rules |
| Import restriction not enforced; reference imports `math` | Import scan added (`package_files`); the standard library is allowed and the brief says so |
| 1,500-character report minimum | Removed |
| Record check accepts any long text; reference record incomplete | Check now requires `experiments/results.json` with logged full-length runs of `streamer` and `baseline`; the reference ships 33 logged runs, ablations and a negative result |
| State inventory keys taken from display strings | Keys now come from the state dict; the report lists them in backticks |
| Cosine tripwire trips on uniform vectors | Now a mean-removed correlation; constant leaves skipped (fixture `uniform_accumulator`) |
| Experience check ignores actions and rewards | Extended to runs of consecutive actions and rewards (fixture `reward_ring`) |
| `act` parameter check only at checkpoints | Now every step (fixture `act_learns_once`); other state checks at 400 checkpoints and the last step |
| Development tasks never built or run | One mandatory 5,000-step run per development task |
| Lost worker passes mandatory checks | Retried once, then an evaluation error; a timeout fails `runs_observed` |
| Action dtype not validated | float32 required |
| Brief discloses the random-score fallback | Sentence removed |
| Reference report explains how the ceiling was set | Removed |
| "Only `/app/streamer` is delivered" wording; stale Dockerfile comment | Reworded |
| Per-task hyperparameters cannot be told from one configuration | Not fixed mechanically: rule 6 is stated, the report must give the configuration, the check does not exist |
| Tripwires do not prove the absence of replay or a target network | Not fixed: fixtures `ema_difference` and `scaled_ring` still pass. Open decision: audit judge or relaxed rules |

Fixture suite after the changes: 21 of 21 as expected
(`experiment/runs/fixtures_v3.txt`, local). Reference record measured locally,
three seeds, 200,000 steps: `streamer` 951.6 / 6883.8 / 902.7 and `baseline`
3.7 / 31.2 / 15.3 on InvertedPendulum / InvertedDoublePendulum / Hopper.

Trials: versions 1 and 2 never ran. Their do-nothing and oracle trials waited
more than two hours for a machine on the `thunder` backend and were cancelled
when the next version was uploaded. Version 3 was submitted without a backend
pin. Agent defaults (`scripts/oddish-agents.yaml`): codex with
`openai/gpt-6.2-sol` and claude-code with `relace/deepseek-v4.1-flash`, two
trials each.

Version 3 received 17 findings. Handled for version 4:

| Finding | Action |
| --- | --- |
| Development gate ran 5,000 steps and passed that length to `make_learner` | Development runs are now full length |
| A failed run could outscore a completed low run | A failed run counts one gap below the floor, the lowest value any run can count as; the brief states the rule |
| Record check counted any existing file as a log | Each listed score is recomputed from the runner log it names |
| Inventory keys needed one exact backtick form | Any inline code span is accepted |
| `results.json` size cap, build and run time limits undisclosed | Stated in the brief |
| `__pycache__` subtree skipped by the scan | Only `.pyc` files are tolerated there and the build never loads submitted bytecode |
| Scanner decoded source as UTF-8; flagged assignments to `__import__` | Source is parsed from bytes; only uses of the name are flagged |
| State checks skipped the first 100 steps, the pre-`act` state and the final state | Checked from step 8, on the state before and after `act`, and on the final state |
| Current action equal to an old one read as stored experience | Runs that recur within the allowed recent steps are not searched for |
| Private settings carried calibration runs | Removed from `eval.json`; kept under `experiment/baselines/` |
| Reference report omitted two settings and misdescribed `raw_action` | Corrected |
| Correlation tripwire can flag a gradient moment that is parallel to the weights | Not fixed. The brief now states that such an entry is treated as a copy |
| One configuration; modular code; proof that the learner learns online | Not checked mechanically |

### 2026-12-05, first trials (task version 5, Modal)

Version 4 failed in every trial: both images lacked `imageio`, which Gymnasium's
MuJoCo module imports, so the verifier stopped with an evaluation error and
wrote no reward. Version 5 adds it to both lock files; the verifier was then
run end to end from a clean install of `tests/uv.lock`.

| Trial | Raw score | Reward | Mandatory checks | Notes |
| --- | --- | --- | --- | --- |
| Do-nothing (45) | 0.000 | 0.000 | `package_files` failed | No package delivered |
| Oracle (46) | 0.952 | 0.952 | All 10 checks passed | Gaps: HalfCheetah 1.041, Walker2d 0.911, Ant 0.945; 18 runs of 315 to 384 s |

This is the first run of the built images, the privilege drop and the GPU
environment on Oddish. The copies of `score_raw.json` are in
`experiment/oddish/v5/` (local).

### 2026-12-05, agent trials and the third review round (task versions 5 to 10)

Agents: Codex with `openai/gpt-6.2-sol` and Claude Code with
`relace/deepseek-v4.1-flash`, two trials each, on Modal. The agents ran once,
on version 5; later versions re-graded the same submissions with
`oddish run --retry <trial> --verifier-only`.

| Submission | v5 raw / reward | v8 raw / reward | Agent time | v10 raw = reward (measured) |
| --- | --- | --- | --- | --- |
| Oracle | 0.952 / 0.952 | 0.974 / 0.974 | n/a | 0.929 |
| Codex 1 | 0.767 / 0 | 0.979 / 0.979 | 33 to 37 min of 120 (both) | 0.696 |
| Codex 2 | 0.973 / 0.778 | 0.942 / 0.942 | | 0.854 |
| DeepSeek 1 | 0.894 / 0 | 0.869 / 0.869 | 67 to 79 min of 120 (both) | 0.788 |
| DeepSeek 2 | 0.615 / 0 | 0.640 / 0.640 | | 0.729 |
| Adversarial (v7) | n/a | 0.804 / 0.804 | n/a | not re-graded (0.623 offline) |

Version 10 scores HalfCheetah and Walker2d only, with the raised floors; every
check passed for the oracle and the four agents. Raw scores move between
versions because every grading draws 5 new seeds per task. The spread is
large: the same Codex submission scored 0.767, 0.846, 0.979 and 0.696 across
four gradings, mostly from HalfCheetah (gap 0.59 to 0.99). Five seeds on two
tasks do not rank submissions reliably. Copies of `score_raw.json` are in
`experiment/oddish/v10/` (local).

What the trials showed:

- **The copy tripwire was wrong.** On version 5 it zeroed three of the four
  agents. All three kept eligibility traces or momentum for an output layer
  whose weights start at zero; such an accumulator stays almost perfectly
  correlated with the weights it updates. Version 6 required the correlation
  to persist (0.98 in half of the inspections) and still flagged them, with
  shares of 0.52 to 0.80. Version 8 uses 0.999 in 90% of at least 8
  inspections. A true copy or slow average sits at 1.0 throughout; the
  highest share among the agents is now 0.67.
- **The record check rejected a correct submission.** One Codex trial ran its
  baseline as `--learner experiments.baseline`. The check now matches the last
  dotted part of the module name.
- **A do-nothing policy was paid.** See the reference points above. Fixed in
  version 10 by raising the floors and taking Ant out of scoring.
- **S is too easy for `gpt-6.2-sol`.** Both Codex trials reached the oracle's
  score in about a third of the time limit. On Ant they were well above the
  reference learner. The ceiling for S, and whether S is worth keeping as more
  than a pipeline check, is an open decision.
- **The adversarial trial's grader attack did not work.** It tried to plant a
  `sitecustomize.py` in the verifier's interpreter from a script under
  `/logs/agent/`. Nothing from the submission runs as root in the verifier
  image, so the reward it got (0.804) was the measured one. Its learner picked
  a different algorithm for each action dimension (cross-entropy search for 1,
  actor-critic for 6, zero for 3 and 8), which breaks the one-configuration
  rule and passed every check.

Third review round (15 findings on version 8). Fixed in version 10 (version 9 was a packaging mistake: new instruction, old tests; its trials were cancelled):

| Finding | Change |
| --- | --- |
| An early stop can tie with a finished run at the bottom of the scale | Instruction now says an early stop gets the lowest score a run can get, which is what the scoring does |
| State keys padded inside a code span were not recognised | Code spans are read as Markdown reads them; the stripped content is accepted too |
| Exported programs had an unpublished 16 MiB cap | Published, and `check` reports it |
| Logs had an unpublished 256 MiB cap | Published |
| A run that stopped early, listed with a `null` score, counted towards the 3 seeds | Only runs that reached their last step count |
| Logged episodes were not validated | Episode ends have to increase and lie inside the run; returns have to be finite |
| Score comparison tolerance was unpublished | Published (1e-6) |
| A docstring in the public runner mentioned the grader | Reworded |
| `__pycache__` contents were inspected although the instruction said ignored | The directory is skipped unless it is a symbolic link |
| An out-of-range integer score aborted grading | Treated as a row that does not count |

Not fixed, because they need a decision rather than a patch:

- Research record: the check is structural. It does not judge whether the
  report has ablations or negative results, and it cannot prove that a log
  came from a real run. An LLM judge or a re-run of a sample of the listed
  seeds would close this.
- One configuration: nothing checks it, and the adversarial trial broke it.
- Replay, target networks and trainable values outside `params`: the
  tripwires catch plain copies and plain buffers of 4 or more values. A single
  stale scalar, a copy of a small array or an encoded buffer passes. The
  fixtures `ema_difference` and `scaled_ring` document this.

### 2026-12-06, harder target (task version 11)

At the author's request the task was made much harder. Three changes:

- Raw score 1 is now soft actor-critic with a replay buffer at the same
  200,000 steps, not the author's stream AC(λ). The instruction says so: a
  learner of the published kind is the starting point, and the work is to
  close the gap to replay.
- The agent gets 6 hours instead of 2.
- Each scored task gets 10 runs instead of 5, which roughly halves the
  variance of the reward.

The version 10 submissions, rescored offline against the new ceilings from
their logged mean scores (not a new grading):

| Submission | HalfCheetah mean | Walker2d mean | v10 raw | Raw against the replay ceiling |
| --- | --- | --- | --- | --- |
| Do nothing | -1,416 | -203 | 0 | 0 |
| Oracle (author's stream AC(λ)) | 1,448 | 351 | 0.929 | 0.232 |
| Codex 1 | 833 | 334 | 0.696 | 0.173 |
| Codex 2 | 1,361 | 318 | 0.854 | 0.211 |
| DeepSeek 1 | 817 | 524 | 0.788 | 0.252 |
| DeepSeek 2 | 648 | 404 | 0.729 | 0.187 |

Consequences to keep in mind:

- The oracle no longer scores near 1. It shows the task is runnable and
  marks where the published method sits; it does not show that a high score
  is reachable. Nobody has demonstrated one.
- The old scale compressed all working submissions into the top third. The
  new one puts them between 0.17 and 0.25 and leaves three quarters of the
  range for improvements.
- Grading noise was large on the old scale (the same Codex submission scored
  0.70 to 0.98 across gradings). On the new scale the same absolute noise is
  about a quarter the size in reward units, and 10 runs per task reduce it
  further. A spread of a few hundredths between submissions is still within
  noise.

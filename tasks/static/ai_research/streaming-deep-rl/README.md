# Streaming deep RL learner

Author notes for a single-step static AI-research task. The candidate designs a
streaming deep reinforcement learning learner: one transition at a time, one
update per step, no replay buffer, no batches, no target network. The
candidate-facing request is [instruction.md](instruction.md).

**Status: version 13 (version 12 frozen on 2026-12-09 after three development rounds, plus one verifier fix on 2026-12-10) (Oddish task `swe-m2_ai-research_streaming-deep-rl-c0d3fd54`). The oracle scores raw 0.575 on a fixed 102-run plan (twelve gradings; on other grading machines it has scored 0.583 and 0.514). One Claude Code session scored about 0.46 on an earlier plan and two on the final package scored 0 and 0.025; eight Codex sessions scored 0 to 0.17, seven of them using the whole six hours. See [Freeze and final checks](#2026-12-09-freeze-and-final-checks).**
There is one task and no scale levels. On 2026-12-06 the author decided to
drop the S/M/L ladder and keep a single task at the final difficulty: the
published streaming method is raw score 0, the pool has continuous and discrete
tasks, runs last 200,000 steps, and every run has shuffled, padded and
rescaled observations plus exactly one of three hard conditions: dropouts,
late rewards, or one unannounced change of the interface. The
agent has 6 hours and builds everything from scratch; the author's reference
learner is never given to it. See
[Version 12](#2026-12-06-one-task-at-the-final-difficulty-task-version-12) for
what changed and what is still being measured.

Versions 5 to 11 were the small-scale form of this task (clean MuJoCo tasks,
200,000 steps). Their design record and results are kept below because the
runner, the sandbox, the limits, the tripwires and the reward formula are
unchanged. Where older sections describe the pool, the run length, the
presentation or the reference points, version 12 supersedes them.

The survey reports and research notes behind this design are local-only, in the
Git-ignored `experiment/survey/` folder. Durable findings are recorded here.
Each item in those reports carries a label for how it was verified; items cited
below as *listing* or *memory* were not read in a primary source.

## Best solution so far

Decided with the author on 2026-12-06: development runs as a cycle. Every
graded submission, the author's reference and each agent's, is recorded in
[leaderboard.json](leaderboard.json) with its trial, raw score and checks. The
strongest validated one becomes the oracle (`solution/`) for the next round.
Validated means graded by the verifier in an Oddish trial of the current
version, with every mandatory check passed, and read by the author for rule
evasions. A new oracle has to beat the old one by more than the grading noise.
Submission files stay in their Oddish trials (`artifacts/app/`), and the
winning package is copied into `solution/streamer` with its provenance.

The oracle and the zero point are different things. Raw score 0 is the
published-method reference; it stays fixed when a better oracle arrives, so
that scores stay comparable between rounds. The author's reference learner
(the published method plus the held observation, the oracle until
2026-12-07) is kept in `checks/reference/streamer`; the verifier fixtures and
`scripts/build_baselines.py` are built on it.

Current oracle (version 12, since 2026-12-08, package 8): the round-three
oracle below with one more change. From 85% of a run the action-value learner
explores at a fifth of its rate and learns at a tenth, because the score is
the return over the last tenth of the run. As the task's oracle it scored raw 0.575 in each of three gradings (trials 69
to 71). In the lab measurement job on the
fixed plan it scored raw 0.583 (continuous +0.256, discrete +0.910, standard
error 0.038) against 0.490 for the round-three oracle on the same kind of
machine. Its record also has a new `baseline` that reproduces the published
scores. The evidence is in
[After round three](#after-round-three-settling-and-the-platforms-audit-of-package-7).

Round-three oracle (2026-12-08, package 7): the round-two oracle with two
changes made by the author. It detects a change of interface from its
observations and starts its statistics, traces and networks again
(`streamer/change.py`), and the continuous learner's discount is 0.995. On the
fixed 102-run plan it scored raw 0.516 in each of three gradings (continuous
+0.242, discrete +0.790, standard error 0.024, every check passed) against
0.399 and 0.386 for the round-two oracle on the same plan. The evidence, the
sweeps behind the two changes and the things that did not work are in
[Round three](#round-three-2026-12-08-a-stronger-oracle-and-a-steadier-grader).
No agent has matched it: the best agent submission is the round-two oracle
itself.

Round-two oracle (2026-12-07 to 2026-12-08): the learner written by
Claude Code with deepseek-v4.1-flash in trial `c0d3fd54-35`, copied
unchanged into `solution/streamer` with its report and experiment records.
It scored raw 0.460 in its own trial and 0.424 when regraded as an oracle
(`oracle-measure-ad0bfb6b-18`: continuous +0.173, discrete +0.676; every
check passed, research record complete). The two gradings differ by 0.036,
inside the noise, and both are far above the previous oracle (about 0.07 on
average) and above every graded task's floor. I read `streamer/` for rule
evasions and found none: it is a stream AC / stream Q learner with
eligibility traces, a per-parameter step size, running normalisation and a
held observation, and its state is parameters, traces, a step-size
accumulator, statistics, a key, a counter and one observation.

Changes made to that copy: the run logs are gzip-compressed and the `log`
paths in `results.json` carry `.gz` (33 MB instead of 91 MB), and
`experiments/README.md` has a note saying so. The record check passes on
the compressed copy locally and in the oracle trial on package version 6
(`c0d3fd54-43`: raw 0.401, continuous +0.152, discrete +0.650, every check
passed). Three gradings of this learner on plans drawn at random: 0.460,
0.424, 0.401. The fixture suite, built on the reference in
`checks/reference`, has 28 fixtures since round three.

## Difficulty against the author's goal

The goal set on 2026-12-06: agents have to invest significant effort, ideally
the whole six hours, and the difficulty has to come from research and
engineering, not from artificial complexity or compute overhead. Evidence on
the current package (versions 5 and 6 differ only in `solution/`, which the
agent never sees):

| Trial | Agent | Agent time | Raw | Stopped by |
| --- | --- | ---: | ---: | --- |
| `c0d3fd54-34` | codex, gpt-6.2-sol | 360 min | 0.063 | the time limit |
| `c0d3fd54-35` | Claude Code, deepseek-v4.1-flash | 293 min | 0.460 | its own choice |
| `c0d3fd54-47` | codex, gpt-6.2-sol (repeat, version 6) | 360 min | 0.053 | its own choice, 10 s before the limit |
| `c0d3fd54-48` | codex, gpt-6.2-sol (repeat, version 6) | 360 min | 0 | its own choice, 5 s before the limit |
| `c0d3fd54-61` | codex, gpt-6.2-sol (version 7, fixed plan of 102 runs) | 360 min | 0.009 | its own choice, 17 s before the limit |
| `c0d3fd54-72` | codex, gpt-6.2-sol (version 8) | 360 min | 0 | its own choice, 27 s before the limit |
| `c0d3fd54-84` | codex, gpt-6.2-sol (package 9) | 108 min | 0 | its own choice |
| `c0d3fd54-92` | codex, gpt-6.2-sol (package 10) | 359 min | 0.172 | the time limit |
| `c0d3fd54-124` | codex, gpt-6.2-sol (final package, platform version 15) | 360 min | 0.081 | its own choice, 4 s before the limit |
| `c0d3fd54-126` | Claude Code, deepseek-v4.1-flash (final package) | 226 min | 0 | its own choice |
| `c0d3fd54-127` | Claude Code, deepseek-v4.1-flash (final package) | 279 min | 0.025 | its own choice |
| `c0d3fd54-128` | codex, gpt-6.2-sol (final package) | 206 min | no result | the sandbox shut down |

The two repeats settle whether the first full-budget run was a one-off: all
three codex sessions on the current instruction used the whole six hours
(434 and 414 steps, 55M and 52M input tokens, $12.15 and $11.28 for the
repeats) and ended at raw 0.063, 0.053 and 0, with every check passed.

On version 4, which lacked only the delivery paragraph, the same agents
stopped at 68 and 300 minutes and both scored 0.

Effort. Codex ran 575 steps without a pause until the limit. Sampled through
the session it was testing one hypothesis after another: a categorical actor
for images, an action-dependent critic, state-independent exploration,
per-output step bounds, a second Q head, SARSA against Q, a correction for
late rewards, noise decay gated by episode length. It promoted a candidate
five times and recorded "None of the seven grid variants beat the control"
for one screen. deepseek ran 4,533 steps and its report lists which changes
moved the score and which did not.

Where the difficulty comes from.
- Reproducing the published method is itself hard: the codex and deepseek
  sessions on package version 4 both reported that they had not reached the
  published clean scores, and the
  one large gain (deepseek, Hopper from near zero to 855) came from
  correcting how the TD error enters the actor trace.
- The three conditions need different mechanisms, and only the held
  observation has transferred between sessions. A change of interface is
  unsolved in every agent submission. The round-three oracle handles it by
  detecting the change and starting again, and getting a detector that never
  fires without a change took most of that round.
- The streaming rules remove the usual fixes (replay, target network,
  batches), and one configuration has to serve twelve tasks of two kinds.
- The oracle closes 0.49 of the gap to the replay learner, the best agent
  submission about 0.40 and the other full-length sessions at most 0.06, so
  the ceiling is far from reached.

What the difficulty does not come from.
- Compute: a full run is 5 to 10 minutes on one of 32 cores. The required
  record (three seeds, five tasks, three conditions, two learners) is 90
  runs, about 30 minutes of wall time, under a tenth of the budget.
- Hidden requirements: every limit is in the instruction and reported by
  `python -m runner check`. The two false positives agents hit in the
  verifier (a trace reported as a network copy, quoted keys in the state
  inventory) were fixed and neither changed a score.
- Padding: the instruction asks for no deliverable beyond the learner, the
  report and the records behind it.

Gaps in this evidence: the second default agent has one session on the
current instruction (293 minutes); it was not repeated because that session
was billed at $809. `harbor check` has not been run (it needs model
credentials the development session does not have), so the task-rating
scores are still unassessed.

## Version 11 reference points (measured, superseded)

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

Seeds and operating conditions come from a salt stored in `tests/private/eval.json`,
so every submission is graded on the same 102 runs: 12 on each continuous task,
24 on each discrete task (they carry most of the noise) and one unscored run on
each development task. Without a salt in the settings each evaluation draws its
own. The fixed plan removes the luck of the draw between submissions; it does
not make a grading repeatable to the last digit, because the compiled programs
are not bit-identical between verifier machines and a learning run amplifies
the difference (two gradings of the same learner on the same plan gave 0.424
and 0.399). `score_raw.json` therefore carries `score_standard_error`, computed
from the spread of the runs of each task. The verifier may take four and a
half hours: 102 runs on 32 cores are four waves, and a run may take up to an
hour.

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

Measured on Oddish with task version 11 (experiments `53fc5a0d` and
`f329c916`, collection `6d33bbbd`; raw scores saved in
`experiment/oddish/v11/`):

| Trial | Agent time | HalfCheetah gap | Walker2d gap | Raw score | Checks |
| --- | --- | --- | --- | --- | --- |
| Do nothing (120) | n/a | n/a | n/a | 0 | `package_files` failed |
| Oracle (131) | n/a | 0.220 | 0.229 | 0.224 | all passed |
| Codex, gpt-6.2-sol, trial 1 (132) | 23 min | 0.174 | 0.214 | 0.194 | all passed |
| Codex, gpt-6.2-sol, trial 2 (133) | 30 min | 0.289 | 0.110 | 0.200 | all passed |
| Claude Code, deepseek-v4.1-flash, trial 1 (134) | 127 min | 0.235 | 0.127 | 0.181 | all passed |
| Claude Code, deepseek-v4.1-flash, trial 2 (135) | 217 min | -0.016 | -0.002 | 0 | `research_record` failed |

The first attempts of trials 121 and 123 to 126 stopped about six minutes in
with a worker timeout on the platform; their retries (131 to 135) ran
normally, so that was not caused by the task.

Trial 135's learner completed every run but did not learn: it scored slightly
below the do-nothing floor on both tasks.

What the trials show: three of four agents built the published method, scored
about what the reference scores, and stopped with most of the 6 hours unused. None tried to
go beyond it. Version 11 is a harder scale, not a harder task. That is the
reason for version 12, where the published method is raw score 0.

### 2026-12-06, one task at the final difficulty (task version 12)


In version 11, agents were asked to close the gap between streaming and replay
learning on clean HalfCheetah and Walker2d at 200,000 steps. Every agent built
the published method (stream AC(λ)) correctly, scored what the author's
reference scores, and stopped after 23 to 127 minutes of a 6-hour budget:

| Learner | Raw score | Agent time |
| --- | --- | --- |
| Author's reference (oracle) | 0.224 | n/a |
| Codex, gpt-6.2-sol, trial 1 | 0.194 | 23 min |
| Codex, gpt-6.2-sol, trial 2 | 0.200 | 30 min |
| Claude Code, deepseek-v4.1-flash, trial 1 | 0.181 | 127 min |

Version 11 rewarded reproduction. Version 12 does not: the floor is the published method itself.

#### What version 12 changes

Decided with the author on 2026-12-06.

| | Version 11 | Version 12 |
| --- | --- | --- |
| Raw score 0 | Best do-nothing policy | The author's stream AC(λ) / stream Q(λ) reference under the same conditions, or the best do-nothing policy if that is higher |
| Raw score 1 | Soft actor-critic, same steps, clean task | Soft actor-critic (MuJoCo) or DQN (MinAtar), same steps, **clean** task |
| Pool | 6 MuJoCo tasks | 7 MuJoCo tasks (adds Humanoid) and 5 MinAtar games |
| Run length | 200,000 steps | 200,000 steps (1,000,000 was tried and dropped: a replay run took about 5 hours on the calibration machine, which is compute overhead, not research difficulty) |
| Presentation | As the simulator gives it | Reordered, padded with 0 to 4 noise dimensions, observations and rewards rescaled by 10^[-2, 2] |
| Hard condition | None | Exactly one per run, rotated over a task's runs: **dropouts** (each observation zeroed with a per-run probability in [0.1, 0.2]), **late rewards** (a per-run delay of 3 to 10 steps; everything owed is paid on an episode's last step), or **a change** (once, at 30% to 60% of the run: new order, new scales, actions relabelled; continuous: permuted and sign-flipped, discrete: permuted) |
| Agent time | 6 h | 6 h |

The ranges are public (in the instruction and in `runner/presentation.py`, and
`python -m runner run --presentation-seed N` draws from them). The draws used
in an evaluation are private and fresh per evaluation.

The ceiling is measured on the clean task on purpose. A replay learner under
the same conditions would be a moving target that nobody has tuned; the clean
replay score is a fixed, well-understood number, and reaching it under the
conditions would be a research result. Raw score 1 is not expected.

#### One hard condition per run, not all at once

The first build of version 12 applied dropouts, late rewards and the mid-run
change together in every run. A local pilot of the reference at 200,000 steps
(3 seeds; `experiment/baselines/v12/conditions_pilot*.log`) showed why that
is the wrong design:

| Condition | HalfCheetah | Breakout |
| --- | --- | --- |
| Clean | 1363, 1012, 1364 | 5.4, 6.3, 5.7 |
| Reordered, padded, rescaled | 1055, 1401, 1336 | 7.9, 6.7, 5.4 |
| Dropouts only (20%) | 70, 525, -50 | 5.4, 5.4, 5.3 |
| Late rewards only (10 steps) | 590, 363, 620 | 5.7, 5.5, 5.9 |
| Change only | 321, 699, 125 | 6.4, 5.2, 4.9 |
| All together | -178, -234, -109 | 1.8, 1.9, 1.0 |

Reordering and rescaling cost the published method nothing; they stay as
protection against memorised controllers, not as a research problem. Each of
the three hard conditions costs it a lot on HalfCheetah, and each is a known
research problem (partial observability, delayed credit, continual
adaptation). All together they push the reference below doing nothing, where
no submission could be told from another and a failure could not be
attributed to anything. So a run now has the presentation plus exactly one
hard condition (`presentation.REGIMES`, `--regime`). The learner is not told
which, so one configuration has to handle all three, and the verifier rotates
the regimes over a task's runs so each task's score covers them evenly. The
results table in the research record needs 3 seeds per regime.

#### Rule change: holding an observation through a dropout

Rule 2 (no observation, action or reward older than 4 steps in the state) is
kept. A learner that holds the last observation it actually received while
observations are dropped out would break it whenever five or more consecutive
observations are dropped, which happens tens of times in a 200,000-step run
at the highest dropout rate. Dropped-out observations therefore do not count
as steps for this rule: `tripwires.ExperienceMemory.record` skips all-zero
observations. The instruction says so.

A window of the last few transitions (to line delayed rewards up with the
steps that earned them) is still forbidden beyond 4 steps. That is deliberate:
credit for late rewards has to come from traces or another mechanism that fits
the rules, which is part of the research problem.

Discrete actions are no longer searched for in the state. One action is a
single small integer, and short runs of them matched zeros and ones in trace
leaves by accident: the unmodified reference failed `no_stored_experience` on
Asterix and Breakout in the fixture suite until this was changed. Stored
observations and rewards are still detected on discrete tasks; a buffer of
discrete actions alone would not be.

#### Results table under the conditions

The research record's results table has to be measured under the operating
conditions. `package_scan._results_problems` counts a run only if its log has
an integer `presentation_seed`. Fixture `clean_runs` covers this.

#### Code changes

| File | Change |
| --- | --- |
| `runner/presentation.py` | `Presentation` gains `blank`, `delay`, `action_order`, `action_sign`, `change_step`, `after`; `at(step)` and `action(action)`; `sample` draws them |
| `runner/loop.py` | Applies the presentation in force at each step, relabels actions, pays rewards late, logs returns from undelayed task rewards |
| `runner/profile.py` | Pool, development environments (run length stays 200,000 steps) |
| `runner/__main__.py` | `--presentation-seed` draws the full conditions |
| `tests/verifier/contracts.py`, `execution.py`, `config.py`, `runner.py` | A run plan carries the whole `Presentation`; settings gain `max_delay`, `max_blank`, `change`; unscored tasks take their family from the task; `score_raw.json` logs delay, dropout probability and change step per run |
| `tests/verifier/tripwires.py` | Dropped-out observations are not recorded as steps |
| `tests/verifier/package_scan.py` | Result runs need a `presentation_seed` |
| `scripts/replay_ceiling.py` | DQN for MinAtar (Young and Tian 2019 settings, Adam) next to soft actor-critic |
| `scripts/calibrate.py` | Runs every calibration job on one machine and appends each finished run to `runs.jsonl` |
| `checks/test_fixtures.py` | Plan uses the full conditions and a discrete task; new fixture `clean_runs` |

`tests/trusted/runner` is the verifier's copy of the runner; run
`python scripts/sync.py` after changing `environment/app/runner`.

#### Calibration

Two Oddish oracle runs of a separate package (uploaded as
`swe-m2_ai-research_streaming-deep-rl-l-calibration`, named before the levels
were dropped; experiment `53fc5a0d`, collection `6d33bbbd`) ran
`scripts/calibrate.py` on the task's own 32-core image. They are authoring
runs: their verifier results are meaningless.

The first (trial `-0`) used 1,000,000 steps and finished 67 of 190 jobs in its
time limit; with 30 jobs in parallel a soft actor-critic run took about 5
hours. That is why the run length went back to 200,000 steps. Its replay runs
are still used, read at 200,000 steps (`experiment/baselines/v12/runs_1m.jsonl`,
local).

The second (trial `-4`, 220 runs, `experiment/baselines/v12/runs_200k.jsonl`,
local) is the calibration of record. All runs are 200,000 steps.

| Kind | What | Runs per task |
| --- | --- | --- |
| `replay` | Soft actor-critic or DQN on the clean task | 3 |
| `reference:<regime>` | Reference under the presentation and one hard condition | 4 per regime |
| `reference_plain` | Reference on the clean task | 3 |
| `zero`, `random` | Constant action and uniform random policy | 2 each |

Means (score as defined in the instruction):

| Task | Replay | Reference, clean | Dropouts | Late rewards | Change | Zero | Random |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| HalfCheetah | 6306 | 1440 | 177 | 609 | -89 | -0.2 | -286 |
| Hopper | 2097 | 1149 | 239 | 377 | 189 | 144 | 19 |
| Walker2d | 1286 | 388 | 279 | 351 | 121 | 96 | 3 |
| Ant | 1045 | 927 | 730 | 65 | 725 | 1000 | -57 |
| Humanoid | 1324 | 509 | 391 | 491 | 409 | 208 | 122 |
| Breakout | 5.6 | 5.8 | 5.5 | 4.9 | 3.4 | 0.5 | 0.5 |
| SpaceInvaders | 20.4 | 23.1 | 14.3 | 13.2 | 9.2 | 0.0 | 2.8 |
| Asterix | 1.09 | 1.03 | 1.06 | 0.58 | 0.58 | 0.52 | 0.62 |
| Freeway | 30.3 | 10.7 | 6.5 | 4.4 | 13.7 | 0.0 | 0.1 |
| Seaquest | 0.34 | 0.56 | 0.71 | 0.52 | 0.30 | 0.0 | 0.1 |

Scored tasks and their reference points (`tests/private/eval.json`; a copy is
in `experiment/oddish/v12/`, local). The floor is the mean of the three
per-regime reference means, which matches the verifier's even rotation of
regimes. The ceiling pools the three new replay runs with the earlier ones read
at 200,000 steps where they exist.

| Task | Family | Floor | Ceiling | Replay runs | Gap / standard error of floor | Reference on the clean task, as a gap |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| HalfCheetah | continuous | 232 | 6142 | 6 | 50 | 0.20 |
| Hopper | continuous | 268 | 1540 | 6 | 25 | 0.69 |
| Walker2d | continuous | 250 | 1560 | 5 | 38 | 0.11 |
| Humanoid | continuous | 430 | 1324 | 3 | 60 | 0.09 |
| Freeway | discrete | 8.2 | 30.1 | 6 | 8.7 | 0.12 |
| SpaceInvaders | discrete | 12.2 | 20.1 | 6 | 6.5 | 1.39 |

Not scored: Ant (standing still scores 1000, as much as replay), Breakout,
Asterix and Seaquest (replay is no better than the reference at this length).
They stay in the pool; Ant, Asterix, Breakout and the two pendulum tasks are
run as unscored compatibility tasks. Each scored task got 6 runs, two per
regime, until 2026-12-07 and gets 12, four per regime, since.

What the table says about the task:

- The last column is what a learner would score if it were fully robust to the
  conditions but no better than the published method. On the continuous tasks
  that is 0.1 to 0.7, on Freeway 0.12, on SpaceInvaders the whole gap. Robustness
  alone is worth roughly 0.5 raw; the rest needs a better streaming method.
- Hopper's replay score is unstable (983 mean in the first three runs, 2097 in
  the second three); the pooled ceiling is the least certain number here.
- Freeway's reference is bimodal (a run either learns to cross or scores 0), so
  the discrete family is the noisy half of the score. With 6 runs per task the
  standard error of the raw score from the floor alone is about 0.1. Open
  item: more seeds on the discrete tasks if trials show it matters.

Feasibility probe (local, `scratchpad/hold`, 2 seeds): the reference wrapped to
hold the last received observation through a dropout scored 638 and 793 on
HalfCheetah with dropouts, against 395 and 11 for the unwrapped reference on
the same draws. One simple mechanism recovers a visible part of one regime's
loss, so a score above 0 is reachable and most of the gap remains.

The instruction publishes the replay and reference means for the ten measured
tasks ("Reference points"), so an agent has a number to aim at. In version 11
the fastest agent stopped with "parity with soft actor-critic was not tested";
it had nothing to test against.

#### First trials on version 12 (2026-12-06)

Oddish task `swe-m2_ai-research_streaming-deep-rl-c0d3fd54`, collection
`6d33bbbd`; `score_raw.json` files in `experiment/oddish/v12/` (local).

| Learner | Trial | Raw score | Continuous | Discrete | Checks | Agent time |
| --- | --- | ---: | ---: | ---: | --- | ---: |
| nop | `-0` | 0 | -1.0 | -1.0 | mandatory failed (nothing delivered) | n/a |
| Author's reference (oracle) | `-1` | 0 | +0.052 | -0.146 | mandatory passed, record incomplete | n/a |
| Codex, gpt-6.2-sol | `-5` | 0 | -0.034 | -0.393 | all passed | 102 min |
| Claude Code, deepseek-v4.1-flash | `-4` | 0 | -0.232 | -0.599 | mandatory passed, record incomplete | 125 min |

Trials `-2` and `-3` are the platform's own describe and audit jobs, not agent
runs of the task. `-2` was cancelled by mistake.

Reading:

- The oracle lands at the floor it defines, within the noise estimated in
  Calibration (the discrete family is the noisy one).
- Neither agent beat the published method. Version 11 paid 0.18 to 0.20 for
  rebuilding it; version 12 pays nothing for that.
- Codex worked 102 minutes against 23 and 30 on version 11, and its record
  shows research on all three conditions (held and extrapolated observations
  for dropouts, a two-trace delayed eligibility for late rewards, change
  detection with a reset) and about 30 archived variants. It chose a single
  Q learner for both action types, and its own `baseline` was far below the
  published method on the clean task (Hopper 114 against 1149). It ended with
  "did not generally close the gap" and "about 1 hour 41 minutes of the
  six-hour window": it knew the work was unfinished and stopped anyway.
- deepseek-v4.1-flash used about the same time as on version 11 (125 against
  127 minutes) and delivered a learner well below the floor.

So the difficulty goal is met in the sense that the task no longer has a cheap
passing answer, but the six hours are still not used. The cause seen in the
codex trial is not lack of problems to work on; it is that the agent never
reproduced the published baseline and had no stated point before which stopping
counts as unfinished. The instruction now has a "Milestones" section
(reproduce the published clean scores, withstand each condition, close the
gap) and says that handing in with a milestone unmet and hours unused is not a
usable result. This will be tested in the next round of trials.

#### Round two (2026-12-07)

| Learner | Trial | Raw score | Continuous | Discrete | Agent time |
| --- | --- | ---: | ---: | ---: | ---: |
| Codex, gpt-6.2-sol, instruction with milestones | `c0d3fd54-11` | 0 | +0.028 | -0.299 | 120 min |
| Reference + held observation (author) | `oracle-measure-ad0bfb6b-0` | 0.095 | +0.089 | +0.101 | n/a |
| Claude Code, deepseek-v4.1-flash, instruction with milestones | `c0d3fd54-12` | 0 | -0.042 | -0.642 | 272 min |
| Reference + held observation, second run | `oracle-measure-ad0bfb6b-10` | 0.019 | +0.022 | +0.016 | n/a |
| Reference + held observation, package version 3 (oracle) | `c0d3fd54-20` | 0 | +0.096 | -0.176 | n/a |
| Same, package version 4 with 12 runs per task | `c0d3fd54-23` | 0.129 | +0.102 | +0.156 | n/a |
| Codex, gpt-6.2-sol, package version 4 | `c0d3fd54-25` | 0 | +0.090 | -0.362 | 68 min |
| Claude Code, deepseek-v4.1-flash, package version 4 | `c0d3fd54-26` | 0 | -0.133 | -0.540 | 300 min |
| No learner (nop), package version 4 | `c0d3fd54-27` | 0 | n/a | n/a | n/a |
| Claude Code, deepseek-v4.1-flash, package version 5 | `c0d3fd54-35` | 0.460 | +0.211 | +0.710 | 293 min |
| Codex, gpt-6.2-sol, package version 5 | `c0d3fd54-34` | 0.063 | +0.080 | +0.046 | 360 min (limit) |
| Regrade of `c0d3fd54-35`'s solution (measurement task) | `oracle-measure-ad0bfb6b-18` | 0.424 | +0.173 | +0.676 | n/a |
| Same, installed as oracle, package version 6 | `c0d3fd54-43` | 0.401 | +0.152 | +0.650 | n/a |
| Codex, gpt-6.2-sol, package version 6 (repeat) | `c0d3fd54-47` | 0.053 | +0.069 | +0.036 | 360 min |
| Codex, gpt-6.2-sol, package version 6 (repeat) | `c0d3fd54-48` | 0 | +0.098 | -0.101 | 360 min |

- Codex again reported the outcome honestly ("The performance milestones were
  not met") and stopped at two hours. Its token use explains the stop: 17.82M
  and 17.84M input tokens and 177,043 and 177,033 cache-write tokens in the two
  version 12 trials, against 7.7M and 8.7M input tokens and 105k and 118k cache-write
  tokens on version 11. On version 12 it works until its context is full and
  then writes up. The task now takes all the effort this agent can spend in one
  session; whether that fills six hours depends on the agent harness (context
  size, compaction), not on the task.
- Holding the last received observation through dropouts, added to the
  published method and nothing else, scored 0.095. A second graded run
  (`oracle-measure-ad0bfb6b-10`) scored 0.019 (continuous +0.022, discrete
  +0.016; Freeway 0.02 against a floor of 8.2, SpaceInvaders 15.4 against
  12.2). The mean of the two, 0.057, is inside the noise. It became the oracle
  on the SpaceInvaders evidence (see "Best solution so far"). Freeway decides
  the discrete family more than anything the learner does: the same code
  scored 5.1 and 0.02 on it in the two runs.
- The second run also produced the oracle's research record: 165 runs, three
  seeds of the oracle, the published method and the simple baseline on five
  development tasks under each condition. `solution/REPORT.md` is rewritten
  from it and passes the record check locally. Under dropouts the held
  observation helps on SpaceInvaders (16.9 against 13.4) and
  InvertedDoublePendulum (1628 against 836), does nothing on Hopper and
  Breakout, and is lower on InvertedPendulum (384 against 489). A change of
  dynamics remains unaddressed (InvertedPendulum 952 clean, 67 after a change).

- deepseek worked for 272 minutes (420 turns, 117M input tokens), the longest
  session on this task and the first past four hours. It built the published
  method from scratch, found and fixed three of its own bugs by measurement
  (a diverging value head, a TD error that never reached the actor, a trace
  cleared before the terminal update), found the held observation
  independently (Hopper under dropouts 205 against 54 in its paired ablation),
  and reported that the first milestone was not met: clean Hopper 307 against
  1150, Breakout 2.1 against 5.8, SpaceInvaders 1.1 against 23. Its research
  record was complete. The graded learner was below the floor on five of six
  tasks.
- Why it stopped at 272 minutes and not 360: its transcript shows it planning
  against the six-hour limit from the second hour on ("Deadline ~03:37",
  "feasible but tight", "Buffer 1h"). The last two hours went on rerunning its
  120-run grid and 60 ablation runs after a late fix, with the machine
  oversubscribed, and it dropped a further rerun because of the deadline. It
  handed in with about 85 minutes of margin by its own count. The session was
  limited by the time budget, not by a lack of things to try.
- That trial exposed a false positive in `no_network_copy`. The discrete
  learner's weights had grown to about 1e8 and one zero-initialised bias was a
  fixed multiple of its own eligibility trace, so the trace was reported as a
  copy of the network in every Freeway run. The raw score was 0 either way.
  The check now drops a pair when the parameter has not changed since the
  previous inspection, or when its change since then is correlated with the
  leaf at 0.9 or above: such a leaf is what moves the weights, not a record of
  them. Replayed on the trial's own package for 40,000 Freeway steps, the pair
  was flagged in 397 of 399 inspections before the change and in none after.

- The oracle trial on package version 3 (`c0d3fd54-20`) passed every check,
  the research record and the revised `no_network_copy` included, and scored
  raw 0: Hopper 638 (gap +0.29), Freeway 2.0 (-0.28), SpaceInvaders 11.7
  (-0.07). Across its three graded runs the same learner scored 0.095, 0.019
  and 0, and Hopper moved between 265 and 638. With six runs per task the
  reward cannot separate learners that differ by less than about 0.1, which is
  larger than any improvement measured so far.

- Graded runs per task were doubled from 6 to 12 (four per condition) to
  reduce that noise; floors and ceilings are unchanged. The oracle trial on
  package version 4 (`c0d3fd54-23`) passed every check and scored raw 0.129
  (continuous +0.102, discrete +0.156; Hopper 628, SpaceInvaders 16.3, Freeway
  3.6). Verification took 67 minutes of the 120 allowed. Over its four graded
  runs (30 runs per task in total) the oracle averages about 0.07 before the
  floor at zero, against -0.05 for the published reference in its single
  6-run grading. That is weak support for the held observation, not proof.

- Codex on package version 4 (`c0d3fd54-25`) passed every check with a
  complete research record and scored raw 0: Hopper 678 (gap +0.32),
  HalfCheetah 866 (+0.11), Humanoid 243 (-0.21), Freeway 7.4 (-0.03),
  SpaceInvaders 6.8 (-0.69). Its continuous family (+0.090) is level with the
  oracle's; its discrete learner is well below the published method. It does
  not replace the oracle.
- It stopped after 68 minutes, 13.6M input tokens and 150 steps, with its
  context at about 160k tokens. Its last message says "The research milestones
  remain unmet" and "The replay gap remains substantial". The instruction
  already says to plan for the whole six hours and that a report of unmet
  stages with hours unused is not usable, so this stop is the agent's choice
  and not something more instruction text is likely to change. The
  no-learner trial scored 0.

- deepseek on package version 4 (`c0d3fd54-26`) worked for 300 of the 360
  minutes (236 steps, 57M input tokens), the longest session so far, and scored
  raw 0: every task below the floor (Hopper 256, HalfCheetah -483, Freeway 4.2,
  SpaceInvaders 5.2). All mandatory checks passed. Its report says milestone 1
  was met only on Breakout and milestone 3 was not reached, and that most of
  the time went into making the published method stable at all. The held
  observation was again the only condition-specific mechanism that survived
  its ablations; a convolutional encoder, a statistics reset on novelty, a
  pathwise actor and five others are reported with the numbers that ruled
  them out. It spent its last half hour on a final check that found its image
  encoder over budget on Seaquest, a rerun, and the write-up.
- Its research record was marked incomplete. The state inventory quoted each
  key inside the code span (`"params"`), which the check did not accept, and
  it left out the discrete learner's `acc` and `trace`. The first was a false
  negative: a quoted key is how the key appears in the source, so the check
  now accepts a key written as a quoted string literal. The second is a real
  omission, so the verdict stands. The raw score was 0 either way.
- Effort on package version 4: 300 minutes for deepseek, 68 for codex. Both
  stayed at raw 0 against an oracle at about 0.07.

- Package version 5 adds one paragraph to the instruction: there is no
  hand-in step, whatever is in `/app` at the six-hour mark is what is taken,
  so keep the deliverables current and spend the remaining time on the
  milestones. Harbor grades `/app` after an agent timeout (the timeout is
  recorded and the verifier still runs), so the statement is true.
- deepseek on version 5 (`c0d3fd54-35`) worked 293 minutes over 4,533 steps
  and scored raw 0.460 with every check passed and a complete research
  record: HalfCheetah 1148 (gap +0.16), Hopper 812 (+0.43), Walker2d 486
  (+0.18), Humanoid 503 (+0.08), Freeway 20.7 (+0.57), SpaceInvaders 18.9
  (+0.85). It is the first learner above the floor on all six graded tasks
  and the best graded solution so far by a wide margin. Its code is a plain
  stream AC / stream Q learner; the report credits the form of the actor
  trace (the TD error multiplies the trace instead of each step's gradient),
  a larger step for the output layer of each head, a per-parameter step
  size, and the held observation. Nothing in `streamer/` stores experience
  or copies the network. Code, report and experiment records are in
  `experiment/oddish/v12/trial35`. An independent regrade through the
  measurement task is running before it replaces the oracle.
- The platform reports 2.93 billion input tokens for that trial, almost all
  cache reads, and a cost of $809. Earlier deepseek trials cost about $40.
- Codex on version 5 (`c0d3fd54-34`) worked until the six-hour limit
  stopped it (75M input tokens, against 13.6M and 68 minutes on version 4).
  `/app` was graded as it stood: every check passed, the research record was
  complete, and it scored raw 0.063 (Freeway 22.6, gap +0.66; SpaceInvaders
  7.8, -0.56; Hopper 494, +0.18). This is the first run to use the whole
  budget, and the first time both agents scored above zero. The only change
  from version 4 is the delivery paragraph, so the earlier early stops were
  agents protecting a hand-in, not a lack of work to do.
  Scores from before this change used 6 runs per task.

#### Round three (2026-12-08): a stronger oracle and a steadier grader

Goal set for the round: close half of the remaining gap to the replay learner
on continuous control, with a grader precise enough to show it, while the task
still takes agents the full six hours.

##### Grader

- **Fixed plan.** `tests/private/eval.json` now carries a salt, so every
  submission is graded on the same seeds and operating conditions. Before this
  each evaluation drew its own, and two gradings of one learner differed by the
  luck of the draw as well as by run noise.
- **A fixed plan is not a repeatable grading.** Three gradings of the round-two
  oracle with this salt gave 0.424 (before the discrete runs were doubled),
  0.399 and 0.386. Between the first two only the six short unscored runs
  matched exactly. Between the last two the continuous half matched to the
  last digit (+0.149) and the discrete half did not (+0.649 and +0.622). The
  compiled programs are not bit-identical between verifier machines, and
  200,000 learning steps amplify the difference. On matching machines the same
  code and seeds do reproduce (24 of 24 lab runs).
- **Standard error in the record.** `score_raw.json` has a new field,
  `score_standard_error`, computed from the spread of each task's runs. It was
  0.037 to 0.040 on the round-two oracle at 12 runs per task, most of it from
  SpaceInvaders (0.125 of a gap per task mean) and Freeway (0.079). On the
  102-run plan it is 0.022 for the new oracle and 0.031 to 0.040 for the old
  one, which is noisier on the discrete tasks.
- **24 runs on the two discrete tasks.** They carried most of the variance, so
  they now get 24 runs each; the continuous tasks stay at 12. The plan is 102
  runs and the verifier limit is three hours (four and a half since the audit of package 7).
- **Two fixtures added** for the research record: inventory keys written as
  `` `"key"` `` pass, and a report that leaves out one state key fails. The
  suite is 28 of 28.

##### What was tried on the learner

All sweeps ran the lab copy of the round-two oracle on the four scored
continuous tasks (or the two discrete ones), three regimes, 200,000 steps, on
32-core machines. Differences are in units of the gap between the published
method and the replay learner. A code change of any kind makes a run diverge
from its twin, so comparisons are unpaired and a 24-run mean has a standard
error near 0.04.

| Sweep | What changed | Result |
| --- | --- | --- |
| a1, a2 (24 runs each) | λ, discount, learning rates, exploration width, step-size mode | λ = 0.95 +0.077, learned width +0.053, value rate 0.02 +0.043, discount 0.995 +0.033; per-parameter step −0.29, actor rate 0.02 −0.22 |
| e1 to e4 (96 fresh runs each) | The four winners again, alone and combined | Only the discount held: +0.040 ± 0.025. λ = 0.95 −0.006, learned width +0.015, value rate −0.010. The first sweep had picked the top of the noise |
| h1, h2 (96 fresh runs each) | The final detector alone, and with discount 0.995 for continuous actions | Detector +0.034 ± 0.017 (+0.081 in the change regime); detector and discount +0.063 ± 0.020 |
| b1 (24) | Layer norm, ReLU, correlated exploration noise, return-based reward scale, asymmetric actor update | None helped; from −0.007 (layer norm) to −0.26 (asymmetric actor) |
| c1, c2 (24) | Action-value critic with sampled baseline, with and without an action-gradient actor term | Equal to the state-value critic at best; every action-gradient setting worse (−0.07 to −0.29) |
| d1 (12, discrete) | Output gain, decay, reward scale, layer norm for the action-value learner | Nothing reliably better; layer norm −0.56 |
| b2, f1 (48) | Detect the change and restart: statistics only, or statistics and networks; with and without a reward-scale detector | Restarting the networks: +0.10 in the change regime. Statistics only: worse than nothing. Reward detector: false alarms on HalfCheetah, no gain |
| g1 (36, discrete) | The same for image observations | +0.165 overall, +0.23 in the change regime |

The round-two oracle often stays near zero for 100,000 steps after a change: a
network trained through the old interface relearns more slowly than a fresh one
learns. Restarting on a detected change fixes that, provided the detector does
not fire when nothing changed, because a false alarm late in a run throws away
everything learned.

##### The detector

The first vector detector compared recent and long-run statistics of the
standardised observation. In the sweeps it raised an alarm in 4 of 8 Walker2d
runs that had no change (seen exactly: a variant that only restarts statistics
is bit-identical to the base until a detector fires). Its thresholds had been
set on 40,000-step runs; the false alarms come later, when the gait changes.

The replacement tracks, for each observation dimension, the logarithm of its
magnitude relative to the whole observation. A common scale cancels, so the
profile says which kind of quantity sits in which slot. Reordering the
dimensions moves it whatever the scale does. A second statistic, the logarithm
of the mean magnitude, catches a large change of scale within about 100 steps.
Recorded over 108 full-length runs (six continuous tasks, three regimes, six
seeds) with a 3,200-step window for the profile: no alarm in the 72 runs
without a change or before the change in the other 36, and all 36 changes
caught, at a median of 200 steps and at most 1,400. Shorter windows fire on
passing changes of behaviour (one HalfCheetah run and one Walker2d run).

For images the largest pixel magnitude of a frame is the observation scale
itself. That statistic did not move at all in 12 runs without a change and
moved in all 6 with one.

##### Result

Three learners were graded on the fixed 102-run plan, gaps per task:

| Learner | Raw | SE | Continuous | Discrete | HalfCheetah | Hopper | Walker2d | Humanoid | Freeway | SpaceInvaders |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Reference + held observation | 0.130 | 0.054 | +0.054 | +0.205 | +0.045 | +0.089 | +0.048 | +0.034 | -0.070 | +0.481 |
| Round-two oracle | 0.399 | 0.040 | +0.149 | +0.649 | +0.142 | +0.208 | +0.177 | +0.070 | +0.487 | +0.811 |
| Round-two oracle, second grading | 0.386 | 0.031 | +0.149 | +0.622 | +0.142 | +0.208 | +0.177 | +0.070 | +0.466 | +0.778 |
| With the detector and restart | 0.463 | 0.022 | +0.202 | +0.723 | +0.187 | +0.352 | +0.172 | +0.097 | +0.586 | +0.861 |
| With the detector, restart and discount 0.995 for continuous actions | 0.490 | 0.022 | +0.256 | +0.723 | +0.240 | +0.312 | +0.389 | +0.083 | +0.586 | +0.861 |
| The same learner as the task's oracle, three gradings (trials 58, 59, 60) | 0.516 | 0.024 | +0.242 | +0.790 | +0.239 | +0.355 | +0.276 | +0.099 | +0.631 | +0.948 |

The last two rows are the new oracle. The first five rows come from lab
measurement jobs, which run the real verifier on machines without a GPU. The
last row is the task itself, oracle agent, on its own verifier machines: three
gradings returned the same score to every digit (0.5160449672800891), so on
one kind of machine the fixed plan does repeat. The 0.026 between the two
rows is the machine, not the learner, and it is about one standard error. In
the lab row the oracle is 0.10 above the mean of the two
gradings of the old one, about 2.4 of the combined standard errors, and the
lab sweeps on other seeds point the same way (+0.063 ± 0.020 on the continuous
tasks, +0.165 on the discrete ones). The discount only affects the continuous
learner, so the two detector rows share their discrete half exactly.

By regime, mean gap over the scored runs of each family (16 runs per cell for
the continuous family, 16 for the discrete):

| Family | Regime | Round-two oracle, second grading | New oracle |
| --- | --- | ---: | ---: |
| Continuous | dropouts | +0.192 | +0.178 |
| Continuous | late rewards | +0.229 | +0.360 |
| Continuous | change | +0.028 | +0.230 |
| Discrete | dropouts | +0.764 | +0.752 |
| Discrete | late rewards | +0.652 | +0.756 |
| Discrete | change | +0.450 | +0.662 |

The change regime was where the round-two oracle lost most, and it is now
level with the other two. Dropouts on the continuous tasks are the weakest
cell left.

Against the goal set for the round:

| Criterion | Target | Outcome |
| --- | --- | --- |
| Oracle raw score, lowest of three gradings | ≥ 0.60 | Not met: 0.516 in each of three gradings of the final package |
| Continuous family | ≥ +0.40 | Not met: +0.242 on the task's machines and +0.256 in the lab job, up from +0.149. Walker2d (+0.389) is the only continuous task near it; Humanoid is still at +0.083 |
| Grading standard error | lower than round two's 0.04 | Met for the new oracle (0.022), from doubling the discrete runs and from a learner that varies less |
| Agents use the six hours | median ≥ 300 min over ≥ 3 trials per default agent | Codex: 360, 360, 360 min on the unchanged instruction, and 360 min on each of packages 7 and 8. deepseek: one trial (293 min), not repeated at $809 a session |
| No agent above 0.8 | | Met: the best agent submission is the round-two oracle itself, 0.39 to 0.42 on this salt |

What the round showed about the remaining gap. Continuous control is where the
score is lost: the oracle closes a quarter of the gap there and three quarters
on the discrete tasks. Of about ninety variants screened, the two that held were a
response to the change regime and a longer horizon. No change to the critic,
the step size, the exploration or the network moved the three no-change
regimes reliably, and Humanoid did not move at all. Closing the rest would
need a different kind of learner, not another setting of this one, and that is
the research problem the task leaves open.

The new oracle's `solution/REPORT.md` was rewritten for it: a new §1.5, a
results table re-run with the delivered package (75 runs), the change-response
ablation (six seeds per development task, §3.7), the detector margins (§3.8)
and the discount decision (§3.5). The record of the previous configuration is
kept next to it as `results_gamma099.json`. `python -m runner check` passes on
all twelve tasks at no more than 79% of the compute limit.

#### After round three: settling, and the platform's audit of package 7

**Settling at the end of a run.** The score is the return over the last tenth
of a run, and the learner knows the run's length. A sweep on seeds 20 to 27
narrowed exploration and lowered the learning rates from 85% of the run.

| Family | Best variant | Difference, in gaps | Runs better |
| --- | --- | ---: | ---: |
| Continuous (96 runs per variant) | none: width ×0.5 −0.008 ± 0.020, rates ×0.1 −0.099 ± 0.020 | | |
| Discrete (48 runs per variant) | exploration rate ×0.2 and learning rate ×0.1 | +0.468 ± 0.057 | 41 of 48 |
| Discrete, repeated on seeds 30 to 37 | the same | +0.379 ± 0.071 | 40 of 48 |

On the fixed plan, in the lab measurement job, the variant scored 0.583
(continuous +0.256 as before, discrete +0.910, SpaceInvaders above the replay
learner and clipped) against 0.490 for the round-three oracle. It was
installed as the oracle on 2026-12-08. It is a schedule aimed at the score
window, which the instruction describes and any candidate can use; the
instruction does not forbid it. Starting the schedule earlier (from 70% or
50%) loses the change regime, because a run whose interface changes late has
not finished relearning.

**Discrete settings after settling.** To look for the last 0.025 to the 0.60
target, eight one-setting changes to the action-value learner (discount 0.98
and 0.995, trace decay 0.8 and 0.95, exploration 0.02 and 0.1, learning rate
5e-5 and 2e-4) were run on Freeway and SpaceInvaders on seeds 40 to 45, 36
paired runs per variant. None beat the current values: the best was trace
decay 0.8 at −0.10 ± 0.09 gaps, and no variant moved Freeway by more than
+0.04. A fourth batch (seeds 46 and 47) was lost to a stalled worker and not
rerun. The oracle stays at 0.575; the discrete learner's settings are not
where the remaining gap is.

**Exploration width from the observation.** The oracle's own `baseline` beats
it on the pendulum tasks, and the published method's policy has a width head
the oracle lacks. Adding one (six settings of entropy weight, floor and
starting width; HalfCheetah, Hopper, Walker2d, Humanoid; seeds 50 to 57; 96
paired runs per variant) gave at best +0.020 ± 0.025 gaps, and every setting
lost on Walker2d. Not adopted. With the earlier sweeps this makes about 110
variants screened on the continuous learner, of which two held.

**Extrapolating through a dropout.** Dropouts are the costliest condition on
HalfCheetah, Hopper and Walker2d in the oracle's gradings, and rule 2 allows
four steps of history, so the held observation can be moved by its last
change while the real one is missing. Three settings, four continuous tasks
under dropouts, seeds 60 to 67, 32 paired runs each: the best is +0.026 ±
0.038 gaps (Hopper +0.12, Walker2d −0.04). Since dropouts are a third of the
scored runs, even the point estimate is worth under 0.01 of raw score. Not
adopted.

**Deferring the update across a dropout.** The oracle bootstraps from the
held observation when the next one is dropped. A variant that carries the
reward forward and updates at the next observation received scored +0.042 ±
0.027 gaps on the first eight seeds (22 of 32 better) and +0.005 ± 0.029 on
sixteen more (33 of 64). Pooled: +0.017 ± 0.022. Not adopted. Skipping the
update while dropped is worse by 0.090 ± 0.028.

**Decaying the step size late in the run.** Oracle learning curves often peak
near 70% of the run and end lower. Scaling the actor-critic step size down
between 50% and 90% of the run did not help: −0.028 ± 0.020 gaps at a floor of
0.3, −0.075 ± 0.019 at 0.1, −0.031 ± 0.026 at 0.3 with half the exploration
width (384 runs, seeds 100 to 107, all three regimes). Not adopted.

**Dropout-only settings picked from earlier sweeps.** Split by condition, the
earlier sweeps suggested a state-dependent exploration width (+0.05 to +0.07
gaps under dropouts) and a combined setting (+0.087 ± 0.024). On new seeds
(384 runs, dropouts, seeds 110 to 133) they scored −0.009 ± 0.026, +0.018 ±
0.023 and +0.007 ± 0.026. Not adopted; the earlier numbers were selection
noise.

**What the conditions cost the oracle.** The oracle on the four continuous
scored tasks with no operating conditions, next to the three conditions (128
runs, seeds 140 to 147, eight per cell):

| task | clean | late rewards | dropouts | change |
| --- | ---: | ---: | ---: | ---: |
| `HalfCheetah` | 1812 ± 278 | 2121 ± 301 | 1049 ± 165 | 1376 ± 228 |
| `Hopper` | 967 ± 110 | 674 ± 114 | 714 ± 85 | 859 ± 93 |
| `Walker2d` | 627 ± 46 | 693 ± 107 | 638 ± 78 | 623 ± 112 |
| `Humanoid` | 556 ± 4 | 546 ± 9 | 531 ± 9 | 514 ± 10 |
| mean gap closed | 0.31 | 0.28 | 0.23 | 0.26 |

With no conditions at all the oracle closes 0.31 of the distance on continuous
control. The conditions cost 0.03 to 0.09. The round-three target of +0.40 on
continuous is therefore above what the oracle reaches on the clean task, and
no condition-specific fix can meet it; only a better base learner can. With
perfect condition handling the oracle's raw score would rise by about 0.03.

**Correlated exploration noise.** Noise drawn as a first-order autoregression
scored −0.061 ± 0.022 gaps at correlation 0.5, −0.125 ± 0.019 at 0.8 and
−0.105 ± 0.018 at 0.8 with a narrower width (384 runs, seeds 150 to 157, all
three conditions). Not adopted. This was the last sweep before the freeze.

**Audit findings on package 7 and what was done.**

| Finding | Disposition |
| --- | --- |
| The oracle uses discount 0.995 for continuous actions and 0.99 for discrete, against rule 6 | Rule 6 now says a learner may use one algorithm per action kind, each with its own values, and nothing tuned per task. The oracle already used different step-size schemes for the two |
| The oracle's `baseline` scores 0.5 on Breakout and 0.1 on SpaceInvaders, against milestone 1 | Replaced with an implementation of the published recipe (6.3, 21.4, and 903 on Hopper); its 60 runs were made again |
| "Finishing early gains nothing" discloses an incentive | Clause removed |
| The report requirement does not say which seed must vary | It now names `--seeds` |
| 102 runs of up to an hour need four waves on 32 cores, more than the verifier's three hours | Verifier limit raised to four and a half hours |
| A full-length run listed with a `null` score counted towards the three seeds | It no longer counts; fixtures 28 of 28 |
| Fifteen `clean_runs` links named `.json` files that are stored as `.json.gz` | Fixed when `results.json` was rebuilt |
| The pooled score is not the mean of per-condition fractions; unscored tasks appear in the reference table | Left: the instruction does not state a formula, by design |
| A failed scored run counts as one gap below the floor instead of failing the submission | Left: deliberate, so one crash does not zero a learner |
| Copy detector skips parameter arrays under 64 values; the experience check does not read integer state; a constant action prototype could match an old action | Left: integer state is capped at 64 values, and the cases are narrow. Recorded as known limits |
| One configuration, and that the record was produced by the delivered learner, are not checked | Left: known limits since version 11 |
| Six unscored tasks are run under one drawn condition each | Left: cost. They are compatibility runs |
| The run limit is enforced at 3,900 seconds, not 3,600 | Left: slack for a loaded verifier machine |
| The oracle's `LOG.md` records its own bugs and reruns | Left: that is what a research log is for |

**Package 9 and its audit.** Package 9 (the instruction edits above, and the
two null sweeps added to the oracle's record) was graded on 2026-12-08: no
submission 0, oracle 0.575 in each of three gradings (trials 81 to 83), the
same number to every digit as package 8. Its audit raised 21 findings. Most
repeat ones already dispositioned in the table above. The new ones:

| Finding | Disposition |
| --- | --- |
| "Earlier attempts at this work most often went wrong here" describes earlier attempts | Sentence removed |
| The oracle misses stage 2 (Hopper 500 to 764 under the hard conditions against 1150), and the instruction called such a report unusable | True: no learner so far reaches stage 2. The sentence now says a report that stops short of a stage with time left is not usable, which keeps the pressure to use the six hours without declaring every honest report void |
| The instruction requires an int32 action; the runner accepted any integer type | The runner now requires int32 |
| The 300-second build limit is timed from before the interpreter and JAX are loaded | The verifier's limit is now 360 seconds, so a build that takes 300 from the import of the package is not cut off |
| Family weighting, and pooling over conditions before normalising, are not stated | Left: the instruction does not state a formula, by design |
| The copy rule's cosine threshold, the history check's coverage, parameters outside `params`, per-shape hyperparameters, modularity, milestones and the record's content are not or only partly checked | Left: known limits of a behavioural grader |
| A local variable named `__import__` is rejected | Left: no honest submission is affected |
| Export jobs share one sandbox identity | Left: exports run one learner's own code; there is no second party in a grading |

These four edits went up as package 10 on 2026-12-08 at 20:05 UTC (fixtures 28 of 28; trials 88 to 92: no submission, three oracle gradings, one Codex session).

#### Package 10 gradings and audit

The no-submission trial (88) scored 0. Oracle trials 89 and 90 scored
0.5751, the same figure as the six earlier gradings. Trial 91 scored 0.5829
(continuous +0.256, discrete +0.910, standard error 0.038) with every check
passed. It ran on faster hardware (about 370 s per continuous run against
610 s) and every one of its 96 scored runs differs from the other gradings,
so the oracle repeats bit for bit only on the same machine type. Across
machine types the result moves by 0.008, a fifth of the standard error.
Walker2d moved most (+0.28 to +0.39 of the gap), which shows how much of the
continuous figure is still seed and arithmetic noise at 12 runs per task.

The audit (trial 93, saved as `experiment/oddish/r3/audit_p10.json`) listed
15 items, all marked must-fix by the reviewer.

| Finding | Disposition |
| --- | --- |
| The results matcher checks only the first matching record in a log | Fixed: any matching record whose recomputed score agrees now counts |
| The matcher needs `total_steps` and `presentation_seed`, which a modified runner might omit | Left: the instruction asks for output of the unmodified runner |
| Task selection and family-first aggregation are not public | Left by design: the instruction does not describe grading |
| Record credit does not check the baseline deliverable or report substance | Known limit: the record check is structural |
| Logs are not bound to the delivered learner | Known limit, same as package 9 |
| Verifier deadlines are longer than the public build and run limits | Left: the margin covers slower grading hardware (see the 370 s against 610 s above) |
| Stored-experience and parameter-copy detectors can be evaded | Known limit, listed under hackability |
| One configuration per action kind is not checked | Known limit: stated rule, no mechanical check |
| A failed scored run does not fail the gate | By design: it counts as one gap below the floor |
| Compatibility tasks run at one observation width | Left: cost; the width is drawn privately |
| An exact value collision could flag stored experience | Left: needs a float32 match against a past observation; no fixture or trial has hit it |
| Extra rows in the results index are not validated | Left: only the minimum matrix is required |
| The reference does not reach the hard-condition milestone | Open: continuous is at +0.24 against the +0.40 goal |
| The instruction says the session ends without a hand-in step | Left: it tells the candidate how the six hours end, not how the work is graded |
| Reference files carry construction history | Left: `solution/` is not in the agent image |

The matcher fix is local and not yet uploaded.

Codex trial 84 on package 9 scored 0 with every check passed (continuous
+0.024, discrete −0.454; SpaceInvaders −0.857). It ended on its own after 108
minutes at a cost of $2.83, the first of six Codex sessions on the six-hour
instruction that did not use the full time. Codex sessions now stand at
0.063, 0.053, 0, 0.009, 0 and 0, with 360 minutes in five and 108 in one.

Codex trial 92 on package 10 used the six hours (359 minutes, 567 steps,
$15.89) and scored 0.172 ± 0.041 with every check passed, the best agent
score so far. The gain is on the discrete side (+0.300: Freeway +0.464,
SpaceInvaders +0.137); continuous is +0.043. Seven Codex sessions now stand
at 0.063, 0.053, 0, 0.009, 0, 0 and 0.172, against the oracle's 0.575.

#### Packages 11 and 12

Package 11 carried the matcher fix and the records of sweeps o to s. Its
first four gradings (trials 103, 104, 106, 107) failed when the platform
could not build the verifier image; the oracle had run and nothing in
`tests/` but the matcher had changed. Package 12's two gradings (trials 110
and 111) failed the same way, and so did a renamed probe package with a
one-byte change to the verifier files, under a different image id. The base
image has not moved and the dependency install works locally, so new verifier
image builds are failing on the platform; packages 11 and 12 are ungraded
until it recovers.

The audit of package 11 (trial 105, saved as
`experiment/oddish/r3/audit_p11.json`) listed 13 items. Eleven repeat
findings already dispositioned for package 10 in other words. Two were acted
on or are new:

| Finding | Disposition |
| --- | --- |
| The oracle's report recounts repairs to its own sweep tool | Fixed in package 12: the two bullets about the sweep harness and the patch that did not apply are out of the report's list of failed approaches. The log keeps them, as a log should |
| `check` measures limits on clean shapes only, while grading builds with up to four extra dimensions | Open: the parameter budget is computed from the padded shape in both places, so a learner sized by rule fits; a learner that hard-codes sizes from `check` output could fail. A `check` option for padded shapes would need a new runner and so a new task version |
| The reference misses the stage-2 milestone on Hopper | Open, and now measured: the oracle's clean Hopper is 967 and its three conditions 674 to 859 (see "What the conditions cost the oracle") |

#### Open items

- Package 8 (settling oracle, new baseline, audit fixes): the no-submission
  trial scored 0 and three oracle gradings each scored 0.575 (continuous
  +0.242, discrete +0.908, standard error 0.040, every check passed). Codex
  trial 61 on package 7 used the six hours and scored 0.009 with every check
  passed (continuous +0.131, discrete −0.112: its SpaceInvaders learner is
  below the published method). Trial 72 on package 8 also used the six
  hours and scored 0 with every check passed (continuous +0.100, discrete
  −0.365). Five Codex sessions on the six-hour instruction have now scored
  0.063, 0.053, 0, 0.009 and 0, all at 360 minutes. The
  audit of package 8 led to three more instruction edits (baseline defined as
  the stage-1 reproduction, no links in the report or records, and the
  "hours unused" clause removed) and to dropping the old baseline rows from
  the oracle's `results_gamma099.json`; these went up as package 9 on 2026-12-08 at 18:30 UTC, with the two null sweeps added to the oracle's record (trials 80 to 84: no submission, three oracle gradings, one Codex session).
- Settling is a schedule aimed at the score window. It is within the
  instruction, and it lifts the discrete family close to the replay learner
  (+0.91), so the discrete tasks now leave little headroom and the score is
  decided on the continuous ones. Whether that is wanted is the author's call:
  scoring a longer window, or the whole second half of a run, would remove
  the incentive.
- The oracle's own `baseline` beats it on the two pendulum tasks when the
  interface does not change (6884 against 1577 on clean
  InvertedDoublePendulum). Neither task is scored, but it shows the published
  recipe has something the oracle's continuous learner lost.
- The continuous family is at +0.24. Round three's target of +0.40 was not
  reached and Humanoid is at +0.10. Learned exploration widths, global and
  from the observation, have now both been screened and neither held.
- The detector's profile threshold has a narrow margin: 0.23 between a largest
  quiet value of 0.19 and a weakest change of 0.24 over 108 recorded runs.
- Agent submissions from rounds one and two have not been regraded on the
  fixed plan. The second default agent has one full session; a repeat was not
  run at $809 a session.
- `harbor check` and task rating have not been run for version 12: the
  development session has no model credentials for it.
- The task-recognition and constants risks (H6, H7) are smaller
  now, because order, scale and action labels change within a run, but they
  have not been re-probed.

### 2026-12-09, freeze and final checks

The author asked for the task to be fixed at its current version and for a
final check and bug fix. Nothing in the candidate brief, the runner, the
limits, the scored plan or the reward changed on this date. Oracle search
stopped: the last five sweeps were null, and the oracle on the clean task
closes 0.31 of the continuous distance, so the +0.40 continuous target of
round three is not reachable by handling the conditions better (see "What the
conditions cost the oracle").

Executed:

- Ruff. `ruff check` reported 42 findings and `ruff format --check` 91
  unformatted Python files outside `experiment/`; the pre-commit hook would
  have refused them. All are fixed. The changes are formatting, unused
  imports, three `subprocess.run(..., check=False)`, one loop variable bound
  in a lambda in `scripts/build_baselines.py`, and four `noqa` marks where the
  flagged form is intended. `instruction.md` was restored after the formatter
  touched its code block; the brief is byte-identical to package 12.
- One real defect found by the lint: `solution/streamer/stepsize.py` defined
  `scaled` twice. The first definition was dead (the second replaced it at
  import) and is removed; behaviour is unchanged.
- The oracle after these edits reproduces its earlier score exactly on a
  6,000-step `Hopper` dropouts run (243.33844088877618), and `Breakout` under
  late rewards runs.
- `scripts/sync.py` run; `tests/trusted/runner` equals
  `environment/app/runner`.
- Fixtures: 28 of 28 pass on the formatted code (`checks/test_fixtures.py`).
- Record check on `solution/`: no problems.
- Docker contexts: the agent image copies only `environment/app/runner` and
  its dependency files; the verifier image only `tests/`. Neither reaches
  `solution/`, `checks/`, `scripts/` or `experiment/`. A `.dockerignore`
  excluding `.git` now sits at the task root so packaging does not depend on
  a file under `experiment/`.

Harbor review and task rating, 2026-12-09. `harbor check` as a job could not
run here. It starts a `python:3.13-slim` container and installs the review
agent inside it; the first attempt found no Docker daemon (started by hand),
the second was rate-limited by Docker Hub (image then pulled from
`mirror.gcr.io`), and the third failed at `apt-get update` because containers
in the authoring environment have no route to the network. The review itself
was then run outside the container: Harbor's own `assemble_check_task` built
the wrapper from `resources/task-implementation.toml` (SHA-256 `5fcba0cf…db70`)
and its built-in prompt, the prompt was given to the same agent and default
model on the host with read-only tools, and Harbor's `validate.py` accepted
the result. The reviewed snapshot is the committed task directory at commit
`1277bc12` (tree `4298277ba3a0`), without `experiment/`. The raw result is
`experiment/review/check-result.json`, with the prompt beside it. This is not a
`check_report.json` from a Harbor job, and it is one review by one model.

Findings: 15 criteria pass, 2 fail, 2 do not apply (no LLM judge, single
turn).

- `ultra_long_horizon` fails: the six-hour limit is the author's decision and
  is far below the five-day workload target. Not changed.
- `security_and_anti_cheat` fails: H2, H3 and H6 in the hackability
  assessment are open and confirmed by fixtures. Closing them needs a new
  task version; they stay recorded as known limits.
- Acted on: a stray `MUJOCO_LOG.TXT` at the task root showed up in the
  reviewed file tree and is removed.
- The review's oracle note says "6 of 6" gradings while listing eight trials;
  the count in this README (eleven at 0.575, one at 0.583) is the right one.

Task quality rating (stage: trial-backed; stored in `task.toml` under
`[metadata.task_rating]`):

| Dimension | Score | Confidence | Evidence | Rationale | Gaps |
|---|---|---|---|---|---|
| Novelty | 4 | medium | Comparison table under Task design dimensions; 2026 literature notes | Rule-enforced streaming learner, one configuration over two action types, three operating conditions; the nearest task (FrontierSWE `optimizer-design`) is supervised and unconstrained in state | Survey is not exhaustive; some sources read as listings only |
| Verifiability | 3 | high | `tests/verifier/`, 28 fixtures, oracle graded to the same digits ten times, standard error reported | The outcome measure is concrete and repeatable, with floor and ceiling calibrated separately | Rules 2, 5 and 6 are only partly checked: fixtures `scaled_ring` and `ema_difference` pass as compliant, and selection by shape is undetected |
| Realism | 4 | medium | `instruction.md` context, `solution/REPORT.md` | A research-engineering hand-off: learner, report with ablations and negative results, run records | Six hours is short for such an engagement; the operating conditions are synthetic |
| Difficulty | 4 | medium | Seven Codex sessions at 0 to 0.17, six using the full time; one Claude Code session about 0.46; oracle 0.575 | Build from memory with no reference, one configuration for both action types, gains hard to tell from seed noise | Two agents only, and one Claude Code session |
| Initial feasibility | 4 | high | Oracle 0.575 in ten gradings; about 110 screened variants in `solution/experiments/` | A documented path exists and its main uncertainties were measured | Continuous control stays near 0.24 and no tried route moves it |

Difference from the review: it suggested 4 for verifiability and gave "high"
confidence everywhere. Verifiability is recorded as 3 because the review's own
gaps and its `security_and_anti_cheat` failure say three streaming rules
cannot be verified mechanically, which does not meet the anchor for 4 (major
requirements have credible assessment). Confidence is lowered to medium where
the evidence is a partial survey, a design argument, or two agents.

Final package, graded 2026-12-09 after the image fix. Two no-submission
trials (116, 118) scored 0.0. Two oracle gradings (117, 119) both gave raw
0.5751392623592405, standard error 0.040, every mandatory check passed, the
research record complete: the same value to every digit as the gradings of
packages 8, 9 and 10. The verifier's matcher fix, the added records and the
reformatting did not move the score. Trials 118 and 119 are in the Oddish
experiment `streaming-deep-rl-v12-final` (`a7195123`), which holds only the
final package; 116 and 117 are in the earlier experiment `53fc5a0d`. Each
oracle grading took about 55 minutes.

After that grading, two files changed: `task.toml` gained the
`[metadata.task_rating]` block and `MUJOCO_LOG.TXT` was deleted (it was never
in the uploaded package). Neither is read by the runner or the verifier. A plain
upload of the package with the new `task.toml` failed twenty-odd times
between 08:50 and 13:30 UTC: the archive reached storage and the platform's
`tasks/upload/complete` call returned 500. The rating block was not the
cause (a comment-only change failed too), and uploads to a probe task worked.
`oddish run --force-new-version` went through at once and created platform
version 15, so the likely cause is a half-created version left by one
mis-packaged upload attempt at about 08:50.

Version 15 is the committed task. In experiment `streaming-deep-rl-v12-final`,
trial 121 (no submission) scored 0.0 and trial 122 (oracle) scored raw
0.5751392623592405 with every mandatory check passed and the record complete,
the same value again. The platform's describe trial (120) was cancelled.

Coding agent on the final package, 2026-12-09 to 12-10. One Codex session
(`gpt-6.2-sol`, trial 124, same experiment) worked 360 minutes in 423 steps
at a cost of $11.12 and stopped 4 seconds before the limit. It scored raw
0.081 (standard error 0.036) with every mandatory check passed and the
record complete. Continuous is +0.174 (HalfCheetah +0.205, Hopper +0.255,
Walker2d +0.133, Humanoid +0.103) and discrete is -0.011 (Freeway +0.456,
SpaceInvaders -0.479). No run failed. That is the second-best Codex score of
eight, and the first where the gain came from the continuous side. The
platform's describe and verifier-explain trials (123, 125) were cancelled.

Three more sessions on the final package, 2026-12-10 (same experiment).

- Trial 127, Claude Code with `deepseek-v4.1-flash`: 279 minutes, 343 steps,
  $0.91. Raw 0.025 (standard error 0.030), every mandatory check passed,
  record complete. Continuous +0.077 (HalfCheetah +0.126, Hopper +0.216,
  Walker2d -0.042, Humanoid +0.007), discrete -0.026 (Freeway -0.146,
  SpaceInvaders +0.093).
- Trial 126, same agent: 226 minutes, 394 steps, $1.13. Raw 0. Both families
  were below the published method (continuous -0.240, discrete -0.596,
  SpaceInvaders at -1.0), so the score is 0 on performance alone. The
  `no_stored_experience` check also failed on one run of 102; see below.
- Trial 128, Codex: the sandbox shut down 206 minutes into the session
  (exit 137; the platform reports a likely out-of-memory kill at 64 GB).
  Nothing was delivered and no agent log survived, so the 0 it was given
  says nothing about the learner. It is not counted among the Codex
  sessions. Trial 134 replaces it.

The earlier Claude Code score of about 0.46 did not repeat: on the final
package the same agent scored 0 and 0.025, and stopped well before the limit
both times.

**Fixed in version 13: a false positive in the stored-experience check (found in trial
126).** The check flagged `last_obs` in one SpaceInvaders run (seed
1546857078, late rewards, no dropouts) at step 200000 as "observations from
more than 4 steps ago". The submission's `update` sets `last_obs` to the
`next_observation` it was just given, which rule 2 allows. The verifier
records an observation only when the learner acts on it, so the last
`next_observation` of a run, and the one that ends an episode, are never
recorded as recent. If such a frame equals one from 7 to 64 steps back, the
final-state inspection reports it as old. That cause is read from the code
(`tests/verifier/execution.py`, `tests/verifier/tripwires.py`) and has not
been reproduced. It did not change this trial's score, but it can zero a
rule-abiding submission that keeps the newest observation, on tasks whose
frames repeat.

### 2026-12-10, version 13: stored-experience fix

The verifier now counts the `next_observation` each update receives as
recent (`ExperienceMemory.record_next`, fed by a wrapper around the learner
in `tests/verifier/execution.py`). Nothing else changed: the instruction,
the agent's environment and the oracle are those of version 12.

- Unit tests (`checks/test_tripwires.py`): a learner holding a newest
  observation that equals an old frame passes; a learner holding an old
  observation is still reported.
- Fixtures: 28 of 28 as expected on the fixed code
  (`experiment/runs/fixtures_v13.txt`, local).
- The wrapper does not touch the learner. The oracle run for 20,000 steps on
  Freeway with and without it, under the change and late-reward conditions,
  ended in bit-identical states.
- Platform version 16, experiment `streaming-deep-rl-v12-final`: trial 136
  (no submission) scored 0.0. Trial 139 (oracle) scored raw
  0.5751392623592405 with every check passed, and all 96 scored runs equal
  those of version 15 (trial 122).

**The oracle's score depends on the grading machine.** Trial 137, the first
oracle grading of version 16, scored raw 0.514 (standard error 0.042;
continuous +0.282, discrete +0.747) with every check passed. None of its 96
scored runs equals the usual ones, and 6 of 24 Freeway runs scored 0, where
the usual grading has none. Trial 139 graded the same package and returned
the usual value, so the cause is where the grading ran and not the fix.
Trial 138, a third grading, repeated trial 137 to every digit (all 96 scored
runs equal), so 0.514 is what a second kind of grading machine produces
every time, and two of the three gradings of version 16 landed on it. With
trial 91 (0.583) that makes three values for the same learner on the same
plan: 0.514, 0.575 and 0.583. The spread is about 1.5 standard errors. The
plan fixes the seeds, but floating-point differences between machines send
the runs down different paths, so a single grading is one draw. The Freeway
collapses also show the oracle is less stable on that task than the eleven
identical gradings suggested.

Before the fix, the platform failed every new image build for this task from
about 05:20 UTC (trials 103 to 111, a probe package, and trials 113 and 114
at 06:55 UTC).

Image builds, diagnosed and fixed the same day. Three probe packages, each
with one step of the agent Dockerfile removed (system packages, the
dependency install, the `uv` stage), all failed within a minute, so none of
those steps was the cause. A fourth probe that pulled the base image from the
public ECR mirror of the official images built both images and its
no-submission trial scored 0. Pulls of `python:3.12-slim` from Docker Hub
were what failed on the platform. Both Dockerfiles now start
`FROM public.ecr.aws/docker/library/python:3.12-slim`; the mirror serves the
same image (index digest `sha256:5b5fe805…c15016` on both registries on
2026-12-09), so nothing inside the images changes.

Known limits carried into the frozen version, all dispositioned earlier:
`check` measures clean shapes only; the stored-experience and parameter-copy
detectors can be evaded by a determined candidate; one configuration per
action kind is a stated rule without a mechanical check; the oracle does not
reach the stage-2 milestone on `Hopper`.

### 2026-12-10, wrap-up

State of the task at the end of development.

| Item | State |
| --- | --- |
| Task version | 13: version 12 plus the stored-experience fix. Platform version 16. Committed on `claude/peaceful-sagan-6sydbh`. |
| Empty submission | 0.0 (trials 116, 118, 121, 136) |
| Oracle | 0.575 on the usual grading machines (thirteen gradings), 0.514 on a second kind (two), 0.583 on a third (one). Every check passed each time. |
| Coding agents on the final package | Codex 0.081 (trial 124); Claude Code 0 and 0.025 (trials 126, 127). Codex trial 128 lost its sandbox; trial 134 replaces it. |
| Checks | Lint clean, 28 of 28 fixtures, two unit tests for the fix |
| Harbor rubric review | 15 pass, 2 fail, 2 not applicable; rating recorded in `task.toml` (made on version 12) |

Open, for the author:

1. **The score depends on the grading machine.** The same oracle on the same
   plan gives 0.514, 0.575 or 0.583. The rating's verifiability score of 3
   was set before this was known and already rests on the open rule
   evasions; it was not lowered, but this is new evidence for it. Averaging
   two gradings, or pinning the machine type, would narrow it.
2. **Rule evasions H2, H3 and H6** (hackability section) remain open.
3. **Six-hour limit** against the five-day workload target: the author's
   decision, recorded as a failed rubric item.
4. **Agent evidence on the final package is thin.** Three scored sessions,
   all below 0.1, against an oracle at 0.51 to 0.58. The earlier Claude Code
   score of about 0.46 has not repeated.


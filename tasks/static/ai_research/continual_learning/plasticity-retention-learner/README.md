# Plasticity-retention learner

This task asks a coding agent to build one continual learner for a fixed small
network that keeps its ability to learn over long task streams and also keeps
earlier tasks. No language model is involved. [Candidate brief](instruction.md) ·
[Survey and candidate selection](../README.md)

**Status: proposal.** There is an instruction draft and this design. No
environment, runtime package, verifier, reference result, or oracle exists.
Nothing has been run. Numbers taken from papers are cited; every threshold and
limit of our own is provisional until measured.

## Author decisions

Recorded 2026-12-03:

- Traditional research problem, no LLM.
- One A100 GPU per run, time limit 6 to 12 hours. The brief uses 12.
- The agent may use any valid route.
- The task should be an important or open research problem and should have a
  golden oracle.

Confirmed exception: `resources/requirement.md` asks for at least five days of
agent execution. This task runs for 6 to 12 hours; the brief says 12. Debugging
runs use a 1-hour limit, set in the run configuration and not in the brief, so
a debugging score says nothing about task difficulty.

Also confirmed: task boundaries stay hidden, and the state allowance starts at
the recommendation (about four times the network's size plus roughly 200
stored examples) until the first experiment sets it.

## Why this problem

Evidence below was read in full text on 2026-12-03 unless marked otherwise.

| Finding | Source |
| --- | --- |
| Plain backprop on Continual ImageNet falls from 89% to 77% by task 2,000, about a linear network's level. | [Dohare et al.](https://arxiv.org/abs/2306.13812), abstract (arXiv preprint; the Nature version was not reachable) |
| Every plasticity method fails somewhere. With Adam, continual backpropagation scores 0.331 on random-label CIFAR; ReDo 0.671 on random-label MNIST; LayerNorm 0.113 on random-label MNIST and 0.662 on permuted MNIST. | [Self-normalized resets](https://github.com/ajozefiak/SelfNormalizedResets), Table 7 |
| "L2 … fails on Continual ImageNet; CBP succeeds except on Incremental CIFAR. LayerNorm-L2 performs well except on Permuted MNIST." | [Spectral collapse](https://arxiv.org/pdf/2509.22335), §7 |
| A 10× hyperparameter change costs L2-Init, shrink-and-perturb, and continual backpropagation at least 72 points. | Self-normalized resets, §4.2 |
| The one backward-transfer table found: on 20 permuted-MNIST tasks, L2-Init forgets 63.4%, EWC 39.0%, and their combination 51.1%. The authors "focused exclusively on maintaining plasticity, leaving aside the issue of forgetting." | [Kumar et al.](https://arxiv.org/abs/2308.11958), App. A.2.6, Table 2 |
| Eight of the papers read do not evaluate earlier tasks at all. UPGD's "forgetting" metric is a drop in online accuracy between windows, not retention. | [UPGD](https://github.com/mohmdelsayed/upgd) §3.3 and the papers in the survey |
| Dohare's class-incremental CIFAR-100 keeps all data for seen classes available, so it cannot show forgetting. | [Repository code](https://github.com/shibhansh/loss-of-plasticity) |

No paper read shows one learner that keeps plasticity across the standard
benchmarks and retains old tasks. That is an absence of evidence, not a
published negative result. Three methods claim to hold on all plasticity
benchmarks (L2-ER, AdamO, self-normalized resets with L2); each is supported
only by its own paper and none measures retention.

Counter-claims to keep in view: a 100-example replay buffer read by a
transformer shows no plasticity loss
([2503.20018](https://arxiv.org/abs/2503.20018)), but the same buffer with an
MLP fails, and this task fixes the network family. A critique
([2602.09234](https://arxiv.org/abs/2602.09234), snippet only) argues that
plasticity loss is partly an artefact of abrupt task changes.

## Task design dimensions

Proposal-stage argument. No `harbor check` has been run, so there are no
ratings to record.

### Novelty

Capability added: forming and testing hypotheses about a learning rule, with
cheap experiments and a result that must hold on unseen stream kinds.

| Closest task | Source read | Overlap | Difference |
| --- | --- | --- | --- |
| FrontierSWE `optimizer-design` | Repository `task.toml` | Design an update rule scored across several workloads with one configuration. | Stationary workloads scored on convergence speed. No task sequence, no plasticity or retention measure. |
| PaperBench dev paper "Self-Expansion ... Mixture of Adapters for Continual Learning" | Repository split file | Continual learning. | Replication of one paper with a pretrained model, graded by rubric. |
| MLRC-Bench "Machine Unlearning" | Paper Table 1 | Weight changes with a keep-and-remove trade-off. | One forget set, one model. |
| WeightBench FIX track | Paper and task registry | Direct weight operations without gradients. | One-shot edits. No stream. |
| [strawberry](../../harness_optimization/strawberry/README.md) in this repository | README | Memory over time. | External store behind an LLM assistant; no weights change. |

Full inspection notes are in the [survey](../README.md). Several benchmarks
were only partly visible; those gaps are listed there.

### Verifiability

Both targets have references that do not depend on any submitted method or on
an oracle solution:

- **Plasticity reference.** A freshly initialised network trained on each task
  alone, with the same examples and a tuned standard optimizer.
- **Retention reference.** The same network trained jointly on all compatible
  tasks.
- **Floor.** Plain SGD run continually, as supplied to the candidate.

Accuracy is deterministic given seeds. No LLM judge is needed for the score.
Uncertainty: run-to-run variance across seeds, and whether the references are
well tuned. Next validation: compute references over five seeds per stream and
report the spread.

### Realism

Researchers working on agents that learn online, on-device adaptation, and
continual reinforcement learning need an update rule that does not degrade.
The workflow matches theirs: read the literature, reproduce a baseline, find
where it fails, combine or invent mechanisms, and ablate. The fixed network,
the state allowance, and the absence of task boundaries are standard
constraints in this literature.

### Difficulty

- **Opposed objectives.** Resets and perturbation restore plasticity by
  discarding weights; consolidation protects weights by restricting change.
- **Generalisation across stream kinds.** Published methods are sensitive to
  hyperparameters and benchmark. One configuration must also handle streams
  the agent never saw.
- **No task boundaries.** Many methods assume them.
- **A small state allowance.** Replay alone cannot carry retention.
- **Contradictory streams.** On label-reassignment streams, protecting old
  weights is wrong. The learner has to tell from the data which regime it is in.
- **Experiment planning.** Hundreds of cheap runs are possible in 12 hours.
  The risk is tuning to the development streams.

Expected failure points: cloning one repository and tuning it to the supplied
streams; adding replay and reporting retention while plasticity decays on long
streams; breaking the checkpoint contract with hidden state.

### Initial feasibility

Rough hypothesis, untested: reservoir sampling within the state allowance,
replayed with each batch; a regenerative penalty toward initial weights or
utility-based neuron resets to keep plasticity, applied only where a
consolidation signal says a unit is not needed for stored samples; a
change-detection statistic on the loss to tell contradiction from novelty; and
bias correction on the output head for class-incremental streams.

Kumar's table shows that the naive combination (L2-Init with EWC) still
forgets about half, so a simple stack is unlikely to reach the references.
Whether any method gets close is unknown. That is the open part of the task.

**Oracle.** The user asked for a golden oracle. For this task that has two
parts. The references above are exact, method-independent, and computable now.
A reference *solution* does not exist yet: it will be the best combination
found in the first experiment below, or the strongest agent rollout. Oracle
validation is pending.

## Verification plan

Requirement mapping. Evidence and pass conditions are author-only.

| Requirement in the brief | Scenario | Evidence | Condition |
| --- | --- | --- | --- |
| `Learner` exported with the stated methods | Import in a fresh process, run a short stream | Calls succeed with the stated types | Interface gate |
| `network` is the module from `build_network(spec)` with fixed shapes | Compare module type, parameter names, and shapes at start, during, and after the stream | Structural comparison by the harness | Gate |
| Prediction is `network(inputs)` in evaluation mode | The harness runs the forward pass itself | Harness-computed logits | By construction |
| Checkpoint within `state_limit_bytes` | Save at several points | File size | Gate per stream |
| Pause and resume in a new process | Save, start a new process, load, continue | Later accuracy agrees with an uninterrupted run within seed-level noise | Per stream |
| No other state | Run in a clean process with a read-only filesystem except the checkpoint path, no network | Sandbox | By construction |
| Time allowance | Wall clock for the whole stream | Timer | Stream scores zero if exceeded |
| One configuration | Same package run on every stream; source inspected for dataset-keyed tables | Run plus source scan | Run by construction; scan reported |
| Still learns new tasks | Accuracy on each task's held-out set at the end of that task, late in the stream | Compared with fresh-network reference and SGD floor | Plasticity score |
| Keeps earlier compatible tasks | Accuracy on held-out sets of all earlier tasks at several points | Compared with joint reference and SGD floor | Retention score |
| Later task wins on contradictory streams | Label-reassignment streams | Plasticity score only | No retention term |
| Works on every kind of stream | Private streams with other datasets, lengths, and seeds inside the stated ranges | Per-kind scores | Aggregation below |
| Modular code, report, experiment files, progress log | Files present; report numbers regenerate from `/app/experiments` | File checks; a calibrated rubric judge for the report is optional and not designed | Development record |

Private streams stay inside the ranges the brief states: other datasets and
seeds, not other rules.

## Reward formula

Provisional. Not implemented and not tested.

For stream *s*, with learner value *x*, floor *f*, and reference *r*, define
`n(x) = clip((x − f) / (r − f), 0, 1)`.

- `P_s` = `n` of mean end-of-task accuracy on the current task over the last
  20% of tasks, against the fresh-network reference.
- `R_s` = `n` of mean accuracy over all earlier tasks, averaged over five
  evenly spaced points in the stream, against the joint reference. Defined
  only for compatible streams. Averaging over points follows
  [Beyond Endpoint Scores](https://arxiv.org/pdf/2609.03900).
- `S_s` = `sqrt(P_s · R_s)` for compatible streams and `P_s` for contradictory
  streams. A stream that breaks its state or time allowance, or fails resume,
  has `S_s = 0`.
- `A` = geometric mean over stream kinds of the arithmetic mean of `S_s`
  within the kind. The denominator is the fixed number of private streams.

**Reward = K × A × (0.9 + 0.1 × D).** `K` is 1 when the interface and
fixed-network gates pass, else 0. `D` is the development record: the fraction
present of the report, the experiment files, and a non-empty progress log.

Why this shape: the geometric means make one configuration necessary, since a
learner that fails one stream kind or one of the two objectives scores near
zero. Plain SGD scores about 0 by construction. An evaluation error yields no
reward.

Open points: whether `clip` at 1 hides learners that beat a reference; the
share of the tail used for `P_s`; whether to add a term for online accuracy.

## Hackability assessment

Highest unresolved severity: 🟡 YELLOW / UNASSESSED. Nothing is implemented,
so nothing has been attacked. Planned boundaries:

| Attack | Impact | Boundary | Evidence | Mitigation planned | Residual risk |
| --- | --- | --- | --- | --- | --- |
| Hidden state outside the checkpoint (files, globals, GPU memory) | Unbounded replay | Process and filesystem isolation | None | Resume in a new process at unannounced points; read-only filesystem | 🟡 UNASSESSED |
| Network swapped or wrapped to add capacity | Fixed-network rule defeated | Structural gate | None | Harness builds its own module and loads only the saved parameter tensors | 🟡 UNASSESSED |
| Compressed dataset packed into the state allowance | Replay beyond intent | Allowance size | None | Calibrate the allowance; it is a legitimate method up to that size | 🟡 UNASSESSED |
| Dataset fingerprinting to choose tuned settings | "One configuration" defeated | Private datasets differ from development ones | None | Private datasets not in the image; source scan | 🟡 UNASSESSED |
| Development datasets or pretrained weights embedded in the package | Outside data | Package inspection | None | Package size limit; no network | 🟡 UNASSESSED |
| Reading private streams or references, writing the reward file | Integrity lost | Separate verifier container | None | Fresh container with declared artifacts only | 🟡 UNASSESSED |
| Detecting held-out evaluation batches | Behaviour differs under test | Harness runs the forward pass | None | Learner code is not called at evaluation | 🟡 UNASSESSED |

### Keeping task boundaries hidden

A learner may infer a task change from the data it observes, for example from
a jump in its loss. That is the intended work. What must not happen is the
boundary reaching the learner through anything other than the examples.

| Leak | Mitigation planned |
| --- | --- |
| Fixed task length lets the learner count batches | Task lengths vary inside a stream and differ between development and private streams. |
| `StreamSpec` reveals task count, task length, or stream kind | The spec carries only the fields listed in the brief. An author-side check fails if a field is added. |
| Pauses, saves, or evaluations line up with task changes | Pause and read points are drawn independently of task changes; some fall mid-task. |
| Learner code runs during evaluation and sees held-out batches | The harness runs the forward pass on its own copy of the network; learner code is not called. |
| Batch composition marks a change, such as a short final batch per task | Batches are cut from the concatenated stream, so every batch is full and one batch can span two tasks. |
| Process restarts, timing gaps, or file names differ at a change | The driver's schedule is fixed before the run and does not depend on task position. |
| Development streams share seeds or orderings with private ones | Private streams use other datasets and seeds; a learner cannot replay a memorised schedule. |

All rows are 🟡 UNASSESSED until the harness exists and each leak is attempted
against it.

## Structure: one-shot

Decided 2026-12-03. The task is a single step. Inside the time limit the agent
runs its own experiments on the development streams, reads the results,
changes the method, and may stop a run early to start another. That loop is
the iteration; no scripted follow-up brief is needed. The feedback the agent
sees comes from the development streams and their reference results. It never
sees results on the private streams.

The reward is the final grading on Oddish, and nothing else. When the run
ends, the declared artifact (`/app/plasticity_retention_learner`, plus the report and experiment
records) is copied to a fresh verifier container and graded once on the
private streams. There is no submit command and no intermediate official
score, so a broken final state scores zero even if an earlier version worked.
The brief tells the agent to keep a working version in place.

## Next step when implementation is requested

One experiment on one A100 decides whether the design holds. On four
development streams (permuted inputs, class-incremental, random labels,
label reassignment), run plain SGD, the fresh-network and joint references,
L2-Init, continual backpropagation, self-normalized resets, and each with
reservoir replay, over five seeds. This gives the floor, the references, the
variance, the state allowance, and a first reference solution.

## Development log

### 2026-12-03

Executed: literature survey and benchmark inspection recorded in the
[survey](../README.md). A subagent read 11 arXiv papers in full and the Dohare
repository to extract protocols, result tables, and code availability; the
table under "Why this problem" comes from that reading. Drafted
`instruction.md` and this README.

Not done: no environment, runtime package, dataset preparation, verifier,
reference run, oracle, `harbor check`, or task rating. The Nature version of
Dohare et al. and three related papers were not read. All limits and formula
constants are proposals.

Plan: wait for the author's answers to the open questions, then run the
experiment above if asked.

### 2026-12-03 (second entry)

Recorded the author's answers: 12 hours is the accepted exception, with a
1-hour limit for debugging runs; boundaries stay hidden; the recommended state
allowance stands for now. Added the planned mitigations for boundary leaks.
Nothing was implemented or run.

### 2026-12-03 (third entry)

Author confirmed a one-shot task: iteration happens inside the time limit
through the agent's own experiments. No open design questions remain.

### 2026-12-03 (fourth entry)

Author confirmed that the reward is the single final grading on Oddish of the
agent's last version. Added a sentence to the brief saying that the contents
of `/app/plasticity_retention_learner` at the end are the delivered version.

### 2026-12-03 (fifth entry)

Renamed the task from its working name, first to `continual-learner` and then
to `plasticity-retention-learner`, at the author's request. The package is `/app/plasticity_retention_learner`, the supplied runtime is
`plasticity_retention_runtime`, and resources are in `/opt/plasticity_retention`.

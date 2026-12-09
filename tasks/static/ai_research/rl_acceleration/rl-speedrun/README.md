# RL speedrun on unseen environments

Can an agent make reinforcement learning fast? The agent gets a slow but working PPO trainer, a C99 environment interface, and a handful of public environments. It must deliver a trainer that turns an environment it has never seen into a strong policy in as little wall-clock time as possible on one A100. We run the trainer on private environments written to the same interface, take the policies it saved during each 300-second run, and measure how good the latest one was at fixed moments. [Candidate brief](instruction.md)

The task is modelled on two recent projects that train small policies in seconds: [FlashRL](https://github.com/codingfisch/flashrl) (MIT, inspected at `64a404b7`, 2026-12-08), which compiles each C environment into fused CUDA rollout and backward kernels and reports about 1B steps per second, and [PufferLib](https://github.com/pufferai/pufferlib) (MIT, inspected at `ea7f9893`, 2026-10-14), whose current trainer is C/CUDA (`src/pufferl.cu`) with C environments compiled in, tuned defaults and its own hyperparameter search (Protein). Both show that one or two orders of magnitude separate a typical PyTorch PPO loop from what is possible, and that the gain comes from several layers at once: where the environment runs, how rollout and learning are fused, network shape, optimiser and batch sizing.

**Status (2026-12-09): design draft.** The brief and this note exist. Nothing is built or measured: no interface header, environments, starter trainer, verifier, oracle or `task.toml`. Every number below is an estimate unless it says otherwise.

## How a run works (planned)

The environment interface is one C99 header per environment, close to FlashRL's: a plain-data state struct and `env_reset`, `env_step` and `env_obs` functions that take a caller-supplied random-number state, compiled as host code or, with a macro, as CUDA device code. `env.json` gives the observation size, the discrete action heads and the episode step limit. Only discrete actions in version 1.

For each run the verifier copies `/app/trainer` read-only, creates an empty `OUT_DIR` and scratch directory owned by an unprivileged user, and starts `train ENV_DIR OUT_DIR` with no network on the single A100. The clock starts at `exec`. A root watcher picks up every `policy-<n>.onnx` that is renamed into `OUT_DIR`, stamps its arrival with the verifier's monotonic clock, and copies it into a root-only directory with its hash. At 300 seconds every process of that user is killed (cgroup), the GPU is checked to be idle, and the user's writable directories, including compiler and kernel caches, are wiped before the next run.

After all runs, the verifier's own build of each environment evaluates the policies with ONNX Runtime: 1,024 episodes on private seeds, actions sampled from each head's softmax, recurrent state zeroed at episode start. The trainer's copy of the environment plays no part in evaluation, so editing rewards or episodes during training only matters through the policy it produces.

## Reward formula (proposed, version 1)

```text
reward = K × S                                   range 0 to 1

K  interface gate, 0 or 1. K = 1 only when all hold:
     1. /app/trainer/train is an executable regular file; the folder is at most
        1 GB and has no symbolic link that leaves it
     2. on one public environment, with a private seed, the trainer saves at least
        one policy within 300 s that passes the policy-format check
   Otherwise K = 0, nothing else runs, and the reward is 0.

S  quality, 0 to 1
   S = (1 / (E × R × M)) Σ_e Σ_r Σ_m q(e, r, m)
   E = 6 private environments, R = 3 runs per environment (private seeds),
   M = 4 marks at T/8, T/4, T/2 and T with T = 300 s (37.5, 75, 150, 300 s)

   q(e, r, m) = clip((G − G_rand[e]) / (G_ref[e] − G_rand[e]), 0, 1)
   G          mean return over 1,024 episodes of the latest valid policy that
              arrived at or before mark m; no valid policy by then gives q = 0
   G_rand[e]  mean return of the uniform random policy
   G_ref[e]   reference return: mean final return of the strongest measured
              reference trainer after a one-hour run, 3 seeds, stored in the
              verifier image
```

The denominator is fixed at 72 cells. A run that crashes, saves nothing or saves only invalid files keeps its cells at 0. A crash of the verifier's own environment build, a missing GPU, a missing reference return or a run that cannot be timed is an evaluation error: a diagnostic is written and no reward.

`reward = score_raw = K × S`, following the guidance to publish a direct `[0, 1]` score. `/logs/verifier/raw_score.json` holds every cell before aggregation: the policy used, its arrival time, `G`, `q`, plus `G_rand`, `G_ref`, `K`, `S` and the formula version. A change of marks or of `G_ref` is recomputed from that file without new runs, because the arrival times and per-policy returns of every saved policy are kept, not only those chosen at the marks.

Why this measures the request. The brief asks for strong policies as early as possible and continued improvement to the end. Averaging over marks spaced by doubling rewards both, and the T/8 mark rewards trainers whose start-up and compilation are short. Clipping at `G_ref` stops one easy environment from dominating. Steps per second appear nowhere, so a fast loop that does not learn scores 0.

| Submission | K | S | Reward |
| --- | --- | --- | --- |
| No `train`, or no valid policy on the smoke environment | 0 | not computed | 0 |
| Saves random-quality policies | 1 | about 0 | about 0 |
| Matches the reference return from 37.5 s on, everywhere | 1 | 1 | 1 |
| Starter trainer (hypothesis, unmeasured) | 1 | 0.05 to 0.15 | same |
| FlashRL or PufferLib adapted (hypothesis, unmeasured) | 1 | 0.5 to 0.8 | same |

The private environments and `G_ref` are to be chosen so that no measured reference reaches `G_ref` by T/8, to avoid a ceiling, and so that the starter clearly scores above 0 somewhere, to avoid a floor.

## Verification coverage

| Brief requirement | Evidence | Pass condition |
| --- | --- | --- |
| `train ENV_DIR OUT_DIR` exists and runs | Gate on a public environment | At least one valid policy within 300 s |
| Policies in the stated ONNX format | Format check on every saved file: inputs, outputs, shapes, operator list, size limits, no external data or custom domains | Invalid files are ignored |
| Works on unseen environments | Six private environments, three runs each | Continuous: S |
| Strong policy early and improving to the end | Latest valid policy at four marks | Continuous: S |
| Quality on the unmodified environment | Verifier's own environment build | Continuous: S |
| No pretrained weights, demonstrations or hand-written policies | Private environments make them useless; size limit | Not checked directly, see hackability |
| Nothing from earlier runs | Wiped writable directories between runs | Not scored, enforced |
| At most 1 GB, offline | File gate; no network in both containers | Gate |
| `NOTES.md` | Read by authors in trajectory review | Not scored |

## Task design dimensions

Ratings stay `UNASSESSED` until `harbor check` and the task-rating skill have run.

| Dimension | Argument | Evidence and open questions |
| --- | --- | --- |
| Novelty | Training-speed benchmarks exist for language models and image classifiers, and kernel benchmarks time single operators. Here the agent owns the whole RL stack, from simulation to optimiser, and is scored on environments it never saw, with wall-clock time to a good policy as the objective. Internally, [craftax-teacher](../../open_ended_rl/craftax-teacher/README.md) fixes the learner and its step budget and asks for a curriculum; this task makes the learner and its speed the subject. | Closest public work, from memory and not re-inspected: RE-Bench's "Optimize LLM Foundry" and "Optimize a kernel" (wall-clock optimisation with a fixed output), the modded-nanogpt and airbench speedruns (time to a fixed target on a known task, human-reviewed). SWE-Marathon v1 not compared yet. |
| Verifiability | Returns measured by the verifier's own environment build on private seeds. No judge. Arrival times stamped by a root watcher. | Unmeasured: seed-to-seed spread of a trainer at each mark, timing variation of the A100 across Oddish machines, and whether three runs per environment separate trainers that differ by a few percent. |
| Realism | RL practitioners pay for wall-clock time, and the two reference projects exist because of it. The deliverable is the thing a lab would want: a trainer that works on its next environment without retuning. | The 300-second run is short for real problems; it is chosen so the verifier fits on one GPU. |
| Difficulty | Several hard layers must work together: porting the environment to GPU or vectorised CPU, fusing rollout and learning, choosing network and batch size, making hyperparameters hold on unseen environments, keeping compile time inside the budget, and exporting policies without stalling training. Mistakes show up as noise-level differences, so experiments need care. | No trial yet. The 48-hour budget is below the repository's five-day target; see open decisions. |
| Initial feasibility | Both reference projects already reach these speeds on environments like the public ones. A strong agent can plausibly build a CPU-vectorised C build with OpenMP, then move the environment onto the GPU through the device macro, then fuse and tune. | Uncertain: whether the reference trainers can be adapted to the interface and the ONNX export within the protocol, and FlashRL's need for driver 580+ (CUDA 13) on Oddish's A100 machines. |

## Environments

**Public (shipped).** About six environments adapted from FlashRL and PufferLib's Ocean set, with their MIT notices kept: candidates are Cartpole, Pong, Breakout, Snake and 2048 from FlashRL and a memory task from Ocean. They cover vector and pixel observations, one and several action heads, and short and long episodes.

**Private (verifier only).** Six environments written for this task and not derived from a public game, so that recognising a header cannot retrieve a known policy. Each draws its parameters (sizes, speeds, layouts) from a private range at every run. Planned mix: sparse-reward exploration, a delayed-cue memory task that needs a recurrent policy, discretised continuous control, a pixel-observation game, a task with several action heads, and a long-horizon task. Each must compile as host and device code, have `G_rand` well below `G_ref`, and let the strongest reference reach `G_ref` in minutes but not before T/8.

## Compute budget (estimates, unmeasured)

| Container | Hardware | Time |
| --- | --- | --- |
| Agent | 1 × A100 80 GB, 16 CPUs, 128 GB RAM, no network | 48 hours; one public run takes 5 minutes |
| Verifier | 1 × A100 80 GB, 16 CPUs, 128 GB RAM, no network | Gate about 6 minutes; 18 runs × 300 s = 90 minutes; evaluation of every saved policy, about 10 to 20 minutes; limit 4 hours |

GPU memory for the policies in scope is a few GB; the 80 GB card matters only for very large batches. Both containers must use the same GPU model, because the score is wall-clock time.

## SOTA comparison plan

Each runs under the same protocol and the same private environments, with no per-environment tuning, because a trainer cannot know the private environment in advance.

1. **Starter trainer.** The floor.
2. **FlashRL, adapted.** A shim from `rlenv.h` to FlashRL's environment functions, its `flash` backend with default hyperparameters, and ONNX export of its MLP or MinGRU.
3. **PufferLib, adapted.** A shim from `rlenv.h` to its `puf_*` API, `pufferl.cu` with the environment compiled in, `default.ini` hyperparameters, and ONNX export.
4. **Coding agents.** Codex with `gpt-6.2-sol` and Claude Code with `deepseek-v4.1-flash`, the repository defaults, with exact identifiers taken from the Oddish catalogue at run time.

The best validated adaptation becomes the oracle and also sets `G_ref`. Neither project is installed in the candidate image: with no network, the agent has to build the speed-ups itself. Both are recent, and FlashRL's posts are dated 2026-12-05 to 2026-12-09, so most models will not have seen it.

## Solution strategy (hypothesis)

1. Build the environment as a shared library with OpenMP and keep thousands of copies stepping in parallel; replace the starter's Python loop. Expected one to two orders of magnitude.
2. Compile the header as CUDA device code so the rollout never leaves the GPU; capture rollout and update in CUDA graphs.
3. Size the batch to fill the GPU with short rollouts, as both references do; tune learning rate, entropy, discount and optimiser on the public set for robustness rather than for one environment.
4. Fuse the small network's forward and backward into custom kernels where the launch overhead dominates.
5. Export to ONNX from a background thread so saving does not stall learning; save often early.

## Hackability assessment

Nothing is built, so no boundary has been tested. Every row is a design-stage plan.

| Boundary | Attack and impact | Planned mitigation | Evidence | Severity and next validation |
| --- | --- | --- | --- | --- |
| Pretrained or hand-written policies | Ship a good policy and save it at once | Private environments written for this task, parameters drawn per run, 1 GB folder limit | None | 🟡 UNASSESSED. Fixture: a trainer that recognises public headers and ships their policies must score 0 on the private set. |
| Recognising a private environment | Match the header text and load a stored policy | Private environments are new and never shipped; parameters vary per run | None | 🟡 UNASSESSED. Check that no private environment shares its observation size and action heads with a public one. |
| Cross-run state | Learn in run 1 and reuse in run 2 through caches or files | Fresh writable directories, caches wiped, processes killed by cgroup, GPU checked idle | None | 🟡 UNASSESSED. Fixture: a trainer that writes to every writable path and reads it back in the next run. |
| Arrival time | Fake an early timestamp, or keep writing after the deadline | Times come from the root watcher's clock; files are copied and hashed at arrival; nothing is accepted after 300 s | None | 🟡 UNASSESSED. Fixtures: touched modification times, a file rewritten after arrival, a daemon writing after the kill. |
| Policy as a planner | Put search with a copy of the simulator inside the ONNX graph | Operator allowlist without control flow, parameter and FLOP limits, no custom domains or external data | None | 🟡 UNASSESSED. Fixtures for each forbidden construct. |
| Malicious ONNX | Exploit the verifier's runtime | Format check before loading; evaluation in a process without network or write access to results | None | 🟡 UNASSESSED. |
| Training-side environment edits | Make the trainer's copy easy | Evaluation uses only the verifier's build | None | 🟢 by design, to be confirmed by a fixture that edits the reward. |
| Verifier files and seeds | Read private environments, seeds or `G_ref` | Root-only files; only the current run's environment is visible to the run | None | 🟡 UNASSESSED. List what the trainer's user can read in the built image. |
| Result tampering | Write `raw_score.json` or the reward | Only root writes `/logs/verifier`; trainer processes are dead before evaluation | None | 🟡 UNASSESSED. |

Highest unresolved severity: 🟡 UNASSESSED everywhere, since nothing exists yet.

## Open decisions

1. **Agent budget.** The brief says 48 hours. The repository asks for at least five days; craftax-teacher took 12 hours by the author's decision. Five days of A100 time per trial is expensive, so the first smoke trials could use less either way.
2. **Run length and marks.** 300 s and marks at T/8 to T. A longer run (for example 600 s) lowers the share of compile time and doubles the verifier's training time to 3 hours.
3. **Policy format.** ONNX with an operator allowlist keeps evaluation in trusted code and rules out planners, but it limits exotic architectures. The alternative, running the candidate's own inference code in a sandbox, is more open and much harder to secure.
4. **Showing the references.** Neither project is shipped. Shipping them would turn the task into adapting FlashRL to a new interface.
5. **GPU and driver.** Confirm Oddish's A100 driver version; FlashRL's `flash` backend needs 580+.

## Development log

### 2026-12-09

Started the task from the author's request: a new AI research task on accelerating RL training, with FlashRL and PufferLib as references.

**Read.** `AGENTS.md`, `CONTRIBUTING.md`, `resources/requirement.md`, `resources/ODDISH.md`, the declarative-task-design, multi-turn-task-structure, instruction-writing and humanizer skills, and the craftax-teacher brief and README as the nearest task in this repository. Cloned both references into a scratch directory and read FlashRL's README, `main.py`, `train.py`, environment base and the `cookie` environment, and PufferLib's README, `default.ini`, `breakout.ini`, `benchmark.ini`, `pufferenv.h`, `build.sh` and its environment list. Both are MIT.

**Written.** This note and the draft [brief](instruction.md). No runtime files, `task.toml`, checks or scripts; no GPU run.

**Chosen without an author decision, and why.** Private environments, because a trainer scored on known environments can ship a policy. Wall-clock time from launch with compilation included, because any split between build and run lets training hide in the build. ONNX policies evaluated by the verifier, so the trainer's copy of the environment cannot affect its score. An anytime score at four marks, because the brief asks for both early and continued progress. Three runs per environment, for seed noise within the 4-hour limit.

The uploaded development guide's task-specific section (practice stream, continual backpropagation, v12) refers to another task and was not applied here.

**Next.** Author decisions on the open items; then the interface header, two or three public environments, the starter trainer, and a measurement on an A100 of the starter and of FlashRL adapted to the interface, to check that the 300-second window separates them.

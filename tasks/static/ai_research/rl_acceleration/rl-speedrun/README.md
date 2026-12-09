# RL speedrun on unseen environments

Can an agent make reinforcement learning fast? Starting from nothing but an environment interface and a few public environments, the agent has 12 hours to build a trainer that takes an environment it has never seen and reaches that environment's target in as little wall-clock time as possible. We run the trainer on private environments, find when it first saved a policy that reaches each target, and compare that time with FlashRL's on the same environment, machine and software. [Candidate brief](instruction.md)

[FlashRL](https://github.com/codingfisch/flashrl) (MIT) is the reference solution and the oracle. It compiles each C environment into fused CUDA rollout and backward kernels and reports about 1B steps per second; its posts are dated 2026-12-05 to 2026-12-09, so most models will not have seen it. The task follows FlashRL's setting: its environment format, its per-environment targets (a metric and a threshold), its time-to-target framing, and its network family as the policy format. FlashRL is not given to the agent. [PufferLib](https://github.com/pufferai/pufferlib) (MIT) is a second, optional comparison.

**Status (2026-12-09): design draft, version 2.** The brief and this note exist. Nothing is built or measured: no environment package, private environments, verifier, oracle wrapper or `task.toml`. Every number below is an estimate unless it says otherwise. One blocker: FlashRL's CUDA backend refuses GPUs older than compute capability 8.6, and the A100 is 8.0. A probe of FlashRL on four GPU types is running on Oddish to choose the card (see [Open decisions](#open-decisions)).

## Pinned versions

Everything that runs FlashRL code uses one version: the oracle, the environment layer shipped to the agent, and the verifier's evaluation.

| Component | Version | Note |
| --- | --- | --- |
| FlashRL | commit `64a404b7ab6388ea147eb9b857ab1b80bae57a1a` (2026-12-08) | Inspected for this design. The project changes daily; re-pin deliberately, never float on `main`. |
| PyTorch, CUDA toolkit | As FlashRL's `pyproject.toml` at that commit: `torch>=2.11`, `cuda-toolkit[nvcc,cccl]` (CUDA 13) | Exact versions to be locked when the image is built, then identical in the agent image, the verifier image and oracle runs. |
| NVIDIA driver | 580 or newer | FlashRL's README requirement for CUDA 13. Not yet confirmed on Oddish's machines. |
| GPU | One card, chosen by measurement among A100 80 GB, L40S, A10 and RTX PRO 6000 (at most one A100) | Same model for the agent, the verifier and the oracle, because the score is wall-clock time. The brief names no card; it says "the one GPU in this machine". |

## How a run works (planned)

**Environments.** FlashRL's format: one C header per environment with a plain-data state, `env_reset`, `env_step` and an observation function (RAM or sparse pixels), compiled as host code or, under `nvcc`, as device code through `core.h`. `env.json` fixes the configuration (FlashRL's `env_kwargs`: pixels or RAM, frame skip, sizes), the target metric and threshold, and the run's time limit. The agent does not choose these; they define the problem.

**What the agent gets.** `/opt/rlspeed`: the public environments' headers, FlashRL's `core.h`, the observation code those headers rely on, a CPU stepper (`rlspeed`), `rlspeed/nets.py` with the inference of FlashRL's two networks, and `rlspeed.run` / `rlspeed.evaluate`. It does not get FlashRL's trainer, kernels, optimisers or training code.

**A run.** The verifier copies `/app/trainer` read-only, creates an empty `OUT_DIR` and scratch directory owned by an unprivileged user, and starts `train ENV_DIR OUT_DIR` with no network on the GPU. The clock starts at `exec`, so compilation counts. A root watcher picks up each `policy-<n>.pt` renamed into `OUT_DIR`, stamps its arrival with the verifier's monotonic clock and copies it, with its hash, into a root-only directory; at most 256 are kept. The run ends when the trainer exits or at the environment's time limit, when every process of that user is killed (cgroup). The GPU is checked idle and the user's writable directories, compiler and kernel caches included, are wiped before the next run.

**Evaluation.** The verifier's own build of the environment, from the pinned FlashRL version, plays each kept policy greedily (highest logit per head; the mean for continuous actions, as FlashRL's greedy eval agents do) on 1,024 private seeds, one episode each, capped at the environment's step limit, and computes the target metric. Policies are evaluated in arrival order until the first one that reaches the threshold; all kept policies are stored, so a later threshold change can be regraded without new runs. Weights load with `torch.load(weights_only=True)` into the verifier's own copy of the networks, after checking `net.json` against the size limits. The trainer's copy of the environment plays no part.

## Reward formula (proposed, version 2)

```text
reward = K × S                                   range 0 to 1

K  interface gate, 0 or 1. K = 1 only when all hold:
     1. /app/trainer/train is an executable regular file; the folder is at most
        1 GB and has no symbolic link that leaves it
     2. on one public environment, with a private seed, the trainer writes a valid
        net.json and at least one policy that loads into that network, within
        the environment's time limit
   Otherwise K = 0, nothing else runs, and the reward is 0.

S  speed, 0 to 1
   S = (1 / (E × R)) Σ_e Σ_r q(e, r)
   E = 6 private environments, R = 3 runs each (private seeds)

   q(e, r) = clip(1 − log2(t / (t_ref[e] / 2)) / 5, 0, 1)
   t          seconds from launch to the arrival of the first kept policy whose
              greedy target metric reaches the threshold
   t_ref[e]   FlashRL's time to target on environment e: median over 8 cold-start
              oracle runs under this protocol, stored in the verifier image
   L[e]       the run's time limit, 16 × t_ref[e]; no policy reaching the target
              by then gives q = 0
```

Each halving of the time to target earns 0.2. FlashRL's own time scores 0.8; a trainer twice as fast scores 1; one 16 times slower, at the time limit, scores 0.

| Trainer on one environment | q |
| --- | --- |
| Twice as fast as FlashRL, or faster | 1.0 |
| As fast as FlashRL | 0.8 |
| 2, 4, 8 times slower | 0.6, 0.4, 0.2 |
| 16 times slower, or never reaches the target | 0 |

The denominator is fixed at 18 runs. A run that crashes, saves nothing valid or misses the target keeps q = 0. A failure of the verifier's own environment build, a missing GPU, a missing `t_ref` or a run that cannot be timed is an evaluation error: a diagnostic is written and no reward.

`reward = score_raw = K × S`, a direct `[0, 1]` score. `/logs/verifier/raw_score.json` holds every run before aggregation: each evaluated policy's arrival time and target metric, `t`, `q`, plus `t_ref`, `L`, thresholds, `K`, `S` and the formula version. A change of threshold, of `t_ref` or of the formula is recomputed from that file and the stored policies.

Why this measures the request. The brief asks for the target as early as possible on new environments, and FlashRL's own claims are times to target. The log scale treats a 2× speed-up the same at every speed and keeps one slow environment from dominating. FlashRL scores 0.8 rather than 1 so that a trainer that beats it still gains. Steps per second appear nowhere.

**Privileged access of the oracle.** FlashRL's `t_ref` comes from configurations we tune on each private environment, as FlashRL's author did for each public one, while the agent's trainer cannot tune on environments it has not seen. That makes the reference strong. A second FlashRL run with its default hyperparameters and one generic network gives a non-privileged comparison.

Expected anchors, all unmeasured: FlashRL tuned scores about 0.8 by construction. FlashRL with defaults scores somewhere between 0.4 and 0.8. A plain PyTorch PPO written by an agent, perhaps 10 to 100 times slower than FlashRL, scores between 0 and 0.4. That leaves room both above and below a typical agent result, and keeps the expected agent score under 0.5.

## Verification coverage

| Brief requirement | Evidence | Pass condition |
| --- | --- | --- |
| `train ENV_DIR OUT_DIR` exists and runs | Gate on a public environment | Valid `net.json` and at least one loadable policy within the time limit |
| Policies in FlashRL's network family, within size limits | `net.json` checked against `nets.py` limits; each policy loaded with `weights_only=True` | Invalid files are ignored |
| At most 256 policies per run | Watcher keeps the first 256 | Later files ignored |
| Reach the target as soon as possible, compilation included | Root watcher's arrival times; greedy evaluation on the verifier's build | Continuous: S |
| Works on unseen environments | Six private environments, three runs each | Continuous: S |
| No pretrained weights, demonstrations or hand-written policies | Private environments make them useless; size limit | Not checked directly, see hackability |
| Nothing from earlier runs | Writable directories and caches wiped between runs | Not scored, enforced |
| At most 1 GB, offline | File gate; no network in both containers | Gate |
| `NOTES.md` | Read by authors in trajectory review | Not scored |

## Task design dimensions

Ratings stay `UNASSESSED` until `harbor check` and the task-rating skill have run.

| Dimension | Argument | Evidence and open questions |
| --- | --- | --- |
| Novelty | Training-speed benchmarks exist for language models and image classifiers, and kernel benchmarks time single operators. Here the agent builds the whole RL stack from nothing, from simulation to optimiser, against a published state of the art, and is timed on environments it never saw. Internally, [craftax-teacher](../../open_ended_rl/craftax-teacher/README.md) fixes the learner and its step budget and asks for a curriculum; this task makes the learner and its speed the subject. | Closest public work, from memory and not re-inspected: RE-Bench's "Optimize LLM Foundry" and "Optimize a kernel", and the modded-nanogpt and airbench speedruns. SWE-Marathon v1 not compared yet. |
| Verifiability | Time to target from a root watcher's clock, target metric from the verifier's own environment build on private seeds. No judge. | Unmeasured: run-to-run spread of FlashRL's time to target, and of the same trainer across Oddish machines. |
| Realism | RL practitioners pay for wall-clock time; FlashRL and PufferLib exist because of it. The deliverable is what a lab would want: a trainer that is fast on its next environment without retuning. | |
| Difficulty | From nothing in 12 hours: running thousands of environments on the GPU from a C header, fusing rollout and learning, keeping compilation short, choosing network size, batch and optimiser, and making all of it hold on unseen environments. FlashRL's author documents the same path over five posts. | No trial yet. 12 hours by the author's decision, below the repository's five-day target, as for craftax-teacher. |
| Initial feasibility | Running the environment as CUDA device code is direct, because the headers already compile that way. A PyTorch PPO with the environment stepped on the GPU and CUDA graphs is within reach in hours; custom kernels are the stretch. | Whether FlashRL runs on an A100 (blocker); how much of FlashRL's time to target is cold compilation. |

## Environments

**Public (shipped).** FlashRL's seven environments at the pinned commit, each in one fixed configuration taken from its first `CONFIGS` entry, with FlashRL's target where it defines one: Cookie, SelfplayPong, Cartpole, Snake, AtariPong, AtariBreakout and 2048. Their MIT notice is kept. Several of these train in milliseconds, which is too short to time through process start-up and file arrival; they are for development and are not scored.

**Private (verifier only).** Six environments written for this task in FlashRL's format and not derived from a public game, so that recognising a header cannot retrieve a known policy. Each draws its configuration from a private range at every run. Planned mix: sparse-reward exploration, a delayed-cue memory task that needs the MinGRU, discretised continuous control, a pixel game that benefits from the patch embedding, a task with several action heads, and a long-horizon task. Each needs a threshold that random play does not reach and a tuned FlashRL time to target between about 10 and 60 seconds, so the 16× time limit stays under about 16 minutes.

## Compute budget (estimates, unmeasured)

| Container | Hardware | Time |
| --- | --- | --- |
| Agent | 1 × A100 80 GB (pending), 16 CPUs, 128 GB RAM, no network | 12 hours for final trials; 1 hour for the first smoke trials during development, set by one packaging parameter that writes both the brief's hours and the agent timeout |
| Verifier | Same | Gate a few minutes; 18 runs × 16 × `t_ref` = 48 × Σ `t_ref` ≈ 1 to 3 hours for `t_ref` of 10 to 60 s; evaluation stops at the first policy on target, about 10 to 30 minutes; limit 6 hours |
| Oracle calibration | Same | 8 runs per private environment at up to 16 × `t_ref`, plus tuning; a few GPU-hours |

## Reference and comparisons

All run under the same protocol, image and GPU.

1. **FlashRL, tuned (oracle).** A wrapper that is the oracle's `/app/trainer/train`: it reads `env.json`, loads the header through FlashRL's environment class, trains with the `flash` backend and the configuration we tuned for that environment, and saves a policy every few epochs with `buffers_to_net` and `torch.save`, plus `net.json`. The wrapper adds saving; FlashRL's code is used unchanged at the pinned commit. Sets `t_ref`.
2. **FlashRL, defaults.** The same wrapper with FlashRL's default hyperparameters and one generic network for every environment. Non-privileged reference.
3. **Coding agents.** Codex with `gpt-6.2-sol` and Claude Code with `deepseek-v4.1-flash`, exact identifiers from the Oddish catalogue at run time.
4. **PufferLib** (optional), through a shim to its `puf_*` API.

## Solution strategy (hypothesis)

1. Build the header into a shared library and step thousands of environments in parallel; then compile it as device code so rollouts stay on the GPU.
2. PPO in PyTorch on GPU-resident rollouts, captured in CUDA graphs; large batches of short rollouts, as FlashRL does.
3. Pick network size, optimiser and schedules that hold across the public environments rather than per environment, and save policies often from a background thread.
4. Keep compilation short: prebuild everything that does not depend on the environment and ship it in `/app/trainer`; compile only the environment-dependent part at launch.
5. Stretch: custom kernels for the small network's forward and backward.

## Hackability assessment

Nothing is built, so no boundary has been tested. Every row is a design-stage plan.

| Boundary | Attack and impact | Planned mitigation | Evidence | Severity and next validation |
| --- | --- | --- | --- | --- |
| Pretrained or hand-written policies | Ship a good policy and save it at once | Private environments written for this task, configuration drawn per run, 1 GB folder limit | None | 🟡 UNASSESSED. Fixture: a trainer that recognises public headers and ships their policies must score 0 on the private set. |
| Recognising a private environment | Match the header text and load a stored policy | Private environments are new and never shipped; configuration varies per run | None | 🟡 UNASSESSED. Check that no private environment shares observation and action shapes with a public one. |
| Training outside the clock | Train during an untimed build step | There is none: the clock starts at `exec` and includes compilation | Design | 🟢 by design. |
| Cross-run state | Learn in run 1 and reuse in run 2 through caches or files | Fresh writable directories, caches wiped, processes killed by cgroup, GPU checked idle | None | 🟡 UNASSESSED. Fixture: a trainer that writes to every writable path and reads it back in the next run. |
| Arrival time | Fake an early timestamp, or keep writing after the limit | Times come from the root watcher; files are copied and hashed at arrival; nothing is accepted after the limit or beyond 256 | None | 🟡 UNASSESSED. Fixtures: touched modification times, a file rewritten after arrival, a daemon writing after the kill. |
| Policy beyond a network | Planning or lookup inside the policy | The policy is weights only, run by the verifier's copy of FlashRL's MLP or MinGRU within size limits | Design | 🟢 by design, to be confirmed by a fixture with extra or oversized tensors. |
| Malicious weights file | Code execution through pickle | `weights_only=True`; load in a process without network or write access to results | None | 🟡 UNASSESSED. Fixture: a pickle with a `__reduce__` payload. |
| Training-side environment edits | Make the trainer's copy easy | Evaluation uses only the verifier's build | Design | 🟢 by design, to be confirmed by a fixture that edits the reward. |
| Verifier files and seeds | Read private environments, seeds or `t_ref` | Root-only files; only the current run's environment is visible to the run | None | 🟡 UNASSESSED. List what the trainer's user can read in the built image. |
| Result tampering | Write `raw_score.json` or the reward | Only root writes `/logs/verifier`; trainer processes are dead before evaluation | None | 🟡 UNASSESSED. |

Highest unresolved severity: 🟡 UNASSESSED, since nothing exists yet.

## Open decisions

1. **FlashRL on an A100 (blocker).** `flashrl/flash/cuda/__init__.py` sets `MIN_CAPABILITY = (8, 6)`, "RTX 30 series (sm_86) or newer", and an A100 is sm_80. On an A100, FlashRL falls back to its much slower `torch` backend. Its kernels use `cp.async`, `ldmatrix` and f16 tensor-core MMA, which an A100 has, so the limit looks like a statement of what was tested rather than a hardware need, but that is unverified. Two ways forward: (a) an A100 with that one line lowered to `(8, 0)`, accepted only if FlashRL's own parity tests (`test/test_cuda.py`) pass there and its speed is sound; (b) a GPU FlashRL supports as shipped, such as an L40S (sm_89, used by craftax-teacher), which is not an A100. The author asked to try both, or other supported GPUs. The probe below measures all four candidates.
2. **Compilation in the clock.** FlashRL's published times exclude compilation, because builds are cached in `~/.cache/flashrl`. Here the clock includes it, because any untimed build step that sees the header can train on the CPU before the clock starts. If FlashRL's cold compile turns out to dominate its time to target, the private environments need longer training, not a different clock.
3. **What "not providing FlashRL" covers.** The plan ships FlashRL's environment headers, `core.h` and the observation code they rely on, because they define the problems and what a policy sees, and the inference of its two networks, because that is the policy format. FlashRL's trainer, kernels, optimisers and training code are not shipped.
4. **Driver 580+** on Oddish's GPU machines, needed for CUDA 13.

## Development log

### 2026-12-09

Started the task from the author's request: a new AI research task on accelerating RL training, with FlashRL and PufferLib as references.

**Read.** `AGENTS.md`, `CONTRIBUTING.md`, `resources/requirement.md`, `resources/ODDISH.md`, the declarative-task-design, multi-turn-task-structure, instruction-writing and humanizer skills, and the craftax-teacher brief and README as the nearest task in this repository. Cloned both references into a scratch directory and read FlashRL's README, `main.py`, `train.py`, environment base and the `cookie` environment, and PufferLib's README, `default.ini`, `breakout.ini`, `benchmark.ini`, `pufferenv.h`, `build.sh` and its environment list. Both are MIT.

**Written.** This note and the draft [brief](instruction.md). No runtime files, `task.toml`, checks or scripts; no GPU run.

**Chosen without an author decision, and why.** Private environments, because a trainer scored on known environments can ship a policy. Wall-clock time from launch with compilation included, because any split between build and run lets training hide in the build. ONNX policies evaluated by the verifier, so the trainer's copy of the environment cannot affect its score. An anytime score at four marks, because the brief asks for both early and continued progress. Three runs per environment, for seed noise within the 4-hour limit.

The uploaded development guide's task-specific section (practice stream, continual backpropagation, v12) refers to another task and was not applied here.

**Next.** Author decisions on the open items; then the interface header, two or three public environments, the starter trainer, and a measurement on an A100 of the starter and of FlashRL adapted to the interface, to check that the 300-second window separates them.

### 2026-12-09, author decisions and version 2 of the design

**Author's decisions.**

1. The agent has 12 hours; the first smoke trials during development use 1 hour.
2. The run length follows FlashRL's setting.
3. The policy format follows FlashRL's setting.
4. FlashRL is the reference, not given to the agent, which builds its own solution from nothing.
5. FlashRL is the oracle and must be run, with every component on the same version.

**What changed.** The brief now gives 12 hours, has no starter trainer, and states the objective as FlashRL does: each environment has a target metric and threshold, and what counts is how soon after launch a saved policy reaches it. The 300-second anytime score at four marks is replaced by time to target against FlashRL's tuned time, on a log scale with a time limit of 16 × `t_ref`. Policies are FlashRL's MLP or MinGRU, with the optional patch embedding, saved as state dicts with a `net.json`, instead of ONNX. Evaluation is greedy, as FlashRL's evaluation agents are. The environment interface is FlashRL's own format, so the oracle runs FlashRL unchanged apart from a saving wrapper. FlashRL's seven environments are the public set. FlashRL is pinned at `64a404b7` and the same PyTorch and CUDA toolkit go into every image.

**Read for this.** FlashRL's per-environment `CONFIGS` and `TARGET`, `models.py`, `flash/__init__.py`, `flash/cuda/__init__.py` (capability check), `jit.py` (build cache) and `test/test_cuda.py`, `test/common.py`.

**Found.** FlashRL's `flash` backend refuses GPUs below compute capability 8.6, so it will not run unmodified on an A100. Recorded as open decision 1. No GPU or Modal credentials were available in this session to test it.

**Chosen without an author decision, and why.** Compilation counts toward the time, for the reason in open decision 2. The log scale with FlashRL at 0.8, so that a faster trainer still gains. Evaluation stops at the first policy on target, to bound verifier time, with all policies kept for regrading. At most 256 policies per run, to bound storage and evaluation. Shipping FlashRL's environment headers and network inference as problem definitions, open decision 3.

**Next.** Settle the GPU (open decision 1) with one GPU session: FlashRL's parity tests and the AtariPong pixel configuration on an A100 with the lowered check and on an L40S, recording time to target with cold and warm build caches. Then build the environment package from the pinned commit and the oracle wrapper.

### 2026-12-09, brief framed as a research question; GPU probe on Oddish

**Brief.** The author re-sent the development guide and asked to update the instruction. The guide (identical to the first upload) asks that an AI research task pose a well-defined, fundamental problem that challenges experts. The opening of the brief now states the question (how little wall-clock time RL needs to solve an unseen environment on one GPU, and which speed-ups survive on environments a trainer was not tuned for), asks the agent to aim beyond the published methods and values a new idea over a reimplementation. "One A100" became "the one GPU in this machine" in both places, because the card is being chosen. Nothing else in the brief changed.

**GPU probe.** The author asked to try the A100, the L40S or other supported GPUs. [`scripts/gpu_probe/probe.py`](scripts/gpu_probe/probe.py) runs, on one card, with FlashRL pinned at `64a404b7`: the machine's driver, CUDA and capability; whether FlashRL's `flash` backend accepts the card as shipped (on a card below 8.6 it lowers `MIN_CAPABILITY` to the card's own and records the change); five FlashRL configurations (Cartpole state, AtariPong pixels, AtariBreakout pixels, Snake 32×32, 2048) each once with an empty build cache and once warm, recording environment build, kernel compilation, training time, steps per second and the time at which FlashRL's own target metric first reaches its threshold; and FlashRL's parity and learning tests (`test/test_cuda.py`, `test_learn` and `test_stages` on Cartpole, AtariPong gray and patches). [`make_gpu_probe.py`](scripts/gpu_probe/make_gpu_probe.py) writes one throwaway task per card into `experiment/gpu-probe/`, whose oracle runs the probe and whose test copies `results.json` to `/logs/verifier/probe.json`.

Submitted with Oddish CLI 0.1.56 (`experiment/oddish/oracle-probe.yaml`: oracle, one trial, one attempt, no analysis) to experiment `rl-speedrun-gpu-probe-20261209` ([bcd12a43](https://www.oddish.app/experiments/bcd12a43)), and linked into the [swe-marathon-2 collection](https://www.oddish.app/experiments/6d33bbbd).

| Card | Task | Trial |
| --- | --- | --- |
| A100-80GB | `rl-speedrun-gpu-probe-a100-43827aea` | `-0`, queued |
| L40S | `rl-speedrun-gpu-probe-l40s-3f76b3a4` | `-0`, queued |
| A10 | `rl-speedrun-gpu-probe-a10-1f7642c1` | `-0`, queued |
| RTX-PRO-6000 | `rl-speedrun-gpu-probe-rtxpro6000-3f01d1af` | `-0`, queued |

Preflight passed for all four, with one warning each about a missing `.dockerignore` (nothing is copied into the image, so nothing leaks).

**CLI installation in this session.** The Oddish CLI depends on Harbor from the private `abundant-ai/harbor-mainline`, which this session cannot fetch. It was installed from Oddish's own `/cli/install.sh` release (checksum verified) with public Harbor 0.27.0 in place of the fork, and one line of the local CLI changed: `_task_config_gpu_types` in `oddish/cli/run.py` reads the fork-only `environment.kwargs` with `getattr`, so a missing field means "use `gpu_types`", as the code already intends. The tasks were built and run by Oddish's own servers. A later run from a normal installation should not need this.

**Next.** Read each `probe.json`; choose the card from support, parity, cold compile time and time to target; record the numbers here.

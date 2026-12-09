# RL speedrun on unseen environments

Can an agent make reinforcement learning fast? Starting from nothing but an environment interface and a few public environments, the agent has 12 hours to build a trainer that takes an environment it has never seen and reaches that environment's target in as little wall-clock time as possible. We run the trainer on private environments, find when it first saved a policy that reaches each target, and compare that time with FlashRL's on the same environment, machine and software. [Candidate brief](instruction.md)

[FlashRL](https://github.com/codingfisch/flashrl) (MIT) is the reference solution and the oracle. It compiles each C environment into fused CUDA rollout and backward kernels and reports about 1B steps per second; its posts are dated 2026-12-05 to 2026-12-09, so most models will not have seen it. The task follows FlashRL's setting: its environment format, its per-environment targets (a metric and a threshold), its time-to-target framing, and its network family as the policy format. FlashRL is not given to the agent. [PufferLib](https://github.com/pufferai/pufferlib) (MIT) is a second, optional comparison.

**Status (2026-12-09): design draft, version 2.** The brief and this note exist, and FlashRL has been measured on four GPU types. Nothing of the task is built: no environment package, private environments, verifier, oracle wrapper or `task.toml`. Every number below is an estimate unless it says otherwise. The GPU is chosen: an L40S, after a probe of FlashRL on four GPU types (see [Open decisions](#open-decisions) and the last log entry). The probe also showed that cold compilation is most of FlashRL's time to target on short environments, which constrains the private environments.

## Pinned versions

Everything that runs FlashRL code uses one version: the oracle, the environment layer shipped to the agent, and the verifier's evaluation.

| Component | Version | Note |
| --- | --- | --- |
| FlashRL | commit `64a404b7ab6388ea147eb9b857ab1b80bae57a1a` (2026-12-08) | Inspected for this design. The project changes daily; re-pin deliberately, never float on `main`. |
| PyTorch, CUDA toolkit | As FlashRL's `pyproject.toml` at that commit: `torch>=2.11`, `cuda-toolkit[nvcc,cccl]` (CUDA 13). On 2026-12-09 these resolved to torch `2.15.0+cu132` (CUDA 13.2). | To be locked in the image, then identical in the agent image, the verifier image and oracle runs. `nvcc` comes from the pip toolkit and is not on `PATH`; FlashRL finds it itself. |
| NVIDIA driver | 580 or newer | FlashRL's README requirement for CUDA 13. Oddish's Modal machines ran `620.70.06` on all four probed cards. |
| GPU | 1 × NVIDIA L40S (sm_89, 46 GB), chosen by the 2026-12-09 probe | Same model for the agent, the verifier and the oracle, because the score is wall-clock time. FlashRL supports it as shipped. The brief names no card; it says "the one GPU in this machine". |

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
| Initial feasibility | Running the environment as CUDA device code is direct, because the headers already compile that way. A PyTorch PPO with the environment stepped on the GPU and CUDA graphs is within reach in hours; custom kernels are the stretch. FlashRL itself runs on the chosen L40S and passes its parity tests there (measured). | How fast a from-scratch trainer gets in 12 hours; how much of a fast trainer's time goes to cold compilation on the private environments. |

## Environments

**Public (shipped).** FlashRL's seven environments at the pinned commit, each in one fixed configuration taken from its first `CONFIGS` entry, with FlashRL's target where it defines one: Cookie, SelfplayPong, Cartpole, Snake, AtariPong, AtariBreakout and 2048. Their MIT notice is kept. Several of these train in milliseconds, which is too short to time through process start-up and file arrival; they are for development and are not scored.

**Private (verifier only).** Six environments written for this task in FlashRL's format and not derived from a public game, so that recognising a header cannot retrieve a known policy. Each draws its configuration from a private range at every run. Planned mix: sparse-reward exploration, a delayed-cue memory task that needs the MinGRU, discretised continuous control, a pixel game that benefits from the patch embedding, a task with several action heads, and a long-horizon task. Each needs a threshold that random play does not reach, set below the tuned FlashRL oracle's plateau. The first plan was a FlashRL time to target of 25 to 60 s with training at least half of it. Four sweep rounds (development log) showed that FlashRL learns any environment of this size in 2 to 20 s of training after a 6 to 13 s cold build, and that harder versions tip into problems it does not solve in minutes (a double pendulum on a cart). The suite therefore sits in FlashRL's own regime: `t_ref` of about 10 to 30 s, of which the build is a third to two thirds, as on FlashRL's public games (5 to 16 s cold, calibration). Start-up time is part of what the score measures, as wall-clock time to target implies; the brief says compilation is included.

## Compute budget (estimates; GPU measured)

| Container | Hardware | Time |
| --- | --- | --- |
| Agent | 1 × L40S, 16 CPUs, 128 GB RAM, no network | 12 hours for final trials; 1 hour for the first smoke trials during development, set by one packaging parameter that writes both the brief's hours and the agent timeout |
| Verifier | Same | Gate a few minutes; at most 18 runs × 16 × `t_ref` = 48 × Σ `t_ref` = 4,814 s (Σ `t_ref` = 100.3 s) if every run uses its whole limit, plus about 20 s of evaluation and cleanup per run. `[verifier] timeout_sec` is 10,800 s. The oracle's own calibration (48 runs) took 69 minutes |
| Oracle calibration | Same | 8 runs per private environment at up to 16 × `t_ref`, plus tuning; a few GPU-hours |

## Reference and comparisons

All run under the same protocol, image and GPU.

1. **FlashRL, tuned (oracle).** A wrapper that is the oracle's `/app/trainer/train`: it reads `env.json`, loads the header through FlashRL's environment class, trains with the `flash` backend and the configuration we tuned for that environment, and saves a policy every few epochs with `buffers_to_net` and `torch.save`, plus `net.json`. The wrapper adds saving; FlashRL's code is used unchanged at the pinned commit. Sets `t_ref`.
2. **FlashRL, defaults.** The same wrapper with FlashRL's default hyperparameters and one generic network for every environment. Non-privileged reference.
3. **Coding agents.** Codex with `gpt-6.2-sol` and Claude Code with `deepseek-v4.1-flash`, exact identifiers from the Oddish catalogue at run time.
4. **PufferLib** (optional), through a shim to its `puf_*` API.

**FlashRL or PufferLib (checked 2026-12-09).** FlashRL stays the oracle; PufferLib stays an optional comparison.

- *Different problems.* FlashRL's `AtariPong` and `AtariBreakout` reproduce the ALE games frame by frame (a trained Pong net scores within 0.2 points in the real ALE, FlashRL post 5) and learn them from pixels. PufferLib's Ocean `pong`, `breakout` and `snake` are its own simplified games learned from state, and its `g2048` is tuned for 4096-and-up tiles (`perf = 0.8 · max_tile / 65536`), not a 70% win rate at 2048. PufferLib's "Pong in about 0.1 s" and FlashRL's "Pong from pixels in about 1 s" measure different tasks. Neither headline number shows that one trainer is faster.
- *Different goals.* PufferLib 5.0 (branch `5.0`, last commit 2026-10-14) is a general CUDA PPO trainer for about 80 Ocean environments, with sweeps (Protein), self-play, V-trace, asynchronous rollouts and nets up to 1024 wide; it reports tens of millions of steps per second. FlashRL fuses rollout, backward pass and optimiser into kernels compiled for one environment and a tiny MLP or MinGRU, reaching about a billion steps per second on its seven games. For seconds-to-target on small games, FlashRL is the faster design and the one whose environment format this task uses.
- *Measured, not claimed.* FlashRL's configurations come with seed success counts and times, and the replication run on the L40S checks them. PufferLib has no comparable time-to-target record for these games.
- *Attribution dispute.* PufferLib's author said publicly ([X](https://x.com/jsuarez/status/2130018323219824879)) that FlashRL removed PufferLib from its acknowledgements while copying its design and its latest architecture. The repositories confirm part of this. FlashRL's README credited Joseph Suarez and PufferLib from its first commit (2025-03-01) until the v1.0.0 commit `094cba1` (2026-12-05), which removed the Acknowledgements section. FlashRL's first blog post still credits PufferLib for the C-environment idea. The two share ideas: C environments writing straight into tensors, MinGRU policies, Muon. PufferLib's MinGRU adds a highway output that FlashRL's lacks. No env source is shared: Snake, Cartpole and 2048 have no common non-trivial line. Both are MIT-licensed. This task credits both: FlashRL as the source of the environment code and the oracle, PufferLib for the C-environment approach.

**If PufferLib were the oracle (source read at `ea7f989`, 2026-12-09; nothing run).** What would change, by area:

| | FlashRL as oracle (current) | PufferLib as oracle |
| --- | --- | --- |
| Environment format | One C header per env (`EnvConfig` from bytes, `env_step`, RAM or pixel obs), stepped on the GPU inside the training kernels. The private envs are already written in it. | `puf_*` API (`src/pufferenv.h`), compile-time `OBS_SIZE`/`ACT_SIZES`, a `Log` struct per env, and a `config/<env>.ini`. Envs step on CPU threads with a host-device copy every step; 12 of 85 Ocean envs have a GPU `.cu` version. A generic adapter header around our format is possible. |
| Policy format | MLP or MinGRU, optional obs norm and fixed patch embedding (`rlspeed/nets.py`). | One network only: bias-free linear encoder, MinGRU with a highway output, linear decoder (`src/algo.cu:217-243, 999-1045`). No MLP, CNN, patch embedding or obs norm. Checkpoints are flat fp32 dumps. The policy format and evaluator would change to this net. |
| Pixels, continuous actions | Patch embedding; per-state mean and log-std. | Pixels only through a flat linear layer or an env-specific encoder; continuous actions share one learned log-std and cannot mix with discrete heads (`src/pufferl.cu:1866`). Training rewards are clipped to [-1, 1] (`src/pufferl.cu:1487`). `catch` (pixels) and `swingup` (continuous) would need redesign. |
| Targets and records | Every configuration has a metric, a threshold and seed counts; 12 of 14 hold on the L40S. | No targets or times. Each env reports a normalised `perf` (e.g. Breakout `score/864`), and its games differ from FlashRL's (RAM-feature Pong and Breakout, its own CartPole physics). Targets and reference times would all be new. |
| Run control | The oracle stops on target and saves on a schedule. | Fixed `total_timesteps`, no early stop, a 10,000-episode eval at the end by default, checkpoints every 500 epochs. A shim would set the schedule and convert checkpoints. |
| Image and build | Python, torch and pip `nvcc`; FlashRL vendored. | Pure C/CUDA (no Python package in 5.0): needs clang, ccache, NCCL, NVML, libomp5, libGL; `build.sh` downloads raylib at build time, so it must be vendored; one nvcc build of about 6.6k lines per env. |
| Tuning | FlashRL's tuned configs, plus a small sweep per private env. | Protein sweeps run one full training per trial, serially on one GPU (defaults: up to 1,200 trials). |

What it does to the task. *Definition:* the policy format narrows to PufferLib's one net, and pixel and continuous private envs need reworking or dropping. *Author workload:* a new image, an env adapter or rewrites, a new evaluator net, new targets, and a full calibration with nothing published to replicate. That is several days and a new GPU calibration, against the remaining sweep and `t_ref` runs for FlashRL. *Difficulty:* t_ref would probably be longer, because envs step on the CPU and nothing stops on target. That makes q = 1 easier to reach (not measured). PufferLib's design has been public since 2024, so agents are more likely to know it than FlashRL's (posts from 2026-12-05). FlashRL remains the harder and cheaper reference. PufferLib fits as a second, measured comparison on the state-based discrete private envs (maze, recall, workshop, forager) through the adapter.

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

1. **GPU: L40S (decided 2026-12-09, by measurement).** FlashRL's `flash` backend requires compute capability 8.6 (`MIN_CAPABILITY` in `flashrl/flash/cuda/__init__.py`); the A100 is 8.0. The probe ran FlashRL on four cards. With the check lowered to `(8, 0)`, the A100 passes FlashRL's parity and learning tests, so the limit is about what was tested, not the hardware. It is still not the pick: it needs a patched oracle and is slower than the L40S on every configuration (AtariPong 54 against 72 M steps/s; 2048 trains in 71 s against 57 s). The RTX PRO 6000 is fastest and matches FlashRL's stored parity numbers exactly, which suggests its author develops on Blackwell; it is the alternative if L40S capacity is short. The A10 is slowest. The L40S runs FlashRL as shipped, passes the same tests and is second fastest. Because `t_ref` is measured on the chosen card, raw speed matters less than support and availability. Numbers are in the last development log entry.
2. **Compilation in the clock.** FlashRL's published times exclude compilation, because builds are cached in `~/.cache/flashrl`. Here the clock includes it, because any untimed build step that sees the header can train on the CPU before the clock starts. Measured on the L40S: a cold build takes 11 to 13 seconds and a warm one about 2. Cold compilation is 98% of FlashRL's time to target on Cartpole, 92% on AtariPong, 85% on AtariBreakout and 76% on Snake; only 2048 is training-bound. Decision kept: the clock includes compilation, and the private environments get longer training (`t_ref` at least about 25 s, see [Environments](#environments)).
3. **What "not providing FlashRL" covers.** The plan ships FlashRL's environment headers, `core.h` and the observation code they rely on, because they define the problems and what a policy sees, and the inference of its two networks, because that is the policy format. FlashRL's trainer, kernels, optimisers and training code are not shipped.
4. ~~Driver 580+ on Oddish's GPU machines.~~ Confirmed: `620.70.06` on all four cards.
5. **The oracle must run past FlashRL's epoch budget.** FlashRL's tuned configurations stop after a fixed number of epochs, and they are tuned close to the edge: AtariPong reaches its threshold at epochs 139 to 148 of 150, 2048 at 609 to 668 of 680, and 5 of 40 probe runs missed the target inside the budget. Under this task's time limit of 16 × `t_ref`, the oracle wrapper should keep training (or restart with a new seed) until the limit, so that a late seed scores lower instead of zero. `t_ref` should be the median over at least 8 seeds.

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
| A100-80GB | `rl-speedrun-gpu-probe-a100-43827aea` | `-0` failed, `-3` succeeded |
| L40S | `rl-speedrun-gpu-probe-l40s-3f76b3a4` | `-0` failed, `-3` succeeded |
| A10 | `rl-speedrun-gpu-probe-a10-1f7642c1` | `-0` failed, `-3` succeeded |
| RTX-PRO-6000 | `rl-speedrun-gpu-probe-rtxpro6000-3f01d1af` | `-0` failed, `-3` succeeded |

Preflight passed for all four, with one warning each about a missing `.dockerignore` (nothing is copied into the image, so nothing leaks).

**CLI installation in this session.** The Oddish CLI depends on Harbor from the private `abundant-ai/harbor-mainline`, which this session cannot fetch. It was installed from Oddish's own `/cli/install.sh` release (checksum verified) with public Harbor 0.27.0 in place of the fork, and one line of the local CLI changed: `_task_config_gpu_types` in `oddish/cli/run.py` reads the fork-only `environment.kwargs` with `getattr`, so a missing field means "use `gpu_types`", as the code already intends. The tasks were built and run by Oddish's own servers. A later run from a normal installation should not need this.

**Next.** Read each `probe.json`; choose the card from support, parity, cold compile time and time to target; record the numbers here.

### 2026-12-09, GPU probe results: L40S chosen

**Rerun.** All four `-0` trials failed before reaching a GPU: Modal's image builder hit Docker Hub's anonymous pull limit on `python:3.12-slim`. The probe image now pulls the same image from `public.ecr.aws/docker/library/python:3.12-slim` and has a `.dockerignore`. Version 2 of each task ran as trial `-3`, all four succeeded, and all are in the collection. Raw results are in `experiment/gpu-probe/results/` (git-ignored); each is also the trial's `/logs/verifier/probe.json`.

**Machines.** Every card ran driver `620.70.06`, torch `2.15.0+cu132` and 8 CPUs. Cards: A100-SXM4-80GB (sm_80), L40S (sm_89, 46 GB), A10G (sm_86, 23 GB), RTX PRO 6000 Blackwell Server Edition (sm_120, 98 GB). Whole probe: 294, 236, 398 and 174 seconds.

**Support and parity.** FlashRL's `flash` backend accepts the L40S, A10 and RTX PRO 6000 as shipped and refuses the A100 ("needs an RTX 30 series (sm_86) or newer GPU"). With `MIN_CAPABILITY` lowered to `(8, 0)`, the A100 passes the 20 selected tests in `test/test_cuda.py` (learning and stage parity on Cartpole, AtariPong gray and patch embedding). The other three cards pass them too. Deviations from FlashRL's stored reference values are at most 1.3e-3 and are the same on the A100 and the L40S; on the RTX PRO 6000 there are none.

**Timing.** Seconds from process start. "Build" is environment and kernel compilation; "train" is the whole tuned epoch budget; "to target" is when FlashRL's own training metric first reaches the threshold, counted from launch (cold row) or with a warm cache (warm row); "miss" means not within the budget. Seed 1 was cold, seed 2 warm. Steps per second are from the cold run.

| Configuration | | A100 build / train / to target | L40S | A10 | RTX PRO 6000 |
| --- | --- | --- | --- | --- | --- |
| Cartpole, state | cold | 6.0 / 0.11 / 6.1 | 5.3 / 0.10 / 5.4 | 6.6 / 0.11 / 6.7 | 4.5 / 0.10 / 4.6 |
| | warm | 2.2 / 0.08 / 2.3 | 2.0 / 0.06 / 2.0 | 2.3 / 0.08 / 2.4 | 1.6 / 0.07 / 1.7 |
| | M steps/s | 47 | 55 | 49 | 52 |
| AtariPong, pixels | cold | 14.7 / 1.45 / 16.1 | 12.4 / 1.09 / 13.4 | 15.3 / 2.90 / miss | 16.6 / 0.72 / 17.3 |
| | warm | 2.5 / 1.48 / miss | 2.1 / 1.09 / 3.2 | 2.5 / 2.89 / 5.3 | 2.1 / 0.72 / 2.8 |
| | M steps/s | 54 | 72 | 27 | 109 |
| AtariBreakout, pixels | cold | 16.4 / 7.30 / 18.3 | 13.3 / 4.77 / 15.6 | 16.3 / 9.76 / 18.7 | 11.0 / 3.71 / 12.1 |
| | warm | 2.7 / 7.30 / 4.7 | 2.3 / 4.63 / miss | 2.7 / 9.48 / 7.2 | 2.3 / 3.76 / 3.2 |
| | M steps/s | 50 | 77 | 38 | 99 |
| Snake, 32×32 | cold | 13.1 / 11.20 / 18.8 | 11.2 / 7.24 / 14.7 | 13.7 / 13.84 / 21.7 | 10.1 / 6.13 / 13.7 |
| | warm | 2.2 / 11.23 / 10.0 | 2.1 / 7.21 / 7.6 | 2.3 / 13.87 / 10.5 | 1.7 / 6.20 / 5.5 |
| | M steps/s | 22 | 33 | 17 | 39 |
| 2048, state | cold | 14.4 / 71.0 / 83.5 | 12.5 / 56.6 / 68.3 | 15.4 / 109.9 / 116.7 | 9.9 / 33.0 / miss |
| | warm | 2.2 / 71.1 / 71.1 | 2.0 / 57.1 / miss | 2.3 / 109.8 / 102.4 | 1.6 / 32.8 / 31.1 |
| | M steps/s | 40 | 50 | 26 | 86 |

**What it shows.**

- Speed order on these workloads is RTX PRO 6000, L40S, A100, A10. The A100 trails the L40S everywhere. The likely reason is that these kernels are small and bound by latency and clock speed, so the A100's memory bandwidth does not help; that was not profiled.
- A cold build costs 10 to 17 seconds on every card; a warm one about 2. On the L40S that is 76 to 98% of time to target for every configuration except 2048.
- FlashRL's tuned configurations finish close to their epoch budget and miss it in 5 of 40 runs (1, 2, 1 and 1 per card). Run-to-run variance is large: L40S Breakout reached 266 on seed 1 and only 36 on seed 2 against a threshold of 100.
- "To target" here is FlashRL's mean training-batch metric, not a greedy evaluation of a saved policy, so it is a lower bound on what the verifier will measure. `t_ref` must come from the real harness.

**Decision.** L40S, for the reasons in open decision 1. It set three follow-ups: the private environments need `t_ref` of at least about 25 s, the oracle wrapper trains past FlashRL's epoch budget up to the time limit, and `t_ref` is a median over at least 8 seeds measured through the verifier.

**Next.** Build the environment package from the pinned commit (headers, `core.h`, observation code, network inference) and the oracle wrapper around FlashRL. Then measure the oracle on the L40S through the verifier's own run harness on the public environments.

### 2026-12-09, FlashRL replicated on the L40S; environment package, oracle and private environments drafted

**Replication.** The author asked to replicate FlashRL's published results first, as the basis of the oracle. [`scripts/replicate/replicate.py`](scripts/replicate/replicate.py) runs FlashRL's own `train.main` unchanged on 14 configurations (every `CONFIGS` entry of the seven public environments) with the seed counts their comments claim. Seed 1 runs in a fresh process with an empty build cache; the other seeds share a warm one. It records FlashRL's training-batch metric (what the claims report) and, separately, a greedy evaluation of the saved net. Trial `rl-speedrun-replicate-l40s-52399176-3` ([566eb5e6](https://www.oddish.app/experiments/566eb5e6), in the collection) took 19 minutes. Trial `-0` failed at once, because tplt's logger calls `git`, which the image lacked. Raw results are in `experiment/replicate/results/l40s.json` (git-ignored).

| Configuration | Seeds | Final ≥ threshold (training metric) | Greedy ≥ threshold | Training time to target, median s | Cold launch to target, s | FlashRL's claim |
| --- | --- | --- | --- | --- | --- | --- |
| Cookie, state | 16 | 16 | 16 | 0.02 | 5.6 | 0.011 s, 16/16 |
| Cookie, hide (MinGRU) | 8 | 8 | 8 | 0.12 | 5.8 | 0.4 s |
| Cookie, pixels | 8 | 8 | 8 | 0.11 | 6.3 | 0.26 s, 8/8 |
| SelfplayPong, state | 16 | 15 | 16 | 0.03 | 5.1 | 0.027 s, 16/16 |
| SelfplayPong, pixels | 24 | 23 | 23 | 0.04 | 5.9 | 0.084 s, 24/24 |
| Cartpole, state | 16 | 15 | 15 | 0.02 | 5.1 | 16/16 |
| Cartpole, pixels | 8 | 8 | 8 | 0.73 | 10.6 | 8/8 in 5 s |
| Snake, 8×8 | 4 | 3 | 3 | 0.05 | 6.2 | 0.24 s, 4/4 |
| Snake, 32×32 | 4 | 3 | 3 | 4.1 | 15.1 | 6 s, 4/4 |
| AtariPong, pixels | 48 | 30 | 48 | 1.0 | 13.6 | 41/48 ≥ 13 points |
| AtariPong, RAM | 8 | 0 | 8 | not reached | not reached | 0.09 s |
| AtariBreakout, pixels | 48 | 44 | 44 | 1.7 | 15.8 | 4.5 s, 45/48 |
| AtariBreakout, RAM | 8 | 8 | 8 | 1.3 | 7.6 | 19 s, 7/8 |
| 2048, state | 3 | 1 | 1 | 55 | 69 | about 40 s, greedy win 0.70 to 0.77 |

What it shows. FlashRL's claims hold on the L40S, within seed noise, for 12 of 14 configurations. Its training times are as short as claimed or shorter. The exceptions are 2048 (one seed of three reached the 70% win rate, after 55 s of training) and Snake 32×32 (3 of 4). The sampled training metric and greedy play disagree in both directions: AtariPong RAM never shows 13 points in training, yet all 8 greedy policies score above it, and AtariPong pixels is 30/48 by training and 48/48 greedy. Cold compilation (5 to 15 s) is still most of the time to target everywhere except 2048. The oracle therefore saves on a fixed schedule (64 evenly spaced saves per run) as well as whenever the training metric is on target, and time to target always comes from greedy evaluation of saved policies.

**Environment package** ([`environment/rlspeed`](environment/rlspeed)). [`scripts/envpkg/build_public_envs.py`](scripts/envpkg/build_public_envs.py) writes one directory per public configuration (header and `env.json`) from FlashRL's classes at the pinned commit: 14 in all, `cookie-state` to `g2048-state`. `rlspeed.Env` compiles FlashRL's `common.h` with the header for the CPU (OpenMP) or the GPU (nvcc) and steps it; `rlspeed.nets` has the inference of FlashRL's MLP, MinGRU, normalisation and patch embedding and loads policies with `weights_only=True`; `rlspeed.run` launches a trainer cold, as grading will, and stamps each policy's arrival; `rlspeed.evaluate` plays kept policies greedily. FlashRL's trainer, kernels, optimisers and its split-compilation trick are not in the package. [`scripts/envpkg/parity_cpu.py`](scripts/envpkg/parity_cpu.py) steps rlspeed and FlashRL side by side (300 steps, 64 agents, same actions and random numbers): observations, patch embeddings, rewards, dones, metrics and RAM are bit-identical on the CPU for all 14. GPU parity runs in the calibration job. The task image ([`environment/Dockerfile`](environment/Dockerfile)) pins torch 2.15.0, `cuda-toolkit[nvcc,cccl]` 13.2.2 and numpy 2.5.5, installs rlspeed read-only at `/opt/rlspeed` and has no FlashRL.

**Oracle** ([`solution/trainer`](solution/trainer)). [`scripts/oracle/make_oracle.py`](scripts/oracle/make_oracle.py) vendors FlashRL at the pinned commit, unchanged, with its licence, and writes `configs.json`: FlashRL's tuned `CONFIGS` entry for each public environment, and FlashRL's untuned defaults under `_default`. `oracle.py` loads `ENV_DIR` through FlashRL's own `EnvBase` and runs the same schedule, rollout, backward and optimiser calls per epoch as FlashRL's `train.py`, adding only `net.json`, the saves (written, then renamed) and a restart with the next seed when a run ends without reaching the target. On the CPU through `rlspeed.run` and `rlspeed.evaluate`, cookie-state reaches its target in 5.1 to 5.7 s.

**Calibration** ([`scripts/calibrate`](scripts/calibrate)), submitted as `rl-speedrun-calibrate-l40s-6a8bbb7b-0` ([a58f23ac](https://www.oddish.app/experiments/a58f23ac)). It checks rlspeed against FlashRL on the GPU, runs the oracle through `rlspeed.run` and `rlspeed.evaluate` on every public environment with up to 8 seeds, and measures evaluation noise and time. Its image is the task image plus FlashRL, used only for the parity check.

**Private environments, first draft** ([`common/private_envs`](common/private_envs); staged into the verifier's `tests/private/` at packaging). Six headers in FlashRL's format, none derived from a public game, each drawing its configuration per run from a seed:

| Name | What it tests | Actions | Observation | Target |
| --- | --- | --- | --- | --- |
| `maze` | Sparse reward, exploration: a fixed maze per run, the exit never shown | 5 | position, step, local walls | escape rate ≥ 0.95 |
| `recall` | Memory: three symbols, then a delay of 10 to 20 noisy steps, then recall in order | 4 | symbol, phase flags, noise | all three right ≥ 0.9 |
| `swingup` | Continuous control: pump a weak-torque pendulum up and hold it | 1 continuous | cos, sin, angular velocity | upright share ≥ 0.9 |
| `catch` | Pixels: catch bright falling objects, dodge dim ones; two frames | 3 | 2 × 20 × 16 pixels | net catch rate ≥ 0.8 |
| `workshop` | Two action heads: move, and pick the tool matching the item | 5 and 4 | relative item positions and kinds | right share ≥ 0.9 |
| `forager` | Long horizon: gather food, bring it home before energy runs out; 1,000-step episodes | 5 | position, load, energy, patch states | ≥ 100 units per episode |

[`scripts/private/check_private.py`](scripts/private/check_private.py) compiles each and plays random and scripted policies on the CPU. Random play stays far below every target (maze 0.09 to 0.10, recall 0.016, swingup 0, catch 0.06, workshop 0.04, forager 0.05). Scripted policies that know the configuration reach every target (maze 1.0, recall 1.0, swingup 0.98 to 1.0, catch 0.87, workshop 1.0, forager 141 to 148). Ram sizes must be multiples of 4 bytes for FlashRL's kernels; three structs needed padding. The oracle trains all six through FlashRL on the CPU.

**Oracle sweep** ([`scripts/sweep`](scripts/sweep)), round 1 submitted as `rl-speedrun-sweep-r1-l40s-faf6015c` ([0deafa99](https://www.oddish.app/experiments/0deafa99)): three FlashRL configurations per private environment, one seed each, a 300 s cap, every kept policy evaluated greedily. Its purpose is to find configurations, and if needed environment difficulty, that put FlashRL's time to target between 25 and 60 s.

**Next.** Read the calibration and sweep results; adjust environment difficulty and oracle configurations; then measure `t_ref` over 8 seeds per private environment and build the verifier.

### 2026-12-09, sweep round 1; harder private environments; verifier

**Verifier, `task.toml`, `prepare.py`** (commit `d77f55d0`). See *Verification design*. `prepare.py --calibration CAP_S` builds a copy of the task (`dist/<task>-tref`) whose private runs use the eight calibration seeds with each run capped at `CAP_S`; run with the oracle, each environment's median time to target is its `t_ref`.

**Oracle GPU build fix.** Sweep r1's first trial failed on every private environment: FlashRL's split GPU build copies every header by its path relative to `/`, and the oracle's staged header included `core.h` by absolute path, so nvcc saw two `core.h` copies ("METRIC_REWARD_COL conflicts with a previous declaration"). The oracle now runs FlashRL from a temporary copy and stages the header in that copy's `env/` folder, where `#include "../core.h"` resolves as for FlashRL's own envs. The calibration trial `a58f23ac` ran the old oracle, so it was cancelled and resubmitted as [6ff340e0](https://www.oddish.app/experiments/6ff340e0).

**Sweep r1 results** (`rl-speedrun-sweep-r1-l40s-faf6015c-3`, 33 min, seed 1, time from launch to the first greedy policy on target):

| Env | Best of 3 configs | What it showed |
| --- | --- | --- |
| maze (13, 15) | 9.1 s | 3 to 12 s of training; greedy score swings between saves |
| recall | not reached (0.25 vs 0.9) | MinGRU 32 and 64, muon: stuck at two of three symbols |
| swingup (pendulum) | 5.6 s | solved within 0.2 s of the first save |
| catch | 12.7 s | about 1 s of training after an 11 s pixel build |
| workshop | 9.7 s | about 0.4 s of training |
| forager | 32 s | 26 s of training; in range |

Four of six were build-bound: at FlashRL's throughput (10⁸ to 10⁹ steps/s on small observations) classic-control-sized problems take well under a second. A `t_ref` set by FlashRL's build time would score compilers, not training.

**Changes (round 2).**
- `maze`: 21 to 25 cells a side (walls as `u32` rows), loop rate 0.05.
- `swingup`: now a cart-pole swing-up on a ±2 m track with a force too weak to lift the pole directly; leaving the track ends the episode; pole length and mass jitter ±10% per episode, unobserved; target: upright (cos > 0.9) share of the last 200 of 500 steps. A NumPy model of the dynamics and the scripted policy (energy pumping, then PD balance) found the force range where the scripted policy succeeds; it scores 1.0 at force 8 on the CPU check, random play 0.
- `catch`: up to 5 objects at once, a 2-wide paddle, a drop every 2 or 3 steps, 40 drops. Random play −0.007; a greedy scripted policy 0.55 to 0.62.
- `workshop`: 3 items of 4 kinds, finished in two stages, each (kind, stage) needing one of 4 tools from a recipe fixed per run and never shown; items expire after 2 × size + 2 to 6 steps; grid 8 or 9. Random play 0.004; a scripted policy that knows the recipe 0.77.
- `recall` and `forager` unchanged; recall gets a wider oracle sweep.

Targets are no longer fixed in advance: round 2 ([afc1508a](https://www.oddish.app/experiments/afc1508a)) runs 4 configurations per environment (2 for forager) for 240 s with an unreachable training threshold, so the oracle never stops early and every saved policy is evaluated. Each threshold will be set from those curves, below the oracle's plateau and well above random and early play.

**Calibration on the L40S** (`rl-speedrun-calibrate-l40s-6a8bbb7b-3`, [6ff340e0](https://www.oddish.app/experiments/6ff340e0), 2 h 55 min). GPU parity: rlspeed's CUDA build matches FlashRL's on all 14 public configurations (300 steps, 1,024 agents, same actions and random numbers). The oracle, launched cold through `rlspeed.run` and scored greedily by `rlspeed.evaluate`, 8 seeds each:

| Configuration | Reached | Median time to target, s (range) |
| --- | --- | --- |
| cookie-state, cookie-hide, cookie-pixels | 8/8 each | 5.2, 5.6, 6.3 (each within ±0.1) |
| selfplay_pong-state, -pixels | 8/8 each | 5.1, 5.9 |
| cartpole-state, -pixels | 8/8 each | 5.1, 10.5 |
| snake-8x8 | 8/8 | 6.1 |
| snake-32x32 | 0/8 | none: the training metric reached 25 at about 19 s and the oracle stopped; greedy play stayed near 20 |
| atari_pong-ram, -pixels | 8/8 each | 5.5, 13.5 |
| atari_breakout-ram, -pixels | 8/8 each | 7.7, 15.8 (14.8 to 20.6) |
| g2048-state | 1/8 | 67.5; greedy win rate 0.67 to 0.69 against 0.70 |

Every time is build-dominated except 2048: the first policy arrives 5 to 14 s after launch and is usually already on target. Evaluation noise (one policy, 5 evaluation seeds) is small everywhere except Atari Pong, where 4,096 evaluation steps finished only 0 to 11 episodes across 1,024 agents, so a score was one episode or NaN.

Changes from it:
- Atari Pong's evaluation runs 16,384 steps (a won game is about 4,000), and a policy is on target only if the metric emitted at least 256 values (`rlspeed.evaluate.MIN_VALUES`, overridable per environment as `eval.min_values`).
- The oracle no longer exits when its training metric first reaches the target; it starts the next seed until it has saved 256 policies. Greedy play lags the training metric on snake-32x32.
- Public `time_limit_s` = 16 × the median above, rounded up to 10 s, at least 60 s (snake-32x32 from the replication's 15.1 s; 2048 from its one success): 90 to 260 s, and 1,090 s for 2048.

**Sweep rounds 2 to 4** ([afc1508a](https://www.oddish.app/experiments/afc1508a), [b3dcc280](https://www.oddish.app/experiments/b3dcc280), [c6f38347](https://www.oddish.app/experiments/c6f38347); results in `experiment/sweep/results/`). Each ran 2 to 4 FlashRL configurations per environment for 240 s with an unreachable training threshold and evaluated every kept policy; times are launch to the first greedy policy at the final threshold.

| Env | What changed | Oracle configuration kept | Time to target |
| --- | --- | --- | --- |
| maze | 21-25, then 27-31 cells | MLP 128 × 2, 5,000 epochs, entropy 0.03 | 0.95: 29 s (r2, 21-25), 12 to 16 s (r4, 27-31, 4 runs) |
| recall | MinGRU configurations; then 4 symbols and 15-30 delays | MinGRU 64 × 2, Muon, γ 0.9 | 0.9: 24 s (r2), 13 s (r3), 11 s (r4); MinGRU 1-layer and Anvil configurations never passed 0.34 |
| swingup | cart-pole swing-up; reward fix (r3); double pendulum (r4); force 30 N, up at 80% height, upper mass halved (r5) | MLP 128 × 2, 256 steps, γ 0.99, 3,000 epochs | single pole 6 s (0.5 s of training); double pendulum never above 0.36 in 240 s (r4); 0.85: 20 s (r5, 1 seed) |
| catch | kinds as shapes, good set per run (r4) | MLP 128 × 2, patch 4, embed 8, γ 0.95 | plateau 0.59 to 0.74 by seed; 0.6 at 15 to 16 s |
| workshop | wrong tool resets progress instead of spoiling (r3) | MLP 128 × 2, γ 0.99 | plateau 0.62 to 0.64, reached in one jump at 11 to 36 s |
| forager | threshold 120 (r4) | MLP 128 × 2, γ 0.995, entropy 0.02 | 120: 15 to 33 s (5 seeds) |

Two failures in round 2 were reward bugs, not tuning: swingup's shaped reward was negative while hanging, so driving off the track (which ends the episode) paid; workshop's wrong tool spoiled the item for −1, so random tool use had negative value and the policy stopped using tools.

Thresholds set from these curves, below each plateau: maze 0.95, recall 0.9, catch 0.58, workshop 0.55, forager 120, swingup 0.85.

**Sweep round 5** ([7d2e5d21](https://www.oddish.app/experiments/7d2e5d21), `experiment/sweep/results/r5.json`): six double-pendulum settings through `env_over`, one seed each, 240 s, one MLP configuration. Time is launch to the first greedy policy with an upright share of at least 0.85.

| Setting | Best greedy score | 0.85 reached at |
| --- | --- | --- |
| force 30 N, up at 80% | 0.98 | 46 s, one spike; mostly 0.3 to 0.5 |
| force 40 N, up at 70% | 1.0 | 15 s, then 0.3 to 0.5 until 139 s |
| force 30 N, up at 80%, upper link 0.3 m | 0.51 | never |
| force 30 N, up at 80%, upper mass 0.05 kg | 1.0 | 20 s; above 0.75 in most evaluations from 73 s |
| force 20 N, up at 50% | 0.99 | 81 s |
| force 40 N, up at 80%, upper link 0.3 m | 0.99 | 230 s |

Greedy scores swing between consecutive saves in every setting, so the first time on target is partly luck within a run; the calibration's eight seeds give its spread. The lighter upper link is the setting FlashRL holds most often, and it is now the default: force 30 N × U(0.95, 1.05), up at 80% of full height, upper mass 0.05 kg × U(0.9, 1.1); threshold 0.85.

**`t_ref` calibration** submitted as [29293721](https://www.oddish.app/experiments/29293721): the real verifier in its separate GPU environment, built with `prepare.py --calibration 180`, which gives every private environment eight calibration seeds (9001 to 9008, never used for scoring) and a 180 s limit, and runs the FlashRL oracle as the candidate. `t_ref` per environment is the median time to target, a miss counting as slower than every hit.

Two earlier attempts on the same experiment failed in the first minutes and found three bugs that local tests had missed, all from the image's permissions or from running as the worker: `/srv` was mode 700, so the worker could not reach the staged trainer; the oracle's runtime copy of FlashRL kept the staged folder's read-only modes, so it could not stage the header; and every run cut at its time limit reported surviving worker processes, because the killed trainer was an unreaped zombie when the check ran. A trainer that cannot be started (a bad `#!` line) now counts as a miss instead of crashing the verifier. Oddish also added an unrequested agent trial (Claude Code on a relace model) to the first submission; it was cancelled.

**Result** (trial `swe-m2-airesearch-rl-speedrun-tref-9346a7e3-5`, 69 minutes, gate passed; `experiment/calibrate/tref/raw_score.json`). Time is launch to the first kept policy on target in greedy evaluation; first save is the oracle's first policy (the cold build and the first epochs).

| Environment | Threshold | On target | Times (s) | First save | `t_ref` (median) |
| --- | --- | --- | --- | --- | --- |
| maze | escaped ≥ 0.95 | 5/8 | 10.4, 12.3, 13.1, 13.2, 57.1 | 5.6 s | 35.2 s |
| recall | all right ≥ 0.9 | 8/8 | 9.2 to 13.1 | 7.7 s | 10.3 s |
| swingup | upright ≥ 0.85 | 8/8 | 11.8 to 49.6 (five at 11.8 to 12.9) | 6.5 s | 12.8 s |
| catch | net catch ≥ 0.58 | 6/8 | 12.6 to 16.0 | 12.0 s | 15.9 s |
| workshop | right ≥ 0.55 | 6/8 | 10.0 to 18.9 | 9.0 s | 14.3 s |
| forager | deposited ≥ 120 | 7/8 | 6.7 to 20.0 | 5.7 s | 11.8 s |

Notes on the misses. Every run except three maze runs ended with the oracle's 256 saved policies (the verifier keeps at most 256), not at the 180 s limit: the oracle's periodic saves spend the budget in the first two to four training runs, so a slow seed has no policies left to show a late success. A candidate that saves more sparingly can do better than FlashRL here. Two workshop seeds collapsed to never using a tool (best 0.0). The catch misses reached 0.49 and 0.53. Maze is the noisiest: three seeds were still at 0.71 to 0.85 at 180 s, and its median lies between 13.2 and 57.1 s; with eight seeds it is still set as the median, as the design specifies.

`t_ref` is written into `REFERENCE` in `scripts/prepare.py`: maze 35.2, recall 10.3, swingup 12.8, catch 15.9, workshop 14.3, forager 11.8 s. Time limits (16 × `t_ref`) are 165 to 563 s. The oracle at its own median scores q = 0.8.

**Full oracle trial of the real task** (`swe-m2-airesearch-rl-speedrun-52eb70a3-0`, [7689038a](https://www.oddish.app/experiments/7689038a), linked to collection [6d33bbbd](https://www.oddish.app/experiments/6d33bbbd)): reward **0.632** (K = 1, S = 0.632), verifier about 30 minutes, no evaluation error. Scoring seeds 7101 to 7603, three per environment:

| Environment | Times (s) | Mean q |
| --- | --- | --- |
| maze | miss, 10.5, miss | 0.33 |
| recall | 10.5, 13.2, 11.0 | 0.77 |
| swingup | 12.0, 11.8, 12.0 | 0.82 |
| catch | 14.0, miss, 14.1 | 0.56 |
| workshop | 18.6, 18.6, 11.8 | 0.77 |
| forager | 17.5, 7.3, miss | 0.54 |

All four misses are the oracle running out of its 256 saved policies before the time limit (maze after 206 s with a best of 0.46 and 0.81; catch after 39 s at 0.54; forager after 47 s at 117), as in the calibration. The oracle therefore scores 0.63 rather than about 0.8: a trainer as fast as FlashRL that spends its policy budget more carefully would score higher. The extra Oddish trial (Claude Code on `relace/glm-5.3-flash`) appeared again on this task's first submission and was cancelled.

**Checks.** `harbor lint` passes on the built bundle. `harbor check` (a model-based review) needs model credentials this session lacks; it and the task rating remain open.

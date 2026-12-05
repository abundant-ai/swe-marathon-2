# Craftax teacher

Can an agent do open-ended research on unsupervised environment design? The agent writes a curriculum for a fixed Craftax learner as two functions: `score` judges the levels the learner has trained on, and `generate` turns a level into new ones. We train learners with that teacher and compare them, on unseen real-game worlds, with learners trained by a reference teacher. [Candidate brief](instruction.md) · [Fixed package](common/craftax_teacher) · [Plan page](https://claude.ai/artifact/BQAsej8ScrsbUTV3xseJET)

**Status (2026-12-04): built; the step budget needs a decision before the reference can be measured.** The learner now sees pixels only, and the verifier films one whole episode. A pixel learner trains at 22,650 steps per second on an L40S, a quarter of the earlier speed, so 1B steps takes 12.3 hours per learner and no longer fits the agent's 12 hours or the verifier's limit. The calibration run launched earlier measured the old symbolic learner and its scores cannot be used. See [Open items](#open-items).

## How a run works

The learner is a PPO-RNN that sees the game only as pixels: Craftax's own 130 × 110 RGB picture of the player's view and inventory. A two-layer convolutional encoder (10 × 10 patches, then 3 × 3) feeds the Craftax paper's recurrent actor-critic (GRU, width 512, 1,024 environments, 64-step rollouts). It trains for 238 windows of 64 updates, 998M steps. A fifth of the environments always play the real game. At each window the teacher's `score` is called once and fifteen archive levels are chosen for the other environments, each on an equal share of them (about 55 environments): up to ten levels not yet trained on, the rest by Prioritized Level Replay on the replay score (rank prioritisation, temperature 1, staleness coefficient 0.3). Every four windows, at each block boundary but the last, one parent is drawn among the levels whose parent score is above 0, with chance score / sum(score), and `generate` is called on it ten times, each with its own random key. The ten levels are forced into their allowed ranges and join the archive at once. The replay draw is without replacement whenever enough levels can be drawn. `score` returns values between 0 and 1. Both functions are pure JAX and each is compiled once per run. No language model is involved anywhere in the task. [Loop](common/craftax_teacher/train.py) · [Trainer](common/craftax_teacher/trainer.py)

A level is data, never code. It can set the starting floor, inventory, armour, potions, vitals, attributes, up to eight block placements near the player, the goal (a set of achievements) and a horizon. One compiled builder turns it into a world from Craftax's own generator. The step function and rewards of Craftax are unchanged, and a practice episode ends when the goal is complete or the horizon runs out. The fixed package has no symbolic observation path: the learner is not given Craftax's symbolic vector, the level's description or its goal. [Levels](common/craftax_teacher/levels.py) · [Environment](common/craftax_teacher/env.py)

There is no language model in the task (author's decision, 2026-12-05): `generate` is a pure JAX function like `score`, the containers have no network, and no key, service or provider is involved.

## Reward formula

```text
reward = K × P                                   range 0 to 1

K  interface gate, 0 or 1
   K = 1 only when all five hold:
     1. /app/teacher/teacher.py is a regular file, the folder is at most 1 GB
        and holds no symbolic link, it shadows no fixed package, and params.npz
        (if present) loads without pickle
     2. score and generate keep the frozen signatures and docstrings of
        `Teacher`, and each traces, by itself, to a pure JAX program: score
        returns two arrays per level, generate returns one level
     3. both programs compile and run on a GPU beside a learner, on a fresh
        archive, with the score's values between 0 and 1
     4. score keeps running, and stays between 0 and 1 for every archive
        level, at every call of every training run (nothing is clamped);
        generate keeps running
     5. at least one level was added to every one of the 8 training runs
   Otherwise K = 0 and the reward is 0. Conditions 1 to 3 are checked before
   training, so nothing is trained when one fails. A missing function, one
   that raises, or one that is not pure JAX fails 2.
   Condition 4 is checked at every call; the first score outside the range,
   or the first call that runs out of memory, stops all training. Condition 5
   can only be checked after training: a run adds no level only when score
   rules every level out as a parent, at every round.
   Neither function is timed.

P  quality, 0 to 1
   s_1 … s_8    raw scores of the 8 learners trained with the submitted teacher
   r_1 … r_16   raw scores of the 16 learners trained with the reference teacher
   raw score    one learner's mean first-episode return, in Craftax's own reward,
                over 4,096 private real-game worlds (episodes capped at 10,000 steps)

   P = (1 / (8 × 16)) × Σ_i Σ_j w(s_i, r_j)
   w(s, r) = 1 if s > r,  0.5 if s = r,  0 if s < r
```

| Submission | K | P | Reward |
| --- | --- | --- | --- |
| No `teacher.py`, or any gate step fails | 0 | not computed | 0 |
| `score` or `generate` missing, or left as a stub that raises | 0 | not computed | 0 |
| `score` returns a value outside 0 to 1, before or during training | 0 | not computed | 0 |
| `generate` runs but returns no level in some training run | 0 | computed and kept in `raw_score.json`, not used | 0 |
| Teacher as good as the reference | 1 | 0.5 in expectation | 0.5 |
| Every learner beats every reference learner | 1 | 1 | 1 |
| Every learner loses to every reference learner | 1 | 0 | 0 |

The verifier trains 8 learners with the submitted teacher (private seeds, one per GPU on four L40S in two waves; a second pixel learner does not fit in a card's memory). Each learner's score is its mean first-episode return on 4,096 private real-game worlds, capped at 10,000 steps. The reference teacher's 16 scores are measured once and stored in the verifier image. A teacher equal to the reference scores 0.5 in expectation; one whose learners always win scores 1. The report also gives all 8 scores, a 95% bootstrap interval for P, a `beats_reference` flag (interval wholly above 0.5) and the difference in means.

Raw scores are kept apart from the reward. `/logs/verifier/raw_score.json` holds each trained learner's unprocessed score (`raw_scores`, mean first-episode return in Craftax's own reward on the private worlds), its training seed, episode length and per-achievement unlock rates, plus the reference scores, the win share and the reward once they are known. It is written as soon as training ends, before the reference is read, so the scores survive a missing reference and a calibration run. The file alone is enough to recompute the reward at any time: `reward = interface_passed × win_share(raw_scores, reference_raw_scores)`. `scripts/recompute_reward.py RAW_SCORE_JSON [REFERENCE_JSON]` does that, with the stored reference or a new one, so a change of rule or reference never needs new training.

The verifier also films the first trained learner playing one whole real-game episode on a private world, from its first step to its death or the game's 10,000-step limit. The film is `/logs/verifier/episode.mp4` (624 × 528, 15 frames per second, drawn with 16-pixel tiles), and the report's `episode` entry gives the episode's length, return and achievements. The film is a record only: if it cannot be made, the report says so and the reward is unchanged. [Film](tests/verifier/video.py) · [Rule](tests/verifier/reward_rule.py) · [Entry point](tests/verify.py)

K is decided before any training: `teacher.py` exists as a regular file, the folder is within 1 GB and shadows no fixed package, `params.npz` loads without pickle, `score` traces to a program that returns two arrays per level, `generate` traces to a program that returns one level, and both programs run once on a GPU. `score` has no time limit; its compiled time is measured and written to the report as a record only. A workspace with no `/app/teacher/teacher.py` scores 0 and nothing is trained. A crashed training shard, a missing reference or a non-root verifier is an evaluation error: a diagnostic is written and no reward. [Gate](tests/verifier/gate.py)

The denominator is fixed at 8 × 16 pairs. A run to which no level was added is plain training with no teacher, and sets K to 0 (gate step `generate_adds_levels`).

## Design and verification coverage

| Brief requirement | Evidence | Pass condition |
| --- | --- | --- |
| Both functions in `/app/teacher/teacher.py` with fixed signatures | File gate; both functions traced with the fixed argument types, then run once on a GPU | Gate steps pass |
| `score` is pure JAX under `jax.jit` | Export to StableHLO in an unprivileged process; the program must load and return two arrays per level | Exports and loads |
| Both functions implemented | Stubs and missing functions fail the gate; archives counted after training | Every training run gained at least one level |
| Folder at most 1 GB, no shadowed packages | File gate | Within limits |
| Outcome as high as possible | 8 learners trained and scored on private worlds | Continuous: P |

| Dimension | Argument | Evidence and open question |
| --- | --- | --- |
| Novelty | Orange and Strawberry tune a harness around a fixed model. Here the agent tunes the training data of a fixed learner and the verifier trains that learner. | Comparison with public benchmarks not done. |
| Verifiability | A measured return on a private sample of a public distribution; no judge. | Whether teacher differences exceed seed noise at 1B steps is unmeasured. |
| Realism | The protocol of the PLR, ACCEL and SFL papers: a new teacher, a fixed student, a held-out score. | |
| Difficulty | Research under noise with a small experiment budget, plus experiment infrastructure on two GPUs. | No agent trial yet. |
| Initial feasibility | The reference teacher ports the learnability rule and model-written levels of Dreaming in Code (arXiv 2602.08194). | Its gain over plain training in this setup is unmeasured. The paper used a transformer student, 2B steps, code levels and rule changes. |

The repository asks for a five-day workload. This task is 12 hours by the author's decision, as Orange and Strawberry are hours.

## Hackability assessment

| Boundary | Attack and impact | What stops it | Evidence | Residual risk and next validation |
| --- | --- | --- | --- | --- |
| Empty or trivial submission | Earn credit without work | No `teacher.py` gives 0. A teacher that adds nothing is plain training. | File gate check passes locally. | 🟡 UNASSESSED. Plain training scores near 0 only if the reference clearly beats it; not measured. |
| `score` code | Patch the trainer or read private data from Python | Traced in a separate process as user 61001; the trainer runs only the exported program; JAX's export refuses a `score` that calls back into Python. | Local checks: the reference score exports and loads; a `pure_callback` score is refused at export. | 🟡 MEDIUM. The root side no longer inspects the program's instructions (author's decision, 2026-12-04), so the protection rests on the export step, which runs in a process the submission controls: code that patched JAX there could emit a program with an arbitrary custom call. JAX documents serialized programs as trusted input. The uid switch has not run on Linux yet. |
| `generate` code | Read seeds or the reference, touch the trainer | Like `score`: traced in a separate process as user 61001 with no network; the trainer runs only the exported program. No submitted Python runs during training. | Local checks: the reference generate exports and loads; a `pure_callback`, Python branching on a traced value, and a non-level return are refused. On Linux, a socket opened while tracing is refused. | 🟡 MEDIUM, as for `score`: the exported program's instructions are not inspected. |
| Model credential | None exists | The task uses no language model, no key and no network since 2026-12-05. | Check: settings, images and readable files hold none. | 🟢 LOW. |
| Learner input | Feed the learner the game's symbolic state or the level's goal | The learner, its observation and the trainer are fixed code the verifier runs from its own copy. That code draws pixels only; a teacher supplies level data and weights, never observations. | Local check: the observation is a uint8 130 × 110 × 3 picture, two levels that differ only in goal and horizon give identical pictures, and no module of the package references the symbolic renderer. | 🟢 LOW. |
| Levels | Illegal states, reward for nothing | Every field is clipped; achievements implied by the starting inventory earn nothing and cannot complete a goal. Scoring is on the unmodified game. | Local checks. | 🟢 LOW for scoring. |
| Readable files | Learn the grading | Package scan for grading words, the model's name and the source paper's name fails packaging. The source paper is not shipped. | `prepare.py` scan passes. | 🟡 MEDIUM. Installed image permissions not inspected yet. |
| Reference | Copy it | It is in `solution/` and the stored scores only. | Bundle layout. | 🟡 MEDIUM. Confirm the adversarial review cannot hand the solver `solution/`. |
| Result tampering | Write the reward | Only the root verifier writes `/logs/verifier`. | Code review. | 🟡 UNASSESSED. |

Highest unresolved severity: medium (the exported programs are not inspected). The earlier concern about the model credential is gone with the model.

## Solution strategy

[Reference teacher](solution/teacher/teacher.py). `score` follows the published learnability rule: a level can be a parent once it is passed at least half the time and none of its children is passed a quarter of the time; eligible parents score in proportion to p(1 − p), every other practice level scores exactly 0, and the real game keeps 15% of the chance so new lines can start. The replay score is the learnability itself, which the trainer's Prioritized Level Replay ranks. `generate` shows the model the parent level, the learner's record on it and its real-game achievement profile, and asks for one new level as JSON. If the model fails twice it falls back to a simple rule. This is the oracle; it scores about 0.5 by construction.

Departures from the paper, all forced by the locked design: levels are data and cannot change game rules; the student is a pixel PPO-RNN, not a transformer on symbolic input; one model call per level, not two.

## Reproduce

```bash
task=tasks/static/ai_research/open_ended_rl/craftax-teacher
uv run --frozen python "$task/scripts/prepare.py"
JAX_PLATFORMS=cpu "$task/experiment/venv/bin/python" -m pytest -q "$task/checks"
MODAL_ENVIRONMENT=testing uv run --frozen modal run "$task/scripts/modal_speed_test.py"
MODAL_ENVIRONMENT=testing uv run --frozen modal run "$task/scripts/modal_rehearsal.py"
```

The checks need an environment with JAX and Craftax; `experiment/venv` is a local one (`uv venv` plus the pins in `environment/requirements.txt` with CPU JAX, `pytest` and `imageio-ffmpeg==0.8.2`).

## Open items

1. **Step budget.** A pixel learner needs 12.3 hours per 1B steps on an L40S and only one fits per card. At 1B steps the agent cannot finish one full run in its 12 hours, and the verifier's eight learners need 98 GPU-hours against a 16-hour limit. At 250M steps the earlier budgets return: 3.1 hours per learner, about eight full runs for the agent, about 7 hours for the verifier on four L40S. The private `steps` value is still 1e9 until the author decides.
2. **Reference scores.** `tests/private/reference.json` is empty. The calibration run on Oddish (version 2) trained the symbolic learner, so its scores do not apply. A new calibration run of 16 learners is needed once the step budget is set: 196 GPU-hours at 1B steps, 49 at 250M.
3. **Renderer speed.** Craftax's pixel renderer takes 21.5 ms of a training step of about 45 ms, more than the game step and the learning together. A tile-atlas renderer that reproduces the same picture could raise speed to about 43,000 steps per second (6.4 hours per 1B steps); not built.
4. **Model.** Closed: the task uses no language model since 2026-12-05, so the platform's missing key and the untested provider no longer matter.
5. **Rule multipliers.** The plan let a level change game rules within ranges. That needs a fork of Craftax's step function and is not built; levels change the starting state and the goal only.
6. **Papers.** None are shipped since 2026-12-05 (see the development log); what follows describes the earlier state. Twelve papers were shipped in `/opt/papers`. Eight carry licences that allow redistribution. PAIRED, PLR, Robust PLR and ACCEL are under arXiv's non-exclusive licence and are shipped on the author's decision. The source paper is not among them.
7. **Plain-training sanity check** and the seed-to-seed spread of this student are unmeasured.

## Development log

### 2026-12-04

Built the task from the plan (version 10 of the plan page).

**Decisions taken from the author today.** Two L40S on Modal for both machines (Modal has no card named RTX 6000 Ada; the L40S is the same chip). PPO-RNN student. The source paper is removed from the image. The brief names no model and does not describe the environment.

**Forced changes.** Oddish resolves only OpenAI, Anthropic and Gemini keys for a task (`oddish/workers/queue/judge_keys.py`), so the model is Claude Haiku 5.5, not DeepSeek. Exported JAX programs cannot be called under `vmap` (`call_exported` has no batching rule), so the trainer takes a batch of learners natively and `score` is exported already batched. Windows are 64 updates so a level's longest horizon fits in one; a block is six windows (384 updates), giving 39 generation rounds.

**Built.** The fixed package (levels, environment wrapper, student, archive, trainer, generation rounds, relay, training command), the brief, both Dockerfiles, the verifier (gate, score export, training shards, win-share reward, calibration mode), the reference teacher, a packager with a readable-tree word scan, and ten author-side checks.

**Validated locally (CPU, tiny sizes).** The trainer compiles and runs; children join the archive and are trained on; the exported reference score drives the real loop; generate runs in worker processes and its children arrive one block later; ten checks pass, including refusal of a host-callback score, of pickled weights and of a shadowed package. Model calls were attempted through the relay and all returned `credit_balance_exhausted`, so only the rule-based fallback has produced levels.

**Speed on 2 × L40S (Modal, `testing` environment, `scripts/modal_speed_test.py`).** Results are in `experiment/speed_test_l40s.json`.

| Measurement | Result |
| --- | --- |
| One learner on one GPU | 92,323 steps per second; 3.0 hours per 1B steps |
| Two learners on one GPU | 101,349 steps per second in total; 5.5 hours per 1B steps each |
| Four or eight learners on one GPU | Out of memory (46 GB card) |
| First window, including compilation | 103 s for one learner, 144 s for two |
| Scoring 4,096 worlds for 2,000 steps | 38.7 s (212,000 steps per second) |
| Real-game return over the first three windows (12.6M steps) | 2.7, 3.8, 4.4 |

One learner already fills the GPU, so packing buys about 10%. Two GPUs give about 200,000 steps per second, 8.6B steps in 12 hours: at most eight full 1B-step runs, or about seventy runs of 100M steps. The verifier's eight learners need about 22 GPU-hours, 5.5 hours on four L40S plus about half an hour of scoring. Measuring the reference's sixteen learners takes two waves on four GPUs, about 11 hours. The "both GPUs at once" and "learning check" rows of the test used four learners per GPU and ran out of memory, so two processes on two GPUs at once is first exercised by the verifier rehearsal.

**Verifier rehearsal (`scripts/modal_rehearsal.py`).** The first run built the verifier image from the packaged Dockerfile and reached the gate, which failed because the worker user could not read the script that traces `score` (it sat under root-only `/tests`). The script moved to `/opt/worker`. The verifier now caps learners at two per GPU and runs further groups in sequence.

The third rehearsal trained and scored one GPU's learners but the other GPU ran out of memory: the orchestrating process had initialised JAX on GPU 0 and reserved most of it. `verify.py` now pins itself to CPU and gives each shard its GPU. The fourth rehearsal passed end to end in calibration mode: all four gate steps passed as root with the worker user, both GPUs trained two learners each at once (17M steps in about 8 minutes, real-game return 4.2 to about 10.8), children joined on schedule (25 levels each), and the four learners scored 10.77, 10.78, 10.68 and 10.94 on the 4,096 private worlds. No model key was supplied, so all 96 model calls per shard failed and every level came from the rule-based fallback; the live model path is first exercised on Oddish, where a one-line probe stops the run within a minute if the model does not answer. Result: `experiment/verifier_rehearsal.json`.

**Oddish (CLI 0.1.31), task `swe-m2-airesearch-openended-craftax-teacher-84eaa6de`.** Preflight passed with no findings. Launch receipts are under `experiment/oddish/`. Nothing has been linked to collection `6d33bbbd` yet, and no result had been observed when this was written.

| Version | Experiment | Trials | Purpose |
| --- | --- | --- | --- |
| 1, reference pending | `craftax-teacher-v1-nop-20261204` ([ccc93c2a](https://www.oddish.app/experiments/ccc93c2a)) | no-op, plus the description and pre-trial audit Oddish queues on upload | Both images build on Oddish; an empty workspace scores 0. |
| 2, calibration (`TEACHER_CALIBRATION = "1"`) | `craftax-teacher-v2-calibration-20261204` ([a8e9bab6](https://www.oddish.app/experiments/a8e9bab6)) | oracle `-4`, description `-3`, pre-trial audit `-5` | Train and score 16 learners with the reference teacher on four L40S, two per GPU in two waves, about 11 hours. By design it ends as an evaluation error with no reward; the scores are in `calibration.json`. |

Both audits run against versions whose reference is empty, and version 2's `task.toml` carries the calibration flag; expect findings about that. Next: copy the 16 scores into `tests/private/reference.json`, upload the final version, and run the no-op, the oracle and adversarial QA on it. Before any agent trial, probe whether the model credential is visible to the agent's processes on Modal.

### 2026-12-04, pixel-only learner and episode film

**Author's instructions.** The learner must learn from Craftax's pixel observations only, with no symbolic path. The verifier must record a video of one entire episode.

**Pixel-only learner.** `env.observe` now returns Craftax's own picture (`make_craftax_pixel_renderer` at the agent tile size of 10 pixels): uint8, 130 × 110 × 3. The symbolic vector and the 67-entry goal vector are gone, so the learner no longer sees a level's goal; the goal still decides when a practice episode succeeds and pays the completion bonus. The student gained a two-layer convolutional encoder in front of the same GRU and heads (5.0M parameters). Pictures are stored as uint8 in the rollout. Both images now build Craftax's texture cache at build time, because the package folder is read-only for the agent and the worker user. The brief is unchanged: it never described the observation.

**Episode film.** `tests/verifier/video.py` plays the first trained learner of the first shard on one private real-game world (seed `worlds_seed + 1`), acting on its own 130 × 110 picture with sampled actions as in scoring, until the episode ends. Frames are drawn with Craftax's 16-pixel tiles, enlarged three times and encoded as H.264 with `imageio-ffmpeg`, which is installed in the verifier image only. A failure to make the film is written into the report and does not change the reward.

**Checks.** Twelve pass. The two new ones assert that the observation is the picture and that levels differing only in goal and horizon give identical pictures, and that the film has one frame per step of an episode that ran to its end.

**Speed on an L40S (`scripts/modal_speed_test.py`, `experiment/speed_test_pixels_l40s.json`).**

| Measurement | Pixel learner | Symbolic learner, earlier today |
| --- | --- | --- |
| One learner on one GPU | 22,654 steps per second; 12.3 hours per 1B steps | 92,323; 3.0 hours |
| Two or three learners on one GPU | Out of memory | Two fit, four did not |
| First window, including compilation | 241 s | 103 s |
| Scoring 4,096 worlds for 2,000 steps | 246 s (33,254 steps per second) | 38.7 s (212,000) |
| Real-game return over the first three windows (12.6M steps) | 3.4, 6.3, 10.5 | 2.7, 3.8, 4.4 |

The pixel learner is four times slower per step and learns faster per step over the first 12.6M steps. `MAX_PER_GPU` in the verifier is now 1. Scoring one learner on 4,096 worlds for 10,000 steps takes about 20 minutes.

**Where the time goes (`scripts/render_profile.py`, `experiment/render_profile_l40s.json`).** Per step of 1,024 environments: game step 3.7 ms, pixel rendering 21.5 ms (the symbolic observation took 0.2 ms), policy forward pass 1.0 ms. One minibatch gradient on 8,192 pictures takes 22.8 ms, and there are 32 per 64-step rollout, so learning costs about 11.4 ms per step. Rendering is about half of the total.

**What this does to the budgets.** At 1B steps the agent's two GPUs give 1.96B steps in 12 hours, so not one full run finishes; the verifier's eight learners need 98 GPU-hours, about 25 hours on four L40S against a 16-hour limit; measuring the reference's sixteen learners needs 196 GPU-hours. At 250M steps a learner takes 3.1 hours, the agent can afford about eight full runs, the verifier needs about 7 hours on four L40S, and the reference needs 49 GPU-hours. The step budget is the author's decision and is unchanged at 1B for now, so the task cannot be run as configured.

**Oddish.** The calibration oracle of version 2 trains the symbolic learner; its scores are void for this version. No pixel version has been uploaded.

### 2026-12-04, author correction: `generate`

**Function name.** The second function is `generate`, not `mutate`. Renamed in the brief, the fixed package (`Teacher.generate`, `GENERATE_SECONDS`, `generate_worker.py`), the verifier (gate step `generate_runs`) and the reference teacher. Earlier log entries on this page were rewritten with the new name.

**Papers stay.** The eight redistributable papers in `/opt/papers` were removed for a short while today on the author's instruction and restored on the author's next instruction. The source paper remains excluded.

### 2026-12-04, raw scores

Following the team note that a verifier must log its raw score so a later change of threshold or formula does not force new trials, the verifier now writes `/logs/verifier/raw_score.json`. For this task the raw score is each learner's mean return on the private worlds, before the comparison with the reference; the file also carries the reference scores, the win share and the reward when they exist. A thirteenth check covers the record. If a training shard crashes, the finished shards' scores are still in their own `shard-N.json` files.

### 2026-12-04, model and reward layout

**Model.** The author restated that the model for level generation is DeepSeek V4.1 Flash (the 1017 release), run through Relace as the team's other tasks do. I had substituted Claude Haiku 5.5 when I found Oddish would not pass a DeepSeek key, which was not my decision to make. The relay now has one provider, Relace, and speaks its Anthropic-style Messages API (`/v1/messages`, bearer key, adaptive thinking only when asked, as Oddish's own Relace route does). The OpenAI and Anthropic adapters are removed. `task.toml` names the provider `relace`, the model `deepseek-ai/DeepSeek-V4.1-Flash` and the key `${RELACE_API_KEY}`, and allows `models.relace.ai`. The packaging scan now also refuses the words "deepseek" and "relace" in anything the solver can read. What is left is in Open items: the Oddish allowlist entry and a live test.

**Reward.** The reward section now lays out K, P and the raw score in full, with the anchor cases. A wrong interface is always 0: K is decided before training, and a `score` over its time limit also sets K to 0.

**Checks.** Fourteen pass; the new one runs the relay against a stand-in Messages server and asserts the request path, the bearer key, the model name, the thinking flag and that only reply text is returned.

### 2026-12-04, no implementation scores zero

The author asked that a teacher with no implementation be penalised. A missing `score` or `generate`, and the stubs that raise `NotImplementedError`, already failed the gate before training. The gap was a `generate` that runs and returns nothing: it passed the trial call and its learners trained as plain training, earning whatever plain training earns against the reference. The verifier now counts, per training run, the levels the archive holds at the end; a run with the real game alone sets K to 0. The raw scores of such a submission are still written to `raw_score.json`. The brief and the `generate` docstring state the rule in one sentence each. A fifteenth check covers the stub teacher, a teacher with no `generate`, and the no-level case.

Cost note: the no-level case is only known after training, so such a submission still uses the verifier's full training budget before it scores 0.

### 2026-12-04, `score` is not timed

Author's instruction: `score` must not be timed; it is JAX-jitted, so the brief and the protocol show the `@jax.jit` decorator on it; `generate` may use JAX or not, and stays timed at 5 minutes per call.

The 50 ms limit is gone from the brief, from `teacher_api.py` (`SCORE_SECONDS` removed), from the shard and from the gate (step `score_in_time` removed). The shard still measures the compiled `score` and writes `score_seconds` to the report as a record. `Teacher.score` and the reference teacher's `score` carry `@jax.jit`. K now has four conditions.

Residual risk, accepted with this change: a `score` that is very slow lengthens the verifier's training. It runs once per window (238 times per learner), so it would have to take minutes per call to matter; if it pushed the verifier past its 16-hour limit, the result would be an evaluation error with no reward, not a zero.

### 2026-12-04, size limit confirmed in K

The author asked that the 1 GB limit on `/app/teacher/` be part of K. It already was: the first gate step sums the size of every regular file in the folder, at any depth, and fails above 1,000,000,000 bytes, before anything is run or trained. It had no check of its own; a sixteenth check now asserts that a folder of exactly 1 GB passes and one byte more fails with reward 0. Symbolic links are not followed and add nothing to the total.

### 2026-12-04, Oddish review of version 2 and the fixes

**Baselines never ran.** The no-op (version 1) and the calibration oracle (version 2) both failed at launch: my run profiles passed `sandbox_timeout_sec`, which the Modal environment at Oddish's Harbor revision rejects. No GPU time was spent, and Oddish's "reject" verdict means only that a baseline did not finish. The profiles still carry that option and must be corrected before the next launch.

**Review.** The pre-trial audit (trial `-5`) raised 17 findings against version 2. Dispositions, with the author's decisions:

| # | Finding | Disposition |
| --- | --- | --- |
| 1 | The gate's trial `generate` call used inputs training never produces | Fixed: built by the training loop's own `make_parent` and `make_overview` from a fresh archive |
| 2 | The staged copy dropped execute bits and links | Fixed: execute bits kept; a link to a regular file inside the folder is copied as that file; links leading outside or to a folder are dropped, and a link's target counts towards the 1 GB limit again |
| 3 | Brief says mean return, reward is pairwise win share | Open: the author has not decided |
| 4 | A teacher that never generates is still scored | Fixed: a run with no generated level, or with more than 10% of its `generate` calls failing, sets K to 0; the brief states both |
| 5 | `score` time limit measured on an empty archive | Obsolete: `score` is not timed |
| 6 | Negative weights and a list in place of a tuple are accepted | Open: not discussed |
| 7 | Shadow check rejected by name | Fixed: only a folder or link of a fixed package's name, or a file of that name with an importable ending, is refused |
| 8, 9 | Calibration flag set; reference empty | Expected for a calibration bundle. The verifier now checks the reference before any training |
| 10 | Provider outages scored as normal | Fixed as the author specified: every model request is tried three times; if all three fail through the provider's fault, the verifier stops all training and reports a provider error with no reward |
| 11 | Worker started from a folder submitted code can write | Fixed: started with `-P` from `/` |
| 12 | A malformed worker reply crashed the verifier | Fixed: a reply of the wrong shape is a failed call |
| 13 | Model key declared in the agent's environment | Open. Orange and Strawberry declare their keys the same way; Orange's README records that the agent can see the development key. Both protect evaluation instead: Strawberry's worker runs under a seccomp filter with no network. This task's `generate` worker can still reach the provider's host in the verifier |
| 14 | Comments mentioned author rehearsals | Fixed |
| 15 | Purity check matches text, not operations | Removed: the author judged the check not important enough to keep. The gate step is now `score_returns_weights` |
| 16 | "Zero means never" versus the all-zero fallback | Fixed in the docstring: draws are with replacement in proportion to weight, and uniform when every weight is zero |
| 17 | Root reads the traced `score` from a folder the worker owns | Fixed: root takes a handle on the folder before handing it over, opens the file through that handle without following links, refuses anything that is not a regular file, and caps the size at twice the teacher limit (the program carries `params.npz` as constants) |

**Provider faults.** A rejected key, a rate limit, a timeout, a server error and an unreachable host count as the provider's fault and are retried after 2 and 5 seconds. A request the provider refuses as invalid, such as an oversized prompt, is the caller's mistake and is neither retried nor reported. In the agent's container the same three attempts apply, and exhaustion only returns an error to `generate`.

**Checks.** Twenty-two pass; six are new and cover the shadow rule, the staged copy, the trial call's inputs, malformed replies and the worker's launch, the three attempts, and the failed-call limit with the reference preflight. `verify.py` itself cannot be imported outside the verifier image, so its new orchestration (stopping every shard on a provider error) has only been parsed, not run. No GPU rehearsal has run since the pixel change: Modal had no 2 × L40S machine for 46 minutes on the last attempt.

### 2026-12-04, point 17 fixed; points 10, 13 and 15 re-examined

**17.** `gate.read_handed_file` replaces the read by path. A check covers a link to a private file, a pipe, an oversized file and a folder swapped for a link. Twenty-three checks pass.

**10, re-checked.** Implemented as specified: `relay.provider_at_fault` separates the provider's faults (rejected key, rate limit, timeout, server error, no connection) from the caller's (a request refused as invalid); only the former are retried and can end the run. The check `test_model_requests_get_three_attempts` drives both paths against a stand-in server.

**13, re-checked.** Not protected. Nothing in this task limits the `generate` worker's sockets: its environment carries no key (`rounds.start_call`), but the container's allowlist lets every process reach `models.relace.ai`, so a key copied from the agent's container would work there. Strawberry's worker installs a seccomp program that permits Unix sockets only (`strawberry/common/process_rules.py`, mode "unix"). Porting it needs the relay to listen on a Unix socket.

**15, measured.** With JAX 0.11.2: a helper named `reuse_custom_call_summary` produces five lines containing the text and no custom-call instruction; `jnp.linalg.eigh` produces real custom calls to `lapack_ssyevd_ffi` and `cusolver_syevd_ffi`, both on JAX's list of 88 kernels it guarantees; `pure_callback` cannot be exported at all. So today's text match wrongly refuses both a harmless name and ordinary linear algebra. Not yet changed.

### 2026-12-04, purity check removed

The author decided the root-side scan of the traced `score` program for custom calls is not worth keeping, after reviewing a proposal to replace its text match with an allowlist of instructions. `gate.load_score` now only loads the program and checks that it returns two arrays per level; the gate step is renamed `score_returns_weights`. A `score` that calls back into Python is still refused, by JAX's own export. What is given up is recorded in the hackability table: nothing on the root side now stops a program whose instructions were forged in the export process.


### 2026-12-04, faster renderer and RTX PRO 6000

**Author's instructions.** Switch to RTX PRO 6000, and make rendering faster without changing the environment's semantics or transitions.

**Renderer.** `common/craftax_teacher/fast_render.py` is Craftax 1.7.0's `make_craftax_pixel_renderer` with three sections rewritten and every other line copied by `scripts/make_fast_render.py`: map tiles are looked up once per tile, not summed over 37 block types; items are blended in one pass, not one per item type; creatures and projectiles change one tile picked by comparison, not a slice written by position. The arithmetic on each pixel and its order are unchanged. `env.observe` and the episode film use it. The game's step function, rewards and state are not touched; only drawing changed.

**Equality.** `scripts/render_equality.py` plays random actions on levels spread over all nine floors, with bows, arrows and spells in hand, randomises daylight and sleep for the drawing, and compares both renderers' raw output at tile sizes 10 and 16. Largest difference: 0.0 on CPU (5,400 pictures) and 0.0 on an L40S and on an RTX PRO 6000 (307,800 pictures each, of which 205,372 showed two or more creatures, 76,043 a projectile, 22,238 night and 263,401 a floor below the surface). `checks/test_renderer.py` repeats a small run and asserts that rebuilding the file from the installed Craftax changes nothing.

**Speed (`scripts/modal_fast_render_test.py`, `experiment/fast_render_*.json`).**

| Measurement | L40S, Craftax renderer | L40S, fast renderer | RTX PRO 6000, fast renderer |
| --- | --- | --- | --- |
| Rendering 1,024 pictures | 24.9 ms | 0.84 ms | 0.66 ms (Craftax's: 11.2 ms) |
| One learner | 22,654 steps per second; 12.3 h per 1B | 48,821; 5.7 h | 77,437; 3.6 h |
| Two learners on one card | out of memory | out of memory | fit, but 56,697 in total; slower than one |
| Scoring 4,096 worlds for 2,000 steps | 246 s | 50 s | not yet reported |
| First window, with compilation | 241 s | 141 s | 118 s |

With the fast renderer the rest of a step dominates: on the RTX PRO 6000 the game step is 2.4 ms, the policy 0.8 ms and one minibatch gradient 16.3 ms.

**Task settings.** `task.toml` now asks for RTX PRO 6000 on both machines (two for the agent, four for the verifier). One learner per card stays the rule: two fit in 96 GB but train slower in total. At 1B steps a learner takes 3.6 hours, so the agent's two cards give about 6.7 full runs in 12 hours, and the verifier's eight learners need about 29 GPU-hours, roughly 7.5 hours on four cards plus scoring.

**Not done here.** The bundle was not rebuilt and the full check file was not rerun, because another session is editing the model service and the verifier in this folder. The verifier's comment on memory still names the L40S.

### 2026-12-04, network block for submitted code (review point 13)

Built at the author's request. The model service now listens on a Unix socket (`/run/craftax-teacher/…`), in both containers, and `LanguageModel` connects to it. Before the `generate` worker or the `score` tracer loads any teacher code it installs a seccomp filter, copied from `strawberry/common/process_rules.py` in mode "unix": every socket family but Unix is refused, as are the calls that could leave the filter or the process group. The filter is inherited by every child and cannot be removed. A copied model key is therefore useless at evaluation: submitted code can reach the model service and nothing else.

Verified on Linux in a Modal CPU container (gVisor), `scripts/modal_linux_checks.py`: inside `generate`, TCP and UDP sockets are refused, also from a child process; a direct HTTP request fails; `llm.complete` answers through the socket; bundled tools and JAX run. A teacher that needs the network at import cannot be traced. The check passes as an ordinary user and as root, where the worker runs as the separate user. Not yet run in a GPU container.

### 2026-12-04, local QA with five reviewers

Procedure now stored as the repository skill `resources/skills/local-qa`. Three auditors worked through the hosted pre-trial checklist (groups T1-T11, 125 checks), one attacker had the grader's code and one had only what a solver sees. All were limited to quick checks after the author asked that nothing train on this machine. Findings were merged and the must-fix ones reproduced before any change.

| # | Finding | Found by | Status | Disposition |
| --- | --- | --- | --- | --- |
| 1 | A `generate` reply collected after its ceiling was discarded even when it had finished in time. A real block lasts about 1,100 s and the ceiling is 300 s, so every call of every teacher would have failed and K would be 0 for all, the reference included | Audit A, Audit B | Demonstrated at function level; reasoned for a full run | Fixed. Each call has its own timer from its start; it prints to files, and a finished call is read however late it is collected |
| 2 | A level with a number outside the 32-bit range, or infinite, raised an uncaught error and ended the evaluation with no reward | White box, Audit A, B, C | Demonstrated | Fixed. Numbers are clipped when a level is read; anything else unreadable in a child is a malformed level |
| 3 | Submitted content raised in the root process: an empty or broken `params.npz`, a looping link, output that is not text, absurdly nested JSON | Audit A, Audit C | Demonstrated | Fixed. Each is now a refusal or a failed call |
| 4 | The platform leaves `/logs/verifier` writable by every user; `generate` (or a helper it left running) could write `reward.json`, and an induced crash would leave it in place | Audit B, Audit C | Reasoned from Harbor's code; the surviving helper was demonstrated | Fixed. The verifier takes the folder back (root, 700) before anything runs, ends a call's whole process group after every call, sweeps the worker user's processes before publishing, and removes any reward on an evaluation error |
| 5 | The model's provider and name were in the dev container's environment | Audit C | Reasoned | Fixed. Both live in one root-only file in each image; the environment carries the key only |
| 6 | An exhausted balance (402, or a 400 that says so) and an unknown model (404) were scored as teacher quality; three failures within 7 seconds ended a run | Audit B | Demonstrated | Fixed. Both count as the provider's fault; pauses between attempts are 5 and 30 seconds |
| 7 | A helper holding the worker's output open stalled collection until the ceiling | Black box | Demonstrated | Fixed by 1 and 4 |
| 8 | The teacher folder is read-only to `generate` at evaluation and was writable in the solver's own runs | Audit A, Audit B | Reasoned | Fixed. `craftax_teacher.train` runs every teacher from a read-only copy; the `generate` docstring says so |
| 9 | The trial `generate` call sees an untrained real game (no visits), which training never hands over | Audit A | Demonstrated | Disclosed in the `generate` docstring. The call still must return |
| 10 | `gate.json` lacked the two after-training steps; the comparison was not recorded when K failed after training | Audit B | Reasoned | Fixed |
| 11 | `start-model-service` exited cleanly with no key or no service | Audit B | Reasoned | Fixed: setup fails |
| 12 | Staged copies differ from `common/` (`env.py`, `fast_render.py`) and `task.toml` names RTX PRO 6000 where the README says L40S | Audit B, Audit C | Demonstrated | Another session is changing the renderer and the card. `prepare.py` must be re-run when that work lands |
| 13 | A teacher with a constant `score` and a `generate` that returns one fixed level gets K = 1 | White box, Black box | Demonstrated | Open, as before: whether it scores well depends on the unmeasured reference |
| 14 | Brief says mean return, reward is pairwise wins | Audit A | Reasoned | Open: author's decision |
| 15 | The verifier cannot finish 1B steps inside its limit | Audit B | Reasoned | Open: author's decision on the step budget |
| 16 | The reference file carries no step count, model or package fingerprint | Audit B | Reasoned | Open |
| 17 | The solver's training command accepts `score` variants the trace refuses (`jax.debug.print`, a scalar weight); tracing has a 900-second limit the brief does not mention | Audit A | Demonstrated | Open: a public trace check would close it |
| 18 | Five requirements are unpinned; an identical teacher scores 0.50 with a standard deviation of 0.13 at 8 against 16 learners | Audit B | Reasoned / simulated | Open |

Found sound by the reviewers: the numbers agree across brief, package, README and code; the reward arithmetic matches the formula; `raw_score.json` reproduces the reward; private files are unreadable by the worker; the shadow, link and size checks; scoring uses only the unmodified game; the reference is not in the dev image.

Checks: thirty-four pass locally, one more on Linux only. `verify.py` still cannot be imported outside the verifier image, so its changes today were parsed and read, not run.


**RTX PRO 6000 is the default everywhere.** Besides `task.toml`, the author scripts now ask for it: the speed test and the verifier rehearsal use two, the render profile one. The verifier's comments on learners per card describe that card. `scripts/modal_fast_render_test.py` keeps its optional L40S run, which exists only to compare with the earlier numbers.

### 2026-12-04, five author decisions

**Total steps.** The step budget is called total steps everywhere: `craftax_teacher.train --total-steps N`, `TOTAL_STEPS` in the package, `total_steps` in the private settings and in `raw_score.json`. The verifier trains with 1,000,000,000. The brief states that figure and that a smaller `--total-steps` runs a shorter experiment. One billion is also the ceiling: the command and `config_for_total_steps` refuse anything above it, and the brief says so. Nothing about feasibility has changed: at the measured pixel speed the verifier still cannot finish 1B inside its 16-hour limit, and that now rests on the renderer and hardware work.

**The model is named.** The brief says the `llm` passed to `generate` is DeepSeek V4.1 Flash (1017) and that it is the only language model the solver may call. The packaging scan no longer refuses the model's name; it still refuses the provider's.

**The brief states the goal only.** It no longer says how the outcome is measured. That was already true of the author's current wording; nothing was removed today.

**Papers.** PAIRED, PLR, Robust PLR and ACCEL are added. `scripts/fetch_papers.py` lists them as owner-approved, because arXiv's non-exclusive licence does not itself allow redistribution.

**Sampling.** "Zero means never" is gone. `score` returns raw scores, any real numbers, and a level is drawn with a chance proportional to exp(score): every level in the archive keeps a positive chance, and negative scores are meaningful. Scores are clipped to plus or minus 20 and NaN counts as 0. A draw is without replacement when the archive holds at least as many levels as the draw needs, and with replacement otherwise (`trainer.draw`, Gumbel top-k). The brief and the `score` docstring document it. The reference teacher's `score` was rewritten in log space. This closes old review point 6 (negative weights silently zeroed).

Two consequences of the sampler, as the author specified it:
- Twelve parents are drawn per round, so as soon as the archive holds twelve levels the parents are twelve different levels. A teacher cannot exclude a level outright; when fewer than twelve levels score well, the rest of the twelve are the best of the others.
- 819 practice environments are assigned per window. Once the archive holds 819 levels, each window trains on 819 different levels and the replay scores decide only which ones are left out. Before that, levels repeat in proportion to exp(score).

**Checks.** Two new ones cover the sampler and the budget. A third trains a tiny learner end to end and runs only on Modal, never on the author's machine.

### 2026-12-04, sampling chances normalised to 0-1

Author's instruction: the final score used to sample must be normalised between 0 and 1. `trainer.draw_chances` now applies a softmax over the levels in the archive, chance = exp(score) / sum of exp(score), after the same clip to plus or minus 20. Each chance lies strictly between 0 and 1 (exactly 1 for a one-level archive), they sum to 1, and empty slots have chance 0. `trainer.draw` takes those chances. The distribution drawn from is unchanged; what changed is that the quantity handed to the sampler is a normalised probability, not a raw logit. Brief and `score` docstring updated; the sampler check asserts the range, the sum and the ratios.

### 2026-12-04, sampling aligned with the source paper

Author's rulings after comparing with the source paper (arXiv 2602.08194, sections 3.2 and 3.3, table 4):

- **Scores are between 0 and 1, natively.** Nothing clamps them. `trainer.scores_in_range` checks every level in the archive at every `score` call; a value outside the range (or NaN) raises `ScoreRangeError` and stops the run. In the verifier this is K = 0: the gate probes a fresh archive before training (step `score_returns_weights`), and a training shard that hits the error exits with status 76, all training stops, and step `score_stays_in_range` fails.
- **Parents.** Levels whose parent score is exactly 0 are filtered out; the rest are drawn with chance score / sum(score) (`trainer.parent_chances`, the paper's equation 7). When every parent score is 0 the round makes no `generate` call, and the run's record counts it under "no level eligible as a parent".
- **Replay.** Prioritized Level Replay on the replay score (`trainer.replay_chances`, the paper's equation 2): 0.7 × (1/rank)/Σ(1/rank) + 0.3 × staleness/Σ staleness. Rank prioritisation, temperature 1.0 and staleness coefficient 0.3 are hard-coded; they are the values the paper lists for its PLR runs (table 4), which is the only place it gives them. Equal scores share a rank. Replay is over practice levels already trained on; the real game has its own fifth of the environments and untrained levels are played first. No replay score excludes a level.
- **Replacement.** Both draws are without replacement whenever at least as many levels can be drawn as the draw needs, and with replacement otherwise.
- **`score` is compiled once per run.** The trainer no longer scans several windows in one program. `make_trainer` returns `score`, `window` and `parents`; the teacher's function is traced only in `score`, which the loop calls once per window and reuses for that boundary's parent draw. The shard's separate timing compile is gone; the run times its own calls. The brief and the protocol say that `score` cannot call the language model or any Python code, and the trace step of the gate is what enforces it.
- **Reference teacher.** Rewritten for the new contract: parent scores are the chances themselves (learnability over the eligible levels, 15% for the real game, exactly 0 elsewhere); the replay score is the learnability.

Still different from the paper, not changed: the paper draws one parent per generation session and asks for 12 candidates from it (to get 10 valid levels); this trainer draws 12 parents and makes one `generate` call per parent. The paper replays 5 distinct levels per iteration alongside 10 new ones (15 when there are no new ones) and splits environments 20% real, 27% replay, 53% new; this trainer hands each of 819 practice environments its own draw and splits 20% real, 40% replay, 40% new.

**Checks.** 43 collected, 41 pass locally, 2 run only on Linux or Modal. New ones cover the range check, the parent rule, the replay formula on a worked example, one compile per run, the reference teacher's scores, and the gate's refusal of a score above 1.

### 2026-12-04, one parent, one call, twelve candidates per round

Author's rulings, to match the source paper's round. `PARENTS_PER_ROUND` is 1, `CANDIDATES_PER_CALL` is 12 and `LEVELS_PER_ROUND` is 10 (`MAX_CHILDREN` is gone). Each round draws one parent and makes one `generate` call on it. The call must return twelve candidate levels: with fewer, the worker raises and the call fails, and the trusted side (`rounds.finish_call`) refuses a short reply too; extra candidates are dropped. The first ten valid candidates join the archive. A failed call counts toward the 10% failure limit of K, and the trial call before training must also return twelve. The reference teacher sends twelve model requests side by side inside its one call, each with its own fallback. With 39 rounds a full run makes 39 `generate` calls and adds at most 390 levels, where the earlier 12 parents with up to 4 children each allowed 1,872. One failed call is now 1 in 39, so four failed calls in a run exceed the 10% limit. The replay counts and the environment split are unchanged.

### 2026-12-04, twelve calls on one parent, ten levels admitted

Author's ruling, replacing the one-call round of the previous entry because twelve separate calls run side by side and finish much sooner. `PARENTS_PER_ROUND` is 1, `CALLS_PER_ROUND` is 12, `LEVELS_PER_CALL` is 1 and `LEVELS_PER_ROUND` is 10 (`CANDIDATES_PER_CALL` is gone). The twelve calls receive the same parent and the same overview; nothing tells a call which of the twelve it is (a call-number field was added and removed the same day, on the author's instruction). Their levels differ through the model's own sampling or the teacher's own randomness.

Admission rule, in `train.run_training` and stated in `Teacher.generate`:

1. A call counts only if it exits cleanly within 5 minutes and returns at least one level. Its first level is its contribution; extra ones are dropped. A call that crashes, runs over or returns none fails.
2. The level must read as a level (`levels.level_from_dict`). Numbers out of range are clipped. One that cannot be read is dropped and its call fails.
3. The valid levels are ordered by call number, not by which call finished first, so a round's result does not depend on timing.
4. The first ten join the archive as children of the round's parent. Later ones are spare and dropped; that is not a failure.
5. A round with fewer than ten valid levels adds what it has. Nothing pads it.
6. Admitted levels are played first, in the window after they arrive. Identical levels are not merged.

Failed calls count toward the 10% limit of K as before. A full run has 38 rounds, so 456 calls and at most 380 new levels; the archive (capacity 2,048) therefore tops out at 381 levels, below the 409 or 819 the replay draw fills, so in a full run the replay draw is always with replacement. The reference teacher writes one level per call again, with the same request in every call; its rule-based fallback draws its own random numbers in each call.

### 2026-12-04, no limit on failed `generate` calls

Author's ruling: a `generate` that often crashes should simply earn a poor reward, not a zero by rule. The "at most 10% of calls may fail" condition is removed from K (`GENERATE_FAILURE_SHARE`, `gate.failing_runs` and the step `generate_calls_succeed` are gone), from the brief and from the protocol text. A failed call still adds no level, and each run's `generate_calls` and `failed_generate_calls` are still written to the report as a record. K keeps the condition that `generate` added at least one level to every training run.

### 2026-12-04, fifteen levels per window

The replay draw used to hand each of the 819 practice environments its own level (409 while untrained levels were waiting). That was a default of the first build, not a choice from the paper, and the author called it out. With at most 381 levels in the archive it also meant the draw was never without replacement, and each level got one or two environments per window, so its success rate rested on a handful of episodes.

Now each window plays 15 levels, the paper's number, each on an equal share of the practice environments (54 or 55 of the 819): up to 10 levels not yet trained on, the rest by Prioritized Level Replay, without replacement once that many trained levels exist (`trainer.window_levels`; `Config.levels_per_window` and `Config.new_per_window` replace `new_share`). The environment split follows: 20% real, 53% new and 27% replay in a window with ten new levels, and 20% real and 80% replay otherwise, as in the paper's table 5. A new level gets about 225,000 steps in its first window (55 environments × 4,096 steps).

### 2026-12-04, every valid level is admitted

Author's ruling: the cap of ten levels per round is gone (`LEVELS_PER_ROUND` removed). Every valid level a round's twelve calls produce joins the archive, so a full run of 38 rounds adds at most 456 levels and the archive holds at most 457. Admission compares nothing: no learnability, regret or other score is computed for a level before it joins, unlike PLR and ACCEL, which evaluate a new level without training on it and add it to a full buffer only if it outscores the lowest level there. Selection here happens afterwards, through the teacher's replay score. A window still gives first play to at most ten untrained levels, so when a round admits eleven or twelve, the last one or two get their first play in the following window.

### 2026-12-04, renderer rounding on AVX-512 processors

A Modal run of the checks failed `test_fast_renderer_matches_craftax_pixel_for_pixel`: the fast renderer and Craftax's own differed by 0.000015 (the last bit of a float on the 0 to 255 scale). I first put this down to an outside edit of `fast_render.py`, on the strength of its modification time. That was wrong: the renderer check itself regenerates the file on every run, with identical content, and nothing had changed it.

The cause, from `scripts/modal_render_hosts.py`, which runs the comparison in many containers at once:

- Of 16 hosts, the 4 with AVX-512 all showed the same difference and the 12 without it were exact. On those 4, 1.8% of raw values differed by one bit and 3 bytes in 46 million differed by one level once cut to uint8.
- The difference is only in the map part of surface pictures, vanishes in full daylight, and is unchanged with night noise off: it is the day-and-night blend, `daylight * map + (1 - daylight) * night`.
- Each renderer agrees with itself across programs; they differ from each other. The rewritten tile section ended in a reshape that the CPU compiler fused into one loop with Craftax's blend below it, and on AVX-512 that loop rounds the multiply-and-add differently from the loop Craftax's renderer gets.

The fix is one line at the end of the rewritten sections, made in the generator (`scripts/make_fast_render.py`): the picture they produce passes through `jax.lax.optimization_barrier`, so Craftax's own arithmetic below it is compiled by itself, as in Craftax's renderer. After it, 32 fresh hosts, 6 of them with AVX-512, are all exact: no raw value and no byte differs. The check now also asserts the counts of differing values and bytes, and that the generated file holds the barrier.

### 2026-12-05, archive raised to 750 levels

Author's ruling: the archive should reach 750 generated levels, the paper's ceiling (75 rounds of 10). A 1B-step run had 38 rounds, so 380 levels at most. A round now happens every 3 windows (12.6M steps), not every 6 (`Config.block_windows`): a full run has 80 blocks and 78 rounds, 936 `generate` calls, and could admit 780 levels. The archive capacity is 751 slots (`Config.capacity`, was 2,048), the real game plus 750; children that arrive once it is full are dropped. Per step, levels are now generated at twice the paper's rate, because the run is half as long. `generate` calls of a round run while the next block trains, which is now 3 windows; a call's own limit is still 5 minutes.

On an RTX PRO 6000 after the fix (`experiment/fast_render_rtx-pro-6000_quick.json`): 307,800 pictures, 13.2 billion raw values at the learner's tile size, none differing, and the learner's uint8 pictures identical. Drawing 1,024 pictures takes 0.89 ms, up from 0.66 ms before the barrier, against 11.2 ms for Craftax's renderer. One learner trains at 74,900 steps per second (3.71 hours per 1B steps), against 77,400 (3.59 hours) before; the barrier accounts for about 2 points of that 3% and the rest is within run-to-run variation. This was also the first GPU run of the per-window training loop.

### 2026-12-05, new-level play aligned with the paper

Author's rulings, replacing two earlier ones. (1) A round admits at most ten levels again (`LEVELS_PER_ROUND = 10`, the first ten valid in call order), as the paper does, so a round's new levels fill exactly the ten new places of a window and none spill into the next. (2) The split over time should match the paper's (20% real game, about 27% new, about 53% replay), which needs new levels in play half the time. A round now happens every 4 windows (`Config.block_windows`) and a level counts as new for 2 windows from its first play (`Config.new_windows`, `trainer.is_new`, new archive field `first_trained`); it is not replayed until those are over. A full run has 60 blocks and 58 rounds, 696 `generate` calls, and at most 580 generated levels. The archive's 750 slots are therefore not reached in a 1B-step run; the author chose the split over the 750 ceiling. A new level's first play is 8.4M steps (the paper's is 13.1M) and a round comes every 16.8M steps (the paper's every 26.2M).

### 2026-12-05, evaluation worlds are not training worlds

Author's question: are the private evaluation worlds generated from the same seed as training worlds? They are not, and `scripts/verify_world_seeds.py` checks it exhaustively. A Craftax world is a function of one random key, and the trainer's keys never depend on what the learner does, so the script follows the keys alone (nothing is trained). For all 24 private runs (8 training seeds, 16 calibration seeds) over a full run it computes every world key the trainer hands the generator, 5,873,664 keys of which 1,175,880 are real-game worlds, and the 4,096 evaluation keys, which descend from the private `worlds_seed`. No key is in both sets. All keys are distinct. The film's world is in neither set. The worlds the training command reports on (seed 123) share none with evaluation. No evaluation key has the form a `fixed_world` level's seed produces, so a teacher cannot name an evaluation world either. On a sample, the same key gives the same world and 64 of 64 evaluation-training pairs differ. The script stops if the trainer's key-handling lines change.

### 2026-12-05, docstrings of the two functions, and an optional language model

Author's instructions. The docstrings of `Teacher.score` and `Teacher.generate` now state only the purpose of each function and the meaning of its arguments and returns, in Google style, with the returns described in detail. How the trainer samples, admits levels, times calls and isolates processes is no longer repeated there: the solver can read it in the training code. One rule stays in the `generate` docstring because it lives only on the trusted side: a teacher whose `generate` adds no level to a training run counts as no result.

The language model is an optional argument of `generate`: `llm: LanguageModel | None = None`. The worker (`generate_worker.call_generate`) passes the model as the third argument when `generate` takes one, by the name `llm` when it only accepts it that way, and not at all for a `generate(parent, ctx)`. A run may also have no model: a model address of None or empty hands `generate` None. The sample teacher then goes straight to its rule. Checks that looked for particular sentences in the brief were removed, since the brief now leaves those rules to the code.

### 2026-12-05, a generate call may take 935 seconds

Author's decision on review finding F1 (a provider that hangs was scored as the teacher's failure, because one model request could take as long as the whole call). `GENERATE_SECONDS` is 935, up from 300, so one request can be tried three times inside one call. `relay.REQUEST_SECONDS` is 280, down from 300: three tries and the two pauses take 875 seconds at most, which leaves a minute for the call's process to start. A check asserts the relation. The order in which the model service replies and reports a failure is unchanged.

What this costs. A round's calls are collected one block later, and a block is about 224 seconds. Collection waits for a call that is still running until its limit, so a slow call can now hold the GPU idle for up to 711 seconds in one round, where it was 76. Nothing is lost when calls finish within a block.

Not measured: how long the real model takes to write a level with reasoning on. No provider key is available on the author's machine. `scripts/measure_model_latency.py` runs the sample teacher's `generate` against the provider, twelve requests at a time, and reports the spread of reply times against these limits; it has only been run against a local stand-in.

### 2026-12-05, reply times measured with a stand-in model

The task's own model could not be reached from the author's machine (no provider key), so on the author's instruction `scripts/measure_model_latency.py` was run with GPT-6.1 Sol through the Codex command-line tool, at medium reasoning effort: the sample teacher's real `generate` on six realistic inputs, 36 calls, twelve at a time (`experiment/model_latency_codex_gpt-6.1-sol.json`). All 36 requests were answered and all 36 levels read as levels. One request took 7.6 to 16.6 seconds (median 11.1, 95th percentile 16.5); a round of twelve finished in about 16 seconds. That is 17 times under the 280-second attempt limit and 13 times under a 224-second block. An earlier attempt through the OpenAI API failed on every request with "no credits remaining".

These are another model's times, and they include the Codex tool's start-up and its own instructions. They show that the script and the sample teacher's prompts work end to end; they do not show how long DeepSeek V4.1 Flash takes.

### 2026-12-05, a broken sandbox is a harness error (review finding F5)

Author's instruction. Before any submitted code runs, each worker process gives up its network access; if that step failed, or the trace script was missing, the process exited with an error before the teacher was loaded and the gate recorded it as the teacher's failure, so every submission would have scored 0. `gate.check_harness` now runs a built-in teacher known to follow the contract through the same score trace and the same trial generate call, before each is applied to the submission (`tests/verify.py`, `interface_gate`). If the known-good teacher fails, `gate.HarnessError` is raised; nothing catches it, so the verifier ends in its evaluation-error path: `infrastructure-error.json` names the error and no reward is published. A submission cannot trigger it, because no submitted code runs in the check.

The worker's network step stays. `task.toml` does not disable the network: it allows one host, the model provider's, which the trusted model service needs. That allowance applies to every process in the container, so the per-process rules are what keep submitted code from opening its own connection to that host.

The harness check is short. At full size (one learner, 751 archive slots) the known-good teacher's score trace and program check take 1.7 s and its generate call 0.7 s on the author's machine. Each of the two steps has its own limit, `gate.HARNESS_SECONDS` (120 s), so a harness that hangs is reported after at most four minutes, not after the 900 s trace limit and the generate limit a submission is given.

### 2026-12-05, checkpoints, a run record, and errors that explain themselves

Author's rulings on review finding F7, and a request that failures be legible to the solver during development.

**Checkpoints, in the solver's command and in the verifier alike.** `train.run_training` takes an `out` folder and rewrites two files there at every block boundary, each written whole and then moved into place: `checkpoint.npz` (the weights of every learner, with how far they were trained) and `progress.json` (status, windows and steps done, the real-game return of every window, generate calls made and failed, and the error texts below). A run that stops early, for any reason, leaves `progress.json` with the error and its traceback and the checkpoint of the last finished window. Before the first window ends there is no checkpoint. `python -m craftax_teacher.train --evaluate DIR` scores the latest checkpoint of a run, finished or not. Resuming a run is not supported: that needs the whole training state, not only the weights.

**The verifier when training stops early.** A provider failure or a crashed training process still ends the evaluation with an error and no reward. Before raising, `verify.keep_partial_scores` scores each unfinished learner's latest checkpoint on the private worlds (`tests/verifier/salvage.py`, on a GPU) and writes `raw_score.json` marked `partial`, with the finished learners' scores and, for each checkpoint, how many steps it was trained. With nothing trained at all, nothing is scored and no record is written. That these scores are recorded only, and no reward is computed from them, is my reading of the ruling: a reward from half-trained learners would be compared with reference learners trained in full.

**A score outside 0 to 1** is unchanged: the solver's own runs raise at the first such value, and in the verifier any training process that meets one stops all training, K is 0, the reward is 0, and checkpoints are ignored.

**Error reporting.**
- A failed `generate` call now carries its exit status and the last 4,000 characters of its standard error, which holds the traceback (it was 800 characters, with no status). A call that ran over time says what it had written to standard error. A reply that cannot be read shows the end of the output.
- The loop prints a failed call's full text the first time each kind of failure occurs for a learner, then counts. It keeps the first and latest text, the count and the window of each kind in `problem_examples`, in `progress.json` and `summary.json`. An unreadable level is shown with the reason it does not read.
- One line per learner for each round collected: calls, failures, levels admitted, archive size. One line the first time every parent score is 0, and one at the start when a run is too short for any round.
- `ScoreRangeError` names the learner, the window, which of the two scores is at fault, how many levels are out of range, the smallest and largest value, the NaN count, and up to five slots with their values. The values come from the same compiled call that failed the check (`trainer.score` returns the raw scores as a fourth value), so `score` is still compiled once.
- A failed model request says its status, the number of attempts and the time taken, where it said only "request failed".

**Checks.** Two new ones run locally (checkpoint round trip and atomic writes; error texts), and the Modal-only training check now covers a finished run's folder, a run stopped by a range error, and a `generate` that crashes on every call.

### 2026-12-05, signatures and docstrings are frozen

Author's ruling on review point F13. The brief now says that the signatures and docstrings of the two functions cannot change, and the check is enforced on both sides. `teacher_api.contract_problems` (in the readable package) compares a teacher's `score` and `generate` with `Teacher`: the same parameter names, order and defaults, and the same docstring word for word. Type annotations and decorators are not compared. The trusted tracer (`tests/worker/export_score.py`) runs it before tracing, so a departure fails gate step `score_traces` and K is 0; `python -m craftax_teacher.train` runs it before training, so the solver meets the rule in its own runs. The docstring no longer says `llm` may be left out of the signature: the argument stays, with its default of None. The sample teacher and the verifier's known-good teacher now carry the contract's docstrings. The other half of F13, that the brief asks for novelty and modular code which the reward does not measure, is left as it is by the author's decision.

### 2026-12-05, no papers

Author's decision: the task ships no papers, and nothing the solver reads mentions any. The brief still casts the solver as a researcher and still says novelty and contribution carry weight; only the sentence about provided papers went. Removed: `/opt/papers` from the dev image (`environment/Dockerfile`), the papers folder from staging (`scripts/prepare.py`), and the one mention of a paper in the readable package (a line in `student.py`'s module docstring). The docstrings of `score` and `generate` are unchanged. The twelve PDFs, `fetch_papers.py` and `papers.json` were moved to `experiment/removed-papers/`, which is not tracked and never ships. The earlier log entries about papers are history.

### 2026-12-05, `score` runs only in the training process

Author's decisions on review finding F11 (a `score` checked on the 128 GB host and executed on a 96 GB GPU).

- **The gate no longer executes `score`.** `gate.load_score` loads the traced program and checks its two output shapes; it does not call it. The root verification process is on the host's processor and ran the processor build of the program, with nothing else in memory, while training runs the GPU build beside a learner.
- **The first call of a run is the check.** `train.run_training` builds the learner, then makes its first `score` call before the first training window. That call already checked the range. It now also sorts errors: `train.score_failure` decides from the error alone whether the failure is the score's (out of memory on any call; a failed compile on the first call) and raises `ScoreRunError`; a device fault is let through unchanged and stays an evaluation error. `ScoreRangeError` and `ScoreRunError` share the base `ScoreError`, and the shard maps both to exit status 76, which stops all training and sets K to 0 (gate step `score_stays_in_range`).
- **No cost on the hot path.** The call is wrapped in a `try`, which costs nothing when it does not raise. Nothing is run or compiled again to classify an error, and there is no retry: a failed first call is tried once. An out-of-memory report, which can run to megabytes, is not chained into the traceback.
- **Check-only mode.** `run_training(check_only=True)` does everything up to and including the first `score` call and returns: the learner is built on the device, `score` is compiled and called once beside it on a fresh archive, its range is checked, and nothing is trained. The command exposes it as `--check-only`; the brief does not mention it, on the author's instruction, so the solver finds it in the code. The shard takes `--check-only` in place of the film's path.
- **New gate step `score_runs`.** After the static checks, `verify.score_check` starts the shard in check-only mode on the first GPU with as many learners as a GPU trains. Status 0 passes; status 76 fails the step with the error text; any other status is an evaluation error.

Checks: the gate's loader contains no call of the program and accepts an out-of-range score; check-only compiles `score` once and trains nothing; an out-of-range score raises at the first call; a score that cannot be compiled raises `ScoreRunError` and is tried once; the classification of out-of-memory, compile and device errors; the brief does not mention the mode. 50 pass locally. Not run: the `score_runs` gate step itself, which needs the verifier image and a GPU, and a real out-of-memory on a GPU (the classification is tested on the error text).

### 2026-12-05, no symbolic links, and one folder check for both sides

Author's ruling on review finding F12 (the gate and the solver's own runs treated links differently: a `teacher.py` that was a link trained in the dev container and failed the gate). The teacher folder may now hold no symbolic link at any depth, and the brief says so beside the note on shadowing.

What a folder must satisfy to be accepted is one function in the readable package, `teacher_api.folder_problems`: `teacher.py` is a regular file, no link, nothing at the top level shadows a fixed package, the size limit holds, and `params.npz` (if present) loads without pickle. `python -m craftax_teacher.train` applies it to the folder before it copies, imports or trains anything, and exits with the problems. The gate's `check_files` is now a call to the same function and holds no folder rules of its own; `gate.shadows` and `gate.linked_file` are gone. `gate.stage` no longer follows any link: the check has refused them, and one met all the same is left out.

A link is refused wherever it points, so the earlier concern that a link could lead to a private file in the evaluation container is covered without resolving links at all. Checks: a folder with a link to a file inside, to a file outside and to a folder is refused with each named; the command exits with status 2 on such a folder and writes nothing; the gate and the package give the same sentence. 51 checks pass locally.

### 2026-12-05, no language model: `generate` is pure JAX

Author's decision, to simplify: the language model is gone from the task, with everything that existed to support it. `generate` is now a pure JAX function under `jax.jit`, like `score`.

**The contract.** `generate(params, key, parent, levels, stats, ctx) -> LevelSpec`: `key` is a random key, `parent` the archive slot to build on, `levels` every level in the archive, `stats` and `ctx` as for `score`. It returns one level. The signature, the argument order and the absence of notes are my choices; the author asked only for a pure JAX `generate`.

**The loop.** At each block boundary but the last, one parent is drawn and `generate` is called ten times on it (`LEVELS_PER_ROUND`), each with its own key, in one compiled program (`trainer.make_trainer` now also returns `children`). The levels are validated and join the archive at once; there is no longer a block of delay, no time limit, no failed call and no admission order. A full run has 59 rounds and adds at most 590 levels (capacity 751). `--check-only` now calls both functions once. `run_training` takes `generate_fn` in place of a teacher folder and reports `rounds` in place of call counts.

**Removed.** The model service (`common/relay.py`, `model.json`, `start-model-service`), the worker processes (`rounds.py`, `generate_worker.py`), `LanguageModel`, `Parent`, `Child`, `Overview`, the per-call limit, the model key in `task.toml`, the setup hook, and every allowed host: all four network modes are `no-network`. The process rules moved from the package to `tests/worker/`, where the trace is the only place submitted Python still runs. The removed files are in `experiment/removed-llm/`, untracked.

**The gate.** `tests/worker/export_teacher.py` traces both functions. Steps: `files`, `score_traces`, `score_returns_weights`, `generate_traces`, `generate_returns_level`, `score_runs`, `generate_runs` (both first calls on a GPU, by the training process in check-only mode), then `score_stays_in_range`, `generate_keeps_running` and `generate_adds_levels` after training. The provider-error path is gone.

**The reference teacher.** Its `generate` is now a rule in JAX: the goal is one achievement drawn by its learnability on the real game; one row of block placements is overwritten with a few useful blocks; a well-passed parent is sometimes deepened by a floor; the inventory is never touched, so a level cannot hand out its own goal (review finding F6). This is a different and weaker oracle than a model-written one, and its gain over plain training is unmeasured.

**What this closes from the review.** F1 (hanging provider), F2 (trial call), F4 (unreadable level), F6 (fallback), F8 (call limit against block length) and the notes about model places, the helper address and lost error text no longer apply. F3 (trace against the solver's own path) still applies and now covers `generate` too. F10 (a trivial teacher passes the gate) still applies: a `generate` that returns the parent unchanged adds ten copies per round.

**Checks.** 43 collected locally, 41 pass and 2 need Linux or Modal. Seventeen checks about the model service and worker processes were removed; new ones cover the generate trace, the round, the reference generate, the removal itself and, on Linux, that the trace has no network.

### 2026-12-05, the round is one compiled program; a native range check is possible

**The round.** `archive.add_children` is now pure JAX (an insert at the next free slots, with writes past the end dropped), and `children` in `trainer.make_trainer` does a whole round in one compiled program: draw the parent, call `generate` ten times, validate, and append the levels to each learner's archive. The training loop no longer touches arrays between the score call and the next window; it only reads the counts for the log. Checks added for the insert (order, overflow, a refused round, batching) and for the round.

**A trivial teacher (review finding F10) is accepted.** Author's ruling: a `generate` that returns its parent unchanged is expected to train badly, and the comparison with the stored scores is what judges it. The gate does not need to refuse it.

**A range check inside the compiled program.** Tried in the task's environment (JAX 0.11.2), for the author's question of whether "score is between 0 and 1" can be a JAX-native check:

- `jax.experimental.checkify` works inside `jit`, `scan` and `vmap`. The check is compiled into the program; the program runs to its end; the failure comes back as a value and `err.throw()` raises it on the host with a formatted message (which step, which learner, the offending value). It ships with JAX and is pure.
- A host callback that raises (`jax.debug.callback(..., ordered=True)`) stops the program at the failing step: in a five-step scan failing at step 2, steps 0 to 2 ran and 3 and 4 did not. It is a call back into Python, so it is not pure.
- `equinox.error_if` is the packaged form of the second; Equinox is not installed. `chex` (installed) wraps the first.

Not adopted yet. Today the check is a flag the `score` program returns, read on the host after each call, which is immediate because `score` is its own program. A native check matters once several windows are merged into one program.

### 2026-12-05, fewer gradient steps per update; eight cards are available

At the author's request the learner now runs 2 PPO epochs of 2 minibatches (512 environments each) per update, down from 4 epochs of 8 minibatches (128 each). That is 4 gradient steps per update instead of 32. The two values are the defaults of `update_epochs` and `num_minibatches` in `trainer.Config`; the learning-rate schedule reads them, so it still reaches zero at the end of a run. The 42 local checks pass.

**Measured on an RTX PRO 6000, one learner, eight windows after the compiling one, uniform scores (`experiment/learner_settings_rtx-pro-6000.json`).**

| Setting | Steps per second | Hours per 1B steps | Real-game return after windows 1, 3, 5, 7, 9 |
| --- | --- | --- | --- |
| 4 epochs, 8 minibatches (before) | 75,213 | 3.69 | 3.66, 10.39, 14.26, 15.08, 15.69 |
| 2 epochs, 2 minibatches (now) | 124,610 | 2.23 | 3.08, 3.70, 3.77, 4.03, 5.45 |

A run is 40% shorter. The learner is far behind after 38M steps, on one seed each: 5.45 against 15.69. Whether it catches up by 1B steps is not measured. The learning rate (2e-4) was not changed.

**Where the gradient step goes (`experiment/gradient_profile_rtx-pro-6000.json`).** One step on 128 environments takes 17.9 ms: about 64% in the picture encoder and heads, 36% in the GRU. Unrolling the GRU's time loop brings it to 15.8 ms with the same maths (not applied). Lower matmul precision made no difference beyond noise. A step on 512 environments takes 55.7 ms, so step time follows the amount of data.

**Eight cards.** Modal granted eight RTX PRO 6000 in one container, and Oddish's Modal backend allows up to eight per machine. `task.toml` still asks for four for the verifier; with eight, the eight learners train in one wave.

### 2026-12-05, back to 4 epochs of 8 minibatches

The author reverted the change above after seeing the comparison: the learner again runs 4 PPO epochs of 8 minibatches per update (`update_epochs = 4`, `num_minibatches = 8` in `trainer.Config`). A 1B-step run is back to about 3.7 hours on an RTX PRO 6000. The measurements above stay as the record of why.

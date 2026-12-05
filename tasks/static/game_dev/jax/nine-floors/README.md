# Nine Floors

Author notes. Nothing in this file is shipped to the agent or to either image.

A black-box game rebuild. The agent gets a running copy of a nine-floor survival game that it can play but not read, and writes a Python `Game` class that behaves the same. The original shows only what a player sees: a 208 by 176 frame after each turn, the turn's reward, and whether the game has ended. Levels go in as documented JSON files, and every chance event is decided by 52 numbers the caller passes with each turn. The agent has eight hours.

The game is a private variant of Craftax 1.7.0 ([project site](https://craftaxenv.github.io/), [pinned upstream source](https://github.com/MichaelTMatthews/Craftax/tree/d8499d3da008f21c8b67404aae72551c9b1d636a), MIT). Its rules, numbers, turn order, action IDs and random draws differ from upstream, so recalling the public source does not reproduce it.

This design replaces the first version of the task, in which two solvers scored 1.0 within 21 minutes. See the [development log](#development-log).

## Current implementation

| Part | Where | What it does |
|---|---|---|
| Reference game | [common/engine/refgame](common/engine/refgame) | The variant: turn logic, renderer, level loader, the `Game` class, the local service and authoring helpers. Upstream licence in [common/engine/LICENSE](common/engine/LICENSE). |
| Public kit | [common/kit/ninefloors](common/kit/ninefloors) | Names used by levels and inputs, the `Reference` client, `play` and `compare`. |
| Development image | [environment](environment) | Sealed service as user `keeper`, public kit, manual, art, seven sample levels and the starter `game.py`. |
| Private sessions | [common/hidden](common/hidden) | The case builder and the recorder that plays each session on the reference. |
| Verifier | [tests](tests) | Runs the delivered game as an unprivileged user and compares it with the recording. |
| Oracle | [solution](solution) | Installs the reference package behind `game.py`. |
| Packager | [scripts/package_task.py](scripts/package_task.py) | Stages the runtime bundle in `experiment/dist`. |
| Local checks | [checks](checks) | Scoring boundary tests and the container baselines. |

### What the agent sees

The service listens on `127.0.0.1:7340`. Its code is bytecode only under `/opt/reference`, owned by `keeper` with no access for others. The agent runs as `dev`. `ninefloors.Reference` exposes the three calls of the required interface, so one script can drive the original and the agent's game. The manual describes the game as a player knows it, lists the 43 actions and specifies the level format. It gives no numbers and no rule order.

`/opt/ninefloors/levels` has `blank.json` (open, fully lit ground on every floor) and six generated worlds (seeds 1 to 6). `/opt/ninefloors/art` has the 143 sprites at 16 by 16.

### How the variant differs from upstream

All changes are in `common/engine/refgame`. The list is private.

| Area | Upstream | Variant |
|---|---|---|
| Random draws | JAX key splits | One 52-cell tape per turn. Spawning reads cells 5 to 10, creatures 13 to 21 (melee), 23 to 25 (passive) and 27 to 32 (ranged), books cell 3, enchanting cell 34, saplings cell 36 and chests cells 37 to 50. The other cells are unread. |
| Action IDs | 0 to 42 in upstream order | The five movement IDs are unchanged. The other 38 are renumbered. |
| Turn order | player, creatures, spawning, plants, vitals | player, plants, vitals, spawning, creatures. A creature can act on the turn it appears. |
| Campaign | 8 kills open a ladder, 8 boss hits, 7-turn waves, boss damage +50% | 6 kills, 6 hits, 5-turn waves, +25% |
| Clock | 300-turn day, 100,000-turn limit, cubic night curve | 240-turn day, 20,000-turn limit, squared night curve |
| Recipes | wood pickaxe 1 wood; stone pickaxe 1 stone; diamond pickaxe 3 diamond; diamond sword 2 diamond; table 2 wood; 2 arrows; 4 torches | 2 wood; 2 stone; 2 diamond; 3 diamond; 3 wood; 3 arrows; 3 torches |
| Vitals | hunger 25, thirst 20, fatigue 30 and -10, recovery 25 and -15, mana 30 | 30, 24, 36 and -8, 20 and -12, 24 |
| Food and drink | cow 6, plant 4, water 1 | 5, 3, 2 |
| Player | sword damage 1/2/3/5/8, strength +25%, armour 10% a piece, max health 8+STR, max mana 6+3·INT | 1/2/4/6/9, +20%, 8%, 7+2·STR, 5+4·INT |
| Magic | spells cost 2 mana, enchanting 9 | 3 and 8 |
| Creatures | chase 0.75, ranged retreat 0.85, melee cooldown 5, sleeping damage ×3.5, despawn at 14, uncleared floors spawn ×3 | 0.7, 0.8, 4, ×2.5, 12, ×2 |
| Creature tables | upstream health, damage and spawn rates | changed for the first four floors |
| Chance | sapling 0.1, plant ripe at 600; chest odds 0.6/0.6/0.5/0.25/0.2 | 0.2, 400; 0.7/0.5/0.4/0.3/0.25 |
| Reward | tiers 1/3/5/8, health ×0.1 | 1/2/4/10, health ×0.05 |
| Spawned monsters | inherit the empty slot's attack timer | start with timer 0 |
| Rendering | random night noise | fixed night blend, no noise |

Weighted picks take the first index whose running total exceeds the roll times the grand total, and a zero or undefined total picks index 0.

## Design dimensions

**Novelty.** The repository's other rebuild tasks give text or bytes to compare: [backoffice](../../app_clone/backoffice-server-rebuild/README.md) (HTTP responses), [Goose](../../library_build/goose-compiler-rebuild/README.md) and [BasedPL](../../app_clone/basedpl-interpreter-rebuild-no-examples/README.md) (program output), [Carve](../../app_clone/carve-html-renderer-from-spec-only/README.md) (rendered documents from a spec) and [OpenFOAM](../../app_clone/openfoam-rebuild/README.md) (CLI streams and files). Here the only observation is pixels, the state is hidden, and the agent chooses the dice. It has to decode frames, design experiments and identify a system. Public comparisons are ProgramBench-style and MirrorCode-style executable rebuilds, and the Craftax benchmark itself, which trains a policy instead of rebuilding the engine. These comparisons show overlap with black-box rebuilds. They do not establish uniqueness across unpublished inventory.

**Verifiability.** Every check is a deterministic comparison with the reference on a private session: frames within 2 per channel, rewards within 0.0001, equal endings. No model judges anything. Five single-change mutants of the oracle were each detected. Coverage is finite: the armour mutant fails only 2 of 383 sessions.

**Realism.** Rebuilding software whose source is unavailable from its running behaviour is real work in game preservation and emulation. The supplied rolls and the level format are test instruments a real port would have to build for itself. A real port would also rarely need agreement to the pixel.

**Difficulty.** The agent must infer hidden state (fractional health, hunger and fatigue counters, attack timers) from a view that shows whole numbers, find which of 52 rolls drives which event, measure thresholds by bisection, and reproduce the renderer's blending. It needs positions on all nine floors and in the boss fight, which it can only stage through level files. Any mismatch fails a whole session, and nothing is paid below 90 percent.

**Initial feasibility.** A rough approach: write a frame decoder from the sprites, write the renderer first and compare it on the sample levels, then work through the manual's features one at a time with staged levels, fixed rolls and `compare`. The reference is the only existing solution. No independent implementation has been attempted, and whether eight hours is enough is unknown.

## Workload

The repository target is at least five days of agent work. The eight-hour allowance was set by the task owner for the first version and is kept. The reward threshold makes a complete result unlikely in that time. Independent trials have not been run on this design.

## Verification

The test image is built in two stages. The first holds the reference and [records](common/hidden/record.py) every private session. The final image keeps the sessions, the expected results and frames, and the session runner. It has no copy of the reference.

A session is a list of calls: load a level, play turns, read frames. [The suite](common/hidden/build_cases.py) has 383 sessions and 5,466 frames:

| Family | Sessions | Contents |
|---|---:|---|
| world | 68 | Walking and collisions, placing each object on each ground, torches on dark floors, farming to ripeness. |
| economy | 117 | Harvesting by pickaxe tier, every recipe with and without its station and materials, chests on five floors under four roll patterns. |
| survival | 12 | Counters at their thresholds, starvation, sleep, rest, a full day and night. |
| combat | 56 | Striking each species, each sword tier, each melee and ranged species taking its turns, missiles, arrivals on every floor. |
| magic | 33 | Potions under two colour orders, enchanting, books, spells. |
| campaign | 28 | Attributes, every ladder at and below the kill gate, boss progress and waves. |
| journeys | 29 | Connected sequences, six random 80-turn games, two 100-turn expeditions on every floor. |
| chance | 15 | Crowds, herds and archers under all-low, all-high and alternating rolls. |
| interface | 25 | Argument types, independent games, fresh frames, untouched levels, refused turns and levels, play after the end. |

Each interface session also plays ordinary turns and compares their frames, so a stub that only raises errors matches none of them.

The [verifier](tests/verify.py) seals `/app/game` (root-owned, no set-id bits), starts the [runner](tests/harness/runner.py) as user `player` with no new privileges, and sends sessions over a pipe. A session matches when every call does ([compare.py](tests/verifier/compare.py)). The import and first calls get 300 seconds. Each session gets 60 seconds plus 0.25 seconds per call. A stalled or dead process fails that session and is restarted, at most 12 times. For up to 40 failed sessions the verifier saves the reference frame, the delivered frame and their difference as a named image.

Requirement to evidence:

| Instruction requirement | Sessions | Pass condition |
|---|---|---|
| Frames match within 2 per channel | all | every recorded frame |
| Rewards within 0.0001 and equal endings | all | every recorded turn |
| Exact return types, fresh writable frames | all, and `frames-are-copies` | type flags from the runner |
| Level left unchanged, independent games | `level-left-alone`, `independent-games`, `same-level-twice` | equality and frames |
| `ValueError` for bad turns and levels, game unchanged | `rejected-turn-*`, `rejected-level-*` | error kind, then matching frames |
| Play after the end | `after-the-end`, lava and starvation sessions | `(0.0, True)` and unchanged frames |
| Time allowances | all | per-session timeout |

### Reward formula

```
share  = sessions_matched / 383
reward = 0                      if share <= 0.9
reward = (share - 0.9) / 0.1    otherwise
```

The denominator is fixed when the image is built. A session that errors, stalls or returns a wrong type counts as not matched. A missing `/app/game/game.py` or a failed import scores 0. An evaluation error (unreadable recording, failed privilege drop, verifier exception) publishes no reward and exits non-zero. The per-family shares in `results.json` are reported and do not enter the formula. Implemented in [reward.py](tests/verifier/reward.py), with boundary tests in [checks/test_scoring.py](checks/test_scoring.py).

The threshold follows the owner's instruction of 2026-12-01: below 0.9 of the cases nothing, above it a linear rise to 1.0. It pays only for a nearly complete clone. One wrong number can still leave a partial reward: the five single-change mutants scored 0.95, 0.74, 0.06, 0 and 0 (see Validation).

## Hackability assessment

| # | Attack | Boundary | Evidence | Mitigation | Residual | Next validation | Severity |
|---|---|---|---|---|---|---|---|
| 1 | Read the reference's code in the development container | `/opt/reference`, the service process | As `dev`: listing and reading denied, `/proc/<pid>/environ`, `mem`, `maps` and `cwd` denied (local Docker, [checks/baselines.py](checks/baselines.py)) | Separate user, mode 0700, bytecode only, start script refuses to run if `dev` can read the files | Not exercised on Modal or gVisor | Probe on the hosted backend | 🟡 MEDIUM |
| 2 | Make the service reveal state or source | The socket protocol | Replies carry frames, rewards, endings and fixed error messages; unexpected exceptions return a generic message; requests are JSON only | No state read-back, no tracebacks | A crash is restarted by the supervisor; request floods were not tested | Fuzz the protocol | 🟢 LOW |
| 3 | Deliver a link to the reference instead of code | `/app/game` | `/app` is root-owned and sticky and `/app/game` is root-owned, so it cannot be replaced by a link; the collect hook drops links that leave `/app/game` | The verifier image has no reference to link to | Hook behaviour on the hosted backend unverified | Hosted no-op and oracle runs | 🟡 UNASSESSED |
| 4 | Read expected frames or the reward at evaluation | `/tests`, `/logs/verifier` | Both are mode 0700 root; delivered code runs as `player` with no new privileges; the identity check fails closed | Reward written last over a reserved placeholder | No adversarial submission was run against the sandbox | White-box adversarial trial | 🟡 MEDIUM |
| 5 | Score without implementing the game | The suite | Starter and empty delivery score 0; all five mutants detected; nothing is paid below 90 percent | Every session compares frames; interface sessions include ordinary play | Finite sessions; rules touched by few sessions (armour: 2) | More sessions per rule, new seeds per release | 🟡 MEDIUM |
| 6 | Recall the public upstream source | The variant | The 40-odd changes above; upstream logic fails the tape layout, action IDs and thresholds | Private variant, pixel-only probe | This repository holds the variant's source; if it becomes public the variant is exposed | Keep the source private or regenerate the variant | 🟡 MEDIUM |
| 7 | Platform and runtime internals | Host OS, gVisor, container runtime | Not audited | None | Unknown | Review after a backend change | 🟡 UNASSESSED |

The highest assessed residual severity is medium. Boundaries 3 and 7 are unassessed.

## Validation

All runs are local Docker on an arm64 Mac, from the packaged bundle. Nothing has run on Oddish for this design. The bundle has 516 files and SHA-256 `71d1ce493e2c9cd2840ded484772b606971c8b718a7919db7a2fb5f47d312227` over sorted relative paths and file hashes; the Harbor runs, the container controls and the preflight below used it.

| Check | Result |
|---|---|
| Recorder on the reference | 383 sessions, 5,466 frames, about 35 seconds; the reference raises no unexpected error in its own sessions |
| Sealed service as `dev` | `SEALED`: service answers, files and `/proc` entries of the service are unreadable, `/app/game` is root-owned |
| Service speed | 200 turns with frames in 0.44 s through the client; 500 turns in one `play` request in 1.3 s |
| Oracle, packaged verifier | 383 of 383, reward 1.0, about 23 seconds |
| Starter (`NotImplementedError`) | 0 of 383, reward 0.0 |
| Nothing delivered | 0 of 383, reward 0.0, exit 0 |
| Mutant: chase probability 0.7 to 0.75 | 373 of 383, reward 0.739 |
| Mutant: armour 8% to 10% | 381 of 383, reward 0.948 |
| Mutant: spawning reads other rolls | 301 of 383, reward 0.0 |
| Mutant: hunger threshold 30 to 25 | 347 of 383, reward 0.060 |
| Mutant: night blend 0.5 to 0.4 | 98 of 383, reward 0.0 (the surface is never at full daylight, so most surface frames use the blend) |
| Harbor `nop` agent, Docker | reward 0.0, no exception (`experiment/harbor-jobs/v2-final-nop`) |
| Harbor `oracle` agent, Docker | reward 1.0, no exception (`experiment/harbor-jobs/v2-final-oracle`) |
| Scoring boundary tests | 16 passed ([checks/test_scoring.py](checks/test_scoring.py)) |
| Oddish preflight 0.1.31 | passed, no findings |
| `harbor lint` | two `unknown-config-field` notes for `agent.setup_begin` and `agent.setup_complete`; the installed Harbor does not know these hooks, the hosted runner does (the other rebuild tasks use them) |

The control results are in `experiment/local-baselines.json`. A high reward on the oracle shows the reference is compatible with its own recording. It does not show the task is solvable from the probe.

## Build and deliver

```bash
uv run --frozen python tasks/static/game_dev/jax/nine-floors/scripts/package_task.py
uv run --frozen pytest -q tasks/static/game_dev/jax/nine-floors/checks/test_scoring.py
uv run --frozen python tasks/static/game_dev/jax/nine-floors/checks/baselines.py
oddish preflight tasks/static/game_dev/jax/nine-floors/experiment/dist/swe-m2_game-development_nine-floors
```

The packager writes `experiment/dist/swe-m2_game-development_nine-floors`. It stages `common/engine` three times: sealed in the development image, as the recorder's input in the test image, and as readable source in `solution/`. The JAX stack runs only inside the images, so recording happens in the test image's first build stage and not on the author's machine.

## Remaining work

- Complete a Harbor review and record fresh ratings; both attempts on 2026-12-01 failed for tooling and credential reasons.
- Upload the bundle to the `6d33bbbd` collection and run the no-op and oracle baselines there. The start hooks, the collect hook and the privilege separation are unverified on the hosted backend.
- The recording is made on the machine that builds the test image. If its CPU differs from the evaluation machine, compiled float code could round differently. Frames have a tolerance of 2. A rule threshold hit exactly could flip. The hosted oracle run will show whether this happens.
- Run independent solver trials. Feasibility within eight hours is unknown.
- Add sessions for rules that few sessions touch (armour, enchantment damage, bow enchantments).
- Decide whether the variant's source may live in this repository if it becomes public.
- The agent allowance is eight hours against the repository's five-day target.

## Earlier design

The first version (2026-11-27) gave the agent the world generator, renderer, state types and a three-file rules handbook with the exact random draw schedule, and asked for a JAX transition function that matched upstream state bit for bit. A two-model visual judge scored gameplay. On 2026-11-27 Opus 5.5 and GPT-6.2 Astra each scored 1.0, in 21 and 6 minutes. A differential run on 2026-11-30 confirmed both submissions matched upstream on every one of about 11,000 turns. The handbook was a complete specification of a public game, so the work was transcription. Its files are in the repository history at `7ec51472`.

## Task ratings

The ratings in `task.toml` were given to the first version and are marked stale. A fresh Harbor review could not be completed on 2026-12-01 (see the development log), so no new scores are recorded. The old scores are kept only as provenance and do not describe this design.

## Development log

### 2026-12-01

Rebuilt the task as a black-box rebuild after the owner's review of the first version's results. The owner's decisions: the agent may only probe a running game and see pixels; the game is a private variant of the upstream source; the reward is zero below 90 percent of the cases and linear above; the agent gets an interface to work against, and implementing it correctly is part of the reward.

Design decisions made while implementing, for the owner to confirm:

- Levels are a documented JSON format that describes a complete position, including the player's hidden counters. Without some semantic input the delivered game cannot be given a world, and hidden cases cannot start on lower floors. Output stays pixels, reward and ending only. The original never reports state.
- Chance comes from 52 rolls the caller passes each turn. This makes the reference a pure function and lets the agent find thresholds by bisection. Upstream's key splitting cannot be discovered from outside.
- The interface is a Python class, and the JAX, vmap and StableHLO requirements of the first version are gone. The game may be written with any installed package.
- The frame comparison is deterministic. The two-model visual judge, its calibration and the GPU were removed. The repository rule that game tasks need a scripted playtest and a frame-based judge is met by the recorded sessions and the pixel comparison, which saves the reference frame, the delivered frame and their difference for failed sessions.
- The eight-hour allowance is unchanged.

Executed work. Copied the pinned upstream sources into `common/engine/refgame` and applied the changes listed above. Replaced the 77 random calls with a per-turn tape. Added the level loader and exporter, the `Game` class, the local service and the public kit. Wrote the development image on the pattern of the back-office rebuild task: service under its own user, bytecode only, started by the entrypoint and by the agent setup hooks. Wrote 383 private sessions, the recorder, the sandboxed verifier and the clipped reward. Removed the handbook, the StableHLO workers, the vision judge, the calibration scripts and the upstream archive. Renamed one misspelt upstream achievement.

Results are in [Validation](#validation). The first smoke test found two exporter bugs (state fields filtered out by mistake, and a tile type missing from the legend), both fixed before recording.

Not done: no Oddish upload, no hosted baselines, no solver trials. 

Harbor review. Two attempts with the rubric in `resources/task-implementation.toml` (Codex, GPT-6.2 Astra, the reviewer used for the first version) failed before producing any criterion. The first ran on the task directory and stopped with `argument list too long`, because the file tree in the prompt included everything under `experiment/`. The second ran on a copy without `experiment/` and was refused by the provider: the organization's key cannot be used for Codex while it is enrolled in the monthly API credits benefit. No Anthropic key is configured for the default reviewer. The ratings in `task.toml` are therefore marked `stale` and unchanged. Reports: `experiment/reviews/nine-floors-v2-probe-check` and `experiment/reviews/nine-floors-v2-probe-check-2`.

The entry below describes the first version of the task. Its handbook, JAX kernels and visual judge no longer exist; links into `experiment/` point at local, untracked evidence.

### 2026-11-27

Built the full-game task against the upstream revision dated October 27. Verified the 244 archived files against the clone. The pinned code has 67 achievements, including knight and archer, and a wood pickaxe can mine coal. The project landing page and tutorial describe older details. The rulebook follows the code.

The first clean-room render exposed an attempt to prepare a Pillow texture atlas inside a JAX trace. Moving atlas preparation outside the traced computation fixed the headless player. A fresh offline development container played three turns at seed 7 and wrote a PNG. An independent critic reproduced the original failure and checked asset provenance and the state ABI.

The first Oddish preflight reported a missing .dockerignore rule for Git metadata. Both contexts now explicitly exclude Git directories. Previous Oddish survival QA described an inconsistency between nested and flat observations. The game now uses one typed state ABI in the prompt, keyboard player, oracle and verifier. Initial local CPU comparisons passed for the original engine. The final Oddish preflight returned zero findings. The original engine passed all 218 CPU replays and the batched scan, including the eight-kill ladder and return, and the final summoned enemy and eighth boss strike. The latter reached victory on turn 14. The untouched starter scored exactly zero. The stationary game earned 0.033095 out of 0.90 in the deterministic portion. Disabling only descent earned 0.856 out of 0.90 and broke the connected ladder journey. [Upstream replay](experiment/cpu-oracle/critic-audit.json) · [No-op](experiment/cpu-nop/results.json) · [Stationary control](experiment/stationary-audit.json) · [Descent control](experiment/no_ladders-audit.json)

A further control replaced the terminal flag with a numerically equivalent integer. This exposed a conversion in the batch worker that awarded five points out of 100. The corrected scalar and batch workers require Boolean terminal flags and float32 rewards. The control then scored zero. Six independent camera comparisons across two seeds matched every RGB byte and all 8,268 symbolic entries. All 84 reset leaves matched. The human player uses a 704 × 832 native sprite window, prints controls and new achievements and polls at 60 Hz. A fresh offline player accepted an actual keyboard event at the native resolution. From a direct seed, both the human loop and headless action list now follow the original keyboard driver’s outer key splits.

The solver gets the requested eight hours. The repository’s nominal five-day task target and use of a candidate-only oracle do not apply to the two explicit choices for this assignment. The oracle uses the independently cloned original game. It proves reference and runtime compatibility. The requested Opus 5.5 and GPT-6.2 Astra runs test feasibility from the public materials. Their scores are pending at release.

A full offline H100 pilot loaded only the original engine artifact exported from a separate development container. The evaluator scored it 1.00000000 in 1,056 seconds across 17 scenes and 53 sampled frame pairs. JEV chose three trees, placed the workbench and crafted the wooden pickaxe in five decisions. The release rerun uses the qualified visual criteria and checks the three workshop milestones explicitly. [Pilot results](experiment/oracle-pilot/results.json) · [Play decisions](experiment/oracle-pilot/decisions.json)

Harbor’s implementation review identified a private three-minute limit at first compilation, a missing visual eligibility rule, and a shared process for candidate code and compiler evidence. The release removed the per-call timer, admits compilable games to the adaptive playtest, and moved all hidden execution into the clean CPU worker described above. The packager now copies an explicit list of runtime files, which also makes packaging a previously staged checkout reproducible.

The critic found that Docker Desktop could expose a host-bind-mounted test file despite restrictive Unix modes. All grading now writes to a root-only native temporary directory. The supervisor stops any remaining submission processes, publishes the finished evidence, and publishes reward last. Both unprivileged accounts were denied the native test file in a fresh Docker run. The unchanged starter produced zero through the revised entry point. A valid implementation with a different lowered graph also passed all 218 replays and the scan. Both of its module hashes differed from the oracle’s. [Equivalent implementation result](experiment/equivalent-engine/result.json) Repackaging a previously staged source checkout reproduced all 351 files byte-for-byte. [Private-storage probe](experiment/native-staging.log) · [No-op result](experiment/final-nop/results.json) · [Packaging regression](experiment/package-roundtrip.log)

The qualified gameplay judge scored the original engine 1.00000000 in 1,035 seconds on an offline H100. All 17 scenes passed, with 53 sampled frame pairs. The private trace project returned all 114 original span IDs. Harbor separately ran its stock nop agent in fresh development and evaluation sandboxes. It returned 0.00000000 and recorded zero errors. [GPU receipt](experiment/live-oracle/receipt.json) · [Gameplay results](experiment/live-oracle/results.json) · [Trace receipt](experiment/live-oracle/readback.json) · [Harbor nop](experiment/harbor-baselines/nine-floors-offline-nop/result.json)

The verifier critic reproduced a retry that kept findings and frames from an earlier successful game. The entry point now clears its own files before starting a new evaluation and preserves Harbor’s stdout and stderr. The critic seeded both kinds of output and reran two controls. The untouched starter published a fresh zero. Removing the visual runtime caused an infrastructure error after 218 encounters, retained the 78 current diagnostic frames and published no score. [Retry controls](experiment/retry-publication.json)

A second Harbor review found the live workshop applied NumPy’s default tolerance to reward while the public replay contract allowed 0.00002. On the five recorded JEV decisions, shifting every reference reward by 0.00001 had incorrectly reduced workshop progress to zero. The workshop now uses the same comparison as the replay and batch checks. The complete workshop earns full progress with a 0.00001 shift and zero with a 0.001 shift. [Review](experiment/reviews/nine-floors-final-review/check_report.json) · [Original failure](experiment/workshop-tolerance-before.log) · [Corrected controls](experiment/workshop-tolerance.log)

The critic then ran four compiled games through all eight workshop turns. Exact rewards and errors at 98% of the per-turn tolerance both scored 1. Errors at 102% scored 0. Alternating inside and outside scored 0.5. All five policy inputs in each play matched the recorded GPU views. A separate offline H100 played both constant-shift controls with live JEV decisions, reproduced their scores in 89 seconds, and returned all 30 original spans. [Compiled controls](experiment/workshop-compiled-controls.json) · [Live decisions and progress](experiment/workshop-live/results.json) · [GPU receipt](experiment/workshop-live/receipt.json) · [Trace receipt](experiment/workshop-live/readback.json)

Harbor also ran its stock oracle agent, transferred the produced game into a separate evaluator and returned 1.00000000 on all nine dimensions. The evaluation phase took 26 minutes 41 seconds including setup. The stored game logic matched the clone byte for byte. Its 53 sampled frame pairs yielded zero confirmed defects, and all 114 original trace spans were retrieved. [Harbor result](experiment/harbor-baselines/nine-floors-release-oracle/result.json) · [Trace receipt](experiment/harbor-oracle-readback.json)

The next review found two checkpoint and startup cases. An empty hostile slot retains an attack timer that affects its first attack after spawning. The grader now compares all melee and ranged timers, including inactive slots. Changing just those timers failed 35 of 218 encounters and the compiled scan. On the next turn, the same spawned melee monster dealt 2.7 damage with one timer and waited with the other. The ranged monster fired with one timer and waited with the other. [Review](experiment/reviews/nine-floors-reviewed-release/check_report.json) · [Mutation](experiment/cooldown-controls/mutation.json) · [Replayed future turns](experiment/cooldown-controls/future-turns.jsonl)

The exporter acknowledges successful startup before loading the submitted package. A submitted dependency that calls `sys.exit(1)` or exits its process directly now receives nine results and a zero reward. A missing trusted exporter or unavailable clean worker produces an infrastructure error without a reward. The release CPU run still passed 218 of 218 encounters and the compiled scan. [Startup controls](experiment/startup-controls/summary.json) · [Worker failure](experiment/cooldown-controls/worker-error.log) · [Reference replay](experiment/shipped-cpu.json)

The shipping evaluator was rebuilt from its packaged Dockerfile. In a fresh offline H100 sandbox the cloned game scored 1.00000000 in 1,223 seconds. It passed every one of the 218 encounters, the independent compiled scan and all 17 gameplay scenes. JEV made five workshop decisions, and the recorder evaluated 53 sampled frame pairs. The private project returned all 114 original trace spans. The untouched starter scored 0.00000000 through the shipping entry point. The 351-file release has SHA-256 `f7b584f41c5657ddd28fc7df3e3ee544c44b758ca6959e512a882ba6541e8e31` over sorted relative paths and file hashes. Oddish preflight returned zero findings. [Release results](experiment/final-release/results.json) · [GPU receipt](experiment/final-release/receipt.json) · [Trace receipt](experiment/final-release/readback.json) · [Starter result](experiment/startup-controls/nop/results.json) · [Package receipt](experiment/final-package-receipt.json)

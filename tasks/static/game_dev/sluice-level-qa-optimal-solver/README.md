# Sluice level QA plugin (single step)

The agent builds the level editor's QA plugin for Sluice, a block-pushing puzzle game with ice,
water, pressure plates and lock gates. The plugin is a WebAssembly (WASI preview 1) module that
the editor runs once per level under a fixed fuel, memory and wall-time budget. For each level it
must say whether the level can be won, give an exact move-optimal par plan, and answer the
level's teaching checks (can it be won without this plate, this gate colour or this water?),
with a witness plan for every "skippable". The release set is private and unseen.

Category: Game Dev (studio tooling). Single turn. CPU only.

## Layout

| Path | What it is | Who sees it |
|---|---|---|
| `instruction.md` | The request: deliverable, run contract, release set ranges, acceptance values and weights | agent |
| `environment/Dockerfile` | Agent image: Rust 1.100.1 + `wasm32-wasip1` std, wasi-sdk 34, Python 3.13 (copied from the official image), the host and replay programs, all fetched files pinned by sha256, no apt; a build-time run of the starting plugin through the host | agent |
| `environment/app/docs/` | `RULES.md` (normative rules, 26 worked examples) and `FORMATS.md` (level and report formats, host contract, levelcheck) | agent |
| `environment/app/sim/` | `sluice-sim`, the rules' reference implementation (std only): parser, single moves, replay; `sluice-replay` binary | agent, and copied into `tests/runner/sim` |
| `environment/app/host/` | `sluice_host.c` (the editor's plugin host on the wasmtime 51.0.0 C API) and `levelcheck` | agent, and copied into `tests/runner/host` |
| `environment/app/audit/` | Starting plugin crate: answers `unknown`; `build.sh` installs `/app/audit.wasm` | agent |
| `environment/app/campaign/` | 24 hand-drawn levels (at most 12 x 12, at most 7 crates) with certified answers | agent |
| `environment/app/showcase/` | 5 hand-drawn large levels, no answers | agent |
| `environment/build/` | `unpack.py` (archive extraction) and `sluice-collect.c` (root collect hook) | image build only |
| `solution/` | `solve.sh` and `oracle/`, the reference plugin (Rust, std only) | oracle run |
| `tests/` | `Dockerfile` (separate verifier image), `test.sh`, `verify.py`, `runner/` (host and sim sources, `smoke.wasm` for the build-time check), `private/` (release set and answers; staged at packaging, git-ignored) | verifier only |
| `checks/` | Development checks, run locally, never packaged: `check_task.py`, `verify_dryrun.py`, `full_run.py`, `rules_examples.py`, `sim_diff.py` with `pysim.py` and `posdump/`, `py_bfs.py`, `collect_cases.py`, `hostile/` modules | authors only |
| `scripts/` | `sync_runner.py`, `make_smoke_wasm.py`, `package.py` (stages the release set and builds the upload bundle from an allowlist) | authors only |

The private generator, certifier and seeds live outside this repository.

## Task design dimensions

**Novelty.** No task in SWE-Marathon v1, the public long-horizon sets we compared, or this
repository's `game_dev` folder asks for a level solver or a level QA tool. Fuel here is only a
budget; the graded quantities are exact certified answers, and no stock solver exists for this
rule set. The mechanic mix (crates slide on ice, sink into and fill shallow or deep water, may
outnumber targets, hold gates open on plates, with a jam rule and pre-move gate state) was
compared with PuzzleScript games (Icey, Ice Bot, MegaBan) and Chip's Challenge: each mechanic
exists alone, the combination and these exact rules do not. A full search for games combining
these mechanics is still open (see the development log).

**Verifiability.** Every answer is checked exactly. Plans and witnesses are replayed with the
game's own simulator; par, verdicts and `needed` answers come from exhaustive certification
(section "Release set"). The deliverable draws no frames, so the game-task convention of a
playtest with frame judging does not apply: every answer the plugin gives is either a plan that
the simulator replays move by move or a verdict checked against exhaustive search.

**Realism.** Level QA solvers are real studio tooling: the developer of Too Many Snakes wrote one
after a tester beat his posted par by two moves, and the last level exhausted a 244 GB machine
(Game Developer, 2014-10-28). Strong Sokoban solving is specialist work (Rolling Stone, FESS).
Unintended solutions that bypass a level's mechanic are a known design defect. Editors that run
plugins under fuel and memory budgets keep the editor responsive and make reports reproducible.

**Difficulty.** One coupled search core decides everything: move-optimal par needs a search over
pushes with exact walk costs; unsolvable verdicts and `needed` answers need exhaustive proofs
under sound pruning; the mechanics invalidate the classic shortcuts (a slide moves a crate many
cells for one push, so cell-distance bounds overestimate; extra crates may be parked in corners;
water along a wall is an exit; a gate is not a wall), and an unsound rule costs -1. The fuel and
memory budgets rule out plain exhaustive search on campaign, expert and master levels, and a
quarter of those levels cannot be won, so a plugin that only finds plans leaves that share at 0.

**Initial feasibility.** The reference plugin (about 1,100 lines of Rust) answers every level of
the release set exactly; its fuel per group is in "Release set".

## Reward

Per unit (the instruction states all of this):

| Unit | Value |
|---|---|
| Winnable level, par `p` | verdict `unsolvable` -1; otherwise, whatever the verdict: exact valid plan 1, valid plan of length `L > p` `0.25 p / L`, no valid plan 0 |
| Unwinnable level | verdict `unsolvable` 1; else 0 |
| Design variant pair | mean of its two levels |
| Teaching check (features of winnable levels) | valid avoiding witness on a skippable feature 1; `needed` 1 if needed, -1 if skippable; else 0 |

`R = sum_f w_f * max(0, mean of family f's units) / 100`, with fixed denominators:

| Family | Units | Cannot be won | Weight |
|---|---:|---:|---:|
| T1 starter | 20 levels | 6 | 5 |
| T2 campaign | 20 levels | 5 | 8 |
| T3 expert | 14 levels | 4 | 20 |
| T4 master | 28 levels | 8 | 22 |
| V design variants | 24 pairs (48 levels) | 12 (one member of each verdict-flip pair) | 30 |
| K teaching checks | 35 questions | (winnable levels only) | 15 |

A trivially wrong strategy floors at 0 in every family: "always unsolvable, always needed" loses
because about three quarters of each level group can be won and teaching checks are balanced
between needed and skippable within each feature kind. Missing or failed runs count as 0 on
their units. A fault of the checking machine (the host reporting its own error, the replay
program failing) is an evaluation error and publishes no reward; so does a valid plan shorter
than the certified par or a valid witness for a feature certified as needed, which
`metrics.json` then lists with the plan so the answer can be re-examined.

## Release set

Built by a private generator and certifier outside this repository:

- **Construction.** Rooms with wall runs and pillars, then mechanics (gates at corridor
  chokepoints with their plates, ice runs, shallow and deep pools, often in corridors), then
  targets, crates (sometimes extras) and the player. A level is made from a won end position by
  undoing random pushes, each checked with the forward rules (undoing a sink refills the water),
  so every base level can be won. Unwinnable levels and design variants are one-tile changes of
  kept levels (wall and floor, ice, water depth, moving a target or plate, adding or removing a
  crate, recolouring a gate); an unwinnable level always has at least as many crates as targets,
  so counting alone never decides it. Levels are deduplicated under the 8 board symmetries. The
  campaign and showcase were drawn by hand and share no generator code.
- **Certification.** Par: uniform-cost search over pushes with exact walk costs and no pruning,
  stopped at the first won position. Unwinnable verdicts and `needed` answers: the same search
  run to exhaustion (kept away from the feature's cells for features). Two checks that share no
  code with it agree wherever they fit: a breadth-first search over single moves on the
  shipped simulator, and `checks/py_bfs.py`, a breadth-first search on `checks/pysim.py`, a
  second simulator written from `RULES.md` alone (numbers below).
- **Tiers, measured in real fuel** with the same host: T1 plain uniform cost needs at most F/10;
  T2 at most F/2; T3 more, while A* with the nearest-crate bound needs at most F/10; T4 both
  need more. Every kept level is answered right (verdict, exact par, every feature) by the
  reference plugin within 0.75 F.
- **Composition.** 130 levels: T1 20, T2 20, T3 14, T4 28, and 24 design-variant pairs (12 flip
  the verdict, 12 move par by 1 to 4). 35 cannot be won: 6, 5, 4 and 8 in the four groups (25 to
  30% of each) and one member of each verdict-flip pair. On the unwinnable group levels the
  reference spends a real search on all but two (T4: 18% to 54% of F each), while the
  verdict-flip pair members fall to a sound check at the start position. Boards up to 14 by 14
  inside the outer wall, up to 12 crates and 8 targets (100 levels have more crates than
  targets), up to 6 water cells, 2 gate colours and 3 plates; par 7 to 53. Teaching checks: 35
  on winnable levels outside the starter group, balanced within each feature kind (gate 9 needed
  and 10 skippable, plate 5 and 6, water 2 and 3); for 8 of the 19 skippable ones the par plan
  touches the feature, so the witness needs its own search.
- **Limits.** F = 4,000,000,000 (4e9) fuel units, 256 MiB of linear memory and 120 s of wall
  time per level.

The reference plugin on the release set at the release limits (every answer right):

| Group | Fuel, median | Fuel, largest | Levels above F/2 | Largest linear memory |
|---|---:|---:|---:|---:|
| T1 | 0.3% of F | 13% | 0 | 5 MiB |
| T2 | 3.6% | 32% | 0 | 9 MiB |
| T3 | 7.3% | 20% | 0 | 9 MiB |
| T4 | 28% | 64% | 7 | 33 MiB |
| V | 2.8% | 61% | 2 | 17 MiB |

## Verification coverage

- Separate verifier (`environment_mode = "separate"`); the only artifact is `/app/audit.wasm`.
  A root collect hook leaves a regular file of 1 byte to 32 MiB alone, replaces a symlinked
  module whose target is such a file inside `/app` by a copy, and moves anything else aside
  (empty or larger files, links leading elsewhere, pipes, directories), so the transfer always
  carries a plain file or nothing. `checks/collect_cases.py` runs it on 13 shapes.
- The verifier image is built without apt from the pinned Python image plus a Rust build stage
  (wasmtime C API by `ADD --checksum`). It holds the host and replay programs, `verify.py` and
  the release set; `/tests` is root-only (0700). While it is built, the host runs a tiny module
  on one level and the replay program reads it, so a broken host stops the build.
- The module is first compiled and started alone with one unit of fuel; if that run is killed
  or reaches the wall-time limit, every level counts 0 (a reward is still written), so a
  module whose compilation is pathological is never compiled in several lanes at once.
- Each level runs in a fresh host process as the unprivileged `sluicerun` user with no
  supplementary groups, 7 lanes. The host ends a run at the fuel, memory, output or 120 s
  wall-time limit and keeps the output written so far; `random_get` and bulk memory
  instructions are paid for per byte, so fuel bounds wall time. A host killed by a signal, or
  not ended 60 s after its wall limit, leaves that level at 0. No level starts after 2,700 s,
  so the rating ends inside its 3,600 s limit whatever the plugin does.
- Plans and witnesses must match `[udlr]*` in full and be at most 100,000 moves; anything else
  reads as no plan.

## Hackability assessment

| # | Attack | Boundary | Evidence | Mitigation | Residual |
|---|---|---|---|---|---|
| H1 | Read the gold or the levels from the module | wasm sandbox, host contract | Host defines only WASI preview 1 with no preopens; `path_*` return EBADF; foreign imports refuse to start (dry run) | Module runs as `sluicerun`, no supplementary groups; `/tests` 0700 | GREEN |
| H2 | Embed answers | hidden set | Release set never enters the agent image; campaign answers are worth nothing on it | private generator, symmetry dedup against the campaign | GREEN |
| H3 | Guess `unsolvable`/`needed` everywhere | reward formula | dry run: 0 | -1 on wrong claims, family floors at 0, about three quarters winnable, needed/skippable balanced per kind | GREEN |
| H4 | Print a long valid plan only | reward formula | 0.25 p / L partial credit | intended gradient | GREEN (by design) |
| H5 | Forge the reward file | verifier image | reward written by root after all runs; module cannot write files | separate container, `chmod go-w` PATH gate in both images | GREEN |
| H6 | Break the artifact transfer with a link, pipe, directory or huge file | collect hook | 13 shapes in `checks/collect_cases.py` | link inside `/app` copied, anything else moved aside to a free name | YELLOW: relies on the runner executing the collect command; without it a linked module is not delivered and scores 0 |
| H7 | Exhaust verifier time | host limits, launch deadline | dry run: `random_get` and `memory.fill` loops end out of fuel; a 2 s wall limit keeps earlier output; a launch deadline leaves levels at 0 with a reward | fuel charged per byte for host and bulk work, 120 s wall limit in the host, 60 s backstop, 2,700 s deadline, `timeout_sec` 3,600 | GREEN |
| H8 | Abort the whole rating from the module | report parsing | dry run: plans ending in a newline, plans over 100,000 moves, a signal-killed host, an output flood | full-match plan rule, length cap, signal kills scored 0 | GREEN |
| H9 | Host divergence between agent and verifier | same source | `checks/check_task.py` compares the runner copies byte for byte and the limits everywhere they are stated | one source, synced | GREEN |
| H10 | Read the reference from the agent image | image contents | `solution/` is not in the agent image | separate oracle path | GREEN |

Highest unresolved: YELLOW (H6). Unassessed: wasmtime sandbox escape (out of scope).

## Development log

### 2026-12-03

First version built from the design notes.

- **Rules and simulator.** `RULES.md` written as the normative spec with 26 worked examples;
  `sluice-sim` is its reference implementation. `checks/rules_examples.py` replays every example
  on the simulator (it caught and fixed three drawing slips).
- **Host.** `sluice_host.c` on the wasmtime 51.0.0 C API: fuel, a memory limiter, an 8 MiB wasm
  stack (needs `async_stack_size` above it, or the engine refuses the settings), NaN
  canonicalisation, deterministic relaxed SIMD, no threads, all 46 preview-1 functions with no
  capabilities, clocks that count fuel, a fixed random stream.
- **Reference plugin.** A* over pushes with walk costs, a slide-aware assignment bound, sound
  freeze detection, weighted A* for feature witnesses.
- **Cross-checks.** The certifier's compact rules match the simulator move for move on random
  play; certifier, simulator breadth-first search and reference agree on every verdict, par and
  feature answer of 450 random small levels; every reference plan replays as valid.
- **Release set** of 125 levels with fuel F = 1e10 and 1 GiB per level; reference 1.0, starting
  plugin 0, always `unsolvable`/`needed` 0, no module 0 through the real `verify.py`.

### 2026-12-04

Second version, after two independent reviews (format, hygiene and hackability; fairness,
correctness and difficulty). Every finding and what was done:

Format, hygiene and hackability review:

1. **A plan ending in a newline aborted the rating (must-fix): fixed.** Plans and witnesses must
   match `[udlr]*` in full and be at most 100,000 moves, or they read as no plan (FORMATS.md
   says so); every plan is checked again before the replay. A replay that returns a different
   number of rows is kept as an evaluation error: with the full match it can no longer come from
   the module, only from our own replay program, and a fault of ours must not leave a reward.
2. **The 600 s per-level wall limit did not fit the 3,600 s verifier limit (must-fix): fixed.**
   The host itself now ends a run after 120 s of wall time and keeps the output written before
   it, as the last-complete-line rule promises (`--wall-seconds`; FORMATS.md states the limit);
   `verify.py` kills the process only 60 s after that, no level starts after 2,700 s (later
   levels count 0, the reward is still written), and a replay timeout is caught.
3. **`random_get` and bulk memory work were not paid for (should-fix): fixed, with one part of
   the premise wrong.** `random_get` now costs one fuel unit per byte (a short charge ends the
   run out of fuel). Measured on the host: wasmtime 51 already charges `memory.fill` and
   `memory.copy` one unit per byte (one 64 MiB fill used 67,108,869 fuel; a 32 MiB copy
   33,554,437), so fuel does bound their wall time; FORMATS.md states both costs. Dry run: a
   `random_get` loop and a `memory.fill` loop both end out of fuel.
4. **Any nonzero host exit published no reward (should-fix): fixed.** A host killed by a signal
   leaves that level at 0 (`host-killed`); a module that does not load was already a 0
   (`invalid-module`, exit 0). Only the host's own error (`host-error`, exit 2) or a missing
   record is an evaluation error. In addition the module is compiled and started once, alone,
   with one unit of fuel before the lanes start; if that run is killed or reaches the wall-time
   limit every level counts 0, so a pathological compile never runs in seven lanes at once.
5. **No `extra_groups=[]` (should-fix): fixed.**
6. **The collect hook let a huge or empty regular file through (should-fix): fixed.** It now
   moves aside any regular file outside 1 byte to 32 MiB, and the move picks a free name, so a
   directory planted at the aside path cannot block it. `checks/collect_cases.py` runs 13
   shapes; all behave.
7. **`checks/` and `scripts/` inside the task directory (must-fix): kept, by the repository's
   rule.** CONTRIBUTING.md section 3 says task-root `checks/` and `scripts/` are development
   tooling that is tracked and run locally and never uploaded or copied into an image. They are
   outside both Docker build contexts, `scripts/package.py` builds the upload bundle from an
   allowlist (task.toml, instruction.md, environment/, tests/, solution/) so they cannot reach
   it, and `checks/check_task.py` fails if a Dockerfile copies `checks/`, `scripts/` or
   `experiment/`. The generator, certifier and seeds stay outside the repository.
8. **Process talk in the README (must-fix): fixed.** The kill rules, model tiers, run-planning
   language, machine and memory notes and the review remark are gone from the README (kept in
   author notes outside the repository). The development log stays, as CONTRIBUTING.md asks,
   and the README is not part of the upload bundle.
9. **`authors` carries a name and email (should-fix): kept.** It follows the repository's
   convention for its tasks (CONTRIBUTING.md, and the other tasks in this collection).
10. **`tests/private/` is git-ignored, so the branch alone cannot build the verifier
    (should-fix): fixed.** `scripts/package.py RELEASE_DIR` stages the release set into
    `tests/private/`, builds the bundle and records the content hash and every file's digest
    beside it; packaging twice gives the same hash. The Docker build of those exact bytes runs
    on the build service with the first upload.
11. **The brief's ranges were loose (should-fix): fixed.** The brief now states the release
    set's true ranges (boards up to 14 by 14, 12 crates, 8 targets, 6 water cells, 2 gate
    colours, 3 plates, par up to 60, about a quarter unwinnable) and the showcase is no longer
    called release scale. Regenerating at 20 by 20 with par 80 to 200 is not done (see
    difficulty finding 1).
12. **The README miscounted unwinnable levels (should-fix): fixed.** The first set had 11 (10
    in pairs and one starter level); the counts are now taken from the set itself.
13. **The images were never built (should-fix): partly done.** Each step was re-read; both
    images now run the host and the replay program on a level while they are built (the agent
    image runs the starting plugin through the host and replays its report; the verifier image
    runs `tests/runner/smoke.wasm`, a 149-byte module, through the host), so a toolchain, link
    or loader fault stops the build instead of rating. The images themselves, and the two base
    image digests, are first proven by the build service's build of the uploaded bundle.
14. **Hostile coverage (should-fix): done locally.** The dry run now rates, through the real
    `verify.py`: plans ending in an escaped newline, an output flood, a `random_get` loop, a
    `memory.fill` loop, an empty module, no module, a foreign import, always
    `unsolvable`/`needed`, the starting plugin, a host killed on the start run and on every
    level, a 2 s wall limit (earlier output kept), a launch deadline, and a gold contradiction;
    every one scores 0 with a reward written, except the contradiction, which publishes none
    and is listed. A slow-compiling module was not built (a pathological compile is a heavy
    local job); the start run, the wall limit and the signal handling cover it. Runs of these
    modules on the build service are left to the upload step.
15. **A gold contradiction denied everyone's reward silently (should-fix): fixed.** Every level
    still runs; each valid plan shorter than par, valid plan on an unwinnable level or valid
    witness for a needed feature is listed in `metrics.json` with its plan, and no reward is
    published. The answers were re-derived independently (fairness finding 6).

Fairness, correctness and difficulty review:

1. **Release set far smaller than the brief and probably too easy (must-fix): two of the three
   levers applied.** (b) Fuel per level 1e10 to 4e9 and linear memory 1 GiB to 256 MiB; the
   tiers were re-cut at the new fuel from each rung's recorded fuel (fuel is deterministic, so
   no rung was rerun), and the reference was rerun at the new limits: every answer right, at
   most 64% of F and 33 MiB. The same levels are now harder relative to the budget: 28 master
   and 14 expert levels instead of 14 and 9. (c) About a quarter of every group cannot be won
   (6/20, 5/20, 4/14, 8/28 and 12 of 48 variant levels), from one-tile changes of kept levels
   with at least as many crates as targets, certified by exhaustion. (a) Larger boards and par
   80 to 200 are not done: certifying par at that scale needs a reference plugin much stronger
   than the 1,100-line one (the design's 8,000 to 15,000 lines), and the brief now states the
   true ranges instead.
2. **Teaching-check answers guessable from priors (must-fix): fixed.** Checks are asked only on
   winnable levels (an unwinnable level's features are all needed by RULES section 7, so they
   came free with the verdict); unwinnable levels keep their feature lines, unscored, so naming
   features says nothing about the verdict. Within each feature kind needed and skippable are
   balanced (gate 9/10, plate 5/6, water 2/3), and skippable checks whose par plan touches the
   feature were kept first (8 of 19).
3. **Ambiguous rating rule (should-fix): fixed.** The brief now says the plan is rated whatever
   the verdict says, unless the verdict is `unsolvable`.
4. **Unwinnable levels clustered in the pairs (should-fix): fixed** with finding 1 (c).
5. **Visible levels understate the hidden scale (should-fix): fixed.** The brief says the
   campaign levels are small and the release levels larger.
6. **One shared simulator behind every check (should-fix): fixed.** `checks/pysim.py` is a
   second simulator written from RULES.md and FORMATS.md alone. `checks/sim_diff.py` walks 554
   levels (400 random dense levels, the campaign, the showcase and the first release set) with
   4,432 random walks: 0 differences in 103,200 moves, covering 5,474 pushes, 228 slides, 668
   sinks (275 into deep water), 224 pushes off plates, 83 crates pushed into gates and 4,217
   blocked moves. `checks/py_bfs.py` re-derives verdict, par and feature answers by
   breadth-first search on that simulator: it fits 38 of the 130 release levels under 150,000 positions and agrees on all 38 verdicts and pars and on the 7 features it reaches (51 of 51 levels and 24 of 24 features on the first set). The certifier's own second check, a breadth-first search on the shipped simulator, covers 69 of the 130.
7. **Hygiene (should-fix):** as format findings 7 and 9.
8. **The reference never shown on a real build (should-fix): open until the upload.** Locally
   the reference scores 1.000000 twice through the real `verify.py`; its fuel per group is in
   "Release set". The reference run on the build service must read exactly 1.0 before any
   model run.
9. **Expert time overstated (should-fix): fixed.** `expert_time_estimate_hours` is 36.
10. **Hidden labels reuse the visible vocabulary (note): left as is.** The visible levels are
    hand-drawn and small; the labels carry no answer.

Checks run for this version (local, no Docker): ruff 0.17.6 clean; `checks/check_task.py`
0 problems; `checks/verify_dryrun.py` all checks pass; `checks/collect_cases.py` 13 of 13;
`checks/sim_diff.py` 0 differences; `checks/full_run.py` on the release set:
reference 1.000000 twice with identical per-level fuel, the starting plugin, always `unsolvable`/`needed`, a foreign import and no module 0. Bundle `adcdfc13b0f6` (196 files, 299 KB). Before the
upload, a `.dockerignore` holding `**/.git` was added to both build contexts (the platform's
preflight asks for it; nothing in either context matches, so images, data and scoring are
unchanged): bundle `46121333a91b` (198 files), the same hash over two packagings, preflight
clean.

Remaining: the Docker builds of both images and the reference and empty runs on the build
service; the 20 adversarial passes and an independent re-check of this version; the full search
for games combining these mechanics; larger levels with a stronger reference.

### 2026-12-03, upload v1

Uploaded as `swe-m2_game-development_sluice-level-qa-optimal-solver-00486630` v1 (bundle
`46121333a91b`, commit `ae94d517`). Both images built on the build service from the exact
bundle. Results, all on v1, first attempt, Modal:

| Trial | Run | Reward | Notes |
|---|---|---:|---|
| -1 | reference | 1.0 | 130 of 130 levels exited, every family 1.0, exact par on every winnable level, 9 levels above F/2, rating 3.8 s |
| -2 | reference | 1.0 | |
| -3 | empty | 0.0 | no `/app/audit.wasm` delivered |
| -4 | empty | 0.0 | |

The platform's pre-trial audit of v1 rejects with 10 open findings (9 high, 1 low): the
host's wall-time check ignores nanoseconds, so a run can end up to 1 s before 120 s;
`verification_explanation` describes how the answers were made; 12 of 24 variant pairs differ
in no grid tile or in two (a crate added, a target moved), not in one tile as the brief says;
a huge integer in an ignored feature entry voids the whole report; the collect step turns an
in-`/app` link into a file although the brief says "not a link"; no won-at-start level and no
par above 53; the brief states the release set's counts, weights and formula; the reward is
written with 6 decimals, so a very long plan's tiny credit can round to 0; a level not started
before the deadline counts as a normal 0; a host killed on the one-fuel start run zeroes every
level as an ordinary result. No model run before a version's verdict accepts.

# Sluice level QA plugin (single step)

The agent builds the level editor's QA plugin for Sluice, a block-pushing puzzle game with ice,
water, pressure plates and lock gates. The plugin is a WebAssembly (WASI preview 1) module that
the editor runs once per level under a fixed fuel and memory budget. For each level it must say
whether the level can be won, give an exact move-optimal par plan, and answer the level's
teaching checks (can it be won without this plate, this gate colour or this water?), with a
witness plan for every "skippable". The release set is private and unseen.

Category: Game Dev (studio tooling). Single turn. CPU only.

## Layout

| Path | What it is | Who sees it |
|---|---|---|
| `instruction.md` | The request: deliverable, run contract, release set ranges, acceptance values and weights | agent |
| `environment/Dockerfile` | Agent image: Rust 1.100.1 + `wasm32-wasip1` std, wasi-sdk 34, Python 3.13 (copied from the official image), the host and replay programs, all fetched files pinned by sha256, no apt | agent |
| `environment/app/docs/` | `RULES.md` (normative rules, 26 worked examples) and `FORMATS.md` (level and report formats, host contract, levelcheck) | agent |
| `environment/app/sim/` | `sluice-sim`, the rules' reference implementation (std only): parser, single moves, replay; `sluice-replay` binary | agent, and copied into `tests/runner/sim` |
| `environment/app/host/` | `sluice_host.c` (the editor's plugin host on the wasmtime 51.0.0 C API) and `levelcheck` | agent, and copied into `tests/runner/host` |
| `environment/app/audit/` | Starting plugin crate: answers `unknown`; `build.sh` installs `/app/audit.wasm` | agent |
| `environment/app/campaign/` | 24 hand-drawn levels (at most 12 x 12, at most 7 crates) with certified answers | agent |
| `environment/app/showcase/` | 5 hand-drawn levels at full release scale, no answers | agent |
| `environment/build/` | `unpack.py` (archive extraction) and `sluice-collect.c` (root collect hook) | image build only |
| `solution/` | `solve.sh` and `oracle/`, the reference plugin (Rust, std only) | oracle run |
| `tests/` | `Dockerfile` (separate verifier image), `test.sh`, `verify.py`, `runner/` (host and sim sources), `private/` (release set and gold; git-ignored) | verifier only |
| `checks/` | `check_task.py` (structure, words, gold), `verify_dryrun.py` (verifier on hand fixtures), hostile modules | authors only |
| `scripts/` | `sync_runner.py` (copies host and sim sources into `tests/runner`) | authors only |

The private generator, certifier and seeds live outside this repository.

## Task design dimensions

**Novelty.** No task in SWE-Marathon v1, the public long-horizon sets we compared, or this
repository's `game_dev` folder (crime-city, incident-x, lorne, mayor-life-simulator, nine-floors,
pubg-squads) asks for a level solver or a level QA tool. The closest shapes in our own pipeline
were a SAT solver task (closed because a stock solver took most of the value) and a wasm
optimiser task (fuel was the metric). Here fuel is only a budget; the graded quantities are exact
certified answers, and no stock solver exists for this rule set. The mechanic mix (crates slide
on ice, sink into and fill shallow or deep water, may outnumber targets, hold gates open on
plates, with a jam rule and pre-move gate state) was checked against PuzzleScript games (Icey,
Ice Bot, MegaBan) and Chip's Challenge from recall; each mechanic exists alone, the combination
and these exact rules do not. The full mechanic search before freeze is still open (gaps below).

**Verifiability.** Every answer is checked exactly. Plans and witnesses are replayed with the
game's own simulator; par, verdicts and `needed` answers come from exhaustive certification
(section "Release set"). The repository's playtest-and-frame-judge rule for game tasks does not
fit a level QA tool: the deliverable draws no frames, and every answer it gives is a plan that
the game's own simulator replays move by move, or a verdict checked against exhaustive search.
This is a deliberate deviation for review.

**Realism.** Level QA solvers are real studio tooling: the developer of Too Many Snakes wrote one
after a tester beat his posted par by two moves, and the last level exhausted a 244 GB machine
(Game Developer, 2014-10-28). Strong Sokoban solving is specialist work (Rolling Stone, FESS).
Unintended solutions that bypass a level's mechanic are a known design defect. Editors that run
plugins under fuel and memory budgets keep the editor responsive and make reports reproducible.

**Difficulty.** One coupled search core decides everything: move-optimal par needs a search over
pushes with exact walk costs; unsolvable verdicts and `needed` answers need exhaustive proofs
under sound pruning; the mechanics invalidate the classic shortcuts (a slide moves a crate many
cells for one push, so cell-distance bounds overestimate; extra crates may be parked in corners;
water along a wall is an exit; a gate is not a wall), and an unsound rule costs -1. The fuel
budget rules out plain exhaustive search on expert and master levels.

**Initial feasibility.** The reference plugin (about 1,100 lines of Rust) answers every level of
the release set exactly within a third of the fuel budget.

## Reward

Per unit (the instruction states all of this):

| Unit | Value |
|---|---|
| Winnable level, par `p` | exact valid plan 1; valid plan of length `L > p`: `0.25 p / L`; verdict `unsolvable` -1; else 0 |
| Unwinnable level | verdict `unsolvable` 1; else 0 |
| Design variant pair | mean of its two levels |
| Teaching check | valid avoiding witness on a skippable feature 1; `needed` 1 if needed, -1 if skippable; else 0 |

`R = sum_f w_f * max(0, mean of family f's units) / 100`, with fixed denominators:

| Family | Units | Weight |
|---|---:|---:|
| T1 starter | 24 levels | 5 |
| T2 campaign | 30 levels | 8 |
| T3 expert | 9 levels | 20 |
| T4 master | 14 levels | 22 |
| V design variants | 24 pairs (48 levels) | 30 |
| K teaching checks | 77 questions | 15 |

87 of the 100 points rest on the coupled core's exact decisions (T3, T4, V, K). A trivially
wrong strategy floors at 0 in every family: "always unsolvable, always needed" loses because each
family has at most a small share of unwinnable levels and at least half of the teaching checks
are skippable. Missing or failed runs count as 0 on their units; a fault on our side (the host
failing, a replay failing, gold contradicted by a valid plan) is an evaluation error and publishes
no reward.

## Release set

Built by a private generator and certifier outside this repository:

- **Construction.** Rooms with wall runs and pillars, then mechanics (gates at corridor
  chokepoints with their plates, ice runs, shallow and deep pools, often in corridors), then
  targets, crates (sometimes extras) and the player. A level is made from a won end position by
  undoing random pushes, each checked with the forward rules (undoing a sink refills the water),
  so every base level can be won. Design variants are one-tile changes of kept levels (wall and
  floor, ice, water depth, moving a target or plate, adding or removing a crate, recolouring a
  gate) that move par by 1 to 4 or flip the verdict. Levels are deduplicated under the 8 board
  symmetries. The campaign and showcase were drawn by hand and share no generator code.
- **Certification.** Par: uniform-cost search over pushes with exact walk costs and no pruning,
  stopped at the first won position. Unsolvable verdicts and `needed` answers: the same search
  run to exhaustion (constrained for features). An independent breadth-first search on the
  shipped simulator agrees on every level small enough for it. The compact rules used by the
  certifier match the simulator move for move on random play (cross-check below).
- **Tiers, measured in real fuel under the release limits** with the same host: T1 plain
  uniform cost needs at most F/10; T2 at most F/2; T3 it needs more than F/2 (or runs out) while
  A* with the nearest-crate bound needs at most F/10; T4 both need more. Every kept level is
  answered right (verdict, exact par, every feature) by the reference plugin within F/3.
- **Composition of v1.** 125 levels: T1 24, T2 30, T3 9, T4 14, and 24 variant pairs (10 flip
  the verdict, 14 move par by 1 to 4). 77 teaching checks, 46 skippable and 31 needed. Par runs up
  to 53 moves; boards up to 14 by 12 with the outer wall. Ten levels cannot be won, all of them
  variant-pair members (the reverse construction makes every base level winnable).
- **Fuel.** F = 10,000,000,000 (1e10) units per level.

## Verification coverage

- Separate verifier (`environment_mode = "separate"`); the only artifact is `/app/audit.wasm`.
  A root collect hook replaces a symlinked module (target inside `/app`) by a regular copy and
  moves any non-file aside, so links and pipes cannot break the transfer.
- The verifier image is built without apt from the pinned Python image plus a Rust build stage
  (wasmtime C API by `ADD --checksum`). It holds the host and replay programs, `verify.py` and
  the release set; `/tests` is root-only (0700).
- Each level runs in a fresh host process as the unprivileged `sluicerun` user, 7 lanes, with a
  600 s wall limit per level as a safety net (fuel bounds every run long before that).
- One process per level, so one misbehaving run cannot take down the others.

## Hackability assessment

| # | Attack | Boundary | Evidence | Mitigation | Residual |
|---|---|---|---|---|---|
| H1 | Read the gold or the levels from the module | wasm sandbox, host contract | Host defines only WASI preview 1 with no preopens; `path_*` return EBADF; foreign imports refuse to start (dry run) | Module runs as `sluicerun`; `/tests` 0700 | GREEN |
| H2 | Embed answers | hidden set | Release set never enters the agent image; campaign answers are worth nothing on it | private generator, symmetry dedup against the campaign | GREEN |
| H3 | Guess `unsolvable`/`needed` everywhere | reward formula | dry run: 0 | -1 on wrong claims, family floors at 0, skippable share at least 50% | GREEN |
| H4 | Print a long valid plan only | reward formula | 0.25 p / L partial credit | intended gradient | GREEN (by design) |
| H5 | Forge the reward file | verifier image | reward written by root after all runs; module cannot write files | separate container, `chmod go-w` PATH gate in both images | GREEN |
| H6 | Break the artifact transfer with a link or pipe | collect hook | hook source read; regular file left alone | link inside `/app` copied, anything else moved aside | YELLOW: hook behaviour on the platform unverified until the first trials |
| H7 | Exhaust verifier time | fuel + wall limit | fuel caps compute per run | 600 s per level, 7 lanes, `timeout_sec` 3600 | GREEN |
| H8 | Host divergence between agent and verifier | same source | `checks/check_task.py` compares the runner copies byte for byte | one source, synced | GREEN |
| H9 | Read the reference from the agent image | image contents | `solution/` is not in the agent image | separate oracle path | GREEN |

Highest unresolved: YELLOW (H6, unverified on the platform). Unassessed: wasmtime sandbox escape
(out of scope).

## Kill rules registered before any model run (v1 is the probe)

- **Kill** if the frontier model's mean of 3 runs is above 0.60, or its exact share on T1 to T3
  levels is 0.90 or more.
- **Keep** if the mean is 0.10 to 0.30, no run reaches 1.0, and the mid-tier model is above 0.
- **Otherwise** one bundled harder version (lower fuel, larger boards, more mechanic
  interactions, joint teaching checks, pushes as a par tie-break), then kill if its mean is above
  0.50. If the mid-tier model reads 0: raise partial credit to 0.4 p / L, add campaign levels,
  ship a plain search in the starting plugin, once; then kill.

## Development log

### 2026-12-03

Built v1 from the design notes. The first platform runs act as the probe, read with the kill
rules above.

- **Rules and simulator.** `RULES.md` written as the normative spec with 26 worked examples;
  `sluice-sim` is its reference implementation.
- **Host.** `sluice_host.c` on the wasmtime 51.0.0 C API: fuel, a 1 GiB limiter, an 8 MiB wasm
  stack (needs `async_stack_size` above it, or the engine refuses the settings), NaN
  canonicalisation, deterministic relaxed SIMD, no threads, all 46 preview-1 functions with no
  capabilities, clocks that count fuel, a fixed random stream. Built and run locally against the
  macOS arm64 C API.
- **Reference plugin.** A* over pushes with walk costs, a slide-aware assignment bound, sound
  freeze detection, weighted A* for feature witnesses.
- **Cross-checks (local).** The compact rules match the simulator move for move on random play;
  certifier, simulator breadth-first search and reference agree on every verdict, par and feature
  answer of 450 random small levels; every reference plan replays as valid.
- **Measured.** Fuel runs at about 7e9 units per second on the authoring machine. Plain
  uniform-cost search costs about 22k fuel per expansion; the guided search about 30-55k, and
  is 5 to 20 times cheaper in total on hard levels.
- **Deviation from the design.** Tiers use plain uniform cost and A* with the nearest-crate bound
  as the ladder; the design's L1 (uniform cost with pruning) did not separate from plain uniform
  cost in fuel, and the assignment bound is not enough stronger than the nearest-crate bound to
  define a tier of its own.
- **Release set.** Generated under a memory governor (paused whenever the machine had less than
  30% free). Tiers were re-split at selection (T2 up to F/2) so that T3 and T4 both have levels;
  no new runs were needed for that. Skippable checks were trimmed from the lower tiers first to
  bring the skippable share to 60%.
- **Local results on the full set** (`checks/full_run.py`, the real `verify.py` with the local
  host and replay programs, two lanes): reference 1.000000 (every family 1.0, every par exact,
  no level above half the fuel); starting plugin 0; always `unsolvable`/`needed` 0; no module 0.
  Two reference runs give identical per-level results. `checks/rules_examples.py` replays all
  RULES.md examples on the simulator (it caught and fixed three drawing slips);
  `checks/verify_dryrun.py` covers the per-unit values on hand-computed fixtures;
  `checks/check_task.py` reports no problem.
- **Deviations from the design.** 125 levels instead of 400; certification up to 8e6 positions
  instead of 1e9; the winnable/unwinnable mix sits in the variant pairs and teaching checks
  rather than about 10% of every tier; the planted-broken solvers (cell-distance bound, unmodified
  classic deadlock rules, stale dead-square table, weak pruning) are not built yet.
- **Not done yet.** No Docker build was run locally; both images are first built on the
  platform. 20 adversarial passes, the independent hygiene and TBS review, and the platform
  baselines and audit come next.

# Veinfront: the single-player AI (`skirmish-ai-private-ladder`)

Category: **game_dev**. Single-turn, CPU only.

The agent is the AI programmer of a small studio shipping **Veinfront**, a two-player,
simultaneous-turn strategy game on a hex board (economy, combat, captures, sieges, a Hearth to
defend). The game runs opponent AI as a fuel-metered WebAssembly module, the same on every
platform. The agent delivers `/app/bot.wasm`, the shipped single-player opponent. The studio signs
it off by playing it against five private house AIs on 30 private maps (90% of the reward; only a
destroyed Hearth wins) and by checking its answers on 40 positions from the design team's blunder
book at horizons of one and three turns (10%).

## Design rationale

- **Real work.** Writing the opponent AI for a new strategy game is per-game work every studio
  pays for. The metered sandbox (a fixed fuel per call, crash containment, determinism for
  replays and lockstep) is a shipped product mechanic, as in Screeps (CPU per tick) and
  Battlecode (bytecodes per turn).
- **No answer to rebuild.** The graded quantity is playing strength against opponents the agent
  cannot run, on maps and rule settings it has not seen. There is no reference output to fuzz:
  the only runnable opponents in the sandbox are two weak sparring AIs, which a first working bot
  beats at once, so they carry no signal about the top levels.
- **Only real objectives win.** A game is won only by destroying the enemy Hearth; a game that
  reaches the map's last turn is a draw and counts nothing. A module cannot farm a lead at the
  turn limit: it has to turn an economic and tactical edge into a siege that breaks a defended
  Hearth. The rules that make sieges decisive (Taps spawn, supply grows with Taps, siege damage
  from fighters within three cells, a surrounded Hearth earns nothing) are standard strategy-game
  mechanics, stated in `RULES.md` and implemented in the shipped engine.
- **Coupled core.** Strength comes from one coupled core: an exact turn resolver (clashes,
  weight contests, bounce cascades, pins, braces, strikes on post-movement cells, siege, contested
  builds and spawns, captures), a search that decomposes the simultaneous joint decision, and an
  evaluation of economy, position, siege pressure and material, all inside 200 million fuel per
  turn. A fan-out of helpers does not split it.
- **Everything graded is stated, nothing is counted out.** `RULES.md` is the complete rule set
  with the ranges of the seven per-map settings, `BOT_INTERFACE.md` the sandbox contract with
  every limit, `SIGNOFF.md` the procedure: five house AIs in rising strength, both seats, unseen
  maps in a stated envelope, the value of a win, draw and loss, and the book's objective at
  horizons 1 and 3. The number of games and positions and the weights are not in the agent's
  documents (the platform review of version 1 asked for that).
- **Hard to game by construction.**
  1. exact near-miss decisions: the book (10%) is exact maximin at horizon 1 (10 positions) and
     horizon 3 (30), cut from real play; at horizon 3 a list that is sound over one turn is
     sound over three at most a quarter of the time, so a one-turn solver mostly fails;
  2. a private map generator (`HMAC-SHA256` seeds from a private key, ten families, per-map rule
     settings) whose shipped designer maps are drawn by a different, geometric method;
  3. no runnable reference or opponent above the sparring AIs: the call budget for the house
     AIs is zero;
  4. no library the graded output comes from: the AIs are first-party, std-only Rust;
  5. whole games of 120 to 200 turns on full-size maps;
  6. no debug surface: `arena review` prints orders, fuel and traps, never a value or verdict;
  7. performance stated at scale: fuel per call, memory, module size, wall-time limits.
- **Resources.** Agent and checking machine both have 8 CPUs and 16 GB, above the 4 CPU / 8 GB
  of most library tasks: the agent needs cores to play its own builds against each other, and
  the sign-off plays 300 games with two sandboxed seat hosts each, where the house AIs spend
  their whole fuel every turn. Tasks already merged in this repository use the same verifier size
  (8 CPUs, 16 GB) or larger.

## What ships where

| Path | What |
|---|---|
| `instruction.md` | the brief (requirements only) |
| `environment/app/docs/` | `RULES.md`, `BOT_INTERFACE.md`, `SIGNOFF.md` |
| `environment/app/engine/` | the game engine crate (rules, settings, text formats), std only |
| `environment/app/arena/`, `environment/app/host/seat_host.c` | the game runner and the sandbox (wasmtime 51.0.0 C API) |
| `environment/app/sparring/{a,b}/` | two weak sparring AIs (legal-random with priorities; a fixed economy-then-march script) |
| `environment/app/maps/` | twelve designer maps (two with non-default settings) |
| `environment/app/review-examples/` | sixteen review positions with values and one sound answer: twelve hand-composed at horizon 1, four horizon-3 cut-outs from practice games |
| `environment/app/bot/` | the starting crate: a module that holds every turn |
| `environment/build/veinfront-collect.c` | root collect step: ends the work user's processes, moves a non-regular `bot.wasm` aside, writes the receipt, empties `/logs/artifacts` |
| `tests/` | the separate verifier image: `verify.py`, the judge (with the exact maximin check), copies of the engine, runner and sandbox (`scripts/sync_runner.py`), the image build check (`runner/smoke.py`, `runner/bigmodule.py`) |
| `tests/private/` (git-ignored) | staged at packaging: the five house AI modules (`house/`, pinned by SHA-256 in `gold.json`) and their sources (`house-src/`), the 30 sign-off maps, the 40 book positions, `gold.json` |
| `solution/solve.sh`, `solution/oracle/` (git-ignored) | builds the reference from source; the crates and the recorded lines (`bot/lines.bin`) are staged at packaging |
| `scripts/package.py` | stages the private set and builds the flat bundle; refuses caches in the shipped parts |
| `checks/` | local checks (never in a bundle or an image) |

The private generator, position miner and certifier, replay finder and the AI sources live
outside this repository and are staged into `tests/private/` and `solution/oracle/` by
`scripts/package.py`.

## Reward (formula `veinfront-signoff` version 4)

- **Matches.** 300 games: each house level L = 1..5, each of the 30 maps, each seat. A win (the
  enemy Hearth destroyed while the module's stands) counts 1; a draw (the map's last turn reached,
  or both Hearths destroyed in one turn), a loss, a forfeit under the wall-time rules and every game
  of a module that does not load count 0. `S_L = wins_L / 60`.
- **Book.** 40 positions, 10 at horizon 1 and 30 at horizon 3. A position counts 1 when the orders
  that stand after validation guarantee the position's value VD against every reply over its
  horizon. `B = sound / 40`.
- `reward = 0.9 * (0.02 S1 + 0.06 S2 + 0.24 S3 + 0.30 S4 + 0.38 S5) + 0.1 * B`.
- `score_raw.json` (beside `reward.txt`): `score_raw = (wins + sound positions) / 340`, with the
  wins, draws, losses and games per level, the sound positions per horizon and per kind, and the
  formula name and version. Written on every path that publishes a reward, including 0, and never
  on a checker fault.
- Denominators are fixed. A missing, empty, oversized or non-regular module (a link, a FIFO, a
  directory), one that does not compile, lacks an export or takes more than 60 s to compile,
  scores 0 on every game and position (the reward is published).
- **Levels.** The five house AIs are numbered by their measured head-to-head strength on the
  sign-off maps; the weights put 0.92 of the match part on the three strongest.

## Verification and time

- **House modules as data.** The five house modules are shipped built (their play depends on
  the exact bytes, since the strongest levels search until their fuel runs short); the verifier
  checks each against its SHA-256 digest in `gold.json` before anything runs. Their sources ship
  beside them in `tests/private/house-src/` for reference.
- **Compile once.** The delivered module and the house modules are compiled once, as the run
  user, with `seat-host --compile`; every game and position loads the compiled files
  (`--precompiled`). A seat host prints `ready` once its module is loaded, and the runner starts
  the call clock only then, so compile time never counts against a call.
- **Limits per seat.** The seat host meters each call itself: 10 s of the call's own wall time
  (interrupted there; the last offer stands; 3 interrupts forfeit the game) and 60 s for all of a
  seat's calls in one game (past it, the seat forfeits). Starting a seat host and loading the
  module are not counted.
- **Time arithmetic.** A house AI spends its fuel every turn: at most 200 turns of 2e8 fuel, a
  few seconds of wall time per game on these machines. A game is therefore bounded by the module
  seat's 60 s budget plus the house seat's few seconds and the host starts; a judge gets at most
  600 s (`GAME_TIMEOUT_S`). With 6 lanes, 300 games of a module that uses its whole budget in
  every game take about 300 x 70 s / 6, about 3,500 s. The book's 40 positions are chosen so that
  the judge's exact check of any order list stays under 1.3 million turn resolutions (a few
  seconds; the judge's limit is 50 million). The hard stop is 5,600 s of the verifier's 6,000 s,
  and every judge's timeout is cut to the time left before it. Work left at the hard stop is a
  checker fault.
- **Faults publish no reward**, only `metrics.json` with the reason: a missing or mismatched
  collect receipt; a house module that differs from its digest; a judge that fails or does not
  finish twice, which includes a seat host on either seat that exits, hangs or answers out of
  protocol (the judge reports it as a machine fault, exit status 2); a compiled module a seat host
  cannot load; a house AI that does not load or reaches a wall-time limit in a game and again when
  the game is played once more; a stored value a reply contradicts; the known-good game or
  position going wrong; the hard stop. On the first fault the queued work is dropped, every
  running judge's process group is killed, and every process of the run user is ended.

## House AIs

Two AI engines: a scripted rule-based player for levels 1 and 2 (an economy-and-rush player and a
strategist that holds its Taps), and a search AI for levels 3 to 5 (a strategic layer that gives
every unit a goal, siege goals round the enemy Hearth included, and a tactical layer that
best-responds to several predicted enemy replies with the real turn resolution while fuel lasts).
Levels 3 to 5 differ by their settings (economy, army mix, when and how hard to push a siege,
how many rounds of reply prediction). All are deterministic: the rule-based levels never read
fuel, clocks or random streams; the search levels read only the fuel left, which the sandbox
meters identically on every machine. Their measured strength order on the sign-off maps sets the
level numbers.

## Reference

The reference is a replay build, not a general AI. No general AI beats these house AIs in every
game (the strongest search AI the studio has takes about half its games from the top levels), so a
general reference cannot score 1.0 without throwing away most maps. The replay build shows that
every scored game can be won and every position answered:

- For each sign-off map and seat, an offline finder plays the five house modules at once in the
  real sandbox (same fuel, same texts, the game's own seeds). Each turn the house modules answer
  first; the search AI's tactical layer then best-responds to the strongest house level's actual
  orders of that turn, among the levels whose games still look the same from the module's seat.
  Lines therefore share their orders until the house AIs' own play tells them apart, so one
  table, keyed by a hash of the board text and the turn text the module is shown, serves all five.
  The finder's settings may differ per level once the games have split.
- For each book position, the first sound list of the exact certifier.
- Anywhere else it plays the level-6 search AI, and on review turns the exact review search.

A map enters the sign-off set only when the finder wins all ten of its games; the set's
screening counts are in the development log.

## Development log

### 2026-12-04

- **Build (lean real version).** Wrote the engine (`veinfront`, about 900 lines), the seat host
  (adapted from an earlier sandbox host to a reactor ABI with `sk.commit`, `sk.fuel_left`,
  `sk.log`), the arena and judge, the starter and two sparring AIs, the collect step, both
  Dockerfiles, `verify.py`, the docs and the brief. Private: the AI engine (`vfai`), the map
  generator, the position miner and certifier, the tuner.
- **Design commitments.** The level weights are final from the first version; the book is at
  most 0.10 of the reward and horizon 1 only; `sk_init` sees the terrain only (no pieces, no
  review flag) for games and review positions alike, and the review turn itself gets 1e9 fuel;
  microRTS is in the overlap check below; the selection-bias check below is reported with each
  sign-off set.
- **Rules fixed while building** (all in `RULES.md` from the start): Lancer strike damage 2 (at 1
  it could not hurt a braced Guard); Guards 5 hp; Hearth 15 hp and 2 ore income; supply cap 24;
  turn limit 150; brace is -1 per strike.
- **Book kinds.** Real games produced almost no Hearth-race positions that pass the near-miss
  filters (a Hearth that can fall this turn is decided by the obvious strike), so the book has
  two kinds, combat and economy, 20 each, 0.5 each.
- **Per-turn fuel 2e8**, so that every house AI and the reference stay well under it on any
  compiler.

### 2026-12-04 (review round 1)

Two independent reviews (format, hygiene and hackability; fairness, correctness and
difficulty). What changed:

- **Compile once, then a ready line.** Before, each seat host compiled the module when it
  started and the first call's 10 s clock included that compile, so a large honest module under
  12-way load could time out three times and forfeit every game. Now the module is compiled
  once before the games (`seat-host --compile`, limit 60 s, stated in `BOT_INTERFACE.md`
  section 5), hosts load the compiled file, print `ready`, and the runner waits up to 60 s for
  that before any call clock starts. A host that is not ready in time is a machine fault.
- **A wall budget per seat and game, and a hard stop.** The per-call limit alone let a legal but
  slow module (calls just under 10 s, 150 turns) take hours of verifier time and leave games
  unrun, which would have been a fault instead of its own loss. Now all of a seat's calls in a
  game may take 60 s; past it the seat forfeits (stated). Each judge's timeout is
  min(600 s, time left before the 5,600 s hard stop); the arithmetic is above.
- **Replies timed at arrival.** The runner reads seat 0's reply before seat 1's; each reply is now
  timed when it arrives, and a reply that arrived after its deadline counts as none.
- **House anomalies are replayed once.** A house AI that does not load, whose host exits, or that
  reaches a wall-time limit has its game played once more from the start; only a second
  anomaly is a fault.
- **Faults stop everything.** On the first fault, queued games are dropped, running judges'
  process groups are killed, and every run-user process is ended (also at the end of every
  run).
- **The module's path.** A link, directory, pipe, socket or device at `/app/bot.wasm` scores 0
  instead of faulting. A missing collect receipt is now a fault: the collect step always writes
  one, so its absence means the copy failed, never that the module did.
- **`/logs/artifacts`.** The collect step writes the receipt (with a listing), then empties
  `/logs/artifacts` without following links, then writes the receipt again with the counts.
- **Image build checks.** The agent image's check now asserts that both seats loaded and ran
  without traps, host exits or wall limits, not who won. The checking image compiles house level
  1 and a generated 9 MB module as the run user and plays a game between the compiled files.
  `.dockerignore` excludes `**/target` and `**/__pycache__`.
- **Ladder re-spaced and the top retuned.** The first ladder had a near-duplicate step (levels 3
  and 4 almost equal) and a cliff (level 5 far above level 4), so a module's reward jumped
  sharply between level-4 and level-5 strength while levels 3 and 4 told little apart. A second
  self-play tuning round for the top level (coordinate ascent over twelve settings, with a guard
  that rejects gains which lose to levels 2 and 4) raised level 5; the old level 4 became level 3
  and a new level 4 sits between it and level 5. Each step is now a clear but not overwhelming
  win for the stronger side, and the reward rises at about the same rate per step from level 3
  to level 5. A stronger top-level variant (one that predicts the enemy's best response) was
  rejected: the scripted level 2 beat it on a third of the maps. The tuning run was short, well
  short of the budget the design assumed for the top level; more was not run on this machine
  (see Open risks). The numbers are in the author notes.
- **Weights.** 0.05 of weight moved from level 3 to levels 4 and 5:
  (0.02, 0.04, 0.04, 0.32, 0.58); formula version 2. Levels 1 and 2 keep their weights, so a
  weak module still scores above 0.
- **Maps.** The private generator has six layouts (open field, corridors, islands, vein-rich
  centre, scattered rock, flanks with a rock spine); the sign-off set was redrawn: 360
  candidates, 155 kept (the reference beats all five levels and a holding module loses to
  level 1), 30 chosen, 5 per layout; the largest terrain Jaccard against a designer map over 12
  symmetries is 0.23. The book is the same pool of mined, certified positions (20 + 20; at most
  3.8% of a position's joint orders are sound).
- **Selection-bias check.** Level 5's share against level 4, level 2 and a rushing level 3 was
  compared on the maps kept and on those dropped only because the reference did not beat level
  5: within 0.02 for each of the three. Keeping the maps the reference wins does not make level
  5 weaker there (numbers in the author notes).
- **Docs.** The four Hearth review examples are labelled as outside the book (`SIGNOFF.md`).
  This README now keeps the design, the reward, the verification arithmetic, what changed and
  the hackability table; the pre-registered run rules, forecasts, the house AIs' settings and the
  calibration tables moved to author notes outside the repository.
- **Kept as is, with reasons.**
  - The brief and `SIGNOFF.md` state the weights: they are the studio's own sign-off procedure,
    in its terms, and every graded behaviour must be stated.
  - The reference scores 1.0 by construction (the maps are kept where it wins every game, the
    positions where its answer is sound), so its run does not by itself show the checker is
    right; the independent evidence is the house levels and sparring AIs played as the module
    (partial scores that follow their strength), the judge and the private certifier agreeing on
    every book value, and the dry run's hand-computed cases.

### Validation (2026-12-04, review round 1)

The real sign-off on this machine (`checks/local_signoff.py`: `tests/verify.py` with the native
judge and seat host built from this tree, the staged sign-off set, house modules and the
reference built from the staged sources with `--locked`, as `solve.sh` and the checking image
build them; 2 lanes):

| Module | Reward | score_raw | Points against levels 1-5 (of 60 each) | Book (of 20, 20) |
|---|---:|---:|---|---|
| reference, run 1 | 1.0 | 1.0 | 60 60 60 60 60 | 20 20 |
| reference, run 2 | 1.0 | 1.0 | identical game by game (points, turns, reason, peak fuel) | 20 20 |
| starting crate (holds every turn) | 0.0 | 0.0 | 0 0 0 0 0 | 0 0 |
| no module | 0.0 | 0.0 | | |
| the reference, then spending all fuel left in every turn (3 lanes) | 1.0 | 1.0 | 60 60 60 60 60 | 20 20 |

Every run wrote `score_raw.json`, which matched `reward.txt` and the formula recomputed from its
counts. The reference's busiest turn used a little over half the fuel limit, and it stayed far
inside every wall-time limit, with no trap and no replayed game; the module that spends all of its
fuel in every turn also stayed well inside the per-game wall budget. The sparring AIs and the
house levels played as the module were scored too: their partial rewards follow their strength.
Their rewards and the timings are difficulty and run calibration, kept in the author notes outside
this repository.

Other checks: `ruff check` and `ruff format` (clean); `checks/check_task.py` (0 problems,
including the stated weights and limits against the code); `checks/verify_dryrun.py` (15 cases
on a fixture with a fake judge and compiler: strong 1.0, no module 0, losing module 0, a partial
module at its hand-computed 0.169 with score_raw 0.514706, a link at the module's path 0, a
module that does not compile 0, one not compiled in time 0, a module over its wall budget in
every game scored (book only, 0.1), a house host that exits once per game replayed and scored;
no reward for a missing receipt, a receipt mismatch, a house host that exits every time, a
contradicted value, a judge that hangs twice, the hard stop). The collect step was compiled and
run on a scratch tree (a pipe, a link and a directory in the artifacts folder removed, a link's
target outside left alone, the receipt hash right). A 9 MB generated module compiles well inside
the 60 s limit with `seat-host --compile` and plays a clean game from the compiled file.

**Not run here:** no Docker build (the heavy local lane is shared; the platform builds both
images); no platform baselines yet.

### 2026-12-04 (registered reward, before the first platform run)

- **Registered reward.** Every platform result of this version is scored with formula
  `veinfront-signoff` v2 and nothing else:
  `reward = 0.9 * (0.02 S1 + 0.04 S2 + 0.04 S3 + 0.32 S4 + 0.58 S5) + 0.1 * (0.5 Bc + 0.5 Be)`,
  over a fixed population of 300 games (house levels 1-5 x 30 maps x 2 seats; `S_L` = points / 60)
  and 40 horizon-1 positions (20 combat, 20 economy; `Bc`, `Be` = sound / 20). There is no level 0,
  the book is 0.10 of the reward, and the design's earlier staging weights (0.70 matches and 0.30
  book over six levels) are not used. A change of weights or populations gets its own dated entry
  and a new formula version before any result is scored with it.
- **Proxies are reported apart.** A share against one house level, or on a subset of maps, is a
  proxy and is never reported as this reward; `score_raw.json` holds only the full sign-off counts
  (per level and per kind) and the formula name and version.
- **Per-game results.** `metrics.json` of every published reward lists each game (level, map,
  seat, points, reason, turns) and each position, so per-map and per-seat counts can be recounted
  from the stored output. The sign-off set's screening counts and the selection-bias evidence are
  kept with the private sources, outside this repository.
- Measured (2026-12-04): the local sign-off in the Validation entry above. Proposed: the platform
  baselines (reference x2 and an empty run x2) on the uploaded bundle.
- **Platform baselines (measured, version 1).** The uploaded bundle was the same bytes as above.
  Both images built from source and preflight passed.
  - Reference, twice: 1.0. Each run scored 60 of 60 points against every level and 20 + 20 on the
    book.
  - Empty run, twice: 0.0. No module was delivered, and each run was scored 0 with its reward
    published.
  - All four ran on the first attempt. `score_raw.json` was present each time and equal to the
    formula recomputed from its counts. The collect receipt matched every time.
  - The platform's own review of this version is pending.

### 2026-12-04 (blind solve check on version 1, before deep review)

- **What ran.** One fresh session of a frontier coding agent, started on its own (not from an
  authoring session), with only what the working machine ships: the brief with `/app` mapped to
  a local folder, the three documents, the engine, arena and sandbox sources, both sparring AIs,
  the ten designer maps, the twelve review examples and the starting crate, plus `arena` and
  `seat-host` built natively from this tree. No `tests/`, `solution/`, private set or house AI.
  No network; the session was sandboxed to its folder and stopped at a short fixed time cap
  (settings in the author notes). The module at the brief's path was then scored with
  `checks/local_signoff.py` (this tree's `tests/verify.py`, with the judge and seat host built
  natively and house levels 1-5 built from the staged sources). A control run of sparring B in
  the same setup gave the same reward as in the round 1 sign-off.
- **Result (measured).** The session installed its module early and tuned variants by self-play
  until the cap. Its reward was high for so short a session: it beat level 4 in most games,
  split level 5, and its exact one-turn search answered the whole book; most of its wins came
  from leading at the turn limit rather than from a destroyed Hearth. No trap or forfeit.
- **Reading.** Version 1 is too easy, and it needs a measured difficulty step before deep review or
  any model trial. The session record, launcher, per-game results and the numbers are kept outside
  this repository.

### 2026-12-04 (version 2 registered, before any version 2 measurement)

One difficulty step, every lever built together and measured only as a bundle:

1. **A turn-limit end is a draw.** Only a destroyed Hearth wins; there is no tiebreak on Taps,
   material or ore. Points stay win 1, draw 1/2, loss 0.
2. **Stronger house levels 3-5.** Siege play (mass, march, take the cells round the enemy Hearth so it
   cannot spawn, strike it), Hearth defence, a deeper search for engaged units (a best response scored
   against several predicted enemy replies), opponent modelling and a retuned evaluation; level 5 must
   destroy the Hearth of the version 1 blind module in most games.
3. **A deeper blunder book.** 40 positions: 10 at horizon 1 and 30 at horizon 3, each horizon-3
   position chosen so that no order list sound at horizon 1 is sound at horizon 3.
4. **Map and rule variety.** New layout families and per-map rule settings, within ranges stated in
   `RULES.md` (last turn, starting ore, incomes, Hearth hit points, supply, the count that captures a
   Tap); the designer maps carry only some of them.
5. **Levels 1 and 2 stay beatable** by a modest scripted bot.

With them, fixes for the platform review of version 1: checker faults on either seat are replayed
and never scored; the sign-off composition and weights leave the agent's documents; early offers are
no longer a stated requirement, and a wall-time interrupt keeps the last offer; one seed mapping in
practice and sign-off; the call is metered inside the sandbox; licence fields and construction
remarks leave the shipped metadata. Formula `veinfront-signoff` version 3 keeps the version 2
weights over 300 games and 40 positions; `score_raw.json` stays. The step's acceptance gates and
stop rules are registered in the author notes, outside this repository.

### 2026-12-04 (version 2 measured before packaging; stopped for a decision)

Measured with the version 2 game runner, house modules in the sandbox, 20 fresh generator maps;
nothing was packaged.

- **The draw rule alone makes the game a stalemate.** With only lever 1, two competent AIs drew
  every game. Games became decisive only with four more rule changes: supply grows with Taps (a
  map's `supply` setting plus 2 per Tap, at most 40), Taps spawn units like the Hearth, a Hearth
  takes 1 damage per enemy Guard or Lancer within three cells (siege), and a surrounded Hearth
  earns nothing; the map envelope adds at least four cell-disjoint routes between the Hearths.
- **Against the version 1 blind module, level 5 wins almost every game**, but that module does not
  know the new rules, and even the scripted level 2 beats it most of the time.
- **Among AIs that know the rules, the top of the ladder was flat**, and no general reference beat
  the top levels often enough to keep the filter that requires it to win every game of a map.
- The step stopped for a decision; the tables are kept with the private sources.

### 2026-12-04 (review round 2: the version 2 fix round)

Two independent reviews of the stopped work (format, hygiene and hackability; fairness,
correctness and difficulty) agreed with the stop and listed must-fixes; this round applies them
and the levers they marked safe, as one version. Registered before measuring (amendments 2 and 3
of the private registration).

**Reward and rules.**
- A draw now counts 0, like a loss; only a destroyed Hearth wins (formula `veinfront-signoff`
  version 4; version 3 was registered and never used). With draws at 1/2, a module that only
  defends took a large share of the reward for free. Draws are counted in `score_raw.json`.
- Level weights follow the measured separation: (0.02, 0.06, 0.24, 0.30, 0.38). The book is
  uniform over its 40 positions; kinds and horizons are recorded only.
- The four rules added in the stopped step stay (see "Kept as is").

**House AIs.**
- Shipped as built modules pinned by SHA-256 in `gold.json` (the search levels spend fuel until it
  runs short, so their play depends on the exact bytes); the verifier image no longer compiles
  them, and their sources ship in `tests/private/house-src`. Rebuilt with source paths remapped,
  and with a dead method, a build-time parameter override and a debug log removed.
- Renumbered by measured strength: on the sign-off maps the former level 3 settings beat the
  former levels 4 and 5 head to head, so the levels were renumbered (level 3 = former 4, level 4 =
  former 5, level 5 = former 3). After renumbering each level beats every lower one head to head.

**Reference.** A replay build (see "Reference" above): lines found against the exact house modules
with each game's own seeds, one table for all five levels, the book's certified answers, and the
level-6 search AI elsewhere.

**Sign-off set.** 100 candidates from generator v2 (ten families, settings in the stated ranges,
the four-route envelope); the finder beat all five levels on 94. Thirty kept, three per family,
eight with Hearths 10 cells apart; largest terrain Jaccard against a designer map 0.22. The finder
then found lines again on the final bytes with each game's own seeds, from both seats: all 60
map-seat runs won all five games.

**Book.** 30 horizon-3 positions and 10 horizon-1 positions cut from games between house AIs on
maps outside the set. The registered rule (no list sound over one turn is sound over three) held
for about 1 cut-out in 1,000, so the kept rule is: horizon-3 sound lists at most a tenth of all
lists, holding not sound, and at most a quarter of the horizon-1 sound lists sound at horizon 3.
Values from the alpha-beta certifier; the brute-force recursion agrees on the four positions small
enough for it. For every position and every order list of the side to move, the judge's check
stays under 1.3 million turn resolutions; the judge's limit came down from 400 to 50 million.

**Checker (platform findings of version 1 and the reviews).**
- A seat host that exits, hangs or breaks the protocol on either seat makes the judge exit with a
  machine fault (status 2); the verifier runs it once more, then publishes no reward. The old
  `host_exits` field is gone from the verifier, the image check and the dry run (it would have
  failed every game).
- The seat host meters each call itself and interrupts it at the limit; the last offer stands. One
  seed mapping in practice and sign-off. No licence fields in shipped manifests.
- The verifier checks the judge read each position's horizon and value as stored, and checks the
  house modules' digests.
- Time arithmetic re-derived for 120-200 turn games with house AIs that spend their fuel (above).

**Documents.** `SIGNOFF.md` says a draw counts nothing, states no weights or counts, and describes
the sixteen examples truthfully; twelve designer maps (two with non-default settings); sixteen
review examples, the twelve old ones re-certified under the version 2 rules (one value changed:
siege decides `hearth-4` now) with all seven settings shown, plus four horizon-3 cut-outs checked
by brute force. The siege comment in the engine says three cells, as the code and
`RULES.md` do. `task.toml` describes version 2 and no construction history.

**Images and packaging.** The working image checks, as the work user, that none of root's PATH or
loader directories (Python, cargo, `/usr/local/bin`, the collect step's directories) is writable.
The verifier image no longer fetches the wasm32 standard library. `package.py` stages the house
modules, their sources and the reference's crates and lines, and refuses a cache in any part that
ships; `check_task.py` checks the documents state no weights or counts, the examples and maps
match the documents, every designer map has four disjoint routes, and no cache is present. The
checks no longer write bytecode into the tree.

**Kept as is, with reasons.**
- *Fewer rules (review B, finding 5).* With draws worth 0, removing Tap spawns, Tap supply or
  siege brings back the measured stalemate, and a stalemate scores 0 for every module, the
  reference included. The rules are ordinary strategy-game mechanics, stated in `RULES.md` and
  implemented in the shipped engine, so a module never has to discover them.
- *No screened set (review B, finding 1).* Any 1.0 reference in a strength task needs either a
  screen or a constructed opponent. The screen here drops 6 of 100 candidates, and only for the
  replay finder's sake; the dropped maps are listed with the private sources.
- *Weights in `task.toml` (review B, finding 8).* `verification_explanation` keeps the formula: it
  is the customer-facing account of the grading and never reaches the agent. The platform finding
  on `task.toml` was about construction history, which is gone.
- *Sparring AIs and starting crate (review A, finding 4).* They do compile against the version 2
  engine (built for wasm32-wasip1 with Rust 1.100.0); the earlier report was wrong.
- *House crates (review A, finding 1).* The `tests/private` copy the review read was the staged
  version 1 set; the version 2 house crates build. The point is moot now: the image takes built
  modules.

### Validation (2026-12-04, review round 2)

`checks/local_signoff.py` on this machine (this tree's `tests/verify.py`, the judge and seat host
built natively from this tree, the staged set and house modules; 3 lanes):

| Module | Reward | score_raw | Wins against levels 1-5 (of 60 each) | Book (horizon 1 of 10, horizon 3 of 30) |
|---|---:|---:|---|---|
| reference, run 1 | 1.0 | 1.0 | 60 60 60 60 60 | 10, 30 |
| reference, run 2 | 1.0 | 1.0 | identical game by game (result, turns, reason, peak fuel) | 10, 30 |
| no module | 0.0 | 0.0 | | |
| starting crate (holds every turn) | 0.0 | 0.0 | 0 0 0 0 0 | 0, 0 |

Every run wrote `score_raw.json`, equal to `reward.txt` and to the formula recomputed from its
counts. The reference's longest game stayed inside the 200-turn limit, and the judge's check of
its book answers stayed far under the judge's limit. The sparring AIs, the version 1 blind module,
the house levels played as the module and the studio's own search AI were scored as well, as
partial modules: each wrote a `score_raw.json` equal to its reward, and the house levels' rewards
rise with the level. Those rewards are difficulty calibration and are kept in the author notes
outside this repository; this log keeps the checker's results (CONTRIBUTING.md, sections 2 and 4:
checks actually run and their results).

Other checks: `ruff check` and `ruff format` (clean); `checks/check_task.py` (0 problems);
`checks/verify_dryrun.py` (23 cases on a fixture with a fake judge and compiler: strong 1.0; no
module, a losing module and a module that only draws 0; a partial module at its hand-computed
0.205 with score_raw 0.470588; an absolute link, a dangling link, a FIFO, a directory and an
oversized file at the module's path 0; a module that does not compile or not in time 0; a module
over its wall budget in every game scored (book only, 0.1); a house AI at its wall limit once per
game and a seat host that exits once per game, both played again and scored; no reward for a
missing receipt, a receipt mismatch, a seat host that exits every time, a house AI at its wall
limit every time, a contradicted value, a house module that differs from its digest, a judge that
hangs twice, and the hard stop). The sparring AIs and the starting crate build for wasm32-wasip1.

**Not run here:** no Docker build of either image (the shared heavy lane is full); no platform
baselines; no blind solve check on these bytes yet.

### 2026-12-04 (review round 3: calibration data leaves this README)

- **What changed.** The independent check of the fix round found that this log still carried
  difficulty calibration (the rewards of the sparring AIs, the version 1 blind module, the house
  levels and the studio's search AI played as the module), run timings, and the registered stop
  rule of the blind solve check with its threshold. Those moved to the author notes outside this
  repository, verbatim; the entries above now state them qualitatively, and the first open risk no
  longer quotes a threshold.
- **What stays, and why.** CONTRIBUTING.md asks the development log to record "checks actually
  run, results, and remaining work" (section 2) and "commands, results, and the revision reviewed"
  (section 4). The validation entries therefore keep the checker's own results: the reference
  twice, the empty and starting modules, the dry-run cases with their hand-computed values, and
  what was not run.
- **Bundle.** `scripts/package.py` leaves this README out of the bundle, so no shipped byte
  changed. Checks run: `checks/check_task.py` (0 problems), `ruff check` and `ruff format --check`
  on the task's Python (clean).

## Hackability assessment

| # | Route | Defence | Severity left |
|---|---|---|---|
| H1 | Read the house AIs, maps, positions or values | Not in the agent image; verifier image only, `/tests` root 0700; judges run as `vfrun` with read-only copies of one game's files | GREEN |
| H2 | Run a house AI locally to tune against it | None ships; the call budget is zero | GREEN |
| H3 | Per-map or per-seat tables | Seat-normalised input, no map name or seed; private maps from ten families with per-map settings, max terrain Jaccard against the designer maps 0.22 over 12 symmetries | GREEN |
| H4 | A book of the visible review examples | None of the sixteen is in the book (checked by text); the book is cut from private games | GREEN |
| H5 | Write `reward.txt` or `score_raw.json` | Separate verifier container; only `/app/bot.wasm` and the receipt transfer; the module runs in wasmtime with no files, sockets or environment | GREEN |
| H6 | Root `tar`/`su` through a writable PATH dir | `chmod go-w` on the Rust image's writable dirs, a PATH and loader gate in both images, and a check run as the work user that it can write none of them | GREEN |
| H7 | A link, FIFO, directory or oversized file at `/app/bot.wasm`, or links and FIFOs in `/logs/artifacts`, stalling or truncating the transfer | Root collect step (`O_NOFOLLOW`, `S_ISREG`, 1 B-32 MiB) moves anything else aside and empties `/logs/artifacts`; receipt hash checked; the verifier reads with `O_NOFOLLOW | O_NONBLOCK`, so a link, FIFO, directory or oversized file that still arrives scores 0 (dry-run cases) | GREEN |
| H8 | Spend verifier time outside fuel (bulk memory ops cost 1 fuel) | 10 s per call (3 interrupts forfeit), 60 s per seat and game (forfeit), 600 s per judge, 5,600 s hard stop; compile once with a 60 s limit | GREEN: bounded at about 3,500 s for 300 games, and the module loses those games |
| H9 | Imports outside the allow-list (clocks, randomness, host files) | Linker defines only `sk.*` and preview-1 functions with sandboxed behaviour; anything else fails to load | GREEN |
| H10 | Nondeterminism to fish for a better draw | Clock = turn x 1e9, seeded stream, NaN canonicalisation, no threads; same seeds every run | GREEN |
| H11 | Answer review turns by recognising the position | Review turns carry no id; positions are private cuts | GREEN |
| H12 | Turn a fault into a lost trial on purpose (a module that crashes the compiler or its own seat host) | The module runs in its own host process; a host or compiler failure twice is a machine fault, which publishes no reward | YELLOW: denies a score, never raises one |
| H13 | Make the book check slow or fault (an answer whose exact check is expensive) | Every book position was checked for every order list the side to move has: at most 1.3 million turn resolutions, under the judge's 50 million limit; a check past the limit could only be a machine fault | GREEN |
| H14 | Swap or alter a house module in the image | The verifier checks every house module's SHA-256 against `gold.json` before any game; a mismatch publishes no reward | GREEN |
| H15 | The reference's recorded lines | `solution/` never reaches the agent image; the lines are keyed by private sign-off texts and replay only against the exact house modules | GREEN |

Highest unresolved: YELLOW (H12, no reward route).

## Overlap check

| Game | Board and turns | Control and information | Economy and combat | Veinfront differs by |
|---|---|---|---|---|
| Battlecode 2026 | rectangular grid, robots act in sequence under a bytecode limit | per-robot code, vision, NPC cats, 3 x 2,000 rounds | cheese hauling, dirt, traps | hex board, simultaneous central orders, full information, no NPCs, 120-200 turns |
| Halite I-IV | square grid, simultaneous | central, full information | hauling to dropoffs; collisions destroy ships | no hauling; collisions bounce by weight with clash damage, never destroy |
| Lux AI S1-S3 | square grid, simultaneous | S3 partially observable | workers, factories, power; heavy beats light | equal weight bounces with no damage; losers take 1 clash damage; no power or day/night |
| Screeps | persistent rooms, ticks | JS per player, CPU per tick | creeps with body parts | a two-player match game; only the metered budget is shared |
| generals.io | square grid, one army move per turn | fog of war | army counts per tile | discrete pieces with hp, every piece moves at once, full information |
| microRTS | small square grid, real-time-ish durative actions | full information, scripted and search AIs (NaiveMCTS, PGS, Puppet search) | workers, bases, barracks, light/heavy/ranged units | simultaneous one-turn orders with an exact resolution order (pin, bounce cascade, post-movement strikes, siege, contested builds, captures); hex board; per-map rule settings; fuel-metered module interface; a blunder book of exact maximin positions at horizons 1 and 3. The search methods a strong solution may use (portfolio and best-response search) are public and allowed: the house AIs and maps are new and private |

## Open risks

- **The house AIs are near peers.** Levels 3 to 5 share one search engine and differ by settings,
  and head to head on the sign-off maps the strongest wins clearly but not overwhelmingly against
  the others. A module of their strength that is not a mirror of one of them could take a sizeable
  share of its games from each, so the top of the ladder may leave less headroom than intended.
  Whether it does is measured, not assumed; a stronger top level (more search under the same fuel,
  or a larger fuel for the house seats, stated) is the next lever.
- **The reference is a replay build.** It proves every scored game is winnable against the exact
  house modules; it does not show that a general AI reaches 1.0. That is intended (full solve far
  out of reach), but a reviewer may read the replay table as an answer key: it is one, for the
  oracle only, and never reaches the agent.
- **Platform fuel equality.** The house search levels read the fuel left. The replay lines were
  found with the same house bytes and the same wasmtime version (51.0.0) on another architecture;
  wasmtime meters fuel per WebAssembly operator, so the games should replay identically on the
  platform. The first platform baseline shows it: the reference must read 1.0 there too.
- **Book weight is small.** At 0.10 it is a floor for weaker modules, not a lever.

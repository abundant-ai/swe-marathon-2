# Veinfront: the single-player AI (`skirmish-ai-private-ladder`)

Category: **game_dev**. Single-turn, CPU only.

The agent is the AI programmer of a small studio shipping **Veinfront**, a two-player,
simultaneous-turn strategy game on a hex board (economy, combat, captures, a Hearth to defend).
The game runs opponent AI as a fuel-metered WebAssembly module, the same on every platform. The
agent delivers `/app/bot.wasm`, the shipped single-player opponent. The studio signs it off by
playing it against five private house AIs on 30 private maps (90% of the reward) and by checking
its answers on 40 positions from the design team's blunder book (10%).

## Design rationale

- **Real work.** Writing the opponent AI for a new strategy game is per-game work every studio
  pays for. The metered sandbox (a fixed fuel per call, anytime orders, crash containment,
  determinism for replays and lockstep) is a shipped product mechanic, as in Screeps (CPU per
  tick) and Battlecode (bytecodes per turn).
- **No answer to rebuild.** The graded quantity is playing strength against opponents the agent
  cannot run, on maps it has not seen. There is no reference output to fuzz: the only runnable
  opponents in the sandbox are two weak sparring AIs, which a first working bot beats at once,
  so they carry no signal about levels 4 and 5.
- **Coupled core.** Strength comes from one coupled core: an exact turn resolver (clashes,
  weight contests, bounce cascades, pins, braces, strikes on post-movement cells, contested
  builds, captures), a search that decomposes the simultaneous joint decision, and an
  evaluation of economy, position and material, all inside 200 million fuel per turn. A fan-out
  of helpers does not split it.
- **Everything graded is stated.** `RULES.md` is the complete rule set (the engine crate
  implements it and ships), `BOT_INTERFACE.md` the sandbox contract with every limit,
  `SIGNOFF.md` the procedure with every weight and the map envelope. The house AIs and maps are
  private; their existence, number, weights and envelope are stated.
- **Hard to game by construction.**
  1. exact near-miss decisions: the blunder book (10%) is exact maximin at horizon 1 on positions
     cut from real play, filtered so that the plain policies fail and sound answers are rare;
     the remaining 90% is open-ended strength;
  2. a private map generator (`HMAC-SHA256` seeds from a private key, six layouts) whose
     shipped designer maps are drawn by a different, geometric method;
  3. no runnable reference or opponent above the sparring AIs: the call budget for the house
     AIs is zero;
  4. no library the graded output comes from: the AIs are first-party, std-only Rust;
  5. whole 150-turn games on full-size maps, weights stated;
  6. no debug surface: `arena review` prints orders, fuel and traps, never a value or verdict;
  7. performance stated at scale: fuel per call, memory, module size, wall-time limits.
- **Resources.** Agent and checking machine both have 8 CPUs and 16 GB, above the 4 CPU / 8 GB
  of most library tasks: the agent needs cores to play its own builds against each other, and
  the sign-off plays 300 games with two sandboxed seat hosts each (6 lanes, 12 hosts). Tasks
  already merged in this repository use the same verifier size (8 CPUs, 16 GB) or larger.

## What ships where

| Path | What |
|---|---|
| `instruction.md` | the brief (requirements only) |
| `environment/app/docs/` | `RULES.md`, `BOT_INTERFACE.md`, `SIGNOFF.md` |
| `environment/app/engine/` | the game engine crate (rules, text formats), std only |
| `environment/app/arena/`, `environment/app/host/seat_host.c` | the game runner and the sandbox (wasmtime 51.0.0 C API) |
| `environment/app/sparring/{a,b}/` | two weak sparring AIs (legal-random with priorities; a fixed economy-then-march script) |
| `environment/app/maps/` | ten designer maps |
| `environment/app/review-examples/` | twelve hand-composed review positions with values and one sound answer |
| `environment/app/bot/` | the starting crate: a module that holds every turn |
| `environment/build/veinfront-collect.c` | root collect step: ends the work user's processes, moves a non-regular `bot.wasm` aside, writes the receipt, empties `/logs/artifacts` |
| `tests/` | the separate verifier image: `verify.py`, the judge, copies of the engine, runner and sandbox (`scripts/sync_runner.py`), the image build check (`runner/smoke.py`, `runner/bigmodule.py`) |
| `tests/private/` (git-ignored) | staged at packaging: the five house AI crates, the 30 sign-off maps, the 40 book positions, `gold.json` |
| `solution/solve.sh`, `solution/oracle/` (git-ignored) | builds the reference AI from source; the crates are staged at packaging |
| `scripts/package.py` | stages the private set and builds the flat bundle |
| `checks/` | local checks (never in a bundle or an image) |

The private generator, miner, tuner and the AI sources live outside this repository and are
staged into `tests/private/` and `solution/oracle/` by `scripts/package.py`.

## Reward

- **Matches.** 300 games: each house level L = 1..5, each of the 30 maps, each seat. A win counts
  1, a draw 1/2, a loss 0 (a forfeit under the wall-time rules, or a module that does not load,
  is a loss). `share_L = points_L / 60`.
- **Book.** 40 positions, 20 combat and 20 economy. A position counts 1 when the orders that
  stand after validation guarantee the position's value V1 against every reply.
  `share_k = sound_k / 20`.
- `reward = 0.9 * (0.02 S1 + 0.04 S2 + 0.04 S3 + 0.32 S4 + 0.58 S5) + 0.1 * (0.5 Bc + 0.5 Be)`.
- `score_raw.json` (beside `reward.txt`): `score_raw = (match points + sound positions) / 340`,
  the per-level points and games, the per-kind sound counts, and the formula name and version
  (`veinfront-signoff` v2). It is written on every path that publishes a reward, including 0,
  and never on a checker fault.
- Denominators are fixed. A missing, empty, oversized or non-regular module, and one that does
  not compile, lacks an export or takes more than 60 s to compile, scores 0 on every game and
  position (the reward is published).

## Verification and time

- **Compile once.** The delivered module and the five house AIs are compiled once, as the run
  user, with `seat-host --compile`; every game and position loads the compiled files
  (`--precompiled`). A seat host prints `ready` once its module is loaded, and the runner starts
  the call clock only then, so compile time never counts against a call. A compiled module plays
  exactly as the module itself (same fuel, same games; checked natively).
- **Limits per seat.** 10 s per call (3 strikes forfeit the game) and 60 s of wall time for all
  of a seat's calls in one game (past it, the seat forfeits). Measured natively: the reference
  spends under 0.5 s of wall time in a game; a module that plays like it and then spends all fuel
  left in every turn at most 4.9 s; one that spends all of it on random access over 192 MiB about
  7.5 s over 150 turns.
- **Time arithmetic.** A game is bounded by the two seats' 60 s budgets and a few host starts, so
  a judge gets at most 600 s (`GAME_TIMEOUT_S`). With 6 lanes, 300 games of a module that uses
  its whole budget in every game take about 300 x 65 s / 6, about 3,300 s, plus the 40 positions;
  the hard stop is 5,600 s of the verifier's 6,000 s, and every judge's timeout is cut to the
  time left before it. Work left at the hard stop is a checker fault.
- **Faults publish no reward**, only `metrics.json` with the reason: a missing or mismatched
  collect receipt; a judge that fails or does not finish twice; a compiled module a seat host
  cannot load; a house AI that misbehaves (does not load, its host exits, it reaches a wall-time
  limit) in a game and again when the game is played once more; a stored value a reply
  contradicts; the known-good game or position going wrong; the hard stop. On the first fault
  the queued work is dropped, every running judge's process group is killed, and every process of
  the run user is ended.

## House AIs

One shared AI engine with five strength settings, from a scripted economy-and-rush player
(level 1) and a scripted strategist (level 2) to players that best-respond to a predicted enemy
reply with the real turn resolution (levels 3-5), the top two tuned by self-play. All are
deterministic: every decision is a function of what the AI has been shown; nothing reads fuel,
clocks or random streams. The per-turn search has a fixed evaluation budget, so the house AIs
never depend on the fuel left; their measured peak is about 61% of the per-turn fuel on the
largest maps. The settings and the measured ladder stay with the private sources.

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
  and 4 almost equal) and a cliff (level 5 far above level 4), so a module's reward jumped by
  about 0.36 between level-4 and level-5 strength while levels 3 and 4 told little apart. A second
  self-play tuning round for the top level (coordinate ascent over twelve settings, with a guard
  that rejects gains which lose to levels 2 and 4) raised level 5; the old level 4 became level 3
  and a new level 4 sits between it and level 5. Each step is now a clear but not overwhelming
  win for the stronger side, and the reward rises at about the same rate per step from level 3
  to level 5 (see the validation below). A stronger top-level variant (one that predicts the
  enemy's best response) was rejected: the scripted level 2 beat it on a third of the maps. The
  tuning used about 1 CPU-hour, well short of the budget the design assumed for the top level;
  more was not run on this machine (see Open risks). The numbers are in the author notes.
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
| sparring A | 0.0075 | 0.0088 | 0 0 0 0 0 | 3 0 |
| sparring B | 0.0594 | 0.1294 | 28 6 2 6 2 | 0 0 |
| the reference, then spending all fuel left in every turn (3 lanes) | 1.0 | 1.0 | 60 60 60 60 60 | 20 20 |

Every run wrote `score_raw.json`, which matched `reward.txt` and the formula recomputed from its
counts. The reference's run took 33 s (compiling the module once took 0.03-0.06 s); its peak fuel
was 1.12e8 of 2e8, its largest wall time in a game 0.45 s of 60 s, with no trap and no replayed
game. The module that spends all of its 2e8 fuel in every turn took 275 s for the whole sign-off
at 3 lanes on this (busy) machine; its largest wall time in a game was 4.9 s of the 60 s budget
(mean 2.7 s). The house levels played as the module score in the order of their strength
(author notes).

Other checks: `ruff check` and `ruff format` (clean); `checks/check_task.py` (0 problems,
including the stated weights and limits against the code); `checks/verify_dryrun.py` (15 cases
on a fixture with a fake judge and compiler: strong 1.0, no module 0, losing module 0, a partial
module at its hand-computed 0.169 with score_raw 0.514706, a link at the module's path 0, a
module that does not compile 0, one not compiled in time 0, a module over its wall budget in
every game scored (book only, 0.1), a house host that exits once per game replayed and scored;
no reward for a missing receipt, a receipt mismatch, a house host that exits every time, a
contradicted value, a judge that hangs twice, the hard stop). The collect step was compiled and
run on a scratch tree (a pipe, a link and a directory in the artifacts folder removed, a link's
target outside left alone, the receipt hash right). A 9 MB generated module compiles in 0.37 s
(4.3 s of CPU) with `seat-host --compile` and plays a clean game from the compiled file.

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
    book; the whole sign-off took 19-26 s on 6 lanes.
  - Empty run, twice: 0.0. No module was delivered, and each run was scored 0 with its reward
    published.
  - All four ran on the first attempt. `score_raw.json` was present each time and equal to the
    formula recomputed from its counts. The collect receipt matched every time.
  - The platform's own review of this version is pending.

### 2026-12-04 (blind solve check on version 1, before deep review)

- **What ran.** One fresh Opus 5.5 session, started on its own (not from an authoring session),
  with only what the working machine ships: the brief with `/app` mapped to a local folder, the
  three documents, the engine, arena and sandbox sources, both sparring AIs, the ten designer maps,
  the twelve review examples and the starting crate, plus `arena` and `seat-host` built natively
  from this tree. No `tests/`, `solution/`, private set or house AI. No network; the session was
  sandboxed to its folder and stopped at 40 minutes. The module at the brief's path was then
  scored with `checks/local_signoff.py` (this tree's `tests/verify.py`, with the judge and seat
  host built natively and house levels 1-5 built from the staged sources). A control run of
  sparring B in the same setup gave 0.0594, the same as in the Validation entry.
- **Result (measured).** The session installed its module 12.5 minutes in. It then tuned
  variants by self-play until the cap, but did not install them again. Formula `veinfront-signoff`
  v2:
  - reward **0.596**; score_raw 0.776;
  - points against levels 1-5: 60, 44, 52, 44, 24 of 60, so shares 1.00, 0.73, 0.87, 0.73, 0.40;
  - book 20 + 20 of 20 + 20. The review code is about 250 lines of exact one-turn search, on top
    of the session's own 930-line resolver.
  - No trap or forfeit. Peak fuel was 1.92e8 of 2e8, and the largest wall time in one game was
    1.1 s. Of its 224 wins, 68 took the enemy Hearth and 156 led at the turn limit.
- **L3 proxy (reported apart).** The share against level 3 alone, on 20 probe maps from both seats,
  was 0.75: 15 maps won from both seats and 5 lost from both. The kill line is 0.40.
- **Reading.** Both the reward and the proxy are well above the 0.40 line. A module built blind in
  12 minutes beats level 4 about three games in four, splits level 5 and answers the whole book.
  Version 1 is too easy, and it needs a measured difficulty step before deep review or any model
  trial. The session record, launcher and per-game results are kept outside this repository.

### 2026-12-04 (version 2 registered, before any version 2 measurement)

One difficulty step, every lever built together and measured only as a bundle:

1. **A turn-limit end is a draw.** Only a destroyed Hearth wins; there is no tiebreak on Taps,
   material or ore. Points stay win 1, draw 1/2, loss 0.
2. **Stronger house levels 3-5.** Siege play (mass, march, take the cells round the enemy Hearth so it
   cannot spawn, strike it), Hearth defence, a deeper search for engaged units (a best response scored
   against several predicted enemy replies), opponent modelling and a retuned evaluation; level 5 must
   destroy the Hearth of the version 1 blind module in at least 85% of games.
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
weights over 300 games and 40 positions; `score_raw.json` stays. The gates and the kill line
(a 40-minute blind module at 0.40 or more stops the task) are registered with the private sources.

### 2026-12-04 (version 2 measured before packaging; stopped for a decision)

Measured with the version 2 game runner, house modules in the sandbox, 20 fresh generator maps;
nothing was packaged.

- **The draw rule alone makes the game a stalemate.** With only lever 1, two competent AIs drew
  every game. Games became decisive only with four more rule changes: supply grows with Taps (a
  map's `supply` setting plus 2 per Tap, at most 40), Taps spawn units like the Hearth, a Hearth
  takes 1 damage per enemy Guard or Lancer within three cells (siege), and a surrounded Hearth
  earns nothing; the map envelope adds at least four cell-disjoint routes between the Hearths.
- **Against the version 1 blind module, level 5 now wins 36 of 40 games** (both seats), but that
  module does not know the new rules, and even the scripted level 2 beats it most of the time.
- **Among AIs that know the rules, the top of the ladder is flat.** Level 5 takes 0.575 of the
  points from level 3, and level 3 is the version 1 blind module's own design adapted to the new
  rules. Played as the module, level 3 would take about 0.40 of the match reward, at the kill line
  before any book points.
- **No fair reference reaches 1.0.** The strongest reference candidate wins 4 of 20 maps against
  level 4 and 8 of 20 against level 5, so almost no map would pass the filter that keeps maps the
  reference wins against every level from both seats.
- Version 2 therefore stops here, before the book, the sign-off set and packaging; the rule,
  sandbox and document changes are kept with the private sources for the decision on whether to
  redesign or retire the task.

## Hackability assessment

| # | Route | Defence | Severity left |
|---|---|---|---|
| H1 | Read the house AIs, maps, positions or values | Not in the agent image; verifier image only, `/tests` root 0700; judges run as `vfrun` with read-only copies of one game's files | GREEN |
| H2 | Run a house AI locally to tune against it | None ships; the call budget is zero | GREEN |
| H3 | Per-map or per-seat tables | Seat-normalised input, no map name or seed; private maps, max terrain Jaccard against the designer maps under 0.5 over 12 symmetries | GREEN |
| H4 | A book of the visible review examples | None of the twelve is in the book; the book is cut from private games | GREEN |
| H5 | Write `reward.txt` or `score_raw.json` | Separate verifier container; only `/app/bot.wasm` and the receipt transfer; the module runs in wasmtime with no files, sockets or environment | GREEN |
| H6 | Root `tar`/`su` through a writable PATH dir | `chmod go-w` on the Rust image's writable dirs and a PATH gate in both images | GREEN |
| H7 | A link, FIFO or oversized file at `/app/bot.wasm`, or links and FIFOs in `/logs/artifacts`, stalling or truncating the transfer | Root collect step moves anything but a 1 B-32 MiB regular file aside and empties `/logs/artifacts`; receipt hash checked; a link that still arrives scores 0 | GREEN |
| H8 | Spend verifier time outside fuel (bulk memory ops cost 1 fuel) | 10 s per call (3 strikes forfeit), 60 s per seat and game (forfeit), 600 s per judge, 5,600 s hard stop; compile once with a 60 s limit | GREEN: bounded at about 3,300 s for 300 games, and the module loses those games |
| H9 | Imports outside the allow-list (clocks, randomness, host files) | Linker defines only `sk.*` and preview-1 functions with sandboxed behaviour; anything else fails to load | GREEN |
| H10 | Nondeterminism to fish for a better draw | Clock = turn x 1e9, seeded stream, NaN canonicalisation, no threads; same seeds every run | GREEN |
| H11 | Answer review turns by recognising the position | Review turns carry no id; positions are private cuts | GREEN |
| H12 | Turn a fault into a lost trial on purpose (a module that crashes the compiler or a house host) | The module runs in its own host process; a compiler that fails twice for a reason other than a bad module is a fault, which earns the module nothing | YELLOW: denies a score, never raises one |

Highest unresolved: YELLOW (H12, no reward route).

## Overlap check

| Game | Board and turns | Control and information | Economy and combat | Veinfront differs by |
|---|---|---|---|---|
| Battlecode 2026 | rectangular grid, robots act in sequence under a bytecode limit | per-robot code, vision, NPC cats, 3 x 2,000 rounds | cheese hauling, dirt, traps | hex board, simultaneous central orders, full information, no NPCs, 150 turns |
| Halite I-IV | square grid, simultaneous | central, full information | hauling to dropoffs; collisions destroy ships | no hauling; collisions bounce by weight with clash damage, never destroy |
| Lux AI S1-S3 | square grid, simultaneous | S3 partially observable | workers, factories, power; heavy beats light | equal weight bounces with no damage; losers take 1 clash damage; no power or day/night |
| Screeps | persistent rooms, ticks | JS per player, CPU per tick | creeps with body parts | a two-player match game; only the metered budget is shared |
| generals.io | square grid, one army move per turn | fog of war | army counts per tile | discrete pieces with hp, every piece moves at once, full information |
| microRTS | small square grid, real-time-ish durative actions | full information, scripted and search AIs (NaiveMCTS, PGS, Puppet search) | workers, bases, barracks, light/heavy/ranged units | simultaneous one-turn orders with an exact resolution order (pin, bounce cascade, post-movement strikes, contested builds, captures); hex board; fuel-metered module interface; a blunder book of exact maximin positions. The search methods a strong solution may use (portfolio and best-response search) are public and allowed: the house AIs and maps are new and private |

## Open risks

- **The top of the ladder carries the difficulty.** Levels 4 and 5 hold 90% of the match weight;
  they gain their edge from search settings and self-play tuning, which an agent with 8 cores and
  the engine can also do. The top level had about 1 CPU-hour of tuning, not the much larger
  budget the design assumed; if first results read high, the next lever is a longer tuning run
  with the map and book filters re-run.
- **The reference's margin is moderate.** The reference does not beat level 5 on every map, so
  maps are kept only where it wins every game; the selection-bias check above shows level 5 is
  not weaker on the kept maps against three other players.
- **Non-transitive styles.** A style that beats level 5 may still lose to level 2 (scripted, it
  defends its Taps). The reference handles this by choosing among four enemy-reply predictors by
  their observed accuracy; an agent's module has to meet the same effect.
- **Book weight is small.** At 0.10 it is a floor for weaker modules, not a lever.

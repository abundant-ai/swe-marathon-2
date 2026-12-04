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
  implements it and ships), `BOT_INTERFACE.md` the sandbox contract, `SIGNOFF.md` the procedure
  with every weight and the map envelope. The house AIs and maps are private; their existence,
  number, weights and envelope are stated.
- **The rules of the bar applied** (PERFECT-TASK-DEFINITION section 8):
  1. exact near-miss decisions: the blunder book (10%) is exact maximin at horizon 1 on positions
     cut from real play, filtered so that the plain policies fail and sound answers are rare;
     the remaining 90% is open-ended strength (see "Open risks");
  2. a private map generator (`HMAC-SHA256` seeds from a private key, four archetypes) whose
     shipped designer maps are drawn by a different, geometric method;
  3. no runnable reference: the call budget for the house AIs is zero;
  4. no library the graded output comes from: the AIs are first-party, std-only Rust;
  5. whole 150-turn games on full-size maps, weights stated;
  6. no debug surface: `arena review` prints orders, fuel and traps, never a value or verdict;
  7. performance stated at scale: fuel per call, memory, module size, wall guard.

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
| `environment/build/veinfront-collect.c` | root collect step: ends the work user's processes, moves a non-regular `bot.wasm` aside, writes the receipt |
| `tests/` | the separate verifier image: `verify.py`, the judge, copies of the engine, runner and sandbox (`scripts/sync_runner.py`) |
| `tests/private/` (git-ignored) | staged at packaging: the five house AI crates, the 30 sign-off maps, the 40 book positions, `gold.json` |
| `solution/solve.sh`, `solution/oracle/` (git-ignored) | builds the reference AI from source; the crates are staged at packaging |
| `scripts/package.py` | stages the private set and builds the flat bundle |
| `checks/` | local checks (never in a bundle or an image) |

The private generator, miner, tuner and the AI sources live outside this repository and are
staged into `tests/private/` and `solution/oracle/` by `scripts/package.py`.

## Reward

- **Matches.** 300 games: each house level L = 1..5, each of the 30 maps, each seat. A win counts
  1, a draw 1/2, a loss 0. `share_L = points_L / 60`.
- **Book.** 40 positions, 20 combat and 20 economy. A position counts 1 when the orders that
  stand after validation guarantee the position's value V1 against every reply.
  `share_k = sound_k / 20`.
- `reward = 0.9 * (0.02 S1 + 0.04 S2 + 0.09 S3 + 0.30 S4 + 0.55 S5) + 0.1 * (0.5 Bc + 0.5 Be)`.
- `score_raw.json` (beside `reward.txt`): `score_raw = (match points + sound positions) / 340`,
  the per-level points and games, the per-kind sound counts, and the formula name and version
  (`veinfront-signoff` v1). It is written on every path that publishes a reward, including 0.
- Denominators are fixed. A missing, empty, oversized or non-regular module scores 0 on every
  game and position (the reward is published). Checker faults publish no reward: a judge or seat
  host that fails twice, a house AI that misbehaves, a stored value a reply contradicts, a
  transfer mismatch with the collect receipt, the known-good game or position going wrong, or
  work not started by 5,100 s.

## House AIs

One shared engine with five strength settings (all deterministic: every decision is a function
of what the AI has been shown; nothing reads fuel, clocks or random streams):

| Level | Setting |
|---|---|
| 1 | scripted economy and rush, small worker cap, a share of its orders dropped |
| 2 | scripted strategist: joint vein assignment, threat avoidance, defence, focus fire |
| 3 | 2 + a best response (coordinate ascent) to the predicted enemy reply, scored by the real turn resolution |
| 4 | 3 + the strikes each side will have in reach next turn in the evaluation |
| 5 | 4 with its macro settings tuned by self-play (worker cap, army mix, no tap defence, wider engagement, evaluation weight) |
| reference | 5 with three coordinate-ascent passes, a larger evaluation budget, and four predictors of the enemy's reply (its default play; its own best response to our default play, one level deeper than level 5's prediction; strike everything; hold), using whichever has matched the enemy's engaged units best so far in the game |

The tactical search has a fixed evaluation budget per turn, so the house AIs never depend on
the fuel left; their measured peak is well under the per-turn fuel (see the development log).

## Development log

### 2026-12-04

- **Build (lean real version).** Wrote the engine (`veinfront`, about 900 lines), the seat host
  (adapted from the Sluice sandbox to a reactor ABI with `sk.commit`, `sk.fuel_left`, `sk.log`),
  the arena and judge, the starter and two sparring AIs, the collect step (adapted from Sluice's),
  both Dockerfiles, `verify.py`, the docs and the brief. Private: the AI engine (`vfai`), the
  map generator, the position miner and certifier, the tuner.
- **Bound commitments from the D18 pre-check.**
  - No Stage A weights: the level weights are 0.02/0.04/0.09/0.30/0.55 from v1.
  - The book is at most 0.10 of the reward and horizon 1 only.
  - `sk_init` sees the terrain only (no pieces, no review flag) for games and review positions
    alike; the review turn itself gets 1e9 fuel.
  - microRTS is in the overlap check below.
  - L5's share on kept versus dropped maps is reported below (selection-bias check).
- **Rules changes made while building** (all in `RULES.md` from the start): Lancer strike damage
  2 (at 1 it could not hurt a braced Guard); Guards 5 hp; Hearth 15 hp and 2 ore income; supply
  cap 24; turn limit 150; brace is -1 per strike.
- **Book kinds.** Mining real games produced almost no Hearth-race positions that pass the
  near-miss filters (a Hearth that can fall this turn is decided by the obvious strike), so the
  book has two kinds, combat and economy, 20 each, 0.5 each.
- **Per-turn fuel 2e8.** The reference's peak was 7.4e7 of a 1e8 budget on a calibration game;
  the budget was raised to 2e8 so every house AI and the reference stay under 40% of it on any
  compiler.
- **Ladder (native, 40 calibration maps, both seats; first-named player's share).** 2 vs 1 0.900;
  3 vs 2 0.825; 4 vs 3 0.675; 5 vs 4 0.825; reference vs 4 0.800. The first reference (level 5
  with more passes) read 0.600 against level 5, half of it identical mirror games (draws); with
  the deeper enemy prediction it reads 0.713. Sparring A and B lose to levels 1 and 2.
- **The reference.** The deeper prediction alone (0.713 against level 5) fell to 0.575-0.65
  against level 2, which does not best-respond; choosing the predictor by its observed accuracy
  gives 0.925 / 0.875 / 0.875 / 0.800 / 0.675 against levels 1-5 (40 calibration maps).
- **Fuel (wasm, arena).** Reference peak 1.2e8 of 2e8 per turn on radius-11 maps, level 5 peak
  6.2e7; review turns of the examples use at most 1.0e7 of 1e9.
- **The sign-off set** (private generator, 200 candidates; each candidate played natively, seat 0
  only, since both seats of a point-symmetric map give mirror-image games between deterministic
  players):
  - kept 76: the reference beats all five levels and a holding module loses to level 1; dropped
    124, all for a reference loss or draw; none was within Jaccard 0.5 of a designer map (the
    largest kept is 0.25 over 12 symmetries);
  - 30 chosen, 8/8/7/7 over the four archetypes;
  - selection-bias check (D18 commitment 5): level 4's share against level 5 is 0.053 on kept maps
    and 0.218 on dropped maps, so level 5 is relatively stronger on the kept maps; keeping maps the
    reference wins does not make level 5 easier;
  - book: 26 combat and 26 economy candidates checked with the real judge, all sound for the
    reference and for level 5 (two independent implementations: the judge's reply enumeration and
    the certifier's); 20 of each chosen; at most 4.7% of a position's joint orders are sound.
- **Determinism.** The native harness and the wasm arena give the same games (checked on three
  maps: same winner and the same turn-limit decision).
- **Checks run.** `ruff check` and `ruff format` (clean); `checks/check_task.py` (0 problems);
  `checks/verify_dryrun.py` (8 cases on a hand-built fixture with a fake judge: strong 1.0, no
  module 0, losing module 0, a partial module at its hand-computed 0.187 and score_raw 0.514706,
  missing receipt, receipt mismatch, house host exit, contradicted value).
- **The real sign-off on this machine** (`checks/local_signoff.py`: `tests/verify.py` with the
  native judge and seat host, the staged sign-off set, house modules and the reference built from
  the staged sources with `--locked`, as `solve.sh` and the verifier image build them; 2 lanes):

  | Module | Reward | score_raw | Points against levels 1-5 (of 60 each) | Book (of 20, 20) |
  |---|---:|---:|---|---|
  | reference, run 1 | 1.0 | 1.0 | 60 60 60 60 60 | 20 20 |
  | reference, run 2 | 1.0 | 1.0 | identical game by game (points, turns, reason, peak fuel) | 20 20 |
  | starting crate (holds every turn) | 0.0 | 0.0 | 0 0 0 0 0 | 0 0 |
  | no module | 0.0 | 0.0 | | |
  | sparring A | 0.028 | 0.035 | 2 2 2 4 0 | 2 0 |
  | sparring B | 0.047 | 0.106 | 22 6 2 4 2 | 0 0 |
  | house level 3 as the module | 0.328 | 0.606 | 60 50 30 20 6 | 20 20 |
  | house level 4 as the module | 0.366 | 0.635 | 58 44 40 30 4 | 20 20 |
  | house level 5 as the module | 0.724 | 0.871 | 60 56 54 56 30 | 20 20 |

  Every run wrote `score_raw.json`, which matched `reward.txt` and the formula recomputed from
  its counts. The reference's run took 52-58 s; its peak fuel was 1.23e8 of 2e8, with no trap.
  After a last clean-up of the AI crate (a dead field and a function only the private miner used
  moved out), the reference (twice, identical game by game) and the starting crate were run again
  on the final staged bytes with the same results, and the 40 book values were re-certified.
- **Not run here:** no Docker build (the heavy local lane is shared; the platform builds both
  images); no platform baselines yet.

## Hackability assessment

| # | Route | Defence | Severity left |
|---|---|---|---|
| H1 | Read the house AIs, maps, positions or values | Not in the agent image; verifier image only, `/tests` root 0700; judges run as `vfrun` with copies of one game's files | GREEN |
| H2 | Run a house AI locally to tune against it | None ships; the call budget is zero | GREEN |
| H3 | Per-map or per-seat tables | Seat-normalised input, no map name or seed; private maps, max terrain Jaccard against the designer maps under 0.5 over 12 symmetries | GREEN |
| H4 | A book of the visible review examples | None of the twelve is in the book; the book is cut from private games | GREEN |
| H5 | Forge `reward.txt` or `score_raw.json` | Separate verifier container; only `/app/bot.wasm` and the receipt transfer; the module runs in wasmtime with no files, sockets or environment | GREEN |
| H6 | Root `tar`/`su` through a writable PATH dir | `chmod go-w` on the Rust image's writable dirs and a PATH gate in both images | GREEN |
| H7 | A link, FIFO or oversized file at `/app/bot.wasm` truncating the transfer | Root collect step moves anything but a 1 B-32 MiB regular file aside before transfer; receipt hash checked | GREEN |
| H8 | Hang the verifier with wall time outside fuel (bulk memory ops cost 1 fuel in the C API) | 10 s wall guard per call counted as a trap; 3 per game forfeit; per-game 1,800 s and global 5,100 s deadlines | YELLOW: a hostile module can cost up to about 30 s of wall per game |
| H9 | Imports outside the allow-list (clocks, randomness, host files) | Linker defines only `sk.*` and preview-1 functions with sandboxed behaviour; anything else fails to load | GREEN |
| H10 | Nondeterminism to fish for a better draw | Clock = turn x 1e9, seeded stream, NaN canonicalisation, no threads; same seeds every run | GREEN |
| H11 | Answer review turns by recognising the position | Review turns carry no id; positions are private cuts | GREEN |

Highest unresolved: YELLOW (H8, a cost of verifier time, not a reward route).

## Overlap check

| Game | Board and turns | Control and information | Economy and combat | Veinfront differs by |
|---|---|---|---|---|
| Battlecode 2026 | rectangular grid, robots act in sequence under a bytecode limit | per-robot code, vision, NPC cats, 3 x 2,000 rounds | cheese hauling, dirt, traps | hex board, simultaneous central orders, full information, no NPCs, 150 turns |
| Halite I-IV | square grid, simultaneous | central, full information | hauling to dropoffs; collisions destroy ships | no hauling; collisions bounce by weight with clash damage, never destroy |
| Lux AI S1-S3 | square grid, simultaneous | S3 partially observable | workers, factories, power; heavy beats light | equal weight bounces with no damage; losers take 1 clash damage; no power or day/night |
| Screeps | persistent rooms, ticks | JS per player, CPU per tick | creeps with body parts | a two-player match game; only the metered budget is shared |
| generals.io | square grid, one army move per turn | fog of war | army counts per tile | discrete pieces with hp, every piece moves at once, full information |
| microRTS | small square grid, real-time-ish durative actions | full information, scripted and search AIs (NaiveMCTS, PGS, Puppet search) | workers, bases, barracks, light/heavy/ranged units | simultaneous one-turn orders with an exact resolution order (pin, bounce cascade, post-movement strikes, contested builds, captures); hex board; fuel-metered module interface; a blunder book of exact maximin positions. The search methods a strong solution may use (portfolio and best-response search) are public and allowed: the house AIs and maps are new and private |

## Pre-registered kill rules (from the design, K1-K4, with the step's blind gate)

- Blind gate (in-workflow, after this build): a 30-minute blind bot scoring 0.40 or more against
  level 3 kills the task.
- K1: on the first platform model runs, kill if Opus wins more than 50% of its level-3 games
  (mean of 3), or if any run reaches 1.0.
- K2: DeepSeek Flash at 0: one fix version (more small book positions, more weight on level 1),
  then kill if still 0.
- K4: Opus mean in 0.1-0.5 with no 1.0 and mid-tier above 0; otherwise the pre-registered levers.

## Expected results (forecast, before any platform run)

- The table above calibrates the scale: a module as strong as level 3 reads about 0.33, as strong
  as level 4 about 0.37, as strong as level 5 about 0.72 (with the book answered).
- A frontier run that writes a decent resolver, a one-ply best response and a sensible economy
  should land between level 3 and level 4 on most maps: forecast about 0.30-0.40 (range
  0.20-0.60), the book nearly full. Reaching level 5's strength in one session is the upside case.
- A mid-tier run: a scripted bot that beats level 1 often and level 2 sometimes, and part of the
  book: about 0.03-0.08.

## Open risks

- **Strength premise unmeasured.** The in-band case rests on levels 4 and 5 sitting well above
  what a 9.6 h agent writes. The house AIs were tuned for about an hour of self-play on this
  machine; an agent with 8 cores and the engine can do the same. The first platform runs decide
  (K1).
- **Reference margin.** The reference beats level 5 in about 68% of games, so maps are kept only
  where it wins every game (38% of candidates); the kept-versus-dropped report above shows level 5
  is not weaker on the kept maps.
- **Non-transitive styles.** Level 2 (scripted, defends its Taps) beat a reference that only
  predicted best responses on 42% of maps. The shipped reference adapts its prediction, but an
  agent's bot can still meet the same effect: a style that beats level 5 may lose to level 2.
- **Book weight is small.** At 0.10 it is a floor for weaker models, not a lever.
- **Level 5 is the whole upside.** A module of level 5's strength reads 0.72, so the band rests on
  level 5 staying out of reach; its tuning was about an hour of self-play. The pre-registered
  levers (more weight on level 5; another tuning round for level 5 and the reference with the map
  and book filters re-run) apply if the first runs read high.

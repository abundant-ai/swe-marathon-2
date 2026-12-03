# Level QA plugin for Sluice

We make Sluice, a block-pushing puzzle game with ice, water, pressure plates and lock gates
(`/app/docs/RULES.md`). Before a level ships, the level designers need three answers about it:

1. Can it be won at all?
2. What is its par: the fewest moves a player can win it in? Par is printed on the level card,
   so it has to be exact. When it is not, players find the shorter route and report it.
3. Can it be won without the mechanic it was built to teach (one plate, one gate colour, or some
   water)? A teaching level that players can win while skipping its mechanic goes back to the
   designer.

Today playtesters and hand checks give these answers. We want the level editor to give them,
through a plugin.

## What to build

`/app/audit.wasm`: a WebAssembly command module (WASI preview 1) as described in
`/app/docs/FORMATS.md`. It must be a regular file, not a link. For each level the editor starts a
fresh instance, gives it the level on standard input, and keeps the last complete line the module
writes on standard output as its report:

```text
{"verdict": "solvable", "plan": "rrdlu", "features": {"<label>": {"answer": "skippable", "plan": "rru"}}}
```

- `verdict` is `solvable`, `unsolvable` or `unknown`, and `plan` is a plan for the level (a string
  over `u`, `d`, `l`, `r`). The plan we want is a par plan: a valid plan with the fewest moves.
- `features` has one answer for each feature the level names: `skippable` when some valid plan
  avoids the feature, carrying such a plan as its witness; `needed` when no valid plan avoids it;
  or `unknown`.
- `unknown` is always an acceptable answer. The module may print an early report and better ones
  later: only the last complete line counts.

## The editor's limits

Every run gets {FUEL_TEXT} units of fuel, 1 GiB of linear memory, an 8 MiB WebAssembly stack and
4 MiB of standard output; the module file is at most 32 MiB and imports only from
`wasi_snapshot_preview1`. Its clocks count fuel used, so a plugin can pace itself. A run that
reaches a limit ends there, and its report is the last complete line written before that.
`FORMATS.md` has the whole host contract. `sluice-host` (source in `/app/host`) is the editor's
host, and `levelcheck LEVEL` runs a plugin on a level exactly as the editor does and checks the
plans in its report.

## The release set

The plugin is accepted against the studio's release set: {N_LEVELS} levels it has not seen,
within these ranges:
- boards up to 20 by 20 cells inside the outer wall;
- up to 14 crates and 12 targets, sometimes more crates than targets;
- up to 24 water cells (shallow and deep), up to 4 gate colours and 6 plates, and ice;
- par up to 500 moves; and some levels cannot be won at all.

It has five groups of levels and one group of questions:
- starter levels ({N_T1}), campaign levels ({N_T2}), expert levels ({N_T3}) and master levels
  ({N_T4}), from small rooms to large multi-room levels;
- design variants ({N_V} pairs, {N_VL} levels): two versions of one level that differ in a single
  tile, where the change may move par or decide whether the level can be won;
- teaching checks ({N_K} questions), the features named by campaign, expert, master and variant
  levels.

## How the plugin is accepted

Every level, pair and teaching check gets a value:
- A level that can be won, with par `p`: a valid plan of length `p` is worth 1; a valid plan of
  length `L` longer than `p` is worth `0.25 * p / L`; the verdict `unsolvable` is worth -1; anything
  else (`unknown`, or no valid plan) is worth 0.
- A level that cannot be won: the verdict `unsolvable` is worth 1; anything else is worth 0.
- A design variant pair: the average of its two levels' values.
- A teaching check: `skippable` with a valid witness that never touches the feature is worth 1
  (with a witness that fails, the answer is worth 0); `needed` is worth 1 when the feature is
  needed and -1 when it can be skipped; `unknown` or no answer is worth 0.

Values are averaged within each group, a negative average counts as 0, and the groups are
weighted: starter 5, campaign 8, expert 20, master 22, design variants 30, teaching checks 15 (of
100). An exact par is worth far more than a longer plan, a wrong "cannot be won" or a wrong
"needed" costs more than an honest `unknown`, and the master levels and the design variants count
most.

## What you have

- `/app/docs/RULES.md` (the rules; the simulator is their reference implementation) and
  `/app/docs/FORMATS.md` (level files, reports, the host).
- `/app/sim`: the game's simulator crate `sluice-sim` (Rust, standard library only, builds for
  `wasm32-wasip1`): level parsing, single moves and plan replay.
- `/app/host`: the plugin host's source. `levelcheck`, `sluice-host` and `sluice-replay` are on the
  PATH.
- `/app/audit`: a starting plugin crate that depends on `sluice-sim` and answers `unknown` to
  everything; `./build.sh` builds it and installs `/app/audit.wasm`.
- `/app/campaign`: {N_CAMPAIGN} levels from our campaign with their answers (`answers.json`).
- `/app/showcase`: {N_SHOWCASE} large levels at full release scale, without answers.
- Rust 1.100.1 with the `wasm32-wasip1` target, wasi-sdk 34 for C and C++ (`/opt/wasi-sdk`), and
  Python 3.13. There is no network and no crate registry: the standard library only.
- The machine has 4 CPUs and 8 GB of memory.

Only `/app/audit.wasm` is used. Keep your sources in `/app/audit` or anywhere else you like.

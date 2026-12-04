# Sluice: file formats and the plugin host

## 1. Level files

A level is plain ASCII text, one item per line, in this order (blank lines are ignored):

```text
sluice 1
name <name>
size <width> <height>
board
<height lines of exactly width tile characters>
player <x> <y>
crate <x> <y>            (one line per crate; zero or more)
feature <label> ...      (zero or more; see below)
end
```

- `<name>` and `<label>` use `a`-`z`, `0`-`9` and `-`; a name has at most 64 characters, a label
  at most 32. Labels are unique within a level.
- Width and height are 3 to 32. Tile characters are listed in RULES.md section 1.
- `x y` is a cell: column then row, both counted from 0 at the top left.
- The player and every crate start on a cell they may stand on (not wall, not water); no two
  share a cell. A level has at least one target.
- Feature lines:
  - `feature <label> plate <x> <y>`: one plate cell;
  - `feature <label> gate <c>`: every gate of colour `c` (`a` to `d`);
  - `feature <label> water <x> <y> [<x> <y> ...]`: one or more water cells.

`sluice_sim::Level::parse` reads this format and reports the first problem with its line number.

## 2. Reports

The plugin answers with report lines on standard output. Each line is one JSON object:

```json
{"verdict": "solvable", "plan": "rrdluul", "features": {"blue-step": {"answer": "skippable", "plan": "ddrruul"}, "west-pool": {"answer": "needed"}}}
```

- `verdict`: `solvable`, `unsolvable` or `unknown`.
- `plan`: a plan for the level, a string over `u`, `d`, `l`, `r`. It may be left out.
- `features`: one entry per feature label of the level. `answer` is `needed`, `skippable` or
  `unknown`. A `skippable` answer carries `plan`, a witness: a valid plan that avoids the
  feature. A missing entry counts as `unknown`; labels the level does not have are ignored.

**The last complete line rule.** A line is complete when its newline has been written. The
report for a level is the last complete line the plugin wrote before its run ended, however it
ended: `_start` returned, `proc_exit` was called, a trap (out of fuel, out of memory, an
`unreachable`), the output limit or the wall-time limit. A plugin may therefore write a first
answer early and better ones later. A last complete line that is not a JSON object counts as a report of
`unknown` for everything; a part of a report that is malformed (a verdict that is not one of the
three words, a plan with other characters, an answer that is not one of the three words) counts
as `unknown` for that part. A plan longer than 100,000 moves counts as no plan.

## 3. The plugin host

The editor runs a plugin with `sluice-host`, built from `/app/host/sluice_host.c` against the
wasmtime 51.0.0 C API. Every level is one run of a fresh instance.

**The module.** A WebAssembly command module (WASI preview 1): it exports `_start` and its
memory, at most 32 MiB of module file. It may import only from `wasi_snapshot_preview1`; a module
that imports anything else cannot be started, and its report is empty. It may have at most two
tables of at most 65,536 elements each; the garbage-collection, typed function reference and
exception proposals are off, so a module that uses them does not load.

**Limits of one run.**

| Limit | Value |
|---|---|
| Fuel | 3,000,000,000 (3e9) units (wasmtime fuel: about one unit per WebAssembly operator) |
| Linear memory | 64 MiB (one memory; `memory.grow` beyond it fails and returns -1) |
| Tables | at most two, at most 65,536 elements each (`table.grow` beyond it fails) |
| WebAssembly stack | 8 MiB (deeper recursion traps) |
| Standard output | 4 MiB (the run ends when a write would pass it) |
| Standard error | kept up to 64 KiB, then dropped; never read by the editor |
| Wall time | 120 seconds, counted from the host's start, compiling included (the run ends there; its output so far is kept) |

The engine runs with fuel counting on, NaN canonicalisation on, deterministic relaxed SIMD and
no threads, so the fuel a run uses is the same on every machine. Bulk memory instructions
(`memory.fill`, `memory.copy`) cost one unit per byte they write. `fd_read` and `fd_write` take
at most 1,024 buffers per call (more returns error 28) and cost one unit per buffer and one per
byte, paid before the copy, for standard error too. Fuel is what bounds a run in practice: the
wall-time limit is far above what the release fuel takes on the editor's machines, even with
several release levels running at a time.

**Before the release run.** The editor compiles and starts the module once on its own, with one
unit of fuel. A module whose compile and start take more than 20 seconds or more than 1.5 GiB
of the machine's memory is not run on any level of the release set.

**What the module sees.**

| Interface | Behaviour |
|---|---|
| arguments | exactly one: `audit` |
| environment | empty |
| standard input (fd 0) | the level file |
| standard output and error (fd 1, 2) | as above |
| `clock_time_get` (every clock) | fuel used so far by this run, as nanoseconds (1 ns per unit) |
| `clock_res_get` | 1 |
| `random_get` | a fixed stream, the same in every run; one unit of fuel per byte written |
| `proc_exit` | ends the run |
| `sched_yield` | returns at once |
| `poll_oneoff`, `proc_raise` | not supported (error 58) |
| files and directories | none: no preopened directory, every `path_*` call fails (error 8) |
| sockets | none (error 8) |

Because the clocks count fuel, a plugin can pace itself: `std::time::Instant` in Rust measures
fuel used.

## 4. Running a plugin

```text
sluice-host [--fuel N] [--memory-mib M] [--wall-seconds S] --out OUTPUT --stats STATISTICS MODULE.wasm < LEVEL
```

The host runs a fresh plugin instance on the level from standard input. The limits in section 3
are its defaults. `OUTPUT` holds the bytes the plugin wrote; `STATISTICS` records how the run
ended, fuel consumed, elapsed wall time and memory use. The report is the last complete line of
`OUTPUT`, as section 2 describes.

The `sluice_sim` library exposes the game state, `Game::try_step`, `Game::step` and `render` for
applying one move and displaying one position. `RULES.md` defines plans, par and teaching checks.

## 5. The campaign answers

`/app/campaign/answers.json` holds, for every campaign level file `<name>.lvl`:

```json
{"<name>": {"verdict": "solvable", "par": 31, "plan": "...",
            "features": {"<label>": {"answer": "skippable", "plan": "..."}}}}
```

- `verdict`: whether the level can be won.
- `par` and `plan`: the level's par and one plan of that length (absent for an unsolvable level).
- `features`: the answer for every feature, with a witness for each skippable one.

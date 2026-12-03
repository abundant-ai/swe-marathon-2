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
that imports anything else cannot be started, and its report is empty.

**Limits of one run.**

| Limit | Value |
|---|---|
| Fuel | 4,000,000,000 (4e9) units (wasmtime fuel: about one unit per WebAssembly operator) |
| Linear memory | 256 MiB (one memory; `memory.grow` beyond it fails and returns -1) |
| WebAssembly stack | 8 MiB (deeper recursion traps) |
| Standard output | 4 MiB (the run ends when a write would pass it) |
| Standard error | kept up to 64 KiB, then dropped; never read by the editor |
| Wall time | 120 seconds (the run ends there; its output so far is kept) |

The engine runs with fuel counting on, NaN canonicalisation on, deterministic relaxed SIMD and
no threads, so the fuel a run uses is the same on every machine. Bulk memory instructions
(`memory.fill`, `memory.copy`) cost one unit per byte they write. Fuel is what bounds a run in
practice: the wall-time limit is far above what the release fuel takes on the editor's machines.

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

## 4. levelcheck

```text
levelcheck LEVEL [--plugin FILE] [--fuel N]
```

Runs a plugin (by default `/app/audit.wasm`) on one level exactly as the editor does, with the
release limits (fuel unless `--fuel` is given), and prints:
- `run:` how the run ended, the fuel used, the size of linear memory at the end and the output
  size;
- `report:` the last complete output line;
- `check:` for the report's plan and every feature witness: whether it is legal, whether it wins,
  its length, which features it touches, and the first problem if any.

levelcheck knows the rules and nothing else about a level: it never says whether a level can be
won, what its par is, or whether a feature is needed. `sluice-host` (its usage line is
`sluice-host [--fuel N] [--memory-mib M] [--wall-seconds S] [--out FILE] [--stats FILE] MODULE.wasm < LEVEL`,
with the release limits as defaults) and
`sluice-replay LEVEL (--report FILE | --plans FILE)` are the two programs it uses; both are on the
PATH.

## 5. The campaign answers

`/app/campaign/answers.json` holds, for every campaign level file `<name>.lvl`:

```json
{"<name>": {"verdict": "solvable", "par": 31, "plan": "...",
            "features": {"<label>": {"answer": "skippable", "plan": "..."}}}}
```

- `verdict`: whether the level can be won.
- `par` and `plan`: the level's par and one plan of that length (absent for an unsolvable level).
- `features`: the answer for every feature, with a witness for each skippable one.

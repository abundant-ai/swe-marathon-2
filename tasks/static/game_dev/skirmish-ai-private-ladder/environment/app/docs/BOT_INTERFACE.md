# Veinfront AI module interface

The game runs every opponent AI as a WebAssembly module inside a metered sandbox, the same on
every platform: each call gets a fixed amount of fuel, and the same module, map and seeds always
play the same game, so replays and lockstep multiplayer stay identical. This document is the
contract between the game and an AI module. `/app/host/seat_host.c` is the sandbox's source
and `/app/arena` the game runner's.

## 1. The module

- A `wasm32-wasip1` module of at most 32 MiB (33,554,432 bytes).
- **Exports:**
  - `memory`;
  - `sk_alloc(len: i32) -> i32`: returns the address of `len` bytes of linear memory the game
    may write the next input into;
  - `sk_init(ptr: i32, len: i32)`;
  - `sk_turn(ptr: i32, len: i32)`;
  - `_initialize`, if the module has it, is called once when an instance is created, before
    `sk_init`.
- **Imports** may come only from:
  - module `sk`:
    - `commit(ptr: i32, len: i32) -> i32` offers an order list (section 3). It returns 0, or -1
      if the bytes are outside memory or longer than 65,536 bytes (that offer is ignored);
    - `fuel_left() -> i64` returns the fuel left in the current call;
    - `log(ptr: i32, len: i32)` writes bytes to the game's log;
  - module `wasi_snapshot_preview1`: every preview-1 function. The module sees no files, no
    sockets, no environment and no arguments. Standard input is always at its end; standard
    output and standard error go to the game's log. `clock_time_get` reads turn x 10^9 ns.
    `random_get` returns a fixed stream chosen by the game's seed and the seat. `proc_exit`
    ends the call like a trap.

  A module that imports anything else, or lacks an export above, does not load.
- **Limits.** At most 256 MiB of linear memory, a 1 MiB WebAssembly stack, one memory, at most
  two tables of at most 65,536 elements. Threads, relaxed SIMD, memory64, garbage collection,
  typed function references and exceptions are off; NaN results are canonicalised.

## 2. Calls and fuel

**A game.**
- Before the first turn, a new instance is created and `sk_init` is called with the board text
  (section 3) and **1,000,000,000 fuel**.
- Each turn, `sk_turn` is called with the turn text and **200,000,000 fuel**.
- Unused fuel does not carry over between calls.

**Fuel.** Fuel is counted with wasmtime 51.0.0's default costs: `nop`, `drop`, `block`, `loop`,
`unreachable`, `return`, `else` and `end` are free, and every other instruction costs 1. Work
the game does on the module's behalf is paid from the same fuel:

| Call | Fuel |
|---|---|
| `sk.commit` | 1,000 + 1 per byte |
| `sk.log`, and `fd_write` | 100 + 1 per byte |
| `random_get` | 1 per byte |
| any other `wasi_snapshot_preview1` function | 10 |
| `sk.fuel_left` | 0 |

**Orders stand as committed.** `sk.commit` may be called any number of times in a call; the
last accepted offer before the call ends is the player's order list for that turn. With no
offer, every piece holds.

**Traps.** If a call traps, runs out of fuel, calls `proc_exit` or is ended by the wall-time
limit below, the call ends and the last offer of that call still stands. The instance is then
thrown away: before the next turn a new instance is created and `sk_init` is called again with
the board text and 200,000,000 fuel. If that `sk_init` traps too, the player's pieces hold for
that turn, and it is tried again before the next one.

**Wall time.** Fuel is the budget; wall time is only a guard against a module that spends time
outside fuel accounting (for example bulk memory instructions, which cost 1 fuel whatever their
length, or code that waits on memory far more than it computes). The sandbox measures each call
itself, from the start of the call (creating the instance, for an `sk_init` on a new instance)
to its end; passing the input in and the answer out are not part of it.
- A call that is still running after **10 seconds** of its own wall time is interrupted and
  treated as a trap: its last offer stands. A player whose calls are interrupted three times in
  one game forfeits that game.
- All of one player's calls in one game together may take **60 seconds** of wall time. The call
  that reaches that total is interrupted there, and the player forfeits the game at that point.
- Starting the sandbox and loading the module (section 5) is not counted.

Ordinary code runs through 200,000,000 fuel in a small fraction of a second on these machines,
so a module that spends its fuel on computation stays far inside both limits; `arena play`
prints each player's wall time.

**A module that does not load** holds every turn of every game.

## 3. Text formats

All text is ASCII, one item per line, fields separated by spaces.

**The seat's view.** Everything a module receives and sends is in its own view. In its view a
module is always the player whose Hearth starts where seat 0's does: for seat 1 the game turns
the board half a turn, (q, r) -> (-q, -r), and turns every direction by three (e <-> w,
ne <-> sw, nw <-> se). Orders are read back the same way. Neither the seat, nor the map's name,
nor the game's seed is given.

**Board text** (`sk_init`):

```text
radius 3
   . . . #
  . * . . .
 . . # . . .
. . . . . . *
 . . . # . .
  . . . * .
   # . . .
rule turns 150
rule start-ore 6
rule hearth-income 2
rule tap-income 1
rule hearth-hp 15
rule supply 12
rule capture 2
```

The first line is the radius R. Then one line per row r = -R .. R, listing the cells of that
row from the smallest q to the largest (indentation and spaces are for reading only): `.` open
ground, `#` rock, `*` vein. Then one `rule NAME VALUE` line for each of the map's seven
settings (`RULES.md` section 1), always all seven, in this order. Map files in `/app/maps` use
the same format, with `H` for seat 0's Hearth and `h` for seat 1's (both on open ground).

**Turn text** (`sk_turn`):

```text
turn 12
ore 9 14
piece 2 -3 guard me 5
piece 0 -5 hearth me 15
piece -1 4 tap them 3
piece 3 1 wall none 4
last -1 3 move nw
last 0 5 spawn lancer se
end
```

- `turn T`: the number of the turn to be played.
- `ore MINE THEIRS`.
- `piece Q R KIND OWNER HP`, one line per piece, in row order; OWNER is `me`, `them` or `none`.
- `last Q R ORDER`: the other player's effective orders of the previous turn, other than
  `hold`, at the cells its pieces started that turn on.
- `review D`: only on review turns (`SIGNOFF.md`).
- `end`.

**Order list** (what `sk.commit` offers): one order per line, `Q R ORDER`, where (Q, R) is the
cell the piece stands on now and ORDER is one of `hold`, `idle`, `move D`, `strike D`, `wall D`,
`tap D`, `spawn KIND D`, with D one of `e ne nw w sw se`. Lines that do not have this form are
ignored. Example:

```text
2 -3 strike nw
0 -5 spawn worker e
-2 1 tap se
```

## 4. Review turns

A review position is played as its own short session: a new instance, `sk_init` with the
position's board text (terrain and settings, no pieces) and 1,000,000,000 fuel, then one
`sk_turn` with the position's turn text, which includes `review D`, and **1,000,000,000 fuel for
each turn of the horizon D** (3,000,000,000 for D = 3). The orders that
stand when that call ends are the module's answer. Review positions may be small boards ringed
by rock, may have any turn number, and may lack a Hearth on either side.

## 5. Loading and tools

**Loading.** The studio compiles a module once, before its games, with `seat-host --compile`
on the machine that runs them; every game and review position then loads that compiled
module, which plays exactly as the module itself. A module must compile within **60 seconds**
on its own; one that does not compile, lacks an export of section 1, or does not compile in
time does not load. (A module of 32 MiB of code compiles in a few seconds.)

**Tools.**
- `arena play A.wasm B.wasm --map MAP [--seed N] [--replay FILE] [--log] [--json]` plays one
  game, A as seat 0 and B as seat 1, under exactly these limits, and prints the result and
  each seat's traps, fuel use and wall time. The game seed N fixes both seats' random streams
  the same way in every game the studio plays, practice or sign-off; a review position uses
  seat 0's stream of its seed. `--log` shows what the modules write. The replay
  file lists each turn's effective orders.
- `arena review BOT.wasm POSITION [--seed N] [--log]` plays one review position and prints the
  orders that stand after validation and the fuel used.
- `seat-host` (from `/app/host/seat_host.c`) is the sandbox both use; `arena` compiles each
  module when it starts a seat, and waits up to 60 seconds for that.

# A software controller for our SH-40 sample handlers

Our bioanalytical lab runs fourteen SH-40 sample handlers from Tellmar Instruments. Each unit has a
plate gantry with a gripper, a 24-slot plate rack, four incubator bays, a plate reader, a reagent
dispenser and a safety interlock bus. Our LIMS drives the units over the SH-40's serial host
protocol. Tellmar has closed, the controller boards are failing, and no spares can be bought.

We are replacing each controller board with an industrial PC that runs a software controller on the
same mechanics. The LIMS integration and the validated workflows built on it must keep running
unchanged: re-validating them would cost far more than the new controller. So the software
controller has to answer the LIMS exactly as an SH-40 does.

## What we need

The behavioural core of that controller: a program that receives the lines an SH-40 receives (host
commands from the LIMS, and the `@` event lines that stand for physical events, as on the service
rig) and answers each one with exactly the response block an SH-40 gives: the same frames, in the
same order, character for character, from power-on through sessions of up to 600 lines.

The LIMS and the operators use the whole behaviour of the unit, including:

- normal runs: start-up, loading, incubation, reading, dispensing and unloading, and every status,
  position, inventory, reading, counter and service query along the way;
- faults and recoveries, including several faults raised together or standing at the same time:
  which one is reported, how they are recorded and listed, how each is cleared or acknowledged,
  and what the unit refuses while they stand;
- enclosure door, emergency stop and light curtain events while gantry moves and incubations are
  under way, bay doors opened during incubations, and events that fall on the same second as a
  timer;
- long shifts of several hundred lines, over which counters roll over or stop at their limits,
  service becomes due, and gripper retries, odometer travel, incubation exposure and the reagent
  level build up;
- every argument at and beyond its limits, every command in every mode and before initialisation,
  and malformed lines.

Behaviour that shows up only in rare situations matters as much as the everyday path: the LIMS's
fault handling depends on it.

## What you have

- `/app/docs/SH40-QUICKCARD.txt`: the surviving operator quick reference. It gives the command
  syntax and argument ranges, the frame formats, the codes, the deck map, the status bits and the
  rig event lines. It does not give timings, counter sizes, fault priorities, clearing rules or
  rounding rules.
- `/app/logs/`: 40 sessions recorded by the lab's serial sniffer during a normal production week, in
  the format of section 8 of the quick card. Each one starts at power-on.
- The service rig: one working SH-40, driven with the `rig` command (run `rig` with no arguments
  for its usage). The rig feeds the unit any host command or rig event line and prints the unit's
  response block.
- `replay-logs`: runs `/app/emu/run` against the 40 recorded sessions and reports the first
  difference in each.
- Python 3.12 (standard library only), Rust 1.99.1 (`rustc` and `cargo`, standard library only),
  and gcc 12. There is no network and no other library.

## The rig

The rig is the only working unit we can spare, and its time is booked. The budget for this job is
218 homing cycles and 30,000 rig-seconds in all.

| Line sent to the unit | Cost |
| --- | --- |
| `rig reset` (power-cycle and homing) | 1 homing cycle and 45 rig-seconds |
| `MOVE`, `PICK`, `PLACE`, `PARK`, `HOME`, `WASTE`, `SCAN`, `DISP`, `PRIME` | 3 rig-seconds |
| Any other host command, whether the unit accepts it or not | 1 rig-second |
| `@TICK n` | n rig-seconds |
| Any other rig event | 2 rig-seconds |
| `rig status` | free |

- The unit keeps its state between `rig` commands. Only a homing cycle (`rig reset`) brings it back
  to its power-on state, and there is no way to save or restore its state.
- The rig serves one client at a time.
- The rig client refuses, at no cost, a line that is not printable ASCII or is longer than 80
  characters.
- Once the budget is spent, the rig refuses further lines. Your work on the program can continue.

## Deliverable

`/app/emu/run`: an executable (a script or a binary), with any files it needs inside the folder
`/app/emu`.

- Each run of the program is one session, starting in the unit's power-on state.
- It reads lines from standard input, one at a time. Each line is printable ASCII, at most 80
  characters long, and may be empty, contain stray spaces or be in any letter case. For each line
  it writes that line's complete response block to standard output, one frame per line, each frame
  ended by a single newline character, and flushes standard output before it reads the next line.
  It exits when its input ends.
- It answers a line in 20 ms on average and never takes more than 1 s for one line; it starts in
  under 2 s; it uses at most 1 GB of memory; it uses no network and leaves no process running once
  its input ends.
- It runs from `/app/emu` as an unprivileged user that can read but not write that folder; use
  `$TMPDIR` for scratch files. It may use the files in `/app/emu`, the Python 3.12 standard library
  and the C library, and nothing else on the machine. It does not use the rig.
- Keep `/app/emu` a plain folder of at most 300 MB, and keep `/app/emu/run` runnable at all times.

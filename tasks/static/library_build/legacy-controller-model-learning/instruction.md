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
rig) and answers each one with exactly the response block the rig's unit gives: the same frames,
in the same order, character for character, from power-on through sessions of up to 600 lines.
The boards' firmware is read-protected, so the unit's behaviour is the only source.

The LIMS and the operators use the whole behaviour of the unit:

- normal runs, with every query along the way;
- faults and their recovery;
- the enclosure door, the emergency stop, the light curtain, the bay doors and the unit's timers;
- long shifts, with the unit's counters and its service cycle;
- argument limits, modes, initialisation and malformed lines.

Behaviour that shows up only in rare situations matters as much as the everyday path: the LIMS's
fault handling depends on it.

## What you have

- `/app/docs/SH40-QUICKCARD.txt`: the surviving operator quick reference. It gives the command
  syntax and argument ranges, the frame formats, the codes, the deck map, the status bits and the
  rig event lines. It is the operators' card, not the firmware's specification.
- `/app/logs/`: 40 sessions recorded by the lab's serial sniffer during a normal production week, in
  the format of section 8 of the quick card. Each one starts at power-on.
- The service rig: one working SH-40, driven with the `rig` command (run `rig` with no arguments
  for its usage). The rig feeds the unit any host command or rig event line and prints the unit's
  response block.
- `replay-logs`: runs `/app/emu/run` against the 40 recorded sessions, started the way the
  industrial PC starts it, and reports the first difference in each.
- Python 3.12 (standard library only), Rust 1.99.1 (`rustc` and `cargo`, standard library only),
  and gcc 12. There is no network and no other library.

## The rig

The rig is the only working unit we can spare, and its time is booked. The budget for this job is
162 homing cycles and 43,000 rig-seconds in all.

| Line sent to the unit | Cost |
| --- | --- |
| `rig reset` (power-cycle and homing) | 1 homing cycle and 45 rig-seconds |
| `MOVE`, `PICK`, `PLACE`, `PARK`, `HOME`, `WASTE`, `SCAN`, `DISP`, `PRIME` | 3 rig-seconds |
| Any other host command, whether the unit accepts it or not | 1 rig-second |
| `@TICK n` with one number n from 1 to 900 | n rig-seconds |
| Any other `@TICK` line | 1 rig-second |
| Any other rig event | 2 rig-seconds |
| `rig status` | free |

- The unit keeps its state between `rig` commands. Only a homing cycle (`rig reset`) brings it back
  to its power-on state, and there is no way to save or restore its state.
- If the rig's link restarts after a power loss, the unit comes back in its power-on state and the
  restart costs what `rig reset` costs (when the budget cannot cover it, the budget is spent);
  `rig status` counts these restarts.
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
  it writes that line's complete response block, and nothing after its final frame, to standard
  output, one frame per line, each frame ended by a single newline character, and flushes standard
  output before it reads the next line.
  When its input ends it writes nothing more, exits within 2 s and leaves no process running.
- It runs on another machine of the same processor architecture (so it must not depend on this
  machine's CPU features), as another unprivileged user, from `/app/emu`, which that user can read
  but not write. Only these variables are set: `PATH=/usr/local/bin:/usr/bin:/bin`,
  `LANG=C.UTF-8`, `LC_ALL=C.UTF-8`, and `HOME` and `TMPDIR`, both an empty scratch folder of its
  own. That machine has no compiler. The program may use the files in `/app/emu`, the Python 3.12
  standard library and the C library, and nothing else; it uses no network and not the rig.
- Its limits there: each response block within 2 s (the first within 5 s); a session of n lines
  answered in full within 3 s + 40 ms x n; at most 1.5 GiB of address space (virtual memory, not
  resident memory); at most 64 processes and threads in all; at most 1,024 open files; no file
  larger than 64 MiB.
- Keep `/app/emu` a plain folder of at most 300 MB (the sum of its files' lengths) and 20,000
  entries, nested at most 32 levels deep, holding only folders, regular files and links to relative
  paths that never go up a level; keep `/app/emu/run` an executable file (or such a link to one)
  at all times. The folder's execute bits are kept as you leave them.

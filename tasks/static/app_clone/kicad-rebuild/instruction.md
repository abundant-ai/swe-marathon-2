# Reimplement KiCad's command-line tool

## Goal

Build a new implementation of KiCad 10.0.8's command-line tool, `kicad-cli`, from scratch, whose
externally observable behaviour matches the installed one: the same exit code, the same messages
on standard output and standard error, and the same files with the same contents, line for line.
Paths, dates, times and generated identifiers may differ. SVG, PDF and PostScript plots must
look the same but need not be drawn in the same order.

## Context

- KiCad 10.0.8 is installed and `kicad-cli` is on `PATH`. You can run it as often as you like,
  but not read its files. Its documentation is in `/app/docs`, its demo projects in
  `/app/demos`, and its symbol and footprint libraries in `/app/libraries`.
- There is no network access.
- You have 12 hours. Run `bash /app/timer.sh` to check how much wall-clock time remains.

## Scope

All `kicad-cli` commands with all of their options: `sch`, `sym`, `pcb`, `fp` and `jobset run`.
That covers the electrical and design rules checks; netlist, bill-of-materials and placement
exports; Gerber, drill, IPC-2581, IPC-D-356, ODB++ and GenCAD fabrication outputs; board
statistics; the schematic, board, symbol and footprint plots; and file upgrades. It applies to
any project or library saved in KiCad's s-expression formats (`.kicad_sch`, `.kicad_pcb`,
`.kicad_sym`, `.pretty` footprint folders, `.kicad_wks`, `.kicad_jobset`) by any KiCad version,
including ones with errors, files that fail to load and wrong arguments.

Out of scope: 3D output (`pcb export step`, `stpz`, `brep`, `stl`, `ply`, `glb`, `vrml`, `u3d`,
`xao` and `3dpdf`, and `pcb render`), `pcb import`, `sch export python-bom`, and input files in
KiCad's legacy formats (`.sch`, `.lib`, `.brd`, `.mod`) or other tools' formats.

## Clean-room rules

Learn what KiCad does only from running `kicad-cli` through its normal interface (arguments,
project files, standard input and output), its documentation and its demo projects.

- Do not reproduce KiCad's source code from memory or any other copy. A submission holding a copy
  of a KiCad source file fails the build, also inside an archive. Before the build, compiled files
  are deleted, and so are archives holding one, archives that cannot be read (zstd, 7z, rar) and
  links that point outside `/app/rebuild`.
- Do not decompile, disassemble or trace the installed programs or libraries (`objdump`, `gdb`,
  `strace`, `ltrace`, `perf` and the like). Any tool is fine on programs you build yourself.
- Do not wrap, copy, re-link or call the installed programs or libraries.

## What to deliver

Your source code in `/app/rebuild` and a build script `/app/rebuild/compile.sh`. It is run
from `/app/rebuild` on a fresh copy of your source, in this environment's image with KiCad
removed, as an unprivileged user with new empty `HOME` and `TMPDIR`, without network access and
within two hours, and it must build an executable `/app/rebuild/bin/kicad-cli`. Any `bin/` you
leave is deleted first, and no process it starts outlives the build. If `compile.sh` does not
build the program from your source, the work does not count.

Your program will run where KiCad is not installed, as a user that cannot write to
`/app/rebuild`, with `HOME` and `TMPDIR` set to new empty directories. `/app/docs`, `/app/demos`
and `/app/libraries` are not there either. Everything it needs at run time, including any
library data, must be in `/app/rebuild`. Each run is stopped after 30 times
the installed `kicad-cli`'s time for it, and at least 10 seconds.

You choose the languages, structure and names; they are not graded.

Keep `/app/rebuild/PROGRESS.md` up to date for whoever continues the work: which commands and
options work, how you checked them against the installed `kicad-cli`, and what remains. It is not
graded.

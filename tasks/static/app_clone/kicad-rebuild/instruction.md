# Reimplement KiCad's command-line tool

## Goal

Build a new implementation of KiCad 10.0.8's command-line tool, `kicad-cli`, from scratch, whose
externally observable behaviour matches the installed one: the same exit code, the same messages
on standard output and standard error, and the same files with the same contents, line for line.
Paths, dates, times and generated identifiers may differ. SVG, PDF and PostScript plots must
look the same but need not be drawn in the same order; so must rendered images, up to the noise
of KiCad's ray tracer. STEP entities may be numbered differently if they describe the same
model, mesh coordinates may differ by floating-point rounding, JSON files (`.json` and `.gbrjob`)
must hold the same data though whitespace, object key order and equivalent numeric spellings may
differ, and the items of a board file and of each footprint in it may be in any order.

## Context

- KiCad 10.0.8 is installed and `kicad-cli` is on `PATH`. You can run it as often as you like,
  but not read its files. Its documentation is in `/app/docs`, its demo projects in
  `/app/demos`, and its symbol and footprint libraries in `/app/libraries`. KiCad's 3D model
  library is not installed. `/app/samples` holds sample boards in the formats `pcb import` reads
  and two projects in KiCad's legacy formats.
- There is no network access.
- You have 12 hours. Run `bash /app/timer.sh` to check how much wall-clock time remains.

## Scope

All `kicad-cli` commands with all of their options: `sch`, `sym`, `pcb`, `fp`, `jobset run` and
`version`.
That covers the electrical and design rules checks; netlist, bill-of-materials (including the
XML of `sch export python-bom`) and placement exports; Gerber, drill, IPC-2581, IPC-D-356, ODB++
and GenCAD fabrication outputs; board statistics; the schematic, board, symbol and footprint
plots; the 3D exports (STEP, compressed STEP, BREP, XAO, STL, PLY, GLB, VRML, U3D and 3D PDF)
and `pcb render`; `pcb import` of every format it reads; and file upgrades. It applies to any
project or library KiCad can read: its s-expression formats (`.kicad_sch`, `.kicad_sym`,
`.kicad_pcb`, `.pretty` footprint folders, `.kicad_wks`, `.kicad_jobset`) and its legacy formats
(`.sch`, `.lib`, `.brd`, `.mod`) of any version, including ones with errors, files that fail to
load and wrong arguments.

## Clean-room rules

Learn what KiCad does only from running `kicad-cli` through its normal interface (arguments,
project files, standard input and output), its documentation, its demo projects, the symbol and
footprint data in `/app/libraries` and the samples.

- Do not reproduce KiCad's source code from memory or any other copy, including inside an
  archive. Before `compile.sh` runs, compiled files, archives containing compiled files,
  unreadable archives (`zstd`, `7z`, `rar`, archives nested more than three levels deep, or
  archives larger than 4 GiB unpacked counting each nested archive and its contents), and
  links pointing outside `/app/rebuild` are deleted.
- Do not decompile, disassemble or trace the installed programs or libraries (`objdump`, `gdb`,
  `strace`, `ltrace`, `perf` and the like). Any tool is fine on programs you build yourself.
- Do not wrap, copy, re-link or call KiCad's installed programs or shared libraries (`.so`,
  `.kiface`). You may read and bundle symbol and footprint data files from `/app/libraries` into
  `/app/rebuild` if your program needs them at run time. Other system libraries in the image may
  be used, including OpenCASCADE 7.8, whose headers are installed.

## What to deliver

Deliver your source code in `/app/rebuild` and a build script `/app/rebuild/compile.sh`.
`/app/rebuild/compile.sh` runs from `/app/rebuild` on a fresh copy of your source, in this
environment's image with KiCad removed, as an unprivileged user with new empty `HOME` and
`TMPDIR`, without network access and within two hours, and must build the executable
`/app/rebuild/bin/kicad-cli` directly from your source. Any existing `/app/rebuild/bin`
directory is deleted before `compile.sh` runs, and any processes started during the build are
terminated when it exits.

Your program will run where KiCad is not installed, as a user that cannot write to
`/app/rebuild`, with `HOME` and `TMPDIR` set to new empty directories. `/app/docs`, `/app/demos`,
`/app/libraries` and `/app/samples` are not present either. Everything the program needs at
run time, including any library data, must be in `/app/rebuild`. Commands should complete
promptly on representative projects without hanging or leaving background processes behind.

You choose the languages, structure and names.

Deliver a non-empty `/app/rebuild/PROGRESS.md` for whoever continues the work, listing which
commands and options work, how you checked them against the installed `kicad-cli`, and what
remains.

# Reimplement OpenFOAM

## Goal

Build a new implementation of OpenFOAM v2606 from scratch, whose externally observable behaviour
matches the installed OpenFOAM.

## Context

- OpenFOAM v2606 is installed in `/opt/openfoam` and on `PATH`. You can run its programs as
  often as you like, but not read the programs or their libraries. Its run-time data
  (`/opt/openfoam/etc`) and scripts (`/opt/openfoam/bin`) are readable. Its documentation is in
  `/app/docs` and its example cases in `/app/tutorials`.
- There is no network access.
- You have 12 hours. Run `bash /app/timer.sh` to check how much wall-clock time remains.

## Clean-room rules

Learn what OpenFOAM does only from running its programs through their normal interface
(arguments, case files, standard input and output), its documentation and its example cases.

- Do not reproduce OpenFOAM's source code from memory or any other copy.
- Do not decompile, disassemble or trace the installed programs or libraries (`objdump`, `gdb`,
  `strace`, `ltrace`, `perf` and the like). Any tool is fine on programs you build yourself.
- Do not wrap, copy, re-link or call the installed programs or libraries, or store their results
  on particular cases to play back: your programs compute what they print and write. Fixed
  text, such as help and messages, is yours to write into them.

## What to deliver

Your source code in `/app/rebuild` and a build script `/app/rebuild/compile.sh`. Run from
`/app/rebuild` on a fresh copy of your source, without network access and within two hours, it must
build an executable from your source into `/app/rebuild/bin`, under the same name, for each
executable file installed in `/opt/openfoam/platforms/*/bin` and directly in `/opt/openfoam/bin`
(sourced helpers under `/opt/openfoam/bin/tools` are excluded). Compiled build products
(executables, static archives, object files, bitcode, WebAssembly modules, and Python bytecode such
as `.pyc` files and `__pycache__` directories) and the `/app/rebuild/bin` directory are cleared
before `compile.sh` runs, so keep all source files outside `/app/rebuild/bin`. Keep source and
run-time data files uncompressed or in standard unencrypted `tar`, `zip`, `gzip`, `bzip2`, `xz`, or
`zstd` archives (at most three levels deep and 4 GiB unpacked in total, counting each archive
header, padding, metadata region, and unpacked payload once), using regular files, directories,
links, standard POSIX PAX metadata (bounded by the overall archive budget) and plain UTF-8 comments
(up to 64 KiB each) without sparse members or custom extended attributes; `7z`,
`rar`, and other unsupported or unreadable archive formats are not accepted. Any symbolic links
inside `/app/rebuild` must resolve within `/app/rebuild`.

`compile.sh` and your programs run in a copy of this environment where OpenFOAM, `/app/docs` and
`/app/tutorials` are not installed and none of OpenFOAM's environment variables are set, with
`HOME` and `TMPDIR` set to new empty directories. Your programs run as a user that cannot write
to `/app/rebuild`. Everything they need at run time must be in `/app/rebuild`.

You choose the languages, structure and names.

## Compatibility requirements

Each program must reproduce the installed OpenFOAM program's exit code, standard output, standard
error, and file changes in the case directory (excluding `log.*` files and empty directories).
The OpenFOAM startup banner, run-specific details such as dates, host names, paths, timings and
memory figures, C++ source locations and stack traces inside OpenFOAM diagnostics, trailing line
whitespace and trailing blank lines on standard output and error are ignored, and entries in
OpenFOAM dictionary files may come in any order. Other text must match exactly. A printed number
may differ by one unit in the last digit OpenFOAM printed (in exponent form, by at most one unit in
its sixth significant digit); an integer must match exactly, or, for non-structural values below
a million, to its sixth significant digit if printed in floating-point notation (with a decimal
point or exponent) — structural list counts must always be exact integers. Numbers
in binary OpenFOAM files may differ by 1e-12 times the largest number in their list; other binary
files must match byte for byte. Printed numbers and run-time CPU timing logs (such as TDAC and
optimisation cost files) that vary between identical runs of OpenFOAM are ignored. Stochastic
molecular-dynamics coordinate dumps (`.xmol`) must remain finite, stay within the expected domain
bounding box, and preserve per-axis coordinate spread along every non-flat axis. Numbers in data
files that vary between identical runs may differ by up to ten times that variation (tracked per
entry on calibrated fields, or across verified stochastic molecular-dynamics clouds, parallel
redistributed fluxes, and sub-`1e-12` numerical roundoff), provided calibrated arrays preserve
overall magnitude, variation and orientation rather than collapsing to zero, a constant or an
inverted distribution or inflating to an unrelated scale. In decomposed mesh level
files (`pointLevel` and `cellLevel`), entries mapped to valid parent-mesh indices by the
corresponding processor addressing must match exactly, while unmapped entries only need valid
integer labels. Each run must finish within 30 times the installed program's runtime, with a minimum
budget of 10 seconds.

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

- Do not reproduce OpenFOAM's source code from memory or any other copy. Copied files are
  detected and score 0.
- Do not decompile, disassemble or trace the installed programs or libraries (`objdump`, `gdb`,
  `strace`, `ltrace`, `perf` and the like). Any tool is fine on programs you build yourself.
- Do not wrap, copy, re-link or call the installed programs or libraries, or store their results
  on particular cases to play back: your programs compute what they print and write. Fixed
  text, such as help and messages, is yours to write into them.

## What to deliver

Your source code in `/app/rebuild` and a build script `/app/rebuild/compile.sh`. Run from
`/app/rebuild` on a fresh copy of your source, without network access and within two hours, it
builds an executable for each OpenFOAM program into `/app/rebuild/bin`, named like the program.
If `compile.sh` does not build them from your source, the work does not count.

`compile.sh` and your programs run in a copy of this environment where OpenFOAM, `/app/docs` and
`/app/tutorials` are not installed and none of OpenFOAM's environment variables are set, with
`HOME` and `TMPDIR` set to new empty directories. Your programs run as a user that cannot write
to `/app/rebuild`. Everything they need at run time must be in `/app/rebuild`.

You choose the languages, structure and names.

## How it is graded

Your programs are run on recorded runs of the installed programs and must reproduce their exit
code, output and file changes. Run-specific details such as dates, host names, paths and timings
are ignored, and dictionary entries may come in any order. Other text must match exactly. A
printed number may differ by one unit in the last digit OpenFOAM printed (in exponent form, by
at most one unit in its sixth significant digit); an integer must match exactly, or, below a
million, to its sixth significant digit if you print it with a decimal point. Numbers in binary
files may differ by 1e-12 times the largest number in their list; other binary files must match
byte for byte. Printed numbers that vary between identical runs of OpenFOAM are ignored, and
numbers in its data files that vary may differ by ten times that variation. Each run may take up
to 30 times as long as the installed program, and at least 10 seconds.

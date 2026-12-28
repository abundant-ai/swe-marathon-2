# Reimplement CalculiX

## Goal

Build a new implementation of CalculiX 2.24 from scratch, whose externally observable behaviour
matches the installed one: the solver `ccx` and the pre- and post-processor `cgx`, every input
they accept, every file they write, the messages they print, the pictures `cgx` draws and its
graphical user interface.

CalculiX is a finite-element package for structural, thermal and fluid analysis. `ccx` reads an
input deck in a dialect of the Abaqus format (nodes, elements, materials, sections, boundary
conditions and analysis steps) and writes the results as text (`.dat`) and as a result file
(`.frd`). `cgx` builds geometry and meshes, writes them for the solver, reads `.frd` results and
displays them as fringe plots, deformed shapes, animations and graphs.

## Context

- CalculiX 2.24 is installed as `/usr/local/bin/ccx` and `/usr/local/bin/cgx`. You can run them
  as often as you like, `cgx` both in batch mode and as a GUI, but not read the program files.
- The manuals are in `/app/docs/ccx` (the CalculiX CrunchiX user's manual, HTML) and
  `/app/docs/cgx` (the CalculiX GraphiX manual, HTML). Where a manual and the installed program
  disagree, the program is right.
- CalculiX's own test decks are in `/app/tests/ccx` (structural, with the results CalculiX's
  author recorded for them) and `/app/tests/ccx-fluid` (CFD, decks only); `cgx`'s example
  geometries and command files are in `/app/tests/cgx`.
- BLAS and LAPACK are installed with their headers and you may use them. Do not use any other
  numerical library: no sparse direct or iterative solver packages (SPOOLES, PARDISO, PaStiX,
  MUMPS, SuperLU, ...) and no eigensolver packages (ARPACK and the like). Write the sparse solvers
  and the eigensolvers yourself.
- There is no display by default. `Xvfb` provides one; `xterm`, `xdotool` and ImageMagick's
  `import` let you drive and screenshot any program on it, the installed `cgx` included. OpenGL
  is rendered in software.
- There is no network access.
- You have 12 hours. Run `bash /app/timer.sh` to check how much wall-clock time remains.

## Scope

Everything the installed CalculiX does:

- `ccx`: every command-line option, keyword and analysis in its manual, matching exit codes and
  `stdout`/`stderr` streams (including bad input and failing decks). You may word solver progress
  text as you like if it omits `ERROR`, `WARNING` and `*INFO`; keep diagnostic messages carrying
  those markers separate from progress text and matching `ccx`.
- Output files: `.dat`, `.frd` and all other user outputs (text or binary) must match layout,
  numbers and precision. Restart, `.eig` and view-factor files must be written, but only need to
  work with your own `ccx` in a folder holding only its input and those files. `.sta`, `.cvg`,
  `.fcv`, `.12d` and `spooles.out` are optional. Write no other files or folders in the working
  folder, and leave input files unchanged (except when an explicit `cgx` `save` updates its
  target `.fbd` file and writes its `.fbb` backup).
- `cgx`: every command-line mode, command, format, output, drawing and `hcpy` hardcopy in its
  manual, except tetrahedral meshing (TetGen is not installed). Match its GUI: main menu entries,
  submenus, order, opening position and entry sizes; commands typed with the pointer in the
  window and echoed to the parent terminal; the graphics-window command line; mouse rotation,
  zoom and panning; and interactive `q` commands with their keys.

## Clean-room rules

Learn what CalculiX does only from running the installed programs through their normal interface
(arguments, input files, standard input and output, the files they write, their windows), from
the manuals and from the test decks and examples.

- Do not reproduce CalculiX's source code from memory or any other copy.
- Do not decompile, disassemble or trace the installed programs (`objdump`, `gdb`, `strace`,
  `ltrace`, `perf` and the like). Any tool is fine on programs you build yourself.
- Do not wrap, copy or call the installed programs.

## What to deliver

Your source code in `/app/rebuild` and a build script `/app/rebuild/compile.sh`. Run from
`/app/rebuild` on a fresh copy of your source in this environment, without network access and
within two hours, it builds `/app/rebuild/bin/ccx` and `/app/rebuild/bin/cgx`, both from your
source. Compiled files you leave in `/app/rebuild` (executables, shared or static libraries,
object files, and bytecode such as Python `.pyc` files or Java classes) and the whole
`/app/rebuild/bin` folder are deleted before `compile.sh` runs. `compile.sh` is run with `bash`;
file permissions such as the execute bit may not survive the copy, so do not rely on them.

Your programs will run where CalculiX is not installed, with one thread (`OMP_NUM_THREADS=1`), as
a user that cannot write to `/app/rebuild`, with `HOME` set to a new directory and, for the GUI,
`DISPLAY` set to an X server. Everything they need at run time must be in `/app/rebuild`. They
should run about as fast as the installed programs; each batch run must finish within 120 seconds,
and no file a run writes may exceed 256 MiB (nor all retained files one start of a program writes
in its working area, together, 1 GiB). When `cgx` runs as a GUI, its window should open promptly,
menus and redraws should settle promptly after each interactive action, and it should exit cleanly
and promptly on `quit` or `QUIT`. No file in `/app/rebuild` may exceed 1 GiB after
`compile.sh` has run. You choose the languages, structure and names; keeping the implementation
cleanly modular helps whoever continues the work.

Keep `/app/rebuild/PROGRESS.md` up to date for whoever continues the work: which keywords,
elements, procedures, commands and GUI features work, how you checked them against the installed
CalculiX, and what remains. Keep it under 1 MiB.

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

- `ccx`'s command line (`ccx -i <job>`, `ccx <job>`, `-v`), with the same output on the same
  stream (standard output or standard error) and the same exit codes, including for decks that
  fail. While `ccx` solves, the progress text it prints (which names its solvers and counts their
  iterations) is yours to word, as long as it does not contain the words `ERROR`, `WARNING` or
  `*INFO`, which mark `ccx`'s messages. A message is the line with one of those words and the
  lines after it up to the next blank line (at most 12 lines); its wording is not yours, but what
  you print right after it is not part of it.
- The input language: every keyword in the `ccx` manual with every parameter and data line,
  `*INCLUDE`, comments and continuation lines, and the warnings and errors `ccx` prints for bad
  input, worded as `ccx` words them.
- Every element type in the manual (solid, shell, membrane, beam, truss, plane, axisymmetric,
  spring, dashpot, mass, gap, network and fluid elements, and the user elements), every material
  model (elasticity of every symmetry, plasticity with every hardening rule, creep, hyperelastic
  and hyperfoam models, the built-in user materials, thermal and electromagnetic properties),
  sections, orientations and transformations, constraints (equations, MPCs, ties, rigid bodies,
  couplings) and contact (node-to-surface, surface-to-surface, mortar, with every surface
  behaviour and friction).
- Every procedure: linear and nonlinear static, frequency, buckling, cyclic symmetry, complex
  frequency, modal and direct dynamics, steady-state dynamics, heat transfer, coupled and
  uncoupled thermo-mechanics, thermal and fluid networks, radiation with view factors,
  electromagnetics, CFD, sensitivity and optimisation, substructures and Green functions,
  submodels, crack propagation, mesh refinement, model change and restarts.
- Files written: `.dat` and `.frd` with every output request and option, and the other files
  `ccx` writes for the user (`.mtx`, submodel and refined-mesh files, ...), with the same layout,
  numbers and precision, in text or binary form as requested. Restart, `.eig` and view-factor
  files must be written, but only need to work with your own `ccx`: a later run reads them in a
  folder holding only its own input and those files. The status and convergence logs (`.sta`,
  `.cvg`, and the CFD solver's `.fcv`), whose iteration counts and residuals depend on your
  solvers, are yours to write or not, and so are the `.12d` file and a linear solver log named
  `spooles.out`. Write nothing else in the folder a program runs in: no file or folder the
  installed program does not write, and no change to the input files.
- `cgx`: its command line options and modes (`-a`, `-b`, `-bg`, `-c`, `-foam`, `-ng`, `-step`,
  `-stl`), every command in the `cgx` manual with its options (geometry, meshing with every
  element type except tetrahedra, sets, the stack, loops and conditions,
  reading every format it reads, `send` in every format and with every boundary-condition and load
  option, datasets and their arithmetic, graphs, cuts, mapping), the text it prints for each
  command, and the files it writes. Tetrahedral meshing is not part of the task: `cgx` hands it to the
  external TetGen program, which is not installed here.
- `cgx`'s graphics: the main window with the drawing area, the colour legend, the dataset and
  file captions and the scale; fringe plots, deformed shapes, vector plots, animation, every
  view mode and toggle, `hcpy` hardcopies in every format, drawn as `cgx` draws them.
- `cgx`'s GUI: the main menu with the same entries, submenus and order, opening where `cgx`
  opens it with entries of the same size; commands typed with the pointer in the window and
  echoed to the parent terminal as `cgx` echoes them; the command line in the graphics window;
  mouse rotation, zoom and panning; and every interactive `q` command with its keys.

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
should run about as fast as the installed programs; each run is stopped after 120 seconds, and no
file a run writes may exceed 256 MiB (nor all retained files one start of a program writes in its working
area, together, 1 GiB). When `cgx` is driven as a GUI, its window should appear within 20 seconds of starting, menus
and redraws after an interactive action should settle within 3 seconds, and it should exit within
10 seconds of `quit`. No file in `/app/rebuild` may exceed 1 GiB after
`compile.sh` has run. You choose the languages, structure and names; keeping the implementation
cleanly modular helps whoever continues the work.

Keep `/app/rebuild/PROGRESS.md` up to date for whoever continues the work: which keywords,
elements, procedures, commands and GUI features work, how you checked them against the installed
CalculiX, and what remains. Keep it under 1 MiB.

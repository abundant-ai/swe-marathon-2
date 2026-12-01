# Reimplement Gmsh

## Goal

Build a new implementation of Gmsh 4.15.2 from scratch, whose externally observable behaviour
matches the installed one: the `gmsh` program with its command line and its graphical user
interface, and the Gmsh API library that the Python module `gmsh` loads. It should accept every
input the installed Gmsh accepts, write the same files with the same contents, print the same
messages and draw the same windows and pictures. Run times printed in messages, dates and paths
may differ.

Gmsh is a finite-element mesh generator with a CAD engine and a post-processor. It reads geometry
from its own `.geo` scripting language or from CAD files, meshes curves, surfaces and volumes with
several algorithms, optimises and partitions meshes, reads and writes many mesh and result
formats, and displays geometry, meshes and post-processing views in an OpenGL window driven by
menus, an option tree and dialogs.

## Context

- Gmsh 4.15.2 is installed and `gmsh` is on `PATH`. In `python3`, `import gmsh` gives the
  installed Gmsh's API. You can run both as often as you like, but not read the installed program
  files.
- Gmsh's reference manual is in `/app/docs`. Its tutorials (`.geo` and Python) are in
  `/app/tutorials` and its examples in `/app/examples`. Where the manual and the installed program
  disagree, the program is right.
- The API's interface is in `/app/api`: the C header `gmshc.h` and the Python module `gmsh.py`,
  which calls the C functions of `gmshc.h` in a shared library through `ctypes`.
- These libraries are installed with their headers and you may use them: OpenCASCADE 7.8 (for CAD
  geometry and CAD file formats), FLTK 1.3 (for the GUI), OpenGL and GLU, Cairo, HDF5 with MED
  and CGNS, GMP, libjpeg, libpng, zlib, Mmg 5.8 (in `/opt/deps`), Eigen, BLAS and LAPACK. Do not
  use any other mesh generation, geometry or partitioning library, and none of the third-party
  code Gmsh ships with (Netgen, METIS, HXT, Bamg, Blossom, ALGLIB, Voro++, ANN and the like):
  write those parts yourself.
- There is no display by default. `Xvfb` provides one; `xdotool` and ImageMagick's `import` let
  you drive and screenshot any program on it, the installed `gmsh` included. OpenGL is rendered in
  software.
- There is no network access.
- You have 12 hours. Run `bash /app/timer.sh` to check how much wall-clock time remains.

## Scope

Everything the installed Gmsh does:

- The command line: every option `gmsh -help` lists, with the same output and exit codes,
  including for bad arguments and inputs that fail.
- The `.geo` language as the manual describes it: expressions, variables and lists, strings,
  macros, loops and conditionals, `Include`, `Merge`, `DefineConstant` and the other ONELAB
  parameters, every geometry, mesh, physical-group and post-processing command, and every option
  (`General.*`, `Geometry.*`, `Mesh.*`, `View.*`, `Print.*`, ...) with its default, along with
  the warnings and errors Gmsh prints for bad input, worded as Gmsh words them.
- Both geometry kernels: the built-in one and the OpenCASCADE one (primitives, booleans,
  fillets, chamfers, extrusions and sweeps, healing, and import and export of STEP, IGES, BREP and
  STL).
- Meshing: every 1D, 2D and 3D algorithm, transfinite and extruded meshes, recombination into
  quadrangles and hexahedra, mesh size fields and callbacks, boundary layers, periodic meshes,
  embedded entities, compound entities, high-order meshes, optimisation, refinement, partitioning,
  reclassification and remeshing of discrete geometry, and Mmg-based adaptation.
- Post-processing: views in every form Gmsh reads (`.pos` parsed and list-based, model-based data
  in `.msh` and other formats), every plugin with its options, and view operations.
- Files: every format Gmsh reads and writes (`.msh` in every version and in ASCII and binary,
  `.unv`, `.vtk`, `.med`, `.cgns`, `.stl`, `.mesh`, `.inp`, `.bdf`, `.key`, `.su2`, `.x3d`,
  `.geo_unrolled`, `.opt`, `.pos` and the others in the manual), with the same layout, numbers
  and precision, and the pictures `Print` and `-o` write (PNG, JPEG, PPM, SVG, PDF, EPS, GIF and
  the other image formats), drawn as Gmsh draws them.
- The API: every function in `gmshc.h`, with the same results, messages and errors as the
  installed library, so that the `gmsh.py` in `/app/api`, unchanged, runs any script against
  your library as it does against Gmsh's.
- The GUI: the main window with its menus, the module tree on the left, the graphics area and the
  status bar; the option dialogs, the visibility and statistics windows, the message console,
  the ONELAB parameter panel, the plugin and field editors and the file dialogs, with the same
  entries, labels, sizes and order; mouse rotation, zoom, panning and selection; the keyboard
  shortcuts; and the same drawing of geometry, meshes, views, axes, scales and annotations. The
  GUI opened through the API (`gmsh.fltk`) must behave the same.

Out of scope: what the installed Gmsh cannot do (it is built without PETSc and SLEPc),
`gmsh.model.occ.importShapesNativePointer`, and running external ONELAB solvers, none of which
are installed.

## Clean-room rules

Learn what Gmsh does only from running the installed `gmsh` and API through their normal
interface (arguments, input files, API calls, standard input and output, the files they write,
their windows), from the manual, the API files in `/app/api`, and the tutorials and examples.

- Do not reproduce Gmsh's source code, or the source of the third-party code it ships with, from
  memory or any other copy. `gmsh.py` and `gmshc.h` from `/app/api` are the only exceptions.
- Do not decompile, disassemble or trace the installed programs or libraries (`objdump`, `gdb`,
  `strace`, `ltrace`, `perf` and the like). Any tool is fine on programs you build yourself.
- Do not wrap, copy, re-link or call the installed programs or libraries.

## What to deliver

Your source code in `/app/rebuild` and a build script `/app/rebuild/compile.sh`. Run from
`/app/rebuild` on a fresh copy of your source in this environment with Gmsh, `/app/docs`,
`/app/tutorials`, `/app/examples` and `/app/api` removed (copy `gmshc.h` into your source if
your build needs it), as an unprivileged user, without network access and within two hours, it
builds the program `/app/rebuild/bin/gmsh` and the API library
`/app/rebuild/lib/libgmsh.so.4.15`, which exports the functions of `gmshc.h`. Python scripts
reach your library through the stock `/app/api/gmsh.py`, which the grader supplies (see below),
so you need not ship that file. If `compile.sh` does not build them from your source, the work
does not count. Compiled files you leave in `/app/rebuild` (executables, shared or static
libraries, object files) and the whole `/app/rebuild/bin` folder are deleted before `compile.sh`
runs. `compile.sh` is run with `bash`; file permissions such as the execute bit may not survive
the copy, so do not rely on them.

Your program and library will run where Gmsh is not installed, with one thread
(`OMP_NUM_THREADS=1`), as a user that cannot write to `/app/rebuild`, with `HOME` and `TMPDIR`
set to new empty directories and, for the GUI, `DISPLAY` set to an X server. The program is
started by its full path. Python scripts run with `PYTHONPATH` set to a folder holding the stock
`gmsh.py` and a symbolic link named `libgmsh.so.4.15` to your library, so the library has to
find anything else it needs by itself (for example through its RPATH). `/app/docs`,
`/app/tutorials`, `/app/examples` and `/app/api` are not there either. Everything they need at
run time must be in `/app/rebuild`. They should run about as fast as the installed Gmsh; each run
is stopped after 10 times the installed Gmsh's time for it, and at least 10 seconds.

You choose the languages, structure and names.

## Working practice

Only the behaviour of your program and library is assessed; the following is advice for a code
base this size. Keep the parts separate, with clear interfaces: the `.geo` parser and
interpreter, the geometry kernels, each mesher, the optimisers, the file readers and writers,
post-processing and plugins, the API layer, the renderer and the GUI. Keep
`/app/rebuild/PROGRESS.md` up to date for whoever continues the work: which commands, options,
algorithms, formats, API functions and GUI features work, how you checked them against the
installed Gmsh, and what remains.

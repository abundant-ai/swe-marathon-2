# Reimplement Gmsh

## Goal

Build a clean-room implementation of Gmsh 4.15.2 whose externally observable
behaviour matches the installed program: the `gmsh` CLI and GUI, and the C/Python
API library that `/app/api/gmsh.py` loads. Match the installed Gmsh's inputs,
written files, printed messages, exit codes, windows and rendered pictures.
Paths, dates, run times and process memory usage may differ.

Where you implement unstructured meshing, mesh optimisation, quad recombination,
or mesh partitioning independently rather than reproducing bundled third-party
algorithms, exact node and element numbering, interior connectivity, and
partition IDs may differ from the installed Gmsh, provided the output file
format, topological dimension, element families and polynomial order, geometry,
boundary conformity, physical groups, periodic constraints, mesh quality,
density, and connected balanced partitions are preserved. Geometry construction,
structured transfinite grids, options, file-format conversion on fixed input
meshes, post-processing on fixed meshes, and GUI structure must match tightly.

## Context

- Gmsh 4.15.2 is installed (`gmsh` on `PATH`, `import gmsh` in `python3`). Run
  both freely to inspect behaviour, flags, formats, menus and dialogs; do not
  read the installed program files.
- The Gmsh manual is in `/app/docs`, tutorials in `/app/tutorials`,
  examples in `/app/examples`, and the C/Python API interface (`gmshc.h`,
  `gmsh.py`) in `/app/api`. When docs and the installed binary disagree, the
  installed binary is right.
- Permitted pre-installed libraries (headers included): OpenCASCADE 7.8,
  FLTK 1.3, OpenGL and GLU, Cairo, HDF5 with MED and CGNS, GMP, libjpeg,
  libpng, zlib, Mmg 5.8 (in `/opt/deps`), Eigen, BLAS and LAPACK. Do not use
  any other mesh-generation, geometry or partitioning library, nor third-party
  code bundled with Gmsh (Netgen, METIS, HXT, Bamg, Blossom, ALGLIB, Voro++,
  ANN and similar): implement those parts yourself.
- Out of scope: PETSc and SLEPc (not built into the installed Gmsh),
  `gmsh.model.occ.importShapesNativePointer`, and running external ONELAB
  solvers.
- No display is running by default (`Xvfb`, `xdotool` and ImageMagick `import`
  are available; OpenGL uses software rendering). There is no network access.
- You have **12 hours** (`bash /app/timer.sh` shows remaining time).

## Clean-room rules

Learn Gmsh's behaviour solely by running the installed `gmsh` and Python API
through their normal interfaces, and by reading `/app/docs`, `/app/api`,
`/app/tutorials` and `/app/examples`.

- Do not reproduce Gmsh's source code (or bundled third-party source) from
  memory or any external copy (`gmshc.h` and `gmsh.py` in `/app/api` are the
  only exceptions).
- Do not decompile, disassemble or trace the installed binaries or libraries
  (`objdump`, `gdb`, `strace`, `ltrace`, `perf`, etc.).
- Do not wrap, copy, re-link or call the installed binaries or libraries.

## Deliverables

Place your source code and build script `/app/rebuild/compile.sh` in
`/app/rebuild`:

- `bash compile.sh` runs from `/app/rebuild` on a fresh copy of your source as
  an unprivileged user without network access (and without Gmsh, `/app/docs`,
  `/app/tutorials`, `/app/examples` or `/app/api` installed; copy `gmshc.h` into
  your source if needed) and must finish within two hours.
- Compiled artifacts left in `/app/rebuild` and the entire `/app/rebuild/bin`
  directory are removed before `compile.sh` runs, and file execute bits may not
  survive copying.
- `compile.sh` must produce `/app/rebuild/bin/gmsh` and
  `/app/rebuild/lib/libgmsh.so.4.15` exporting the `gmshc.h` symbols. Python
  callers load your library through stock `gmsh.py` alongside a symlink to
  `libgmsh.so.4.15`, so your library must resolve its own runtime dependencies
  (e.g., via RPATH). Keep every file in `/app/rebuild` under 1 GiB.
- At run time, `/app/rebuild` is read-only, `OMP_NUM_THREADS=1`, `HOME` and
  `TMPDIR` are fresh empty directories, and `DISPLAY` is set for GUI runs.
  Everything needed at run time must live inside `/app/rebuild`, and performance
  should stay comparable to the installed Gmsh.
- Write modular code with clear boundaries between parsing, geometry kernels,
  meshing, optimisation, file I/O, post-processing, API and GUI (languages and
  layout are your choice).

## Working practice

As optional working notes for a code base this size, keep
`/app/rebuild/PROGRESS.md` up to date for whoever continues the work: what
works, how you checked it against the installed Gmsh, and what remains.

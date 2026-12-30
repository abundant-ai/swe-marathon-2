# Reimplement Blender

## Goal

Build a new implementation of Blender 4.3.2 from scratch whose externally observable behaviour
matches the installed program: the `blender` executable, its command line, its embedded Python
runtime (`bpy` and its standard submodules), the `.blend` file format, modelling, modifiers,
nodes, animation, physics, shading, compositing, video sequence editing, all three built-in
render engines (Cycles CPU, EEVEE and Workbench), file importers and exporters, and the
graphical user interface. It should accept every input the installed Blender accepts, write the
same files and scene data, print matching messages and exit codes, and draw matching renders
and windows. Run times, memory reports, timestamps, build strings, temporary paths and internal
`.blend` memory-block pointer values may differ; individual commands should finish within a
reasonable multiple of the installed program's runtime (at least 60 seconds and up to 30 minutes
per invocation).

Blender is a 3D creation suite. It stores scenes in `.blend` datablock archives, edits meshes,
curves, surfaces, grease pencil objects, armatures, lights and cameras through interactive tools
and Python scripts, evaluates procedural modifier and node graphs, animates and simulates scenes,
composites and edits video sequences, imports and exports 3D and media formats, and renders
images and animations through ray-traced and OpenGL engines.

## Context

- Blender 4.3.2 is installed and `blender` is on `PATH`. You can run it as often as you like,
  both headless (`-b`) and with a display, but you cannot read the installed binary or its
  bundled Python scripts.
- Blender 4.3's offline HTML User Manual is in `/app/docs/manual` and its Python API Reference
  is in `/app/docs/python_api`. Where the documentation and the installed program disagree, the
  installed program is right.
- Static non-code assets (fonts, OpenColorIO colour-management configuration and LUTs, studio
  lights, matcaps, icons and themes) are in `/app/resources/datafiles`. You may read these files
  and ship them with your rebuild.
- These libraries are installed with their headers and you may use them: Python 3.13 and NumPy,
  X11 (`libx11`, `libxi`, `libxfixes`, `libxrandr`, `libxxf86vm`), OpenGL and Mesa (`libepoxy`,
  `libgl`), FreeType, Fontconfig, OpenAL, libsndfile, SDL2, FFmpeg (`libavcodec`, `libavformat`,
  `libavutil`, `libswscale`, `libavdevice`, `libavfilter`), OpenImageIO, OpenColorIO, OpenEXR,
  libpng, libjpeg, libtiff, libwebp, OpenJPEG, libpotrace, pugixml, Eigen, FFTW3, GMP, TBB,
  jemalloc, Boost (`filesystem`, `iostreams`, `locale`, `regex`, `thread`), zlib, zstd, lzma and
  lzo2.
- Write the 3D core yourself: `.blend` reading and writing, mesh and curve modelling (`BMesh`,
  booleans, bevel, subdivision, remeshing), modifiers, Geometry Nodes, Shader Nodes, Compositor
  Nodes, animation and rigging, physics solvers, Cycles CPU ray tracing and BVH traversal,
  Workbench and EEVEE rendering, the `bpy` Python API, the 3D scene importers and exporters, and
  the UI. Do not use Embree, OpenSubdiv, OpenVDB, Bullet, QuadriFlow, Mantaflow, Ceres, Draco,
  CGAL, Assimp, tinyobjloader, cgltf or any other third-party 3D kernel, ray tracer, physics
  engine or 3D scene I/O library.
- There is no display by default. `Xvfb` provides one; `xdotool`, `xclip` and ImageMagick's
  `import` let you drive and screenshot any program on it, the installed `blender` included.
  OpenGL 4.5 Core Profile is rendered in software via Mesa `llvmpipe`.
- There is no network access.
- You have 12 hours. Run `bash /app/timer.sh` to check how much wall-clock time remains.

## Scope

Everything the installed Blender 4.3.2 does:

- **Command line:** every option `blender --help` lists (`-b`/`--background`, `--factory-startup`,
  `-y`/`-Y` autoexec controls, `-f`/`-a`/`-s`/`-e`/`-j`/`-o`/`-F`/`-x` rendering options,
  `-E`/`--engine`, `-t`/`--threads`, `-P`/`--python`, `--python-expr`, `--python-exit-code`,
  `--python-console`, `--`, `--window-geometry`, `-noaudio`, `--version`, `--help`, and the
  rest), including exit codes and error messages for invalid flags, missing files and failing
  scripts.
- **`.blend` files and datablocks:** reading and writing Blender 4.3 `.blend` files (including
  compressed `.blend` files and legacy file versioning that Blender 4.3 opens), preserving
  datablock types, ID properties, collections, packing, library linking and overrides so that
  `.blend` files written by your implementation open cleanly in Blender 4.3 with matching scene
  state and vice versa.
- **Python API (`bpy`):** `bpy.data`, `bpy.context`, `bpy.ops` operators, `bpy.types` RNA types
  and properties, `bpy.props`, `bpy.utils`, `bpy.path`, `bpy.app`, `bpy.msgbus`, `bmesh`,
  `mathutils`, `idprop`, `blf`, `gpu`, `imbuf` and `aud`, including custom classes registered via
  `bpy.utils.register_class`, driver expression evaluation (with restricted mode enforced by
  default) and `--python-exit-code` propagation.
- **Modelling, geometry and modifiers:** mesh primitives and `BMesh` edit operations (extrude,
  inset, bevel, loop cut, knife, bridge, dissolve, subdivide, merge, triangulate, normals,
  UV unwrapping, validation), curves, surfaces, metaballs, text objects, Grease Pencil v3, and
  all built-in modifiers (Generate, Deform, Edit and Physics stacks) evaluated through the
  dependency graph.
- **Node systems:** Geometry Nodes (including fields, attributes, instances, simulation zones
  and node groups), Shader Nodes (`Principled BSDF` and all built-in BSDF, texture, math, color
  and vector nodes for materials and worlds) and Compositor Nodes.
- **Animation, rigging and physics:** keyframes, F-Curves (interpolation, handles, extrapolation,
  modifiers), Actions, NLA strips, Drivers, Object and Bone Constraints, Armatures (FK, IK,
  skinning, weight painting, symmetrize) and built-in simulations (rigid body, cloth, soft body,
  particles, ocean and dynamic paint).
- **Rendering, colour management and VSE:** Cycles on CPU (deterministic with fixed seed and
  `--threads 1`), Workbench, EEVEE (OpenGL 4.3+ Core Profile), Freestyle line rendering,
  OpenColorIO view transforms (AgX, Filmic, Standard), render layers/passes, the Video Sequence
  Editor, and all image and video outputs (`PNG`, `JPEG`, `JPEG2000`, `BMP`, `TARGA`, `TIFF`,
  `WEBP`, `HDR`, `OPEN_EXR`, `OPEN_EXR_MULTILAYER`, `DPX`, `CINEON`, `FFMPEG`).
- **Scene import and export:** Wavefront OBJ/MTL, STL (ASCII and binary), PLY (ASCII and binary),
  glTF 2.0 / GLB, FBX and SVG (curve and Grease Pencil).
- **Graphical user interface:** the default Layout and workspace tabs (Modeling, Sculpting,
  UV Editing, Texture Paint, Shading, Animation, Rendering, Compositing, Geometry Nodes,
  Scripting), top menu bar (`File`, `Edit`, `Render`, `Window`, `Help`), 3D Viewport with
  navigation, selection, Object/Edit/Sculpt modes, toolbar (`T`), sidebar (`N`), header shading
  and overlay controls, Outliner, Properties editor tabs, Timeline, Shader/Geometry Node editors,
  UV Editor, Python Console, Preferences, File Browser dialogs, keyboard shortcuts and status bar.

Out of scope: GPU compute devices for Cycles (CUDA, OptiX, HIP, oneAPI, Metal), OpenImageDenoise
(OIDN), Open Shading Language (OSL), OpenVDB and Mantaflow fluid/smoke simulations, USD, Alembic,
OpenXR/VR, NDOF 3D mice, Wayland, online extension repositories and network features—none of which
are enabled or reachable in this environment.

## Clean-room rules

Learn what Blender does only by running the installed `blender` through its normal interfaces
(command-line arguments, `.blend` and media files, Python scripts, standard output/error, files
it writes and its GUI windows), from `/app/docs` and from the static assets in
`/app/resources/datafiles`.

- Do not reproduce Blender's source code, bundled Python scripts or bundled third-party code from
  memory or any other copy.
- Do not decompile, disassemble, dump memory from or trace the installed program (`objdump`,
  `gdb`, `strace`, `ltrace`, `perf`, `ctypes` memory reads, bytecode extraction and the like).
  Any debugging tool is fine on programs you build yourself.
- Do not wrap, copy, re-link or call the installed program or its libraries.

## What to deliver

Put your source code in `/app/rebuild` and a build script `/app/rebuild/compile.sh`. Run from
`/app/rebuild` on a fresh copy of your source in this environment with Blender, `/app/docs` and
`/app/resources` removed, as an unprivileged user, without network access and within two hours,
`compile.sh` must build `/app/rebuild/bin/blender`. Copy any static assets from
`/app/resources/datafiles` that your build uses into `/app/rebuild` beforehand. Compiled files
left anywhere in `/app/rebuild` (executables, shared or static libraries, object files, Python
`.pyc`/`.so` extensions) and `/app/rebuild/bin` are removed before `compile.sh` runs, so keep no
source files inside `/app/rebuild/bin`. `compile.sh` is run with `bash`; do not rely on execute
bits surviving file copies. Keep every file in `/app/rebuild` under 1 GiB, including build
outputs.

Your program will run where Blender is not installed, with `--threads 1` (and `OMP_NUM_THREADS=1`,
`LP_NUM_THREADS=1`), as a user that cannot write to `/app/rebuild`, with `HOME` and `TMPDIR` set
to fresh empty directories and, for OpenGL and GUI runs, `DISPLAY` set to an X server with
`LIBGL_ALWAYS_SOFTWARE=1`. It is invoked by its full path (`/app/rebuild/bin/blender`). Everything
it needs at run time must live inside `/app/rebuild` and be located relative to the binary without
external environment setup.

Implementation languages, build system and internal structure are unrestricted; separating
subsystems (`.blend` I/O and datablock storage, the dependency graph, geometry and modifiers, node
evaluation, animation and physics, the Python `bpy` runtime, importers and exporters, each render
engine, and the window manager and UI) is recommended to help you iterate safely.

Optionally maintain `/app/rebuild/PROGRESS.md` as a development log (which CLI options, `bpy`
modules, modifiers, nodes, file formats, render engines and UI workflows work, how you checked them
against the installed Blender, and what remains). Use the full 12-hour window to keep extending
subsystems, fixing discrepancies, and testing outputs against the installed `blender` rather than
stopping after an initial prototype.

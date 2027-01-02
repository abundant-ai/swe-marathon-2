# Reimplement SolidCraft

## Goal

Build a clean-room implementation of SolidCraft 0.77.0 from scratch whose externally observable
behavior matches the installed program: the parametric B-rep geometry and constraint solver, the
command registry and feature timeline, every file format it reads and writes, the 2D engineering
drawings, the viewport and studio rendering, the CLI, the MCP server, Python SDK compatibility,
and the desktop GUI.

SolidCraft is a parametric 3D CAD application. Designs are built from constrained sketches,
unit-aware parameters, and an editable feature timeline producing exact B-rep solids, surfaces,
sheet metal parts, weldment frames, assemblies, 2D drawings, and rendered images. Every action is
a typed command callable from the desktop UI, the CLI, command scripts, or the built-in MCP server.

## Context

- SolidCraft 0.77.0 is installed as `/usr/local/bin/solidcraft` (desktop application, also accepts
  `--cli`) and `/usr/local/bin/solidcraft-cli` (headless CLI). You may run them as often as you
  like, from the command line, through MCP, or on a virtual display, but you may not read either
  executable.
- Offline user documentation, built-in modeling skills, command guides, and starter examples
  are in `/app/docs` and `/app/examples`. You may read them. Where the documentation and the
  installed program disagree, the installed program is right.
- You may use general-purpose platform, UI, graphics, math, serialization, image, compression,
  scripting, and WebAssembly runtime libraries (for example `wgpu`, `egui`, `winit`, Qt, SDL,
  OpenGL/Vulkan, `serde`, `glam`/`nalgebra`, Eigen, `zip`, `png`, QuickJS, Rhai, Wasmtime,
  FreeType/HarfBuzz).
- You must write the CAD geometry, constraint solving, and CAD file interchange yourself: the 2D/3D
  sketch constraint solver, exact B-rep/NURBS solid and surface kernel, booleans, fillets,
  chamfers, shells, sweeps, lofts, threads, sheet-metal bend/unfold rules, HLR projection, and
  STEP/IGES/DXF/3MF/STL/OBJ/glTF/OpenUSD/URDF/FreeCAD/Rhino CAD codecs. Do not link, embed, or
  copy existing CAD/B-rep/CSG/exchange kernels or libraries (`solidcore`, `cadmpeg`, OpenCASCADE /
  OCCT, CGAL, Manifold, Clipper2, `truck`, `fornjot`, `csgrs`, Assimp, OpenUSD, STEPcode,
  `libdxfrw`, `lib3mf`, or similar).
- There is no display by default. `Xvfb`, `openbox`, `xdotool`, `xclip`, and ImageMagick's
  `import` are installed so you can drive and screenshot GUI windows, including the installed
  SolidCraft. Software Vulkan (`llvmpipe`) and OpenGL are provided by Mesa.
- There is no network access.
- You have 12 hours. Run `bash /app/timer.sh` to check how much wall-clock time remains.

## Scope

Implement the installed SolidCraft 0.77.0 behavior across its local desktop, CLI, and MCP
surfaces:

- **Command registry and CLI (`solidcraft-cli` and `solidcraft --cli`):** Support the subcommands
  listed by `solidcraft-cli --help` (`run`, `eval`, `check`, `script`, `textconv`,
  `export-snapshot`, `snapshot`, `thumbnail`, `render`, `exec`, `commands` including `--schemas`
  and `--id`, `recipe`, `oracle`, `kernel-cases`, `mcp`, `plugin check|test|precompile`, `skill`,
  `gpu`, `icon`, `licences`, `crashes`) and the command registry reported by `solidcraft-cli
  commands`, with matching JSON parameter schemas, structured results, exit codes, and error
  messages (including `--param-check`, `--param`, `--params-file`, `--quality`, `--chord`,
  `--flat-faces`, `--curved-faces`, `--purpose`, `--validation`, `--allow-errors`,
  `--fail-on-import-warnings`, and `--fail-on-missing-fonts`).
- **Parametric sketches and constraints:** 2D and 3D sketches on standard planes, construction
  planes, and body faces; lines, arcs, circles, ellipses, splines, rectangles, slots, and
  polygons; geometric and dimensional constraints solved to exact degrees of freedom (`dof = 0`);
  sketch patterns, projections, and DXF/SVG export.
- **Part, surface, sheet-metal, plastic, form, and weldment modelling:** Unit-aware parameters and
  expressions (`mm`, `in`, `deg`, formulas), configuration tables, and an editable feature timeline
  with rollback, suppression, reordering, checkpoints, and automatic recomputation on parameter
  changes. Solid features (primitives, extrude, revolve, sweep, loft, fillet, chamfer, shell,
  draft, holes, modelled/cosmetic threads, booleans, split, patterns, mirror), surfaces (patch,
  boundary, offset, trim, stitch, thicken, midsurface), freeform SubD forms, sheet metal (base,
  edge, and path flanges, hems, tabs, unfold/refold, flat pattern DXF and bend tables), plastic
  features (bosses, lips, grooves, snap fits), and weldment frames (structural profiles, miters,
  copes, gussets, end caps, weld beads).
- **Assemblies, motion, and inspection:** Multi-component hierarchy and occurrences, rigid and
  kinematic joints, gears and cams, motion traces, contact sets, exploded views, bills of
  materials, mass/volume/surface-area/bounding-box/inertia measurements (`eval` and `measure`),
  `body_topology`, interference detection, wall thickness, hole inspection, draft/curvature
  analysis, tolerance stacks, and 3D PMI annotations.
- **2D engineering drawings:** Drawing sheets, orthographic base/projected/section/detail views
  with hidden-line removal, dimensions, GD&T frames, balloons, tables, title blocks, and export
  to PDF, SVG, DXF, and PNG.
- **File formats:** Native `.sc` design containers (read, write, round-trip, and `textconv`);
  import and export of STEP, IGES, STL, OBJ, 3MF, GLB (binary glTF), and OpenUSD
  (`.usda`/`.usdz`, interchange and distribution); export of URDF; import of FreeCAD and Rhino files.
- **Viewport snapshots and rendering:** Deterministic CPU and software-GPU viewport snapshots
  (including camera presets and section planes), thumbnails, and studio product rendering with
  materials, appearances, studio lighting, and HDR environments.
- **MCP server, scripting, plugins, and Python SDK compatibility:** JSON-RPC 2.0 MCP server over
  stdio (`mcp --headless`, `mcp --connect 127.0.0.1:PORT`) and local Streamable HTTP
  (`mcp --http ADDR --http-info-file PATH` with bearer token, rejecting requests with missing or
  invalid tokens and becoming ready within 30 seconds), exposing the same MCP tools
  (`find_commands`, `call_command`, `batch`, `run_script`, `inspect_design`, `measure`,
  `body_topology`, `screenshot`, `conjure_mode`, `pending`, `skill_reference`), sandboxed
  TypeScript `run_script` execution with automatic rollback on failure, and sandboxed WebAssembly
  plugin validation/execution (`plugin.*`). The unmodified Python client (`import solidcraft`)
  must work when pointed at your CLI via `SOLIDCRAFT_CLI`.
- **Desktop GUI (`solidcraft`):** Window launch on X11 displays (`1280×800`, remaining cleanly
  laid out with all required controls reachable down to `940×940` windows; `--sample`,
  `--control PORT`, `--new-instance`, `--view`, `--read-only`, file arguments), workspace
  switcher (`Design`, `Drawing`, `Render`), ribbon tabs (`Model`, `Surface`, `Assemble`, `Insert`,
  `Inspect`, `Annotate`, `Manage`, `View`, `Sheet Metal`, `Weldments`), Browser tree, interactive
  3D viewport with ViewCube and navigation bar, History timeline, Parameters dialog with live
  recomputation, Command Search (`S`), File Open/Save/Export, live `--control` TCP bridge for
  bridged MCP sessions, and persisted user settings.

Out of scope: anonymous usage telemetry, automatic update checks, Workshop cloud links
(`solidcraft://`), remote LLM API calls from the in-app Agent Chat panel, downloading plugins from
GitHub, uploading crash reports, launching external 3D-printer slicers, physical 3Dconnexion
SpaceMouse drivers, the WebAssembly browser app (`solidcraft-web`), and macOS QuickLook.

## Clean-room rules

Learn how SolidCraft behaves only by running the installed binaries through their normal
interfaces (CLI arguments, JSON scripts, MCP, desktop GUI, file inputs/outputs) and by reading
`/app/docs` and `/app/examples`.

- Do not reproduce SolidCraft's or SolidCore's source code from memory or any copy.
- Do not decompile, disassemble, or trace the installed binaries (`objdump`, `nm`, `strings`,
  `gdb`, `strace`, `ltrace`, `perf`, or similar). You may use any tool on binaries you build.
- Running the installed binaries through their normal interfaces during discovery is permitted, but
  your submitted source code, `compile.sh`, and built executables must not wrap, copy, or invoke
  the installed binaries.

## What to deliver

Put your source code in `/app/rebuild` with a build script `/app/rebuild/compile.sh`. Run with
`bash /app/rebuild/compile.sh` from `/app/rebuild` on a fresh copy of your source, without
SolidCraft, `/app/docs`, `/app/examples`, or network access, within two hours, it must build:

- `/app/rebuild/bin/solidcraft`
- `/app/rebuild/bin/solidcraft-cli`

(Both may be separate binaries or `solidcraft-cli` may delegate to `solidcraft --cli`.) Any
assets, fonts, or resources your build needs at runtime must live inside `/app/rebuild` and be
located without external setup. Keep `/app/rebuild` source-only and self-contained:
`bash /app/rebuild/compile.sh` must build both binaries from scratch without relying on existing
`/app/rebuild/bin` contents, prebuilt executables, shared or static libraries, object files,
WebAssembly binaries, or preserved execute bits. Do not place source files under `/app/rebuild/bin`.

Your binaries will run without the installed SolidCraft present, as a user that cannot write to
`/app/rebuild`, with a fresh `HOME` directory and (for GUI workflows) `DISPLAY` pointed at an X
server. Keep runtime performance comparable to the installed SolidCraft across both ordinary parts
and large assemblies or feature ladders, and keep resident memory bounded (building within 24 GiB
RSS; parallel CLI invocations within 4 GiB RSS each; sequential performance and GUI sessions within
10 GiB RSS).

Write highly modular code with clear boundaries between the math/B-rep kernel, sketch constraint
solver, parametric document/timeline engine, CAD importers and exporters, 2D drawing/HLR engine,
renderer, MCP/scripting/plugin layer, CLI, and desktop GUI, with the CLI and GUI sharing one
core implementation. You choose the implementation languages, crate/module layout, and names.

You may optionally keep working notes in `/app/rebuild/PROGRESS.md` to track which command
namespaces, modeling features, file formats, MCP/Python interfaces, and GUI workflows are done and
what remains across sessions.

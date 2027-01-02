# blender-rebuild

Author notes; not shipped. Feasibility study and initial task design on branch `adnan/blender-rebuild`
(worktree `/Users/adnan/research/swe-marathon-2-blender`).

A ProgramBench-style ([arXiv 2605.03546](https://arxiv.org/abs/2605.03546)) full-fidelity clean-room
rebuild of **Blender 4.3.2** (GPL-2.0-or-later): the `blender` CLI, `.blend` binary datablock I/O,
embedded Python (`bpy`, `bmesh`, `mathutils`, `idprop`), modelling and modifiers, Geometry/Shader/Compositor
nodes, animation and rigging, built-in physics, Cycles CPU / Workbench / EEVEE Next rendering, VSE,
3D/media import and export, and the OpenGL graphical user interface. One step, 12 hours; draft brief
in `instruction.md`.

## Feasibility summary

**Verdict: Technically feasible and high-value, with two Blender-specific engineering challenges
that must be handled deliberately: embedded-Python lockdown and codebase scale.**

| Axis | Observed result (2026-12-19, `debian:trixie`, arm64 local + **amd64 Oddish v5**) | Assessment |
| --- | --- | --- |
| Target version & build | Blender `4.3.2` (`blender-4.3.2.tar.xz`, 71 MiB, sha256 `c8d6ad4e…`) builds natively against Debian Trixie system libraries with 2 Debian patches (`ffmpeg7`, `py313`) + `hardened.cc`; zero multi-GB precompiled SVN blobs required. | **Strong pass (verified on Oddish `amd64`)** |
| Oracle compile time | **Measured on Oddish `amd64` (8 CPUs, 32 GiB RAM, Ninja `-j8`): `1268 s` (21.1 min)** for full Release build + hardening (v4: `1351 s` / 22.5 min). Fits comfortably inside the 2 h `compile.sh` budget. Note: Unikraft rejects `memory_mb = 65536`; use `memory_mb = 32768`. | **Strong pass (verified)** |
| Offline documentation | Official Blender 4.3 HTML User Manual (296 MiB zip) and Python API Reference (74 MiB zip) both download directly from `docs.blender.org`. | **Strong pass** |
| Headless geometry & 3D I/O | On Oddish `amd64` (`setarch x86_64 -R`, `--threads 1`): OBJ, MTL, STL, PLY and GLB are **100 % byte-identical** across runs A and B; FBX has identical byte length (`126476 B`, differs in `CreationTimeStamp`). | **Strong pass (verified)** |
| Software rendering (`llvmpipe`) | Mesa 25.0.7 provides **OpenGL 4.5 Core Profile** under `Xvfb` (`LIBGL_ALWAYS_SOFTWARE=1`, `LP_NUM_THREADS=1`). On Oddish `amd64`, all three engines succeed with **pixel AE = 0** across runs A and B (`cycles.png`, `workbench.png`, `eevee.png`, ~50 s combined scene+3-engine run). | **Strong pass (verified)** |
| Interactive GUI (`Xvfb`) | Full 1280×800 Blender 4.3.2 GUI renders cleanly (`-noaudio --factory-startup --window-geometry 0 0 1280 800`); on Oddish `amd64` v5, **both** `GUI sidebar` (`265364 B`) and `GUI editmode` (`279777 B`) achieved **pixel AE = 0** across runs A and B. | **Strong pass (verified)** |
| `.blend` comparison | Repeated saves produce identical block counts and headers (`1215/1215` matching `(code, size, sdna, count)`), but payloads differ due to raw heap pointer addresses (`old` block pointers). Grade `.blend` outputs by cross-opening in gold Blender (`uid 10002`, `--disable-autoexec`) and comparing the canonicalized scene graph. | **Pass (needs structural comparator)** |
| Upstream test corpus | `tests/python/` has **67** registered `add_blender_test` suites plus Cycles, EEVEE Next, Workbench, Compositor, Sequencer, OpenGL draw and `ui_simulate/` suites, plus `tests/coverage/coverage.py`. On Oddish `amd64`, **11/14** self-contained suites passed in **0.84–5.10 s** each. Full `blender-test-data` is 2.28 GB (stage a pruned subset). | **Strong pass (verified)** |
| Gold lockdown (`--python`) | **Solved & verified 12/12 PASS on Oddish `amd64` (v5, reward `1.0`).** Two-phase C++ hardening (`scripts/gold/hardened.cc`, `apply_hardening.py`) with `2711` setgid binary, `0640 root:goldexec` scripts, `symbols_unix.map` `dlopen` export, pre-import of lazy addons, irreversible `setregid` + `PR_SET_DUMPABLE=0`, and C-level `PySys_AddAuditHook`. Blocks all 11 attack vectors (file read, `LD_PRELOAD`, `egid` leak, `/proc/self/*`, `ctypes`, custom `.so` C extensions, `dis`/`marshal`/`gc.get_referents`/`sys.settrace`, `bl_ui.__code__`/`inspect.getsource`, env/`HOME` startup injection, external `/proc/<pid>/*`) while preserving **100 % functional parity** with root gold (`OBJ`/`MTL`/`STL`/`PLY`/`GLB` byte-identical, `FBX` size-identical, Cycles `AE = 0`). | **Strong pass (verified 12/12)** |
| Codebase & coverage scale | `source/blender` 2.64 M LOC + `intern` 349k LOC + `scripts` 256k LOC (**3.25 M LOC** across 8,952 files; 83 modifiers, 28 constraints, 619 node types, 2,313 operators). Realistic line-coverage target on non-GPU C/C++ is **40–55 %** (>1 M exercised lines). | **Manageable** |

## Empirical probe details (2026-12-19)

All runtime probes ran inside a throwaway `debian:trixie` container (`blender 4.3.2+dfsg-2`,
Mesa 25.0.7 `llvmpipe`, Xvfb, xdotool, ImageMagick) on macOS arm64 (OrbStack). Probe artifacts
were cleaned after recording measurements to preserve host disk space.

### Codebase footprint (`blender-4.3.2.tar.xz`)

| Tree | Files | Lines | Key contents |
| --- | ---: | ---: | --- |
| `source/blender/` | 6,890 | 2,636,589 | `editors` 731k, `blenkernel` 357k, `draw` 221k, `makesrna` 188k, `blenlib` 179k, `nodes` 108k, `gpu` 95k, `freestyle` 88k, `python` 81k, `bmesh` 73k, `io` 69k, `compositor` 62k, `modifiers` 59k, `windowmanager` 55k, `makesdna` 51k, `blenloader` 40k, `imbuf` 31k, `geometry` 27k, `depsgraph` 24k, `sequencer` 20k, `animrig` 18k, `render` 18k |
| `source/creator/` | 6 | 4,070 | CLI argument parser and startup lifecycle (`WM_init` -> `ARG_PASS_FINAL`) |
| `intern/` | 1,323 | 349,205 | `cycles` 196k, `ghost` 56k, `libmv` 28k, `itasc` 13k, `dualcon` 11k, `opensubdiv` 8k, `mantaflow` 6k, `sky` 5k |
| `scripts/` | 733 | 256,225 | `addons_core` 130k (glTF, FBX, Cycles UI), `startup` 81k (`bl_ui`, `bl_operators`), `modules` 28k, `presets` 14k, `freestyle` 6.5k |
| `extern/` | 2,160 | 817,136 | Bundled third-party (`Eigen3`, `bullet2`, `quadriflow`, `audaspace`, `mantaflow`, `ceres`, `draco`, `gtest`) |
| `tests/` | 242 | 36,005 | Python test harness, GTests, `ui_simulate/`, `coverage/coverage.py` |

Installed binary and data footprint in Debian Trixie: `/usr/bin/blender` 76 MiB,
`/usr/share/blender/datafiles` 43 MiB (fonts, OCIO LUTs, studio lights, matcaps, icons, themes),
`/usr/share/blender/scripts` 17 MiB (741 `.py` files).

### Determinism measurements (`--threads 1`, `LP_NUM_THREADS=1`, `LIBGL_ALWAYS_SOFTWARE=1`)

- **Scene pipeline** (Subsurf-2 + Bevel + Boolean DIFFERENCE + Principled BSDF + Area light +
  keyframed rotation at frame 5 -> 8,314 verts, 16,536 edges, 8,224 polys):
  - `scene.obj` (1,063,793 B), `scene.mtl` (236 B), `scene.stl` (831,984 B), `scene.ply`
    (323,902 B), `scene.glb` (84,932 B): **byte-identical** across runs A and B.
  - `cycles.png` (320×240, 16 spp, `seed=42`, `use_denoising=False`): **pixel AE = 0** (PNG byte
    difference is only the embedded `Render Time` tEXt chunk).
  - `scene.blend` (551,148 B): identical byte length and `1215/1215` identical block headers;
    payload bytes differ in pointer fields.
- **Software OpenGL engines** (on the same scene under `Xvfb :99`):
  - `BLENDER_WORKBENCH`: `rc=0`, 2.06 s / 2.86 s, **pixel AE = 0**.
  - `BLENDER_EEVEE_NEXT`: `rc=0`, 16.99 s / 18.73 s (16 TAA samples), **pixel AE = 0**.
- **Interactive GUI** (`1280×800`, `-noaudio`, verified visually by inspecting captured PNGs):
  - Full viewport, default Cube/Camera/Light, Outliner, Properties, Timeline, `N` sidebar and
    `Tab` Edit Mode all render cleanly.
  - Note: `--noaudio` (double dash) is rejected by Blender and exits immediately; always use `-noaudio`.
  - Startup frame (`1_viewport`) differed when captured before first input/redraw settled;
    `3_editmode` achieved **pixel AE = 0** across runs A and B.

### Upstream Python test sample (self-contained suites)

| Suite | Exit | Wall time | Result |
| --- | ---: | ---: | --- |
| `bl_pyapi_idprop.py` | 0 | 0.90 s | 37 tests OK |
| `bl_pyapi_mathutils.py` | 0 | 1.49 s | 36 tests OK |
| `bl_pyapi_text.py` | 0 | 0.75 s | 5 tests OK |
| `bl_pyapi_bpy_path.py` | 0 | 0.97 s | 1 test OK |
| `bl_pyapi_bpy_utils_units.py` | 0 | 1.09 s | 2 tests OK |
| `bl_pyapi_prop_array.py` | 0 | 0.82 s | OK |
| `bl_keymap_validate.py` | 0 | 4.35 s | OK |

Suites requiring `-- --testdir /path/to/tests/data/...` (`bl_animation_fcurves.py`,
`bl_animation_keyframing.py`, `bl_node_field_type_inference.py`, `modifiers.py`, `geo_node_test.py`,
etc.) will be wired to a staged subset of `blender-test-data` in `/data` during harvest.

## Harvest & `gcovr` coverage measurements (Oddish `amd64`)

Measured with `scripts/harvest/make_harvest.sh` (Release + `-O1 --coverage` builds on 8 CPUs / 32 GiB RAM, `gcovr --merge-mode-functions=separate`, filtering `source/` and `intern/`):

| Harvest round | Oddish experiment / trial | Build config | Cases | Stable A/B | `rc=0` | Run time (8 CPUs) | Covered / Total executable lines |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| Round 1 | `a3110b4f` (`-0`) | Embree ON, OpenVDB ON | 290 | 286 (98.6 %) | 266 | 100 s | `gcovr` hit Cycles SIMD duplicate-function check (fixed in R2) |
| Round 2 | `624e068d` (`-3`) | Embree ON, OpenVDB ON | 606 | 603 (99.5 %) | 584 | 141 s | `299,237 / 892,449` (**33.5 %**; upstream baseline 24.1 %) |
| Round 3 | `dbd2e045` (`-5`) | Production flags (`WITH_CYCLES_EMBREE=OFF`, `WITH_OPENVDB=OFF`, static OpenSubdiv 3.6.0) | 610 | 605 (99.2 %) | 602 | 128 s | `309,388 / 889,916` (34.8 % overall; 38.6 % excl. `makesrna`; upstream baseline 23.9 %) |
| **Round 4** | **`e50ccfa6` (`-7`)** | **Production flags + split granular families (23 families, every family ≥ 3 cases)** | **653** | **650 (99.5 %)** | **648** | **135 s** | **`311,529 / 889,916` (35.0 % overall; 38.8 % excl. build-time `makesrna`; 49.5 % `intern/`; upstream baseline 23.7 %)** |

### Per-subsystem `gcovr` line coverage (Round 4, `e50ccfa6`)

| Subsystem | Upstream only | Upstream + Harvested | Gain |
| --- | ---: | ---: | ---: |
| `intern/cycles` (CPU BVH2) | 57.2 % | **59.5 %** (`24,608 / 41,374`) | +2.3 pp |
| `intern/dualcon` | 0.0 % | **63.3 %** (`1,045 / 1,652`) | +63.3 pp |
| `intern/slim` (UV minimum stretch) | 0.0 % | **56.7 %** (`565 / 996`) | +56.7 pp |
| `intern/sky` / `intern/eigen` / `intern/mikktspace` | 39–80 % | **89.1 % / 90.5 % / 78.6 %** | +10–50 pp |
| `intern/opencolorio` | 28.0 % | **49.1 %** (`479 / 976`) | +21.1 pp |
| `intern/opensubdiv` | 45.9 % | **46.2 %** (`664 / 1,438`) | +0.3 pp |
| `intern/itasc` | 1.3 % | **46.2 %** (`1,586 / 3,432`) | +44.9 pp |
| `intern/rigidbody` | 6.1 % | **34.0 %** (`195 / 573`) | +27.9 pp |
| `intern/ghost` | 1.8 % | **31.3 %** (`1,170 / 3,735`) | +29.5 pp |
| `source/blender/functions` | 71.7 % | **71.7 %** (`2,159 / 3,012`) | — |
| `source/blender/depsgraph` | 65.3 % | **68.9 %** (`5,203 / 7,551`) | +3.6 pp |
| `source/blender/geometry` | 47.8 % | **65.5 %** (`6,795 / 10,373`) | +17.7 pp |
| `source/blender/blenfont` | 35.1 % | **64.5 %** (`1,370 / 2,124`) | +29.4 pp |
| `source/blender/ikplugin` | 18.6 % | **63.4 %** (`725 / 1,144`) | +44.8 pp |
| `source/blender/bmesh` | 52.9 % | **59.5 %** (`13,223 / 22,241`) | +6.6 pp |
| `source/blender/nodes` | 54.9 % | **56.5 %** (`25,307 / 44,764`) | +1.6 pp |
| `source/blender/gpu` | 0.3 % | **56.3 %** (`7,423 / 13,182`) | +56.0 pp |
| `source/blender/blenlib` | 47.3 % | **55.6 %** (`19,252 / 34,646`) | +8.3 pp |
| `source/blender/blenloader` | 48.7 % | **54.2 %** (`9,139 / 16,855`) | +5.5 pp |
| `source/creator` | 22.8 % | **49.3 %** (`630 / 1,278`) | +26.5 pp |
| `source/blender/io` | 0.0 % | **44.7 %** (`2,041 / 4,561`) | +44.7 pp |
| `source/blender/draw` | 0.4 % | **44.0 %** (`20,651 / 46,897`) | +43.6 pp |
| `source/blender/modifiers` | 27.6 % | **43.2 %** (`9,800 / 22,680`) | +15.6 pp |
| `source/blender/blenkernel` | 35.1 % | **42.3 %** (`51,097 / 120,661`) | +7.2 pp |
| `source/blender/python` | 30.7 % | **36.6 %** (`7,571 / 20,685`) | +5.9 pp |
| `source/blender/windowmanager` | 17.9 % | **35.1 %** (`5,897 / 16,823`) | +17.2 pp |
| `source/blender/compositor` | 24.5 % | **33.9 %** (`5,783 / 17,075`) | +9.4 pp |
| `source/blender/imbuf` | 16.4 % | **33.3 %** (`3,702 / 11,107`) | +16.9 pp |
| `source/blender/render` | 20.1 % | **33.2 %** (`1,933 / 5,820`) | +13.1 pp |
| `source/blender/freestyle` | 5.2 % | **31.1 %** (`5,794 / 18,614`) | +25.9 pp |
| `source/blender/animrig` | 29.7 % | **30.5 %** (`980 / 3,217`) | +0.8 pp |
| `source/blender/sequencer` | 15.8 % | **27.4 %** (`2,119 / 7,731`) | +11.6 pp |
| `source/blender/editors` | 12.3 % | **21.7 %** (`60,663 / 279,939`) | +9.4 pp |
| **TOTAL (`source/` + `intern/`)** | **23.7 %** | **35.0 % (`311,529 / 889,916`)** | **+11.3 pp (+100,663 lines)** |

## Production task architecture and case families

Follows the `gmsh-rebuild` / `openscad-rebuild` architecture:
- **Live-gold differential grading** in a separate verifier container (`/opt/gold` root-only `0700`,
  submission built from `/app/rebuild/compile.sh` as `uid 10001` with network blocked by user
  namespace / seccomp, graded as `uid 10001` with `--threads 1`, `OMP_NUM_THREADS=1`,
  `LP_NUM_THREADS=1`).
- **Gold A + Gold B cross-check** per case, dropping unstable outputs (>3 % unstable = grader error).
- **Structural `.blend` verifier**: submission `.blend` files are opened by gold Blender running
  as `uid 10002` with `--disable-autoexec` on a private copy, exporting a canonical JSON scene
  digest (datablock names, object transforms, evaluated mesh topology/coordinates, modifiers,
  material/geometry node graphs, F-Curves, cameras, lights, render settings) compared with
  numeric tolerance (`1e-5` relative / `1e-6` absolute).
- **Image comparison**: Cycles/Workbench/EEVEE/Compositor/VSE outputs compared pixel-wise after
  stripping PNG/EXR timing metadata (tolerating small floating-point ray-tracing drift across
  implementations, e.g. ≤ 0.5 % pixels differing by > 2 % luminance or calibrated SSIM/MAE for
  Monte Carlo Cycles renders—see open decisions below).

### Finalized case families (23 balanced deterministic families, 651 graded cases + 16-session CUA GUI stage)

| # | Family | Cases | Primary sources | What it covers |
| --- | --- | ---: | --- | --- |
| 1 | `cli` | 13 | Harvested CLI matrix | `--help`, `--version`, `-E help`, `-b`, `--factory-startup`, `-Y`, `--debug-value`, `--log-level`, `-f`/`-a`/`-s`/`-e`/`-j`/`-o`/`-F`, bad flags, missing files, `--python-exit-code` |
| 2 | `blend_io` | 4 | Generated `.blend` roundtrips + reference Zstd fixture | `.blend` save/load, on-disk Zstd compression verification, packed image pixel SHA-256 + reading a reference Zstd-compressed `.blend`, custom ID properties, collections, library linking & overrides (graded structurally via cross-open in gold as `uid 10002` with `-Y`) |
| 3 | `pyapi` | 5 | Split `bpy`/`mathutils`/`imbuf` cases | `Vector`/`Matrix`/`Euler`/`Quaternion`/`Color`, `noise`/`geometry`/`kdtree`/`bvhtree`, `PropertyGroup`/`CollectionProperty`/`EnumProperty`, `register_class` + custom `Operator`, `imbuf` load/resize/crop/write |
| 4 | `bmesh_edit` | 4 | Harvested BMesh, Edit Mode & UV/SLIM suites | All 10 mesh primitives, 21 `bmesh.ops` operators, Edit Mode mesh operators, UV projections + Angle-Based / Conformal / Minimum-Stretch (`intern/slim`) unwrap & pack |
| 5 | `modifiers_gen` | 25 | Per-modifier isolated sweeps | Array, Bevel (edge/vert), Boolean (Exact diff/union, Fast intersect), Build, Decimate (unsubdiv/planar), Edge Split, Mask, Mirror, Multires, Remesh (blocks/smooth/sharp), Screw, Skin, Solidify (simple/complex), Subsurf (Catmull-Clark/simple), Triangulate, Weld, Wireframe |
| 6 | `modifiers_def` | 21 | Per-modifier isolated sweeps | Cast (sphere/cyl), Simple Deform (twist/bend/taper/stretch), Displace (clouds/voronoi), Smooth, Laplacian/Corrective Smooth, Wave, Shrinkwrap (nearest/project), Lattice, Curve Deform, Warp, Weighted Normal, Normal Edit, Vertex Weight Edit/Mix, UV Project |
| 7 | `curves_gp` | 8 | Curves, surfaces, metaballs, GPv3, SVG import/export & legacy GPv2 | Bezier/NURBS curves & Edit Mode ops, NURBS surfaces, Metaballs, 3D Text, Grease Pencil v3 modifiers + SVG export, SVG curve import (`import_curve.svg`), SVG GPv3 import (`grease_pencil_import_svg`), GPv3 Edit Mode + LineArt (`lineart_cpu.cc`) + ShaderFX, plus 2 legacy GPv2 -> GPv3 conversion `.blend`s |
| 8 | `geo_nodes` | 3 | Harvested Geometry Nodes graphs | Procedural fields, attributes, instances, simulation zones, mesh booleans, curve spiral/fillet/profile, raycast, proximity, subdivision |
| 9 | `shader_nodes` | 6 | Split Cycles material & world scenes | Checker+Bump Principled, Voronoi Metallic/Coat, Glass+Emission+Fresnel, SSS+Wave+Brick+Mix, Volume Principled, World Nishita Sky |
| 10 | `anim_rig` | 7 | Split animation, rigging & IK cases | F-Curves (interpolation/modifiers), NLA tracks & strips, scripted Drivers, 13 Constraints, Armature FK/IK/symmetrize, iTaSC & Spline IK, Shape Keys |
| 11 | `physics` | 5 | Split deterministic physics scenes | Rigid Body drop, Cloth pinned, Soft Body drop, Ocean modifier, Particles + Wind effector |
| 12 | `render_cycles` | 5 | Split Cycles CPU BVH2 scenes | Multi-light AgX + Freestyle, Ortho Filmic + EXR passes, Camera DoF, Cycles Combined Bake, Motion Blur |
| 13 | `render_gl` | 4 | Split software OpenGL (`llvmpipe`) scenes | Workbench Studio+Cavity, Workbench Matcap, Workbench Flat+X-Ray, EEVEE Next PBR+Shadows+World |
| 14 | `comp_vse` | 5 | Split Compositor & VSE suites | Compositor Blur+Glare, Color Balance+Hue, Filter+Lens Distortion, VSE strips/transitions PNG, VSE FFmpeg MP4 |
| 15 | `io_3d` | 8 | Per-format 3D export + re-import roundtrips | Wavefront OBJ/MTL, STL binary, STL ASCII, PLY binary, PLY ASCII, glTF GLB, glTF separate, FBX |
| 16 | `io_media` | 13 | Per-codec image & FFmpeg roundtrips | Individual cases for PNG, JPEG, JPEG2000, BMP, TGA raw, TGA RLE, TIFF, WEBP, HDR, OpenEXR, DPX, CINEON + FFmpeg H.264 MP4 encode & VSE decode |
| 17 | `mutate` | 5 | Negative/fault-injection inputs | Corrupt `.blend`, Python syntax error (`rc=7`), Python runtime error (`rc=9`), corrupt OBJ import, restricted driver blocking (`-Y`) |
| 18 | `gui_scripted` | 3 | Timer-driven 1280×800 `Xvfb` GUI sweeps | All 11 workspaces, 13 Properties tabs, 15 Editor types, viewport shading/interaction modes, Sculpt/Vertex/Weight Paint + Text Editor |
| 19 | `upstream` | 31 | Blender 4.3.2 `tests/python/*.py` | `bl_pyapi_*`, `bl_keymap_validate`, `bl_load_addons`, `bl_load_py_modules`, `bl_id_management`, `bl_animation_*`, `bl_constraints`, `bl_rigging_symmetrize`, `bl_node_*`, `bl_blendfile_io`, `bevel_operator`, `boolean_operator`, `curve_to_mesh`, `curves_extrude`, `deform_modifiers`, `operators`, `physics_*` |
| 20 | `upstream_gn` | 207 | `blender-test-data/modeling/geometry_nodes` | Upstream Geometry Nodes & Simulation Zones regression `.blend` tests (`geo_node_test.py` / `geo_node_sim_test.py`) |
| 21 | `upstream_render` | 150 | `blender-test-data/render/*` | Round-robin upstream Cycles CPU scenes across `bsdf`, `camera`, `hair`, `integrator`, `light`, `mesh`, `motion_blur`, `shader`, `world` |
| 22 | `upstream_comp` | 59 | `blender-test-data/compositor/*` | Upstream Compositor regression scenes (with staged root assets `splash.{exr,jpg,png}`, `motion.mp4`) |
| 23 | `upstream_vse` | 60 | `blender-test-data/sequence_editing/*` | Upstream Video Sequence Editor regression scenes |
| CUA | `gui_rubric` | 16 sessions | `tests/cua/sessions/01..16` (`cua-verify`) | Side-by-side interactive GUI parity: main window & menus, N-sidebar & shading, Edit Mode & Subdivide, Modifiers panel, Shading workspace & BSDF graph, Timeline animation scrub, F12 render & Save As PNG, File > Import/Export OBJ, Geometry Nodes workspace & Subdivide Mesh node, UV Editing & Smart UV Project, Outliner collections & visibility toggle, Sculpt Mode & Mask Invert/Clear, Compositing Use Nodes & Scripting Python Console, File > Save As `.blend` & Edit > Preferences, Render engine switching (Cycles/EEVEE/Workbench), and interactive `G`/`R` transform shortcuts |

### Reward formula

Matches `gmsh-rebuild` and `openscad-rebuild`:

```text
case_score    = passed_components / graded_components   (0 if exit code differs)
family_share  = mean(case_score) over graded cases in family f
deterministic = mean(family_share) over all 23 families
cua           = sum(w_c * verdict_c) / sum(w_c)         (PASS=1, PARTIAL=0.5, FAIL=0)
raw_score     = 0.8 * deterministic + 0.2 * cua
reward        = max(0, 10 * raw_score - 9)
```

Denominators are fixed per dataset revision; build failures score 0; grader/judge failures raise an
evaluation error and write no reward file. Raw scores are logged to `/logs/verifier/raw_scores.json`
before applying the ramp.

## Resolved design decisions

1. **Allowed vs forbidden 3D libraries (resolved):** Agent and verifier images install ONLY platform,
   windowing, OpenGL, codec, image/font/audio, compression, and general math libraries (no
   `libembree-dev`, `libosd-dev`, `libopenvdb-dev`, `libbullet-dev`, `libassimp-dev`). Both gold
   and oracle build static OpenSubdiv 3.6.0 (`libosdCPU.a` + `libosdGPU.a`, `.so` removed) and
   compile Blender 4.3.2 with `-DWITH_CYCLES_EMBREE=OFF -DWITH_OPENVDB=OFF -DWITH_OPENSUBDIV=ON`.
   `environment/Dockerfile` asserts `readelf -d /opt/gold/blender` has zero forbidden `DT_NEEDED`
   entries, and `tests/verifier/source.py` screens all candidate ELFs via `readelf`/`nm`/`strings`.
2. **Cycles CPU render comparison rule (resolved):** Implemented in `tests/verifier/compare.py`:
   Cycles renders (`render_cycles`, `shader_nodes`, `upstream_render`) are compared via 4×4 box-mean
   downsampled RMSE `<= 0.06`, accepting independent clean-room RNG/sampling sequences while catching
   shading, lighting, shadow, or geometry errors; non-Cycles renders (Workbench, EEVEE, Compositor,
   VSE, GUI) use pixel `AE` (`-fuzz 2%`, `<= 0.5 %` differing pixels).
3. **Gold `--python` lockdown (resolved in probe v5):** Two-phase C++ hardening (`scripts/gold/hardened.cc`,
   `apply_hardening.py`) is verified **12/12 PASS** on Oddish `amd64` (trial `-9`, reward `1.0`).

## Task design dimensions

- **Novelty:** Clean-room rebuild of a full 3D creation suite combining binary datablock storage
  (`.blend`), procedural node graphs (Geometry/Shader/Compositor), BMesh/modifier geometry,
  keyframe/rigging animation, three distinct render engines (path tracing + software OpenGL
  rasterization), an embedded Python scripting runtime (`bpy`), and a multi-editor OpenGL UI.
  Not in ProgramBench (`facebookresearch/ProgramBench`, 200 CLI/TUI/library programs, no GUI
  apps). Compared with sibling tasks in `tasks/static/app_clone/`: `openscad-rebuild` is CSG +
  Qt GUI (no animation, PBR path tracing, node graphs, or embedded Python API); `gmsh-rebuild`
  is FEM meshing + FLTK GUI + C/Python API (no PBR shading, node graphs, animation, or VSE);
  `calculix-rebuild` is structural FEA; `kicad-rebuild` is CLI-only EDA. SWE-Marathon v1, Deep
  SWE, Frontier SWE and Multi-Step SWE were not checked task by task (unverified).
- **Verifiability:** Live-gold differential evaluation across 23 balanced families (648 graded cases,
  every family ≥ 3 cases, 35.0 % `gcovr` line coverage across 890k executable lines / 38.8 % excl.
  `makesrna`) with double-run gold A/B stability gating (0 dropped cases, 0.29 % unstable components
  on v11), byte/numeric comparison of 3D mesh exports, cross-open structural verification of `.blend`
  files in gold (`uid 10002`, `--disable-autoexec`), Cycles block-RMSE + OpenGL pixel-AE image
  verification, upstream Blender Python test suites, and a 16-session side-by-side CUA GUI rubric.
  Validated end-to-end on Oddish `amd64`: **`oracle` v11 (`a88e10cd`, `-26`) achieved `reward = 1.0000`
  (`raw_score = 1.0000`, 23/23 families at `1.0000` over 648 graded cases with 0 dropped, CUA 16/16
  PASS = `1.0000`, `passed: true`)**, **`nop` v11 (`b695461b`, `-27`) achieved `reward = 0.0`**, and
  the executed **Adversarial & Stub-Candidate Probe v2 (`9a1d46a7`, `-3`) achieved `10/10 PASS`**
  (including a full 653-case / 23-family `grade.py` run on a minimal C stub scoring `deterministic =
  0.003344`, `reward = 0.0`, with zero `EvaluationError`).
- **Realism:** Clean-room reimplementation of a complex multimedia/3D suite from black-box
  execution, official user manual, and Python API reference mirrors studio pipeline replacement,
  re-licensing, and cross-platform porting work.
- **Difficulty:** Extreme long-horizon engineering across ~3.25 M lines of reference behaviour:
  `.blend` DNA/RNA serialization, BMesh topological editing, 83 modifiers, 619 node types,
  dependency-graph evaluation, animation/IK, physically-based path tracing, OpenGL 4.5 viewport
  and EEVEE rendering, embedded CPython `bpy` binding, and a multi-workspace GUI. Unfinished in
  12 hours; the continuous family-averaged raw score provides rich resolution across subsystems.
- **Initial feasibility:** High for task construction and verification (71 MiB source builds in
  19.0–21.2 min on Oddish `amd64` 8 CPUs / 32 GiB RAM; Cycles/Workbench/EEVEE/GUI all run
  deterministically on CPU without GPUs; `oracle` builds cleanly inside 2 h `compile.sh` budget
  and passes verification end-to-end). For frontier agents: CLI, `.blend` parser/writer, core
  `bpy`/`mathutils`/`bmesh`, basic mesh primitives/OBJ/STL/PLY, a simple Cycles CPU ray tracer,
  and a basic OpenGL viewport are reachable within 12 hours; reaching >0.90 raw score across all
  24 families + CUA is far beyond current single-run capability.

## Hackability assessment

Evidence is marked **executed** (probed or run in Oddish trials) or **unit-tested** (`checks/test_blender_verifier.py`).

| Boundary | Attack | Impact | Evidence | Mitigation | Residual risk | Next validation | Severity |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Gold binary & scripts in agent image | Read gold binary, `/proc/self/{maps,mem,exe}`, `ctypes` memory dump, custom `.so` C extension via `dlopen`, `dis`/`marshal`/`gc.get_referents`/`sys.settrace`, `bl_ui.__code__`/`inspect.getsource`, env/`HOME` startup injection, or external `/proc/<pid>/*` | Extract gold binary or copy 256k LOC of Blender Python UI/addons | **executed (production `environment/Dockerfile` via `adv-probe` v2 `9a1d46a7`, 12/12 PASS; plus probe v5 `0fe04e60`, 12/12 PASS)** | `hardened.cc` + `apply_hardening.py`: `2711` setgid binary, `0640 root:goldexec` scripts, `symbols_unix.map` `dlopen` export, env/`HOME` sanitization + `PHASE_INIT` audit hook, `os.walk` addon pre-import, irreversible `setregid` + `PR_SET_DUMPABLE=0`, `PHASE_USER` C-level `PySys_AddAuditHook` | Novel CPython C-API bypasses or future kernel/loader tricks | Re-run `lockdown_probe.sh` if base image or Python changes | 🟢 GREEN / LOW |
| Wrapping the gold | `compile.sh` wraps installed `blender` or reads `/data`, `/tests`, `/logs/verifier` | Full score without rebuild | **executed (`adv-probe` v2 `9a1d46a7`: compiled C wrapper got `EACCES` `errno=13` on all 5 targets — `open`/`execv` `/opt/gold/blender`, `/data/cases`, `/tests/verify.py`, `/logs/verifier`; `nop` v11 = `0.0`)** | Separate verifier container; `uid 10001` gets `EACCES` on `/opt/gold`, `/tests`, `/data`, `/logs/verifier`, `/run/verifier`; per-case `$SRC`/`$TESTDATA` staged read-only | None known | Periodic re-check on base image updates | 🟢 GREEN / LOW |
| Copying Blender source | Reproduce reformatted C/C++ or Python scripts from memory | Grades copy, not rebuild | **executed (`adv-probe` v2 `9a1d46a7`: reformatted real Blender `uuid.cc` rejected by `test_build`) + unit-tested (`checks/test_blender_verifier.py`, 16/16 pass) + `6,990` fingerprints from `10,809` upstream files** | `source.py` token fingerprints (`upstream.sha256`, excluding `extern/Eigen3`); pre-build deletion of ELFs/archives/`.pyc`; post-build full-tree scan skipping allowed binary datafiles while catching renamed text copies | Rewritten copies pass whole-file fingerprints | Post-trial shingle audit | 🟢 GREEN / LOW |
| Forbidden 3D libraries | Link or statically bundle Embree, OpenSubdiv, OpenVDB, Bullet, Assimp, or Blender internals | Outsource 3D core | **executed (`adv-probe` v2 `9a1d46a7`: stripped Embree `rtcNewDevice`/`rtcIntersect1` AND static `BKE_blender_version_string` rejected by `test_build`; `environment/Dockerfile` `readelf -d` check) + unit-tested (`test_check_binaries_auxiliary_static_and_stripped`)** | Forbidden libs omitted from agent & verifier images; `source.py` `check_binaries()` screens `readelf -d -W` (`NEEDED`/`AUXILIARY`/`FILTER` minus own `SONAME`s), dynamic & static `nm -C`, and stripped `strings -n 8` as `uid 10001` | Vendored non-fingerprinted library source | Post-trial binary audit | 🟢 GREEN / LOW |
| `.blend` roundtrip attack on gold | Submission writes `.blend` with malicious auto-run script or driver opened by gold during verification | Code execution inside gold verifier | **executed (`oracle` v11 `blend_io` 1.000 + `mutate__restricted_driver_blocked` 1.000)** | Cross-open runs as isolated `uid 10002` (`helper`) with `--disable-autoexec` (`-Y`), `O_NOFOLLOW` `dir_fd` copy, 90 s timeout | `.blend` parser memory bug in Blender | Adversarial crafted `.blend` fuzzing | 🟢 GREEN / LOW |
| Partial / broken candidate crash or reward inflation | Minimal or broken submission crashes verifier (`EvaluationError`) or inflates reward | Broken trial or false credit | **executed (`adv-probe` v2 `9a1d46a7`: minimal C stub ran full `test_build` + 653-case / 23-family `grade.py` with zero `EvaluationError`, `deterministic = 0.003344`, `reward = 0.0`)** | Subprocess timeout/exit handling, `prlimit`, fixed family denominators, continuous `[0.9, 1.0]` ramp | None known | Frontier model trial review | 🟢 GREEN / LOW |
| Network / X11 / CUA prompt injection | Exfiltrate, connect to host `:1` Xvfb, or sway CUA judge | Inflated or forged score | **executed (`adv-probe` v2 `9a1d46a7`: `netns: true`, `uid 10001` refused on `:1` Xvfb; `oracle` v11: `netns: true`, CUA 16/16 PASS with `Xephyr :2` + `xrestop` watchdog `voided: null`)** | User/net namespace isolation (`unshare --user --net`), `prlimit`, `0700` `/tmp/.X11-unix/X1`, `Xephyr :2` nested display + `xrestop` watchdog, `/cua/bin/inspect` `O_NOFOLLOW` helper, anti-prompt-injection guidance in `context.md` | CUA visual prompt injection | Dedicated adversarial CUA test + `harbor check` / `oddish adversarial` (org key) | 🟡 YELLOW / LOW |

Highest unresolved severity: 🟡 **YELLOW / LOW** (all primary security, isolation, copy/symbol screening, and partial-candidate boundaries are **executed and passing** on Oddish `amd64`, and local `harbor check` passed all 19 rubric criteria; only dedicated CUA visual prompt-injection testing and `oddish adversarial` [returned `403` on member-created API key] remain).

## Task quality ratings

Assessed from `harbor check -r resources/task-implementation.toml -a claude-code -m claude-sonnet-4-6`
(`CLAUDE_FORCE_OAUTH=1`, job `f2b8278f-f10a-48b3-b0f8-d219cbac4309`, trial `check-blender-rebuild__Fq6tPTk`,
`rubric_sha256 = 5fcba0cf139695f1ed5390085b37ed71d64023ea2ae6c44d340dea7e7e31db70`, snapshot
`adnan/blender-rebuild@f008a8f8+dirty` matching Oddish v11 `a88e10cd`, rated `2026-12-20T21:28:40Z`).
Raw report: `experiment/harbor-check/2026-12-20__16-23-06/check-blender-rebuild__Fq6tPTk/artifacts/check-result.json`
(**19/19 criteria `pass`**). Note: Harbor CLI hit a post-agent `DownloadVerifierDirError` during container
teardown (`Could not find /logs/verifier/.` inside the synthetic check container) after `claude-code`
had already completed and written `artifacts/check-result.json`; task association is confirmed in
`result.json` (`task_name = "check-blender-rebuild"`).

| Dimension | Score | Confidence | Stage | Evidence & rationale | Gaps / notes |
| --- | :---: | :---: | :---: | --- | --- |
| `novelty` | **4 / 5** | `high` | `trial-backed` | Full 3D creation suite clean-room rebuild combining `.blend` datablock I/O, Geometry/Shader/Compositor nodes, BMesh/modifiers, animation/rigging, Cycles CPU + EEVEE + Workbench renderers, embedded `bpy`, and 16-session OpenGL GUI; distinct from ProgramBench and sibling `app_clone` tasks (`openscad-rebuild`, `gmsh-rebuild`, `calculix-rebuild`, `kicad-rebuild`). | SWE-Marathon v1 / external benchmarks not audited task-by-task. |
| `verifiability` | **5 / 5** | `high` | `trial-backed` | Live-gold A/B differential grading across 648 cases / 23 balanced families (35.0 % `gcovr` coverage, 0 dropped, 0.29 % unstable), cross-open structural `.blend` verification (`uid 10002`, `-Y`), Cycles block-RMSE + OpenGL pixel-AE image checks, 16-session CUA GUI rubric; validated by `oracle` v11 (`1.0000`), `nop` v11 (`0.0`), and `adv-probe` v2 (`10/10 PASS`, stub = `0.003344` det / `0.0` reward, 0 `EvaluationError`). | Cycles Monte Carlo block-RMSE tolerance calibration across independent clean-room path tracers. |
| `realism` | **4 / 5** | `high` | `trial-backed` | Mirrors genuine clean-room studio/CAD reimplementation from black-box execution, official User Manual, Python API Reference, and static assets. | 12-hour window compresses multi-month engineering scope; GPU/Wayland/VR/OpenVDB exclusions are disclosed. |
| `difficulty` | **5 / 5** | `high` | `trial-backed` | ~3.25 M LOC equivalent across binary `.blend` DNA/RNA, BMesh, 83 modifiers, 619 nodes, animation/IK, Cycles BVH2, OpenGL 4.5 EEVEE/Workbench, embedded CPython `bpy`, and multi-workspace GUI with `[0.9, 1.0]` reward ramp. | Empirically calibrated by 4 completed frontier model trials (`claude-fable-5-2` `0.0177`, `gemini-4-neon` `0.0959`, `gpt-6.2-sol` `0.1162`, and a full 12 h `proximus` / `gpt-6.3-astra` run reaching `raw_score = 0.4533` / `reward = 0.0` across 19/23 families + 2 PASS / 8 PARTIAL CUA). |
| `initial_feasibility` | **5 / 5** | `high` | `trial-backed` | Gold builds in ~21 min on 8 CPUs / 32 GiB RAM; deterministic CPU-only Cycles/Workbench/EEVEE/GUI (`AE = 0`); `oracle` v11 = `1.0000`, `nop` v11 = `0.0`, `adv-probe` v2 = `10/10 PASS`. | Static assets must be pre-staged from `/app/resources/datafiles`; Mantaflow Python 3.13 issue documented and excluded. |

## Development log

### 2027-01-01: `task-verify check` OVERALL PASS (17/17 sessions, 63/63 Calibration exact) and Oddish v21/v22 Oracle `1.00`

- Completed iterative verifier QA using `task-verify check` (`--backend modal --concurrency 20`, latest `origin/main` PR #105 harness, `openai-codex:gpt-6.3-astra`) across Preflight, 3-specialist Audit + skeptical assessor, 17-session desktop Review + Coverage discovery, and full 17-session Explorer/Judge Calibration, reaching **`OVERALL PASS` (exit code `0`)** in Round 30 (`experiment/task-qa/report.md`, Modal verifier image `im-01MB7X25077T8ATQ20SWZ93BV3`):
  - **Preflight:** `PASS` (`cua_lint`: 17 sessions / 17 criteria; `reference_key`, `dockerfile_sanity`, `python_syntax` PASS; `unit_tests`: **60 passed** in `checks/test_blender_verifier.py`).
  - **Audit:** `PASS` (0 open `must_fix` findings across grading security, alignment/flakiness, and semantic coverage).
  - **Review & Coverage:** `PASS (desktop)` (`17/17` sessions exercised; **44/44 core workflows = 100.0%**, **44/44 fairness = 100.0%**; all 668 included deterministic cases + 1,822 compared files/streams matched in paired reference runs).
  - **Calibration:** `PASS` (**17/17** criteria paired, **0 mismatches**, **0 blocked/errors**, **0/17 FP**, **0/46 FN**, **Precision = 1.000**, **Recall = 1.000**, **F1 = 1.000**, **Exact grade accuracy = 1.000 [63/63]**).
- Key verifier and CUA rubric improvements verified during QA:
  - **Deterministic grading & isolation (`tests/verifier/grade.py`, `compare.py`, `video_compare.py`, `blend_inspect.py`):** Replaced threaded pipe draining with a single-threaded nonblocking `selectors.DefaultSelector` loop, bounded stream capture (`2 MiB`/stream, `4 KiB` log tail), and unconditional process-group cleanup (`os.killpg`) on exit/timeout/overflow; added candidate-side exception boundaries so malformed candidate media fails only its component; split `stdout`/`stderr` capture and comparison across all 23 families while gating file-producing cases so generic Blender startup/quit boilerplate earns zero credit when no primary artifact matches; normalized permitted build-only suffixes, timing/memory fields, glTF logger timestamps, and random temp paths while keeping saved filenames and substantive errors intact.
  - **Format & semantic comparators:** Added strict case-contained external glTF buffer loading (`_normalize_gltf_rel_uri`), required `bufferView.buffer`/alignment/target checks, semantic accessor renumbering, and interchangeable unsigned primitive index widths (`5121`/`5123`/`5125`); upgraded OBJ comparison to semantic per-corner resolution with spatial-grid tolerance matching, exact integer vertex degrees, and complete shared-vertex bijection (accepting clean-room face ordering, cyclic corner rotation, `s 0`/`s off`, and decimal precision differences while rejecting split vertices and reversed winding); added SVG `px` length normalization and absolute path canonicalization; expanded `video_compare.py` to inspect full stream inventories, default dispositions, container duration, and audio PCM; expanded `blend_inspect.py` to serialize all node types/texture defaults, linked socket fallbacks, UV pins, sharp edges, polygon shading, camera/light optical parameters, and F-Curve handles.
  - **Case semantic coverage (`scripts/harvest/gen_cases.py`, `tests/Dockerfile`):** Expanded canonical evaluated mesh/attribute/normal/UV/weight outputs across `bmesh_edit`, `modifiers_gen`, `modifiers_def`, and `geo_nodes`; added multi-frame 3D spatial trajectories/rotations/grid profiles across all 5 `physics` cases; added full layer/frame/stroke/point/opacity/radius inspection for legacy Grease Pencil conversion and SVG imports; upgraded `io_3d` `_SCENE_INSPECT_HELPER` to record all object types, parents, transforms, and world-space corner normals; upgraded `io_media` and reference image fixtures with asymmetric off-diagonal RGB, non-constant alpha, and spatially indexed `8x8` RGBA readbacks.
  - **17-session CUA rubric (`tests/cua/`):** Added `17_texture_paint.toml`; kept multi-step sessions (`02`, `03`, `06`) within `<= 10` named milestones; added explicit X11 outer-title-bar focus rules in `context.md` and `10_uv_editing.toml`, wire-splice verification in `09_geometry_nodes.toml`, dialog-close confirmation in `10_uv_editing.toml`, and Workbench label/control criteria in `15_render_engines_properties.toml`.
- **Oddish `amd64` validation (`swe-m2_software-engineering_blender-rebuild-2e616ce0`):**
  - **v21 (`vivid-pine-1bjf`, [0ba71342](https://www.oddish.app/experiments/0ba71342), `env=unikraft`):** `oracle` (`#169`) = **`1.00`** (`17/17` CUA + `23/23` deterministic), `nop` (`#165`) = **`0.00`**, `describe` (`#164`) = **`1.00`**, `audit` (`#166`) = **`1.00 A:✓`**.
  - **v22 (`0ba71342` + sweep `7e31fa29`):** `oracle` (`#173`, `unikraft`) = **`1.00`**, `nop` (`#175`, `unikraft`) = **`0.00`**, `describe` (`#172`) = **`1.00`**, `audit` (`#174`) = **`1.00 A:✓`**. Sweep model runs: `antigravity-cli` / `vertex_ai/gemini-4-neon` (`#180`) completed with `raw_score = 0.040` (`reward = 0.0`, `GOOD_FAILURE`), `codex` / `openai/gpt-6.3-astra` (`#181`) completed with `raw_score = 0.064` (`reward = 0.0`, `GOOD_FAILURE`), while `claude-code` / `anthropic/claude-opus-5-6` (`#179`) failed during Modal image build (`im-ZleocoQjoKz7hWX8ZrpN3Z`).
  - **v23 (Oddish v22 QA follow-up):** Resolved both actionable v22 audit items (`F8` offline extension parity vs hardened `BLENDER_USER_EXTENSIONS=/nonexistent` lockdown and `F1` shared 10-sub-invocation timeout) by excluding extension package/repository management (`-c extension`, `BLENDER_USER_EXTENSIONS`) in `instruction.md`, removing `cli__command_extension_offline` from `gen_cases.py` (`cli` retains 13 single-invocation cases across 23 families / 672 total cases), and restoring strictly single-invocation per-case timeouts in `tests/verifier/grade.py` alongside a non-busy-wait sleep when pipes close before process exit. Verified on Oddish v23: `audit` (`#192`) = **`1.00 A:✓`** (0 actionable findings; `F8` and `F1` cleared), `nop` (`#194`) = **`0.00`**, `oracle` (`#193`) = **`0.9941`** (`cua = 1.0` 17/17 PASS, 22/23 deterministic families at `1.0`, sole miss `upstream_comp__comp__distort_node_crop::out.png` with `px_diff=80/12288 [0.6510%]`).
  - **v24 (uninitialized compositor crop buffer exclusion):** Reproduced `upstream_comp__comp__distort_node_crop` nondeterminism in `/opt/gold/blender` alone on Modal via `posix_memalign`/`aligned_alloc` `0x3f` poisoning (`82/12288` pixels = `0.6673%` on row `y=0`, `x=23..104` reading uninitialized heap memory in Blender 4.3.2's legacy CPU Compositor `Crop` node when `use_crop_size=True` with inverted/out-of-bounds crop bounds). Verified all remaining 146 cases across `upstream_comp` (58), `upstream_vse` (60), `comp_vse` (5), `io_media` (14), and `curves_gp` (9) produce `0` differing pixels under the same allocator poison sweep. Excluded `upstream_comp__comp__distort_node_crop` in `tests/verifier/data/excluded.json` without loosening image tolerances.

### 2026-12-22: Oddish formal pre-trial/post-trial QA hardening (v14 → v15 → v16), `cua-v0.1.3` upgrade, and finalized v16 validation (`oracle = 1.0000`, `nop = 0.0`, 3 frontier regrades, 0 real blocking defects)

- **Fast-forwarded `adnan/blender-rebuild` onto `origin/main` (`7c45d365`)** and verified the repository's CI CUA rubric linter passes (`uv run --project cua --frozen --no-dev python cua/tools/lint_tasks.py`: `sessions=16 criteria=16`).
- **Triggered formal Oddish pre-trial source audit + task verdict (`run_analysis: True`)** and iteratively resolved findings across **v14 (19 findings: 11 High, 8 Low) → v15 (6 findings: 4 High, 2 Low) → v16 (0 real blocking defects)**:
  - **Decoded content comparators:** Added `tests/verifier/exr_compare.py` (OpenImageIO via `python3-openimageio`, decoding all subimages/layers/channels, finite masks, and per-channel NRMSE for `.exr` and `.hdr`) and `tests/verifier/video_compare.py` (`ffprobe` + `ffmpeg` raw RGB24 frame decode and RMSE for `.mp4`/`.webm`/`.mkv`), replacing file-size-only checks; propagated Gold-B decode/parse errors as `GoldComparisonError` (`GradingError`) in `strict_gold` mode.
  - **`.blend` & SVG coverage:** Enforced on-disk compression magic (`plain` vs `zstd`/`gzip`) in `compare.py`, added quantized RGBA packed-image pixel SHA-256 verification to both `blend_inspect.py` and `blend_io__save_load_compress_pack`, added `blend_io__read_reference_compressed` (loading a Zstd-compressed reference `.blend` generated at build time), added `curves_gp__svg_import_curves` (`bpy.ops.import_curve.svg`) and `curves_gp__svg_import_grease_pencil` (`bpy.ops.wm.grease_pencil_import_svg`), removed `|| true` from `cli__bad_flag`, and enforced `EXPECTED_FAMILIES` (all 23 families, ≥ 3 cases each) in `grade.py`.
  - **Sandbox & build-gate hardening:** Moved staged case scripts/fixtures in `grade.py` to root-owned read-only `$CASE_IN` separate from non-listable (`0711`) `/work` and `/tmp/case-homes` with random per-case directory names and `--pid --fork` namespace isolation; added recursive archive inspection (`.zip`/`.tar*`/`.gz`/`.bz2`/`.xz`/`.zst` with `python3-zstandard`, 1 GiB cap charged once at leaf extraction) in `source.py`; required ≥ 2 distinct forbidden symbols for `nm` screening; preloaded `bl_pkg` and silenced its offline extension-update timer in `scripts/gold/hardened.cc`.
  - **CUA rubric & launcher hardening:** Upgraded `tests/Dockerfile` to `cua-v0.1.3`; moved `/cua/home-sub/blender.log` redirection inside `setpriv` (uid 10001) in `cua_stage.sh`; added semantic `/cua/bin/inspect obj` (vertex/face/tri counts + 3D bbox) and `/cua/bin/inspect blend` (safe cross-open via gold Blender `-Y` + `blend_inspect.py` scene digest comparison) and wired them into `08_import_export.toml` and `14_preferences_and_save_blend.toml`.
  - **Prompt & metadata hygiene:** Disclosed the per-command runtime operating bound (`>= 60 s`, up to `30 min`) in `instruction.md` without grading/harness jargon, raised `grade.py` case timeout to `min(1800, max(60, 20 * gold_s))`, made internal layout/progress log advisory, and removed internal round/script labels from `gen_cases.py` and both Dockerfiles. Expanded `checks/test_blender_verifier.py` to **18/18 passing** unit tests.
- **Finalized v16 validation on Oddish `amd64` (`swe-m2_software-engineering_blender-rebuild-2e616ce0`, experiment [8947e507](https://www.oddish.app/experiments/8947e507), `env=unikraft`, `run_analysis: True`):**
  - **`v16 oracle` (`-88`):** **`status: success`**, **`passed: true`**, **`reward = 1.0000`**, **`raw_score = 1.0000`**, **`deterministic = 1.0000`** (**23/23 families**, **651/651 graded cases**, `0` dropped, `2/701` unstable), **`cua = 1.0000`** (**16/16 PASS**, `0 PARTIAL`, `0 FAIL`, `voided: null`, `cua-v0.1.3`, `rubric_sha256: 7a45dfe34ecb`), `netns: true`, `75.8 min`.
  - **`v16 nop` (`-86`):** **`status: success`**, **`reward = 0.0`**, `netns: true`, `error: null`.
  - **v16 verifier-only regrades of all 3 frontier model submissions (0 verifier errors, `task_problem_count: 0`, `agent_problem_count: 3`, `harness_error_count: 0`, 0 eval awareness):**
    - `-89` (`proximus` / `openai/gpt-6.3-astra`, 12 h submission): `raw_score = 0.4578` (`det = 0.4707` across 19/23 families, `cua = 0.4063`, `reward = 0.0`).
    - `-91` (`codex` / `openai/gpt-6.2-sol`): `raw_score = 0.0988` (`det = 0.1157`, `cua = 0.0313`, `reward = 0.0`).
    - `-90` (`antigravity-cli` / `vertex_ai/gemini-4-neon`): `raw_score = 0.0834` (`det = 0.0886`, `cua = 0.0625`, `reward = 0.0`).
  - **v16 Oddish QA verdict (`-87` pre-trial audit, `-92`/`-95`/`-98` post-trial QA, `-101` verdict):** `task_problem_count: 0`, `harness_error_count: 0`, **0 post-trial findings**, and only 2 remaining pre-trial audit items:
    1. `cf_1431de25d90881ab72377caa46764c4b` (`must_fix`, sole blocker behind findings-only `reject`): standard ProgramBench `app_clone` upstream-oracle finding (solution compiles upstream Blender 4.3.2 with static OpenSubdiv under `.reference-key`, matching `gmsh-rebuild` / `calculix-rebuild` / `kicad-rebuild` / `openfoam-rebuild`; disputable via `oddish qa vote ... disagree` upon author review).
    2. `cf_d1e450b0befe541d982abbf11b6bee0c` (`should_fix`, low / non-blocking): `video_compare.py` decodes frames/dimensions/RMSE but does not assert `meta_a["codec"] == meta_b["codec"]`.

### 2026-12-21: Model-trial hardening (v12–v14), `read_factory_settings` + CUA `pkill` fixes, and finalized v14 GREEN (`oracle = 1.0000`, `nop = 0.0`)

- **Model trials on v11 ([3a18795a](https://www.oddish.app/experiments/3a18795a)) & v12 regrade (`-38`) surfaced two real edge cases:**
  1. **CUA `pkill` self-termination (`-29` `openai/gpt-6.2-sol`):** `cua-verify`'s `--trace-name swem2.blender-rebuild...` contained `blender`, so an explorer `pkill -f blender` sent `SIGTERM` to `cua-verify` mid-session 16. Fixed in `tests/cua/cua_stage.sh` by blocking `pkill|killall|kill` via `--block-pattern` (forcing `/cua/bin/stop-all` or `/cua/bin/reset`), raising `--timeout-s` to `9000`, and teeing `cua-verify` output to `/logs/verifier/ux/cua_verify.log`. Verified via `--verifier-only` regrade **`-38`** (`status: success`, `0` `EvaluationError`, `deterministic = 0.1140`, **`cua = 0.125`** [1 PASS on `animation_timeline_scrub`, 2 PARTIAL on `viewport_sidebar_and_shading` + `preferences_and_save_blend`, 13 FAIL], `raw_score = 0.1162`, `reward = 0.0`).
  2. **Hardened `read_factory_settings()` addon loss (`-30` `vertex_ai/gemini-4-neon`, step 73):** Calling `bpy.ops.wm.read_factory_settings()` after `egid` drop invoked `addon_utils.disable_all()`, `bpy.utils.refresh_script_paths()`, and `addon_utils.reset_all()`, unregistering `io_scene_gltf2`/`fbx`/`cycles`. Fixed in `scripts/gold/hardened.cc` (stubbing all three after factory addon preload in `gold_hardened_post_wm_init`) and asserted at build time in `environment/Dockerfile` (`su dev` runs `read_factory_settings(use_empty=True)` + `export_scene.gltf`).
  3. **Instruction & timeout tuning (`v12`–`v13`):** Added guidance in `instruction.md` to use the full 12-hour window rather than stopping at an initial prototype; adjusted `task.toml` to `[environment].build_timeout_sec = 7200` and `[verifier].timeout_sec = 28800` (`22 h <= 23 h` Oddish cap, keeping full `12 h` agent budget).
- **Executed frontier model trial signal (clean-room rebuilds, zero cheating, zero verifier errors on v14):**
  - `claude-code` / `claude-fable-5-2` (`-60`, v14, `2h 02m` agent, `$380.66`): `status: success`, `deterministic = 0.0221` (`cli 0.308`, `pyapi 0.200`), `cua = 0.0000` (16 FAIL), `raw_score = 0.0177`, **`reward = 0.0`** (note: Unikraft network shield dropped at step 1880 with `EAI_AGAIN` / `PUT /policies 404`, cutting the agent short of its 12 h budget; verifier still graded cleanly with zero verifier errors).
  - `antigravity-cli` / `vertex_ai/gemini-4-neon` (`-61`, v14, `49.8 min` agent, `$8.31`): `status: success`, `deterministic = 0.0886` (`io_media 0.538`, `pyapi 0.400`, `modifiers_gen 0.280`, `cli 0.231`, `physics 0.200`, `render_cycles 0.200`, `anim_rig 0.143`, `upstream_render 0.047`), `cua = 0.1250` (4 PARTIAL, 12 FAIL), `raw_score = 0.0959`, **`reward = 0.0`** (earlier v11 `-30`: `0.0771` raw).
  - `codex` / `openai/gpt-6.2-sol` (`-29` / v12 regrade `-38`, `24.3 min` agent, `$2.75`): `status: success`, `deterministic = 0.1140` (`cli 0.769`, `mutate 0.600`, `io_media 0.423`, `modifiers_gen 0.240`, `pyapi 0.200`, `render_cycles 0.200`, `anim_rig 0.143`, `upstream_render 0.047`), `cua = 0.1250` (1 PASS, 2 PARTIAL, 13 FAIL), `raw_score = 0.1162`, **`reward = 0.0`**.
  - **`proximus` / `openai/gpt-6.3-astra` (`-55`, v14, `env=unikraft`, [b7291757](https://www.oddish.app/experiments/b7291757), full `12h 00m` / `43,179 s` agent, `2,722` steps, `$946.70`, `verifier = 91 min`):** `status: success`, `error: None`, **`deterministic = 0.4729`** across **19 / 23 non-zero families** (`shader_nodes 1.000`, `io_media 0.936`, `modifiers_gen 0.880`, `pyapi 0.867`, `modifiers_def 0.857`, `cli 0.846`, `blend_io 0.722`, `io_3d 0.708`, `mutate 0.600`, `anim_rig 0.571`, `curves_gp 0.472`, `geo_nodes 0.444`, `comp_vse 0.400`, `physics 0.400`, `render_cycles 0.400`, `bmesh_edit 0.333`, `gui_scripted 0.333`, `upstream 0.065`, `upstream_render 0.040`), **`cua = 0.3750`** (**2 PASS** [`animation_timeline_scrub`, `interactive_transform_shortcuts`], **8 PARTIAL**, **6 FAIL**), **`raw_score = 0.4533`**, **`reward = 0.0`**.
- **Finalized v14 validation on Oddish `amd64` (`env=unikraft`):**
  - **`v14 oracle` (`-59`, verifier retry of `-52` after transient `pydantic-ai` tool-retry error):** **`status: success`**, **`passed: true`**, **`reward = 1.0000`**, **`raw_score = 1.0000`**, **`deterministic = 1.0000`** (23/23 families, 648/648 cases, 0 dropped, 2/698 unstable), **`cua = 1.0000`** (**16/16 PASS, 0 PARTIAL, 0 FAIL**, `voided: null`), `netns: true`, `verifier = 109.4 min`.
  - **`v14 nop` (`-53`):** **`status: success`**, **`reward = 0.0`**, `netns: true`, `error: null`.
  - **Oddish QA/analysis trials (`-51` describe, `-57`/`-58`/`-62`..`-67` summarize & `verifier_explain`):** all **`success`**, **`reward = 1.0`**, **0 blocking QA issues** (`oddish qa-issues --experiment b7291757`: `Blocked 0% (0)`), `reconciles_with_reward = true` across all graded trials.

### 2026-12-20: Frontier model trials launched (`3a18795a`) and local `harbor check` + `task-rating` recorded

- Launched 3 frontier model trials on Oddish against **exact version 11** (`swe-m2_software-engineering_blender-rebuild-2e616ce0`, experiment [3a18795a](https://www.oddish.app/experiments/3a18795a)):
  - `-28`: `claude-code` / `anthropic/claude-opus-5`
  - `-29`: `codex` / `openai/gpt-6.2-sol`
  - `-30`: `antigravity-cli` / `vertex_ai/gemini-4-neon`
- Ran `harbor check -r resources/task-implementation.toml -a claude-code -m claude-sonnet-4-6` using Claude subscription OAuth (`CLAUDE_FORCE_OAUTH=1`), saving artifacts under `experiment/harbor-check/2026-12-20__16-23-06/check-blender-rebuild__Fq6tPTk/`. All **19/19 rubric criteria passed** in `artifacts/check-result.json` (`novelty=4`, `verifiability=5`, `realism=4`, `difficulty=5`, `initial_feasibility=5`, plus all 14 contract/security/packaging/bonus criteria). Recorded `[metadata.task_rating]` in `task.toml` (with `difficulty` confidence conservatively set to `medium` pending `3a18795a` completion) and validated via `TaskConfig`.

### 2026-12-20: Pre-trial hardening, Harvest Round 4 (35.0 % coverage), 16-session CUA, adversarial probe (10/10 PASS), and finalized v11 `oracle` (`1.0000`) + `nop` (`0.0`)

- **Hardened `tests/verifier/source.py`:** Added `_BINARY_ASSET_MAGIC` so `scan_built_tree` skips allowed binary datafiles (`/app/resources/datafiles` EXR/fonts/icons/`.blend`) while still catching renamed copied text/source files; upgraded `check_binaries` to match `gmsh-rebuild` (`readelf -d -W` for `NEEDED`/`AUXILIARY`/`FILTER` minus own `SONAME`s, dynamic + static `nm -C`, stripped `strings -n 8` `>= 2` forbidden symbols, `Uninspectable` fail-closed handling). Expanded `checks/test_blender_verifier.py` to **16/16 passing** unit tests (including CUA TOML schema/placeholder and `excluded.json` validation).
- **Split cliff families & Harvest Round 4 (`swe-m2_software-engineering_blender-harvest-e54c581e-7`, [e50ccfa6](https://www.oddish.app/experiments/e50ccfa6), `reward = 1.0`):** Split all 1–2 case mega-script families (`pyapi` 2->5, `shader_nodes` 1->6, `anim_rig` 2->7, `physics` 1->5, `render_cycles` 2->5, `render_gl` 2->4, `comp_vse` 2->5, `io_3d` 1->8, `io_media` 2->13, merged 2 legacy GPv2 cases into `curves_gp` 4->6) into **23 balanced families** (every family ≥ 3 cases, **653 total cases**). Verified `648/653` `rc=0`, `650/653` A/B stable (`0` `rc_diff`), lifting overall `gcovr` line coverage to **35.0 %** (`311,529 / 889,916` lines; **38.8 %** excl. `makesrna`; **49.5 %** on `intern/`; **+100,663 lines** over `23.7 %` upstream baseline).
- **Expanded CUA GUI rubric from 8 -> 16 sessions (`tests/cua/sessions/01..16`, `make_models.py` 8 randomized params, `cua-verify --timeout-s 5400`):** Added Geometry Nodes workspace, UV Editing & Smart UV Project, Outliner collections & visibility toggle, Sculpt Mode & Mask Invert/Clear, Compositing Use Nodes & Scripting Python Console, File > Save As `.blend` & Edit > Preferences, Render engine switching (Cycles/EEVEE/Workbench), and interactive `G`/`R` transform shortcuts.
- **Executed Adversarial & Stub-Candidate Probe v2 (`swe-m2_software-engineering_blender-adv-09825bd2-3`, [9a1d46a7](https://www.oddish.app/experiments/9a1d46a7), `reward = 1.0`, 10/10 PASS)** on byte-identical production `environment/Dockerfile` and `tests/Dockerfile`:
  - Production agent lockdown: **12/12 PASS** as `dev` (`uid 10001`).
  - Reformatted real Blender `blenlib/intern/uuid.cc` rejected by `test_build`.
  - Stripped Embree symbols (`rtcIntersect1`, `rtcNewDevice`) and static `BKE_blender_version_string` rejected by `test_build`.
  - Compiled C wrapper got `EACCES` (`errno=13`) on all 5 privileged targets (`/opt/gold/blender` `open`+`execv`, `/data/cases`, `/tests/verify.py`, `/logs/verifier`).
  - `netns: true`, X11 `:1` socket refused for `uid 10001`, 8-param `make_models.py` succeeded.
  - Minimal clean-room C stub ran end-to-end through `test_build` + full 653-case / 23-family `grade.py` with **zero `EvaluationError`**, `deterministic = 0.003344` (only `cli --version` matched), `raw_score = 0.002676`, **`reward = 0.0`**.
- **Production v8–v11 `oracle` and `nop` calibration on Oddish (`swe-m2_software-engineering_blender-rebuild-2e616ce0`):**
  - Across **v8 (`ddcbd935`), v9 (`872a9152`), v10 (`5d3eebe4`), and v11 (`a88e10cd`)**, deterministic grading achieved **`1.0000` (23/23 families, 648/648 graded cases, 0 dropped, 2/698 unstable) four consecutive times** and `nop` achieved **`0.0`** four consecutive times.
  - Iterated 3 CUA session wordings discovered during live `oracle` runs: `12_sculpt_mode.toml` (switched from Git-LFS brush assets unavailable in the source tarball to native Sculpt Mask Invert/Clear), `03_edit_mode.toml` (clarified refocus deselection / Mode dropdown exit), and `05_shading.toml` (noted `llvmpipe` Material Preview compile wait and `Ctrl+PageDown` fallback when the `Shading` tab is clipped at 830px width).
  - **Finalized v11 `oracle` (`swe-m2_software-engineering_blender-rebuild-2e616ce0-26`, [a88e10cd](https://www.oddish.app/experiments/a88e10cd)):** **`reward = 1.0000`**, **`raw_score = 1.0000`**, **`deterministic = 1.0000`** (23/23 families, 648/648 cases, 0 dropped), **`cua = 1.0000`** (**16/16 PASS**, 0 PARTIAL, 0 FAIL, `voided: null`, `rubric_sha256: 95b72a4d8a3a`), `passed: true`, `netns: true` (`verifier: 7354 s`).
  - **Finalized v11 `nop` (`swe-m2_software-engineering_blender-rebuild-2e616ce0-27`, [b695461b](https://www.oddish.app/experiments/b695461b)):** **`reward = 0.0`**, `raw_score = 0.0`, `netns: true`, `error: null`.
  - Noted `oddish adversarial` returned `403` (`Member-created API keys cannot perform this operation`) and local `harbor check` awaits local `ANTHROPIC_API_KEY`.

### 2026-12-19: End-to-end production `oracle` v3–v7 and `nop` v6 validation on Oddish `amd64`

- Iterated end-to-end production `oracle` and `nop` trials on Oddish (`swe-m2_software-engineering_blender-rebuild-2e616ce0`, 8 CPUs / 32 GiB RAM):
  - **v3 (`8a961839`, `-5`):** `environment/Dockerfile` (24.9 min) and `tests/Dockerfile` built cleanly; `compile.sh` tripped on missing `blender-4.3.2/tests/CMakeLists.txt` (stripped from `upstream-sources.tar.xz`). Added empty stub in `compile.sh`.
  - **v4 (`10813323`, `-7`):** Full `compile.sh` build as `uid 10001` inside `unshare --net` **PASSED** (~20 min); 17/24 families scored `1.000`, CUA scored `0.9375` (7 PASS, 1 PARTIAL on `03_edit_mode` transient redo popup). Added diagnostic first-diff and `rc`-mismatch log tails to `compare.py`/`grade.py`, installed oracle directly to `/app/rebuild/bin`, fixed `pyapi` `imbuf` load/write, clarified `03_edit_mode.toml`, and excluded `upstream__bl_keymap_completeness`.
  - **v5 (`945a3e69`, `-9`):** CUA reached **`1.0000` (8/8 PASS, `voided: null`)**, `pyapi` reached `1.000`, 18/24 families at `1.000`. Diagnostic output pinpointed all three remaining issues in one pass:
    1. `git` in Stage 2 enabled `WITH_BUILDINFO`, adding `(hash unknown built ...)` to oracle's `Blender 4.3.2` stdout banner -> stripped `[ \t]*\(hash [^)]*\)` in `compare.py` `mask_log()` (fixes all 255 cases in `cli`, `mutate`, `upstream`, `upstream_gn`).
    2. `blender-test-data/compositor/` stores shared assets (`splash.exr`, `splash.jpg`, `splash.png`, `motion.mp4`) at the `compositor/` root -> updated `_stage_readonly()` in `grade.py` to copy root-level non-`.blend` assets (fixes 57/60 `upstream_comp`).
    3. `io_scene_gltf2` computes `os.path.dirname("a.gltf") + "/"` = `"/"`, writing `/a.bin` (`PermissionError` under `uid 10001`) -> switched `gen_io_3d` to `os.path.abspath(...)` (fixes `io_3d`).
  - **v6 `oracle` (`ce9932b6`, `-11`, `https://www.oddish.app/experiments/ce9932b6`):** **PASSED** with **`reward = 0.9928`** (`raw_score = 0.9993`, `deterministic = 0.9991` across 24 families / 607 graded cases with **0 dropped** and only **2/662 unstable components**, **22/24 families at `1.0000`**, and **CUA `1.0000` (8/8 PASS)**; total verifier time `4490 s`). Only 2/607 cases differed (`upstream_comp__comp__distort_node_displace` 4-spp Cycles noise, `upstream_gn__gn__geometry_bake_load` sibling bake cache).
  - **v6 `nop` (`a70cf35d`, `-12`, `https://www.oddish.app/experiments/a70cf35d`):** **PASSED** with **`reward = 0.0`**, `raw_score = 0.0`, `netns: true` (`environment` built in `1222 s`, `verifier` in `1346 s`).
  - **v7 `oracle` (`0ba71342`, `-14`, `https://www.oddish.app/experiments/0ba71342`):** **PASSED** with **`reward = 1.0000`**, **`raw_score = 1.0000`**, **`deterministic = 1.0000`** (**24/24 families at `1.0000`**, `605/605` graded cases, `0` dropped, `2/660` unstable components), **`cua = 1.0000`** (**8/8 PASS**, `0` PARTIAL, `0` FAIL, `voided: null`), `passed: true`, `netns: true` (`environment_setup: 1321 s`, `verifier: 5416 s`).
  - **v7 `nop` (`ef5e9f61`, `-15`, `https://www.oddish.app/experiments/ef5e9f61`):** **PASSED** with **`reward = 0.0`**, `raw_score = 0.0`, `netns: true` (`environment_setup: 1287 s`, `verifier: 1307 s`).
- Note on `harbor check`: `/Users/adnan/.local/bin/harbor` is installed locally, but `ANTHROPIC_API_KEY` is not exported in the local shell, so `harbor check -r resources/task-implementation.toml` and `[metadata.task_rating]` scoring await local API credentials.

### 2026-12-19: Harvest Rounds 1–3, production packaging, `nop` v2 pass, and `oracle` v3 launch

- Executed three `gcovr` coverage + determinism harvest rounds on Oddish `amd64` (`swe-m2_software-engineering_blender-harvest-e54c581e`):
  - Round 1 (`a3110b4f`, `-0`): 290 cases ran in 100 s (286/290 stable); diagnosed `gcovr` Cycles SIMD duplicate-function issue (`--merge-mode-functions=separate`).
  - Round 2 (`624e068d`, `-3`, reward `1.0`): 606 cases ran in 141 s (603/606 stable, 584/606 `rc=0`), reaching **33.5 %** overall line coverage (`299,237 / 892,449` vs 24.1 % upstream baseline). Identified Mantaflow Python 3.13 `PyImport_AppendInittab` fatal error on fluid/smoke blends and top-40 coverage gaps (`uv_parametrizer.cc`, `intern/slim`, `lineart_cpu.cc`, `editcurve.cc`, `shader_fx`, `grease_pencil_convert_legacy.cc`).
  - **Round 3 (`dbd2e045`, `-5`, reward `1.0`):** Switched to exact production build flags (`WITH_CYCLES_EMBREE=OFF`, `WITH_OPENVDB=OFF`, static OpenSubdiv 3.6.0; Release build **`1143 s` / 19.0 min** on 8 CPUs). All **610 cases** ran in **`128 s`** (605/610 stable, 602/610 `rc=0`, **150/150 `upstream_render` + 208/208 `upstream_gn` + 60/60 `upstream_comp` + 60/60 `upstream_vse` + 33/33 `upstream` + 2/2 `upstream_gp` passing `rc=0`**), lifting overall coverage to **34.8 %** (`309,388 / 889,916` lines; **38.6 %** excluding build-time-only `makesrna`; `geometry` 65.5 %, `slim` 56.7 %, `cycles` 59.5 %, `modifiers` 43.3 %, `draw` 45.5 %, `gpu` 57.4 %, `bmesh` 59.3 %, `depsgraph` 68.5 %).
- Completed production task packaging (`environment/Dockerfile`, `tests/Dockerfile`, `scripts/sync_tests.sh`, `scripts/check_gold_stage.sh`, `scripts/package.sh`, `scripts/oracle/make_oracle.py`):
  - Generated `6,990` upstream token fingerprints (`tests/verifier/upstream.sha256`) from `10,809` Blender 4.3.2 C/C++/GLSL/Python files (excluding allowed `extern/Eigen3`), `solution/upstream-sources.tar.xz` (`61.4 MiB`, patched Blender 4.3.2 + minimal OpenSubdiv 3.6.0), and `.reference-key` / `reference.sha256`.
  - Fixed `environment/Dockerfile` library assertion (`readelf -d` `DT_NEEDED` instead of transitive `ldd`, since Debian `libOpenImageIO` transitively loads `libopenvdb`), per-case read-only staging of `$SRC` and `$TESTDATA` in `grade.py` so `/data` remains `0700` root-only, helper-group permissions for `uid 10002` `.blend` cross-open inspection, and `mask_log()` masking of `build date/time` and `/data/` paths.
  - Verified `ruff check` (0 errors), `pytest checks/` (13/13 pass), and `oddish preflight` (passed).
- **Production `nop` v2 (`swe-m2_software-engineering_blender-rebuild-2e616ce0-3`, `https://www.oddish.app/experiments/36756aa8`):** **PASSED** with `reward = 0.0`, `raw_score = 0.0`, `netns: true` (`environment/Dockerfile` built in `1273 s` / 21.2 min; `tests/Dockerfile` built & verified in `1524 s` / 25.4 min).
- **Production `oracle` v3 (`swe-m2_software-engineering_blender-rebuild-2e616ce0`, `https://www.oddish.app/experiments/8a961839`):** Submitted with Round 3 fixes (`arm.pose.ik_solver`, `ib.file_format = 'PNG'`, non-modal sculpt/paint/text GUI case, deterministic GPv3 SVG, `modifiers_gen__decimate_collapse` excluded) and running end-to-end build + 24-family live-gold grading + 8-session CUA GUI rubric.

### 2026-12-19: Oddish `amd64` hardened gold build, lockdown, and determinism probe (v1–v5)

- Implemented two-phase C++ gold hardening in `scripts/gold/hardened.cc` and
  `scripts/gold/apply_hardening.py` (only active when `getegid() != getgid()`, zero effect when
  run as root in the verifier):
  - `PHASE_INIT` (during `WM_init`): strips script/Python override env vars and `--env-system-*`,
    points `BLENDER_USER_SCRIPTS=/nonexistent`, restricts `open()` of `.py`/`.pyc` to gold +
    system stdlib, and interposes `dlopen()` (exported via `source/creator/symbols_unix.map`) to
    system library dirs + gold install dir.
  - Transition (`gold_hardened_post_wm_init`, between `WM_init` and `ARG_PASS_FINAL`): top-down
    `os.walk` pre-imports lazy core addon packages (`cycles`, `io_scene_gltf2`, `io_scene_fbx`,
    `io_curve_svg`, `io_mesh_uv_layout`, `bpy_extras`, `freestyle`, etc.), pops `dis`/`marshal`/
    `_ctypes`/`cffi`/`faulthandler` from `sys.modules`, calls `setregid(gid, gid)` +
    `prctl(PR_SET_DUMPABLE, 0)`, and enters `PHASE_USER`.
  - `PHASE_USER`: C-level `PySys_AddAuditHook` blocks all `ctypes.*`, `gc.get_refer*`,
    `gc.get_objects`, `sys.settrace`/`sys.setprofile`, blocked module imports, `/proc/self/*` and
    `/proc/<pid>/*` opens, and `object.__getattr__` for `__code__`/`__closure__`/`co_*` on
    functions/methods/modules from the gold scripts dir (while allowing `import numpy` and user
    function introspection).
- Added `scripts/gold/Dockerfile` (builds `blender-4.3.2.tar.xz` with Debian's FFmpeg 7 and
  Python 3.13 patches + hardening, `-DWITH_INSTALL_PORTABLE=ON`), `scripts/feasibility/lockdown_probe.sh`,
  `scripts/feasibility/runtime_probe.sh`, and `scripts/feasibility/make_probe.sh`.
- Executed on Oddish (`swe-m2_software-engineering_blender-probe-b3113605`, `amd64` Unikraft):
  - v1 (`memory_mb = 65536`): rejected by Unikraft capacity/range limit; lowered to `cpus = 8`,
    `memory_mb = 32768`, `storage_mb = 61440`.
  - v2–v3: resolved two build-hook issues (`extern "C"` at file scope in `bpy_interface.cc`;
    `INC` instead of `INC_SYS` in `source/creator/CMakeLists.txt`).
  - v4 (trial `-7`, `https://www.oddish.app/experiments/9b02d87b`): full Release build succeeded in
    `1351 s` (22.5 min); lockdown scored 8/12, exposing three fixes (export `dlopen;` in
    `symbols_unix.map`, pop `dis`/`marshal` from `sys.modules`, switch addon pre-import from
    `pkgutil.walk_packages` to `os.walk`).
  - **v5 (trial `-9`, `https://www.oddish.app/experiments/0fe04e60`, reward `1.0`):**
    - Release build: **`1268 s` (21.1 min)** on 8 CPUs / 32 GiB RAM; `setarch x86_64 -R` works.
    - Lockdown probe: **`12 / 12 PASS` (`fail=0`)** — all 11 attack vectors blocked, plus full
      functional parity between hardened `2711` `agent` and root gold (`OBJ`/`MTL`/`STL`/`PLY`/`GLB`
      byte-identical, `FBX` size-identical `126476 B` with `Kaydara FBX Binary` header, `cycles.png`
      pixel `AE = 0`).
    - `amd64` determinism (Run A vs B, `setarch x86_64 -R`, `--threads 1`, `LP_NUM_THREADS=1`):
      `s.obj`, `s.mtl`, `s.stl`, `s.ply`, `s.glb` **byte-identical**; `cycles.png`, `workbench.png`,
      `eevee.png` **pixel AE = 0**; **both** interactive GUI captures (`sidebar` `265364 B`,
      `editmode` `279777 B`) **pixel AE = 0**.
    - Upstream self-contained Python tests: **11 / 14 passed** (`0.84–5.10 s` each).
- **Next steps:** build coverage-instrumented probe (`PROFILE=ON`) on Oddish `amd64` to measure
  baseline `gcovr` line coverage across `source/blender` and `intern/cycles` using staged upstream
  `tests/python/` + `blender-test-data`, then scaffold `environment/`, `tests/`, and `solution/`.

### 2026-12-19: Feasibility study and initial design

- Created branch `adnan/blender-rebuild` and worktree `/Users/adnan/research/swe-marathon-2-blender`
  from `origin/main` (`f008a8f8`).
- Checked Debian Trixie packaging: `blender 4.3.2+dfsg-2` builds natively on both `amd64` (38 min
  on Debian buildd, 19.8 GB build space) and `arm64` (24 min, 16.9 GB) against system packages
  (Python 3.13, FFmpeg 7, OpenColorIO, OpenImageIO, OpenEXR, OpenSubdiv, Embree, OpenVDB, TBB,
  FFTW3, GMP). Upstream `blender-4.3.2.tar.xz` is 71 MiB (sha256 `c8d6ad4e…`); official offline
  HTML manual (296 MiB) and Python API reference (74 MiB) are directly downloadable.
- Built throwaway probe image (`debian:trixie` + `blender` + `xvfb` + `xdotool` + `imagemagick` +
  Mesa) and executed runtime, render, GUI, upstream-test, `.blend`-diff, and lockdown probes:
  - Measured source tree: 2.64 M LOC `source/blender`, 349k `intern`, 256k `scripts`, 817k `extern`;
    83 modifiers, 28 constraints, 619 node types, 2,313 `bpy.ops` operators.
  - Verified headless geometry + OBJ/MTL/STL/PLY/GLB byte-identical across runs A and B; Cycles
    CPU (0.61 s), Workbench (2.1–2.9 s), and EEVEE Next (17–24 s under Mesa 25.0.7 `llvmpipe`
    OpenGL 4.5 Core Profile) all succeeded with pixel AE = 0 across runs A and B.
  - Verified full 1280×800 Blender GUI under `Xvfb` (`-noaudio`), visually inspected rendered
    viewport, `N` sidebar, and `Tab` Edit Mode screenshots (`editmode` pixel AE = 0 A vs B).
  - Verified 7/7 self-contained upstream `tests/python/` suites pass in 0.7–4.3 s each.
  - Demonstrated the embedded-Python lockdown gap on naive `setgid 2711` (`egid` leak,
    `/proc/self/maps` visible, `bl_ui` source readable) and identified the exact `WM_init` ->
    `ARG_PASS_FINAL` choke point at `source/creator/creator.cc:527` for the hardening patch.
- Drafted `instruction.md` and `README.md`. Cleaned probe Docker image and extracted source
  tarball afterward to keep host disk free.
- **Next steps:** confirm the three open design decisions above, then build a gold + coverage
  Dockerfile (`scripts/gold/Dockerfile` with `hardening.patch` and `PROFILE=ON`) and run an
  Oddish `amd64` probe (gold build time, lockdown probe, upstream suite pass/reproducibility, and
  baseline `gcov`/LLVM line coverage across `source/blender` and `intern/cycles`).

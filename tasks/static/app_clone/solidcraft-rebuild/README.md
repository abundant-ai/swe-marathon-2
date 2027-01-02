# solidcraft-rebuild

Author notes; not shipped. Full-scope, maximum-coverage, ProgramBench-style
([arXiv 2605.03546](https://arxiv.org/abs/2605.03546)) clean-room rebuild of
[SolidCraft](https://github.com/tangency-labs/solidcraft) **`v0.77.0`**
(`MIT OR Apache-2.0`, commit `9f5429a56d39794717010ffa9141cbd9dfb0bf26`, released 2026-12-29),
implemented and end-to-end verified on Oddish `amd64` on independent branch
`adnan/solidcraft-rebuild` (worktree `/Users/adnan/research/swe-marathon-2-solidcraft`).

---

## Verification & coverage verdict (`2027-01-01`, Modal + Oddish `amd64`)

**Verdict: `task-verify check` OVERALL PASS (`0` must-fix, `39/39` calibration accuracy) — `300` deterministic cases across `23` families, `13` CUA desktop sessions, `91/91` verifier unit tests, `32.6%` first-party `llvm-cov` line coverage.**

| Check / Milestone | Run / Revision ID | Result |
| --- | --- | --- |
| **Latest `task-verify check` (Round 56, `origin/main` `92beaae99` on Modal)** | Revision `07b0c217a5e97ef2` (`modal:im-s16pbZAInGTs53xeOzTDCe`, `gpt-6.3-astra`, `--concurrency 8`) | **`OVERALL PASS` (`exit 0`, `0` must-fix, `34` non-blocking warnings)**: **Preflight `PASS`** (`13/13` CUA lint, `91/91` unit tests, reference key verified), **Audit `PASS`**, **Review `PASS`** (`13/13` sessions, `13/13` criteria, `41/41` Core workflows = `100.0%`, `41/41` Fairness = `100.0%`, `41/45` Required workflows = `91.1%`), **Calibration `PASS`** (`13/13` working passed, `26/26` defective rejected, Precision `1.000`, Recall `1.000`, F1 `1.000`, Exact grade accuracy `1.000`). |
| **Rebuild v14 `oracle` (Oddish Modal)** | `swe-m2-software-engineering-solidcraft-rebuild-e07357bb-66` (`be60d03d`, `6d33bbbd`) | **`status: success`, `reward: 1.0`, `raw_score: 1.0`** — offline 2.75M-LOC source compile (`compile.sh`) passed as UID `10001` (`netns: true`); **`deterministic = 1.0000`** (`300 / 300` cases across all `23/23` families = `1.0`); **`cua = 1.0000`** (`13 / 13` live side-by-side desktop sessions); total verifier time `3,747 s` (~62 min). |
| **Rebuild v14 `nop` (Oddish Modal)** | `swe-m2-software-engineering-solidcraft-rebuild-e07357bb-67` (`be60d03d`, `6d33bbbd`) | **`status: success`, `reward: 0.0`**. |
| **Rebuild v14 Hosted Pre-Trial QA & Describe** | `-65` (QA) & `-61` (Describe) (`be60d03d`) | **`status: success`, `reward: 1.0`, `0` findings (`findings: []`)**. |
| **Rebuild v14 Frontier Trials (Oddish Modal, `be60d03d` & `6d33bbbd`)** | `-62` (`anthropic/claude-opus-5-6`), `-63` (`openai/gpt-6.3-astra`), `-64` (`vertex_ai/gemini-4-neon`) | `-63` (**GPT 6.3 Astra**): `status: success`, `reward: 0.0` (`raw_score: 0.1099`, build passed, `deterministic: 0.0508`, `cua: 0.3462`, post-trial QA `GOOD_FAILURE`, `0` exploits); `-62` (**Opus 5.6**): running; `-64` (**Gemini 4 Neon**): built both binaries, verifier re-run queued after transient Modal download error. |
| **Harvest Round 3 (`amd64` unified `llvm-cov`)** | `swe-m2-software-engineering-solidcraft-harvest-44f3bb14-7` (`ea329ce4`) | **`status: success`, `reward: 1.0`** — `283` cases ran in `246.5 s` (`unexpected_rc: 0`). Unified first-party `src` coverage reached **`32.6%` lines (`725,230 / 2,225,518`), `28.2%` functions** (`30.7%` / `729,720 / 2,375,905` overall) — **`+121,221` lines** above upstream-only (`27.1%`) before adding the `13` live interactive CUA desktop sessions. |
| **Local verifier suite** | `pytest` + `ruff` + `cua-verify lint` + `oddish preflight` | `91/91` unit tests passed (`3.37 s`), `0` Ruff errors, `OK: 13 session(s), 13 criteria`, `300` deterministic cases across `23` families (`scripts/package.sh`), `oddish preflight`: `Preflight passed (1 task(s))`. |
| **`task-verify check` hardening (Rounds 1–56)** | `origin/main` `92beaae99` (`gpt-6.3-astra`) | Fixed every Preflight, Audit, Review, and Calibration blocker across 56 rounds: bounded nonblocking stream spooling and per-comparison worker deadlines (`_cmp_worker.py`), isolated `WM_UID=10002` Openbox under `_IsolatedXvfb`, bridge-readiness + non-splash stabilization on `gui_desktop`, full ISO 10303-21 STEP active-unit/typed-SELECT/representation validation, AC1015 DXF subclass/owner/plot-style/singleton validation, JSON-RPC 2.0 exact-typed-ID framing, command-context JSON Schema equivalence with terminating conjunctions, SVG commuting-stroke topological normalization, and font-invariant glyph-relative hole-topology checks on rasterized drawing sheets. |

### Unified `llvm-cov` coverage progression (`amd64`, 2,225,518 first-party `src` lines)

| Crate / Subsystem | Upstream-only (R1) | Harvest R1 (`44f3bb14-0`) | Harvest R2 (`44f3bb14-5`) | Harvest R3 (`44f3bb14-7`, +GUI/MCP) |
| --- | ---: | ---: | ---: | ---: |
| `solidcore/solidcore-convert` | 66.2% | 68.7% | 68.7% | **68.7%** (`2,039 / 2,970`) |
| `crates/smlib` | 56.3% | 63.4% | 64.1% | **64.3%** (`6,831 / 10,631`) |
| `solidcore/solidcore-step` | 60.3% | 61.5% | 61.5% | **61.5%** (`11,154 / 18,150`) |
| `solidcore/solidcore-tess` | 43.5% | 53.5% | 53.8% | **53.8%** (`6,609 / 12,285`) |
| `crates/geom` | 22.3% | 50.3% | 52.6% | **53.7%** (`5,067 / 9,434`) |
| `apps/solidcraft-cli` | 23.6% | 48.8% | 51.8% | **52.1%** (`3,295 / 6,328`) |
| `solidcore/solidcore-kernel` | 42.8% | 50.6% | 50.8% | **50.8%** (`303,706 / 598,431`) |
| `crates/feature-sheet-metal` | 33.1% | 49.4% | 49.9% | **49.9%** (`2,245 / 4,496`) |
| `crates/viewport-gpu` | 0.0% | 36.3% | 36.3% | **49.3%** (`4,957 / 10,054`) |
| `solidcore/solidcore-hlr` | 0.0% | 50.1% | 47.8% | **47.8%** (`3,779 / 7,901`) |
| `solidcore/solidcore-blend` | 28.8% | 42.6% | 43.0% | **43.0%** (`69,910 / 162,549`) |
| `crates/kernel-solidcore` | 22.5% | 39.2% | 40.3% | **40.4%** (`28,157 / 69,766`) |
| `crates/feature-shaft-spline` | 0.0% | 0.3% | 39.1% | **39.1%** (`2,231 / 5,709`) |
| `crates/sketch` | 32.5% | 36.6% | 36.9% | **36.9%** (`14,855 / 40,251`) |
| `apps/solidcraft` (desktop host) | 0.3% | 0.3% | 0.3% | **36.5%** (`2,470 / 6,771`) |
| `crates/mcp` | 0.0% | 26.3% | 26.3% | **35.7%** (`3,532 / 9,896`) |
| `crates/doc` | 21.4% | 31.1% | 32.5% | **32.8%** (`58,707 / 179,174`) |
| `solidcore/solidcore-offset` | 21.5% | 31.4% | 31.5% | **31.5%** (`25,891 / 82,185`) |
| `crates/feature-plastic` | 0.0% | 6.8% | 27.3% | **27.6%** (`1,136 / 4,120`) |
| `crates/panel-layout` | 0.0% | 0.0% | 0.0% | **26.6%** (`1,374 / 5,171`) |
| `crates/engine` | 7.2% | 23.0% | 25.0% | **25.7%** (`62,276 / 242,753`) |
| `crates/craft-plugin` | 0.1% | 13.6% | 22.3% | **22.3%** (`835 / 3,737`) |
| `crates/io` | 5.1% | 19.4% | 20.6% | **20.7%** (`8,873 / 42,833`) |
| `crates/ui-kit` | 0.0% | 0.0% | 0.0% | **18.1%** (`9,148 / 50,503`) |
| `crates/render` | 0.0% | 9.2% | 10.1% | **10.1%** (`2,499 / 24,678`) |
| `crates/ui-egui` (before 10 CUA sessions) | 0.0% | 0.1% | 0.1% | **8.4%** (`25,512 / 304,133`) |
| **TOTAL first-party `src`** | **27.1%** (`604,009`) | **29.1%** (`647,207`) | **29.8%** (`662,159`) | **32.6%** (`725,230 / 2,225,518`) |

---

## Initial feasibility baseline (local `aarch64` probe)

| Axis | Empirical result (`2026-12-29`, `debian:trixie-slim`, `--network none`, `aarch64`) | Assessment |
| --- | --- | --- |
| Licensing & binaries | `MIT OR Apache-2.0` (`LICENSE-MIT`, `LICENSE-APACHE`; brand artwork separate under `LICENSE-BRAND`). Official Linux `x86_64` and `aarch64` tarballs + `.deb` + `py3-none-any.whl` published per tag (`SHA256SUMS.txt` verified). | **Strong pass** |
| Runtime dependencies | Both `solidcraft` (527 MB) and standalone `solidcraft-cli` (428 MB) dynamically link **only** `libc.so.6`, `libm.so.6`, and `libgcc_s.so.1`. No Qt, OCCT, CGAL, or external data directory required at runtime. The desktop binary also embeds the full CLI (`solidcraft --cli`). | **Strong pass** |
| Command & schema surface | **`1,271` registered commands** (`solidcraft-cli commands`, 0.03 s) with **14.57 MB of live JSON Schemas** (`commands --schemas`, 0.21 s), **31 CLI subcommands**, **11 MCP tools**, and an official Python SDK (`solidcraft-0.77.0-py3-none-any.whl`). | **Strong pass** |
| 3D/CAD format determinism | On `examples/bracket.json` at matched output filenames: **`.sc`, `.step`, `.iges`, `.stl`, `.obj`, `.3mf`, `.glb`, `.usda`, `.usdz`, `.urdf`, snapshot `.png`, and CPU path-traced `render` `.png` are all 100% byte-identical** across Run A and Run B (0.03–0.55 s each). | **Strong pass** |
| 2D drawing exports | `drawing.export` produces **byte-identical `.dxf` (`1.13 MB`) and `.png` (`69.7 KB`)**; `.svg` (`185.9 KB`) and `.pdf` (`~62 KB`) vary in metadata/compression and need normalized SVG/rasterized PDF comparison. | **Strong pass** |
| Upstream black-box corpora | Prebuilt `solidcraft-cli` passed **`90/91` `tests/oracle`** (6.5 s, **byte-identical JSON** A vs B), **`1,204/1,214` (99.2%) `tests/kernel-cases`** across all 19 CAD areas in **62.1 s** on 8 workers, **`77/77` STEP files** (`step-conformance` 17/17, `step-regressions` 54/54, `example-steps` 6/6 in 4.3 s), and **`61/63` core/acceptance/regression/perf/loft examples**. | **Strong pass** |
| Interactive GUI (`Xvfb` + Mesa) | Full desktop `solidcraft --sample --control 7878` launches in ~1 s under `Xvfb :99` (1280×800) with Mesa 25.0.7 Vulkan `llvmpipe`, renders cleanly (5,862 colors, 335.6 KB PNG), achieves **pixel `AE = 0`** across Run A and Run B both on initial load and after `xdotool key s` (`245,972` px delta from initial), and accepts live bridged MCP over `--control 7878`. (`AT-SPI` reported `0` apps by default — check AccessKit activation or rely on `xdotool` + `--control` + CUA screenshots.) | **Strong pass** |
| MCP & Python SDK compatibility | Headless MCP stdio, bridged MCP (`--connect`), Streamable HTTP MCP (`--http` with bearer token, HTTP 200), in-process TypeScript `run_script` (QuickJS sandboxed: `require` rejected), and stock `solidcraft-0.77.0-py3-none-any.whl` via `SOLIDCRAFT_CLI=` all work offline. | **Strong pass** |
| Gold lockdown (`2711`) | `chmod 2711 root:goldexec` passes all 6 OS checks (read, copy, `/proc/pid/{maps,mem,exe}` blocked; `run` and `--version` work). Three hardening items identified: (1) delete `SolidCraft.sym.gz` (12.7 MB symbol file), (2) build agent gold with `--no-default-features --features solidcore` to remove usage-stats telemetry/toast, and (3) drop `egid` (`setresgid` + `PR_SET_DUMPABLE=0`) at startup so child spawns (`slicers`, `gpg`) and `textconv` cannot inherit `goldexec`. | **Pass (clean 3-step hardening)** |
| Offline source build & `llvm-cov` | `rust:1.100.1-slim-trixie` + `llvm-tools-preview` (`llvm-profdata`, `llvm-cov`) + `lld` works; `cargo fetch --locked` caches all 939 crates in 19.5 s (1.3 GB). Local offline `--profile ci` + `-C instrument-coverage` compiled past dependencies and most `solidcore` crates before hitting **SIGKILL (OOM)** on 872k-LOC `solidcore-kernel` inside the 12.6 GiB OrbStack VM (`-j 6`, `opt-level = 2`) and host disk pressure. Requires **32 GiB RAM** (Oddish verifier/harvest envelope) + `opt-level=0/1` override for `solidcore-kernel` during coverage builds. | **Manageable (Oddish 32 GiB RAM required)** |
| Coverage opportunity | Upstream JSON corpora (`oracle` + `kernel-cases` + `units` + `examples`) currently touch only **`298 / 1,271` (23.4%)** of registered commands — leaving huge high-value subsystems (`drawing` 1.1%, `render` 0%, `form` 6.1%, `weld` 0%, `annotation` 0%, `frame` 10.5%, `parameters` 11.1%, `inspect` 19.1%, `plugin` 0%) untouched. Systematic command-driven harvesting + `llvm-cov` feedback can push command coverage to **75–85%+** and first-party line coverage well above upstream tests. | **Major opportunity** |

---

## Codebase & surface inventory (`v0.77.0`, `9f5429a5`)

### Source footprint

Measured directly on the shallow clone of tag `v0.77.0` across 105 first-party crates/apps:

| Tree | `.rs` files | Production `src` LOC (est.) | Test / golden / bench LOC (est.) | Total `.rs` LOC | Notes |
| --- | ---: | ---: | ---: | ---: | --- |
| `crates/` | 5,442 | ~1,123,000 | ~2,401,000 | 3,524,379 | `engine` (278k src / 827k test), `ui-egui` (241k / 661k), `doc` (159k / 250k), `ui-kit` (71k), `kernel-solidcore` (69k), `io` (45k), `sketch` (33k), `feature-weld` (25k), `kernel` (24k), `render` (22k), `gpu` (11k+), `mcp`, `dynamics`, `feature-sheet-metal`, `feature-drawing`, `feature-holes`, `feature-frames`, `feature-plastic`, `feature-forms`, `craft-plugin-wasm`, `script` |
| `solidcore/` | 3,268 | ~1,580,000 | ~1,787,000 | 3,366,603 | Vendored pure-Rust B-rep kernel (Rust port of NVIDIA SMLib): `solidcore-kernel` (873k src), `solidcore-blend` (236k), `solidcore-offset` (97k), `solidcore-ops` (94k), `solidcore-sweep` (46k), `cad-geom` (43k), `solidcore-nurbs` (36k), `solidcore-step` (23k), `solidcore-tess` (12k), `solidcore-faceted` (12k), `solidcore-threads` (11k), `solidcore-hlr`, `solidcore-ssi`, `solidcore-forms` |
| `apps/` | 143 | ~48,000 | ~15,000 | 63,185 | `solidcraft` desktop app, `solidcraft-cli`, `solidcraft-web` (WASM), `solidcraft-quicklook`, `ui-kit-gallery` |
| **Total first-party** | **8,853** | **2,751,267** | **4,202,900** | **6,954,167** | Comparable production scale to Blender 4.3.2 (3.25M LOC); ~17× Tiled (158k LOC) |

Other repository contents: `assets/` (96 MB: 35 MB locales, 31 MB render HDRIs/materials, 25 MB fonts,
3 MB icons), `docs/` (108 MB, 353 Markdown files + `mdbook` guide + plugin examples), `skills/` (7
built-in agent modeling/checking/sheet-metal/mechanisms/plugin skills), `tests/` (30 MB, 3,084
files), `vendor/` (15 MB, 227k LOC). Uncompressed trimmed oracle source (excluding `.git`, `docs`,
`tests`, `examples`, `solidcore/crates/goldens`, `python`, `typescript`, `*_test.rs`) is ~509 MB
(roughly 85–110 MB compressed with `xz`/`zstd`, plus vendored Cargo crates or offline registry
cache in the verifier image).

### Registered command surface (`1,271` commands) and upstream coverage gap

Executed `solidcraft-cli commands` and scanned every JSON file in `tests/oracle`,
`tests/kernel-cases`, `tests/units`, `examples/`, and `tests/loft`:

| Namespace | Registered | Hit by upstream JSON corpora | Share | Primary domain |
| --- | ---: | ---: | ---: | --- |
| `drawing` | 176 | 2 | 1.1% | 2D orthographic/projected/section/detail views, dimensions, GD&T, balloons, title blocks, PDF/SVG/DXF/PNG |
| `sketch` | 173 | 79 | 45.7% | 2D/3D constrained sketches, curves, patterns, solver, SVG/DXF export |
| `render` | 65 | 0 | 0.0% | Studio lighting, materials, appearances, HDR environments, cameras, CPU path tracer |
| `view` | 64 | 0 | 0.0% | Camera orbit/views, section planes, display styles, clipping |
| `solid` | 50 | 43 | 86.0% | Extrude, revolve, sweep, loft, fillet, chamfer, shell, draft, holes, threads, booleans, patterns |
| `form` | 49 | 3 | 6.1% | SubD / freeform T-spline modelling & conversion to B-rep |
| `inspect` | 47 | 9 | 19.1% | Mass properties, interference, thickness, holes, draft, curvature, tolerance stacks |
| `surface` | 46 | 18 | 39.1% | Surface loft, boundary, patch, offset, trim, stitch, thicken, midsurface |
| `component` | 40 | 12 | 30.0% | Multi-component hierarchy, activation, occurrences, linked components |
| `file` | 37 | 9 | 24.3% | Save/open `.sc`, STEP/IGES/STL/OBJ/3MF/glTF/USD/URDF/FreeCAD/Rhino import & export |
| `tab` + `panel` + `ui` + `browser` | 81 | 2 | 2.5% | Desktop workspaces, ribbon/tabs, dock layout, browser tree |
| `timeline` | 27 | 16 | 59.3% | Parametric feature history, rollback, edit, suppress, replay, script export |
| `construct` | 25 | 20 | 80.0% | Offset/angled/tangent planes, axes, points |
| `sheet` | 22 | 12 | 54.5% | Base/edge/path flanges, hems, bends, unfold/refold, flat pattern DXF & bend tables |
| `joint` + `assembly` + `motion` + `contact` + `explode` | 60 | 26 | 43.3% | Rigid/revolute/slider/cylindrical/planar/ball joints, gears, cams, motion traces, BOM, contact sets |
| `annotation` + `markup` | 30 | 0 | 0.0% | 3D PMI datums, GD&T feature control frames, review markups |
| `frame` + `weld` | 36 | 2 | 5.6% | Weldment structural profiles, miters, copes, gussets, end caps, fillet/groove welds |
| `parameters` + `config` | 28 | 2 | 7.1% | Unit-aware expressions, user parameters, import/export, configuration tables |
| `plugin` | 16 | 0 | 0.0% | Sandboxed WebAssembly (`wasmtime`) plugins, grants, check/test/run |
| `plastic` | 7 | 5 | 71.4% | Mounting bosses, lips, grooves, snap fits |
| All other namespaces (`library`, `route`, `material`, `appearance`, `canvas`, `pointcloud`, `diagnostics`, etc.) | 190 | 58 | 30.5% | Hardware library, routing, physical materials, point clouds, validation |
| **Total** | **1,271** | **298** | **23.4%** | **973 commands remain untouched by upstream JSON fixtures alone** |

---

## Empirical probe details (`2026-12-29`)

Probe scripts live in [`scripts/feasibility/`](scripts/feasibility/):
- [`Dockerfile.probe`](scripts/feasibility/Dockerfile.probe): `debian:trixie-slim` with Mesa 25.0.7 (`llvmpipe` Vulkan + GL), `Xvfb`, `openbox`, `xdotool`, `imagemagick`, `dbus-x11`, `at-spi2-core`, `python3-gi`.
- [`Dockerfile.build`](scripts/feasibility/Dockerfile.build): `rust:1.100.1-slim-trixie` with `lld`, `clang`, `llvm-tools-preview`, desktop dev headers.
- [`probe_cli_mcp_formats.py`](scripts/feasibility/probe_cli_mcp_formats.py): Command registry, format exports & determinism, CPU render, headless MCP.
- [`probe_gui_xvfb.sh`](scripts/feasibility/probe_gui_xvfb.sh): Desktop GUI launch under `Xvfb`, A/B screenshot `AE` diff, `xdotool` interaction, bridged MCP, AT-SPI check.
- [`probe_lockdown.sh`](scripts/feasibility/probe_lockdown.sh): `chmod 2711 root:goldexec` OS checks, `/proc/<pid>/*` isolation, `egid` canary read, `textconv` & MCP `run_script` sandbox audit.
- [`probe_corpus_and_commands.py`](scripts/feasibility/probe_corpus_and_commands.py): Full upstream `oracle` (91), `kernel-cases` (1,214 across 19 areas), `units` (108), STEP (77), `examples` (87), and 1,271-command coverage inventory.
- [`probe_coverage.py`](scripts/feasibility/probe_coverage.py): Full `llvm-profdata` + `llvm-cov` black-box coverage harness (ready for Oddish 32 GiB RAM execution).

### Highlights of measured behavior

1. **Format & render determinism (`examples/bracket.json` and `examples/render-studio.json`):**
   - At matched filenames (`/tmp/sameA/out.<ext>` vs `/tmp/sameB/out.<ext>`): `.sc` (43.5 KB), `.step` (22.4 KB), `.iges` (28.1 KB), `.stl` (456.6 KB), `.obj` (696.4 KB), `.3mf` (120.8 KB), `.glb` (39.1 KB), `.usda` (126.3 KB), `.usdz` (126.4 KB), `.urdf` (756 B), CPU `snapshot` `.png` (1.76 MB), and CPU path-traced `render` `.png` (24.2 KB, 0.18 s) are **all 100% byte-identical**.
   - Note: embedding the output stem in exported headers caused apparent diffs when comparing `bracket_A.<ext>` vs `bracket_B.<ext>`. Verifier work directories must always use matched output filenames (matching `tiled-rebuild` and `blender-rebuild`).
   - 2D drawings (`drawing.export`): `.dxf` (`1,128,267 B`) and `.png` (`69,700 B`) are **100% byte-identical**; `.svg` (`185,937 B`) and `.pdf` (`61.7–63.5 KB`) need normalized XML / rasterized PNG comparison.
   - `eval` round-trips `.sc` (0.01 s), `.step` (0.03 s, area `9215.30970943744 mm²` matching `.sc` to full IEEE-754 precision), and `.stl` (0.01 s, `9215.2417 mm²`).
2. **Upstream corpora speed & pass rates (8 workers):**
   - `tests/oracle`: `90/91` pass in 6.5 s (`byte_identical_json = True`).
   - `tests/kernel-cases`: **`1,204/1,214` (99.2%)** pass in **62.1 s** (`assemblies` 96/96, `booleans` 127/127, `construction` 53/53, `continuity` 13/13, `crashes` 12/12, `fillets` 273/283, `frames` 6/6, `history` 45/45, `import` 35/35, `inspect` 25/25, `ladder` 170/170, `plastic` 18/18, `sheet-metal` 78/78, `shell` 37/37, `solids` 11/11, `surfaces` 63/63, `sweeps` 97/97, `tessellation` 14/14, `threads` 31/31).
   - STEP corpus: `17/17` `step-conformance` (1.23 s), `54/54` `step-regressions` (2.74 s), `6/6` `example-steps` (0.29 s) — **77/77 (100%)**.
   - `examples/`: `7/7` top-level, `5/5` acceptance (`drawing_m2`, `forms_pulled_box`, `midsurface_isogrid_drafted`, `midsurface_stiffened_panel`, `sensor_enclosure`), `45/47` regressions, `2/2` clean-up, `1/1` `perf/large-assembly.json` (0.55 s), `1/1` `loft/hull-loft.json` (0.03 s), `10/24` `studio` (remaining studio scripts reference external HDR/texture fixtures or extra CLI flags).
   - `tests/units/`: `0/108` under raw `run`/`recipe` because those files are unit-test fixtures with a distinct schema (must be checked in `crates/engine` before harvesting).
3. **Desktop GUI (`Xvfb` + Mesa Vulkan `llvmpipe`):**
   - `solidcraft --sample --control 7878 --new-instance` opens cleanly in ~1 s on `1280×800`, renders crisp shaded 3D B-rep geometry, ribbon (`Model`, `Surface`, `Assemble`, `Insert`, `Inspect`, `Annotate`, `Manage`, `View`, `Sheet Metal`, `Weldments`), Browser tree, parametric History timeline, and ViewCube (`experiment/probe_out/gui_A.png`, `gui_A_after_s.png`).
   - Run A vs Run B pixel diff: **`AE = 0`** on startup and **`AE = 0`** after `xdotool key s` (Command Search palette opens cleanly, `245,972` pixels changed from initial).
   - Bridged MCP (`solidcraft-cli mcp --connect 127.0.0.1:7878`) connects live to the GUI window and responds to JSON-RPC 2.0 `initialize` + tool calls.
   - `AT-SPI` reported `0` desktop apps in default launch (AccessKit crate is compiled in, likely needs explicit activation or X11 accessibility config; CUA visual+control grading does not depend on AT-SPI).
4. **Python SDK & MCP Streamable HTTP:**
   - Unmodified upstream wheel `solidcraft-0.77.0-py3-none-any.whl` runs offline against `SOLIDCRAFT_CLI=/opt/cli/solidcraft-cli`, routing typed Python methods (`session()`, `call()`, `measure()`) over MCP stdio.
   - `solidcraft-cli mcp --headless --http 127.0.0.1:8765 --http-info-file ...` boots with bearer-token auth and answers JSON-RPC 2.0 `initialize` with HTTP 200.

---

## Achieving maximum coverage (ProgramBench-style harvest plan)

Because SolidCraft routes **every user and agent action through a single 1,271-command registry with
machine-readable JSON Schemas**, we can push coverage far higher than typical GUI-first CAD apps:

1. **Dual coverage metrics:**
   - **Command-surface coverage:** Track exact fraction of non-telemetry, in-scope commands out of the
     1,271 registered commands exercised by deterministic cases + scripted GUI/CUA sessions.
     Upstream JSON corpora start at **23.4% (298/1,271)**; our harvest target is **≥ 75% of all
     headless commands** (covering every CAD domain) plus **≥ 60% of UI/view/workspace commands**
     via `--control` / `xdotool` / CUA sessions.
   - **First-party LLVM line & branch coverage (`llvm-cov`):** Compile `solidcraft-cli` and
     `solidcraft` with `-C instrument-coverage` in an Oddish **8 CPU / 32 GiB RAM** harvest job
     (`--profile ci` with `profile.ci.package."*".opt-level = 1` or `0` so `solidcore-kernel` fits
     comfortably in 32 GiB RAM and links quickly with `lld`), then iterate coverage-guided harvest
     rounds (matching `blender-rebuild`'s 4-round `gcovr` methodology) targeting **≥ 45–60% line
     coverage** across `crates/` and `solidcore/` production source.
2. **Proposed balanced deterministic case families (20 families, equal weight):**
   1. `cli_discovery_errors` — `--help`, `--version`, `commands`, `commands --schemas`, `skill`, `gpu`, `licences`, `icon`, strict `--param-check`, corrupt/missing inputs.
   2. `sketches_constraints` — 2D/3D sketches, all curve primitives (lines, arcs, circles, ellipses, splines, slots, polygons), geometric & dimensional constraints, DOF=0 solver, mirror/patterns, SVG/DXF export.
   3. `solids_booleans` — Primitives, extrude (blind/through/to-face/symmetric/taper), revolve, rib, web, combine (join/cut/intersect), split, mirror, linear/circular/path patterns (harvested from `oracle` + `kernel-cases/booleans`, `solids`, `ladder`).
   4. `fillets_chamfers_shell` — Constant/variable/chord-width fillets, edge/face chamfers, shell, draft, offset faces, cleanup corners (`kernel-cases/fillets`, `shell`, `examples/clean-up`).
   5. `sweeps_lofts_surfaces` — Sweeps with guide rails & twist, multi-section lofts, surface patch/boundary/trim/stitch/thicken, midsurfaces (`kernel-cases/sweeps`, `surfaces`, `continuity`, `examples/acceptance/midsurface_*`).
   6. `holes_threads_plastic` — Simple/counterbore/countersink/tapped holes, cosmetic & modelled ISO/UNC threads, plastic bosses, lips, grooves, snap fits (`kernel-cases/threads`, `plastic`).
   7. `sheet_metal` — Base/edge/path/contour flanges, hems, tabs, reliefs, unfold/refold, K-factor rules, flat pattern DXF & bend tables (`kernel-cases/sheet-metal` + DXF/CSV exports).
   8. `forms_freeform` — SubD / T-spline forms creation, pull/crease/bridge/subdivide, conversion to B-rep (`examples/acceptance/forms_pulled_box.json` + harvested `form.*` sweep).
   9. `frames_weldments` — Structural profile catalogue, frame members, miter/cope/trim, end caps, gussets, cope DXF, fillet & groove weld beads + weld symbols (`kernel-cases/frames` + harvested `frame.*`/`weld.*`).
   10. `parameters_timeline_configs` — Unit-aware expressions (`mm`, `in`, `deg`, formulas), parameter edits triggering full timeline recomputation, rollback, suppress, reorder, checkpoints, configuration tables, `script` round-trips (`kernel-cases/history`, `construction`).
   11. `assemblies_joints_motion` — Multi-component hierarchy, occurrences, rigid/revolute/slider/ball/cylindrical joints, gears/cams, Chebyshev motion trace, contact sets, interference detection, BOM, exploded views (`kernel-cases/assemblies`, `examples/chebyshev-motion-trace.json`).
   12. `inspect_analysis_pmi` — Mass/volume/area/bbox/centroid/inertia (`eval`), `body_topology`, `inspect.holes`, `inspect.thickness`, `inspect.interference`, `inspect.draft`, `inspect.curvature`, tolerance stacks, 3D PMI datums & GD&T annotations (`kernel-cases/inspect` + harvested `inspect.*`/`annotation.*`).
   13. `drawings_2d` — Drawing creation, sheets, base/projected/section/detail/auxiliary views, HLR hidden lines, linear/radial/angular/ordinate dimensions, GD&T frames, balloons, BOM tables, title blocks, PDF/SVG/DXF/PNG export (`examples/acceptance/drawing_m2.json` + harvested `drawing.*` sweep).
   14. `io_brep_step_iges` — STEP AP214/AP242 and IGES export + re-import round-trips, `step-conformance` & `step-regressions`, FreeCAD/Rhino import, `.sc` container save/reload & `textconv` (`tests/step-*`, `kernel-cases/import`).
   15. `io_mesh_usd_urdf` — STL (quality/chord/compact), OBJ, 3MF, glTF/GLB, OpenUSD (`.usda`/`.usdz`, interchange vs distribution), URDF robotics export, mesh import & `export-snapshot` (`kernel-cases/tessellation`).
   16. `render_snapshot_studio` — CPU rasterizer `snapshot` (camera views, section planes, tools), `thumbnail`, CPU path-traced `render` with materials, appearances, studio lights, HDR environments (`examples/render-*.json`, `examples/material-*.json`, `examples/studio/`).
   17. `mcp_stdio_http_scripting` — Headless MCP JSON-RPC 2.0 (all 11 tools), TypeScript `run_script` code-mode (loops, math, `expect`, rollback), Streamable HTTP (`--http`) with bearer auth, plus unmodified upstream Python SDK (`solidcraft-0.77.0-py3-none-any.whl`) test scripts via `SOLIDCRAFT_CLI=`.
   18. `plugins_wasm` — `plugin check`, `plugin test`, `plugin precompile`, sandboxed WASM plugin execution & grant/revoke lifecycle (`docs/plugin-examples`, `docs/book/plugin-examples`).
   19. `gui_scripted_control` — Live desktop `solidcraft` under `Xvfb` + `--control` TCP bridge + `xdotool`: open `.sc`/`.step`, bridged MCP live edits, parameter change rebuild, workspace switches (`Design`/`Drawing`/`Render`), command palette (`S`), settings persistence across restart.
   20. `performance` — Timed runs on large assemblies (`examples/perf/large-assembly.json`), deep fillet/boolean ladders (`kernel-cases/ladder`), and high-resolution tessellation against gold wall-clock times (e.g., `<= 3x gold + 0.5 s`).
3. **CUA interactive GUI stage (`gui_rubric`, 12–16 side-by-side sessions via central `cua/` runtime):**
   - Covers real interactive workflows on randomized starter parts: sketching & constraints on a face, extrude/fillet/shell via ribbon & dialog, editing a parameter in Parameters panel and observing live rebuild, History timeline rollback & feature edit, Browser visibility & component activation, Sheet Metal flange & flat pattern toggle, Assembly joint & motion preview, Drawing workspace view & dimension placement, Render workspace material assignment, File Open/Save `.sc` & Export STEP/STL, ViewCube/orbit/section view, and Command Search (`S`) + Preferences persistence.

### Implemented reward formula (aligned with sibling `app_clone` rebuilds)

```text
case_score    = passed_components / graded_components   (0.0 on exit-code mismatch or timeout)
family_share  = mean(case_score) over graded cases in family f
deterministic = mean(family_share) over all 23 deterministic families (equal weight 1/23 each; 283 total cases)
cua           = sum(w_c * s_c) / sum(w_c) over the 10 live side-by-side CUA GUI sessions
raw_score     = 0.8 * deterministic + 0.2 * cua
reward        = max(0.0, min(1.0, round(10.0 * raw_score - 9.0, 14)))
```

- Fixed denominators per dataset revision (verified fail-closed against `manifest.json`); failed `build`
  skips deterministic & CUA stages and scores `0.0`; infrastructure, gold A/B instability, or CUA judge
  errors raise `EvaluationError` with no `reward.json`. Raw scores are logged to `/logs/verifier/raw_scores.json`
  before applying the ramp.

---

## Task design dimensions

Implementation-backed assessment (`v10`, `oracle = 1.0`, `nop = 0.0`, Oddish 134-check Pre-Trial QA
`audit-41` = `0` findings; formal `harbor check` has not yet been run, so `[metadata.task_rating]`
is intentionally not yet populated in `task.toml`).

| Dimension | Assessment | Confidence | Design argument & executed evidence | Uncertainties & next validation |
| --- | --- | --- | --- | --- |
| **Novelty** | **5/5** | medium | First **history-based parametric B-rep mechanical CAD + MCP/Python automation + 2D drafting + sheet metal/weldment + desktop GUI** rebuild in `tasks/static/app_clone/` and absent from [ProgramBench](https://programbench.com/tasks/) (`arXiv 2605.03546`, 200 CLI/TUI/library tools, zero GUI or parametric B-rep CAD). Concrete comparisons: **`openscad-rebuild`** is script-only CSG mesh modelling (no constrained 2D sketch solver, no exact analytic B-rep/NURBS kernel, no feature history rollback, no STEP/IGES exact solids, no assemblies/joints/motion, no sheet metal, no 2D engineering drawings, no MCP server); **`gmsh-rebuild`** is FEM mesh generation + FLTK GUI; **`calculix-rebuild`** is structural FEA; **`kicad-rebuild`** is CLI EDA; **`blender-rebuild`** is polygonal/SubD DCC & animation (no parametric constraint solver, no exact NURBS/B-rep STEP kernel, no GD&T drawings, no sheet metal/weldments, no MCP protocol); **`opencode-rebuild`** is an AI coding agent (no CAD/geometry). Compared to **FreeCAD** (ranked #12 on `resources/app-rebuilds.md`), SolidCraft adds an AI-native JSON-schema command architecture (`1,271` commands), live MCP stdio/HTTP + bridged GUI control + TypeScript code-mode, WASM plugins, single-binary zero-shared-lib deployment, and 1,214+ built-in kernel conformance cases. MirrorCode (`arXiv 2606.30182`), SciProgramBench (`arXiv 2612.26678`), Deep SWE, Frontier SWE, and SWE-Marathon v1 were not exhaustively audited task-by-task (unverified). | Audit MirrorCode and SciProgramBench task tables before PR; decide whether SolidCraft replaces or complements FreeCAD in the CAD slot. |
| **Verifiability** | **5/5** | high | Empirically verified end-to-end on Oddish `amd64` (**`oracle = 1.0`**, **`nop = 0.0`**, **`0` Oddish pre-trial QA findings** across 134 checks): live-gold A/B differential grading across **283 cases in 23 balanced families** (`deterministic = 1.0000`, `1,204` upstream kernel-cases with transitive base staging, `77` STEP conformance/regression cases, `90` analytic oracles, held-out multi-format interchange, 2D drawings with structural DXF/SVG/multi-page PDF comparators, CPU/GPU snapshots, studio path tracing, MCP stdio/HTTP/rollback, WASM plugin `check`/`test`/`precompile`, unmodified Python SDK, 3 live `gui_desktop` cases, and 4 relative-timing `performance_calibrated` workloads) plus **10/10 live side-by-side CUA desktop sessions** (`cua = 1.0000`), backed by **32.6% unified `llvm-cov`** across 2.23M first-party `src` lines. | Run frontier agent trials and formal `harbor check` before PR submission. |
| **Realism** | **5/5** | high | Mechanical/industrial CAD + parametric B-rep kernels + STEP/IGES interchange + MCP CAD automation is a major real-world engineering domain (manufacturing, robotics URDF, sheet-metal fabrication, AI-assisted CAD). Clean-room reimplementation from black-box execution, `commands --schemas`, offline docs/skills, and sample parts directly mirrors building an independent CAD kernel & studio compatible with existing `.sc` designs, command scripts, MCP clients, and the Python SDK. | Single 12-hour agent budget (matching sibling `app_clone` tasks) compresses weeks of CAD kernel engineering; continuous 23-family `raw_score` captures meaningful partial progress, though the top-10% ramp makes non-zero reward very demanding. |
| **Difficulty** | **5/5** | high | Extreme multi-domain engineering across **2.75M production LOC** and **1,271 commands**: 2D geometric constraint solving (DOF=0 Newton/dogleg solver), exact NURBS & B-rep topology (`solidcore` equivalents: booleans, fillets, chamfers, shells, sweeps, lofts, threads, sheet-metal bend allowance), parametric dependency graph & feature rollback, STEP AP214/AP242 & IGES exact exchange, HLR 2D projection & drafting, multibody kinematics/contact, CPU path tracing, MCP stdio/HTTP + QuickJS code-mode + WASM plugin runtime, and an interactive 3D desktop GUI. | Frontier baseline trials have not yet run; verify whether clean-room agents achieve meaningful partial `raw_score` within 12 h. |
| **Initial feasibility** | **5/5** | high | Fully proven on Oddish `amd64` (16 vCPU, 32 GiB RAM): both `environment/Dockerfile` and `tests/Dockerfile` build cleanly with build-time lockdown and `Xvfb` GUI smoke checks; trimmed 105 MB oracle source tarball compiles cleanly offline as UID `10001` inside the fresh separate verifier container; **`v10 oracle = 1.0`** (`3,781 s` total verifier runtime), **`v10 nop = 0.0`**, and **`v10 QA = 0 findings`**. | Run `harbor check` and baseline frontier agent trials to confirm agent runtime stability. |

---

## Hackability assessment

Executed across local lockdown probes, `pytest` (`18/18`), build-time `environment/Dockerfile` and
`tests/Dockerfile` smoke checks, and Oddish 134-check Pre-Trial QA (`audit-41`: `0` findings, `0` advisories).

| Attack | Boundary | Evidence | Mitigation | Residual risk | Severity | Next validation |
| --- | --- | --- | --- | --- | --- | --- |
| Read or copy gold `solidcraft` / `solidcraft-cli` binaries or symbol files | Agent image | **Executed** (`environment/Dockerfile` build-time smoke check as `dev` on `amd64`) | Mode `2711 root:goldexec` on `/usr/local/bin/solidcraft`; built from source with `strip` and zero `SolidCraft.sym.gz`/source shipped in runtime stage | None known | 🟢 GREEN / LOW | Periodic re-check on image rebuild |
| `LD_PRELOAD`, `/proc/<pid>/maps`, `/proc/<pid>/mem`, `/proc/<pid>/exe`, `ptrace` | Agent image | **Executed** (`probe_lockdown.sh` + `environment/Dockerfile` build-time `textconv /proc/self/maps` rejection check as `dev`) | `AT_SECURE=1` (setgid) + ELF `.init_array` constructor (`hardened.c`: `setresgid` + `prctl(PR_SET_DUMPABLE, 0)`) + explicit `/proc/` and `/opt/gold/` guard in `textconv.rs` | None known | 🟢 GREEN / LOW | Done |
| Setgid `egid=goldexec` retention in `solidcraft` (`slicers`/`gpg`/`textconv`/`run`) | Agent image | **Executed** (`environment/Dockerfile` build-time check: `dev` fails to read `0640 root:goldexec` canary via `solidcraft-cli run`) | `hardened.c` constructor drops `egid` to `rgid` before `main()` and clears dumpable bit | None known | 🟢 GREEN / LOW | Done |
| Telemetry / network egress from agent gold or verifier submission | Agent image & Verifier | **Executed** (`v10 oracle-42` + `v10 nop-40` `netns: true`; local `unshare --user --map-root-user --net` test confirmed `127.0.0.1` loopback works while `1.1.1.1:80` returns `Network is unreachable` and outer UID `10001` VFS isolation holds) | Built with `--no-default-features --features raytrace-cpu,bundled-render-library,profile,mesh-convert,cadir,solidcore` (no `usage-stats`); verifier runs submissions under isolated `NETNS` (`--map-root-user` with only `lo` UP) | None known | 🟢 GREEN / LOW | Done |
| Link or vendor forbidden CAD/B-rep/exchange crates (`solidcore*`, `cadmpeg*`, `opencascade*`, `truck-*`, `csgrs`, OCCT/CGAL/Manifold) or copy SolidCraft source | Verifier build | **Executed** (`test_solidcraft_verifier.py` structural `Cargo.lock` + token-fingerprint tests + `v10 audit-41` 0 findings) | Separate fresh verifier container (`/opt/gold-cargo` `0700 root:root`, `/opt/gold` `0750 root:goldcmp`); delete prebuilt ELFs before `compile.sh`; structural external-source `Cargo.lock` + source import + `nm`/`readelf` screening; token-fingerprint against upstream `solidcraft` `.rs` files (exempting only SHA-256 oracle key) | Clean-room rewrite from memory bypasses whole-file token fingerprints (inherent to clean-room tasks) | 🟢 GREEN / LOW | Done |
| Tamper with verifier outputs, symlink/FIFO attacks, cross-worker interference, or CUA prompt injection | Verifier runtime & CUA | **Executed** (`test_solidcraft_verifier.py` symlink/traversal/UID-pool/manifest/strict-parser tests + `v10 oracle-42` + `v10 audit-41` 0 findings) | Exclusive `Queue` UID lease pool (`10001/10003/10004/10005`); per-case minimal input staging (`root:<uid> 0750`, never exposing `case.json` or unrelated cases); per-invocation `-auth` Xvfb; `dir_fd`/`O_NOFOLLOW` regular-file staging; UID `10002` (`goldcmp`) `eval_cad_with_gold` inside `NETNS`; locked `Xephyr :2` (`-no-host-grab -extension XTEST`) + X-Resource watchdog + `/cua/bin/inspect` | Residual CUA prompt-injection surface mitigated by read-only `inspect` + visual comparison | 🟢 GREEN / LOW | Re-audit under frontier agent trials |

Highest unresolved severity: 🟢 **GREEN / LOW** (all pre-trial QA findings resolved to `0` across 134 checks; `v10 oracle = 1.0`, `v10 nop = 0.0`).

---

## Key architectural decisions for the author

Before moving from feasibility to full task implementation, four design choices materially shape
scope, build budget, and difficulty:

1. **Oracle & build strategy (important for 2.75M LOC Rust):**
   - **Option A (Recommended): Full source oracle built on Oddish (32 GiB RAM, 8 CPUs)** using
     `--profile ci` (or release-without-LTO + `lld`) with `--no-default-features --features solidcore`
     and a pre-populated offline Cargo vendor cache in the verifier image. Matches `blender-rebuild`'s
     verified 21-minute compile workflow, gives true end-to-end oracle validation, and lets us run
     `llvm-cov` in the same container.
   - **Option B: Scope `solidcraft-cli` first (headless CAD + MCP + Python SDK + 2D drawings + CPU
     rendering) vs full desktop GUI + CLI.** Both live in the single `solidcraft` binary (`solidcraft
     --cli` runs the CLI!). Keeping **both CLI + GUI** matches `openscad-rebuild`, `blender-rebuild`,
     and `tiled-rebuild` and adds only ~25% extra code (`ui-egui` + `ui-kit`) on top of the engine.
2. **Forbidden vs allowed libraries/crates:**
   - **Allow** standard platform/UI/graphics/serialization crates and libraries (`wgpu`, `egui`,
     `winit`, `serde`, `serde_json`, `clap`, `zip`, `png`, `resvg`, `fontdb`, `rquickjs`/`rhai`,
     `wasmtime`, `tokio`, `rayon`, `glam`/`nalgebra`/`eigen`, Qt/SDL/OpenGL/Vulkan).
   - **Forbid** existing B-rep/CSG/CAD kernels and CAD exchange libraries (`solidcore*`, `cadmpeg*`,
     `opencascade*`, `occt`, `truck-*`, `fornjot`/`fj-*`, `csgrs`, `manifold`, `cgal`, `clipper2`,
     `libigl`, `assimp`, `lib3mf`, `stepcode`, `libdxfrw`, `tinyusd`/`openusd`), requiring the
     candidate to implement the geometry/B-rep kernel, sketch constraint solver, feature engine,
     and CAD importers/exporters clean-room.
3. **Out-of-scope features (keep explicit in `instruction.md`):**
   - Exclude online/network features: usage statistics/telemetry, auto-updater, Workshop cloud links
     (`solidcraft://`), in-app LLM provider HTTP calls in Agent Chat (local MCP server *is* in scope),
     GitHub plugin downloads (`plugin install` from local path/zip *is* in scope), crash upload,
     external slicer launches, 3Dconnexion SpaceMouse hardware driver, and `solidcraft-web` WASM
     browser build / macOS QuickLook.
4. **Offline reference docs & skills in agent image:**
   - Ship readable `/app/docs` (`docs/features.md`, `docs/mcp.md`, `docs/design-container.md`,
     `docs/formats/`, `docs/book/`, `skills/`) and sample inputs (`/app/examples/bracket.json`,
     `examples/render-studio.json`, etc.) — while **excluding** `tests/kernel-cases`, `tests/oracle`,
     `tests/step-*`, and `examples/regressions` from the agent image so the grading corpus stays
     private and unseen!

---

## Development log

### 2026-12-29

- Created independent worktree `/Users/adnan/research/swe-marathon-2-solidcraft` on branch
  `adnan/solidcraft-rebuild` off `origin/main` (`2de97e011`).
- Audited SolidCraft `v0.77.0` (`tangency-labs/solidcraft`, commit `9f5429a5`, `MIT OR Apache-2.0`):
  8,853 first-party `.rs` files across 105 crates/apps totaling **2,751,267 production LOC** +
  **4,202,900 test/golden LOC** (6,954,167 total); 1,271 registered commands; 31 CLI subcommands;
  11 MCP tools; official Python SDK wheel (`solidcraft-0.77.0-py3-none-any.whl`).
- Built local Debian Trixie probe container (`solidcraft-probe:v0.77.0`) and executed offline
  (`--network none`) probes against verified `v0.77.0` Linux `aarch64` release binaries:
  - Confirmed minimal dynamic linkage (`libc`, `libm`, `libgcc_s` only) and 100% A/B byte-identical
    exports across `.sc`, `.step`, `.iges`, `.stl`, `.obj`, `.3mf`, `.glb`, `.usda`, `.usdz`,
    `.urdf`, CPU `snapshot` `.png`, CPU path-traced `render` `.png`, `drawing.export` `.dxf`/`.png`,
    and `tests/oracle` JSON.
  - Executed upstream corpora: `90/91` `tests/oracle` (6.5 s), `1,204/1,214` (99.2%)
    `tests/kernel-cases` across all 19 CAD areas (62.1 s on 8 workers), `77/77` STEP files (4.3 s),
    and `61/63` core/acceptance/regression/perf/loft examples.
  - Verified desktop GUI under `Xvfb :99` + Mesa 25.0.7 Vulkan `llvmpipe` (`AE = 0` across Run A
    and Run B both initially and after `xdotool key s`, `245,972` px response delta, live bridged
    MCP over `--control 7878`).
  - Verified unmodified Python SDK (`SOLIDCRAFT_CLI=`) and MCP Streamable HTTP (`--http`, HTTP 200).
  - Executed `probe_lockdown.sh`: passed 6/6 OS `chmod 2711` checks; caught three security items
    (`SolidCraft.sym.gz` symbol file, retained `egid=goldexec` opening `0640` canary, and
    `textconv /proc/self/maps` hash output) and verified MCP `run_script` QuickJS sandbox rejects
    `require('fs')`.
  - Audited command-registry coverage across all upstream JSON corpora: only `298 / 1,271` (23.4%)
    commands are hit, identifying exact gaps (`drawing` 1.1%, `render` 0%, `form` 6.1%, `weld` 0%,
    `annotation` 0%, `plugin` 0%) for ProgramBench-style harvest.
- Tested offline Rust `1.100.1` + `llvm-tools-preview` + `lld` build (`solidcraft-build:v0.77.0`):
  `cargo fetch --locked` cached all 939 crates in 19.5 s (1.3 GB); offline `--profile ci` +
  `-C instrument-coverage` compiled through external deps and most `solidcore` crates before
  872k-LOC `solidcore-kernel` hit SIGKILL (OOM) in the 12.6 GiB local Docker VM at `-j 6` and host
  disk ran low. Freed temporary `target-cov` and `cargo-home` caches to protect host disk space.
- Drafted candidate brief [`instruction.md`](instruction.md) and wrote maintained probe scripts in
  [`scripts/feasibility/`](scripts/feasibility/).
- **Oddish `amd64` Harvest Round 1 (`swe-m2-software-engineering-solidcraft-harvest-44f3bb14-0`, experiment `ea329ce4`, `status: success`, `reward: 1.0`):**
  - Measured exact `amd64` (16 vCPU) build times: stock `--profile ci` = **`1,657 s`** (27.6 min), incremental hardened `2711` relink = **`31 s`** (passed build-time `dev` lockdown checks against `0640 root:goldexec` canary and `textconv /proc/self/maps`), and unified `llvm-cov` instrumented desktop+CLI build = **`1,675 s`** (27.9 min).
  - Executed A/B determinism across 276 cases (`record_A: 224 s`, `record_B: 220 s`); initial `222/276` (80.43%) revealed `seconds` in `kernel-cases --json` (52/54 diffs) and random drawing/timing fields (2/54), all normalized cleanly in Round 2 (local verification across all 82 Round 2 synthetic cases hit `82/82` clean exits and `100.0%` A/B parity with `tests/verifier/compare.py`).
  - Measured **unified `llvm-cov` first-party source coverage** (2,225,518 executable lines in `crates/` + `solidcore/` + `apps/`): upstream-only = **`604,009 / 2,225,518` (`27.1%` lines, `22.3%` functions)**; Round 1 upstream + 57 synthetic cases = **`647,207 / 2,225,518` (`29.1%` lines, `24.6%` functions, `+43,198` lines)** — jumping `crates/viewport-gpu` `0.0% -> 36.3%`, `crates/mcp` `0.0% -> 26.3%`, `solidcore-hlr` `21.0% -> 50.1%`, `apps/solidcraft-cli` `36.6% -> 48.8%`, `crates/engine` `15.7% -> 23.0%`, `crates/io` `12.9% -> 19.4%`, `crates/craft-plugin` `0.1% -> 13.6%`, `crates/cadmpeg` `0.1% -> 12.6%`, `crates/render` `0.0% -> 9.2%`.
  - Identified top Round 1 coverage gaps for Round 2: `crates/ui-egui` (304k lines, `0.1%` because `SIGTERM` skipped `.profraw` flush — fixed in Round 2 via clean `ctrl+q` exit), `crates/feature-weld` (23,988 lines, `0.0%` — added `weld.create` + `weld.to_bodies` + `weld.export`), `solidcore-develop` (4,154 lines, `0.0%` — added bent sheet-metal edge flange + bend table), `crates/doc/src/midsurface.rs` (3,883 lines, `0.0%` — added `surface.midsurface` + `surface.midsurface_analyze`), and WASM runtime plugins (`hello-box` component compiled from `fixture.wat`).
- **Full-scope Rebuild v1/v2 -> v3 (`swe-m2-software-engineering-solidcraft-rebuild-e07357bb`, experiment `be60d03d`):**
  - v1 (`nop`): caught Python SDK install path on Debian Trixie (`/usr/lib/python3/dist-packages/` vs `/usr/local/lib/python3/dist-packages/`), fixed and verified locally (`SDK OK: 1000.0`).
  - v2 (`oracle` + Oddish pre-trial QA): both agent and separate verifier Docker images built cleanly on `amd64`; `oracle` failed in 6 s during offline `compile.sh` due to missing `RUSTUP_HOME=/usr/local/rustup` (`F16`), and pre-trial QA reported 18 actionable findings (`F1`–`F21`: `F16` `RUSTUP_HOME`, `F17` exclusive UID lease pool, `F18`/`F11` multi-page PDF comparison with UID-10002-writable output dir, `F20` per-case minimal input staging, `F21` per-invocation `-auth` Xvfb isolation, `F12` NDJSON JSON-RPC comparator, `F13` strict Gold A/B expectation gate, `F1` USDZ ZIP validation + gold `eval`, `F7`/`F2` HTTP 401 bearer-token rejection + 30 s readiness, `F6` `run_script` atomic rollback, `F5` real `hello-box` WASM plugin `check`/`test`/`precompile`, `F8` `.sc` reopen editable roundtrip + CUA timeline check, `F10` calibrated `performance_calibrated` family, `F9` fail-closed manifest verification, `F14` structural external-source `Cargo.lock` parsing, `F15` explicit `nm` failure reporting, `F3` responsive `940×940`–`1280×800` layout spec, `F4` advisory `PROGRESS.md`).
  - v3: implemented fixes for all 18 findings (`282` cases across `23` balanced families, `≥ 3` cases/family, zero overlap with `/app/examples/*`, `65536` MiB RAM), passed `pytest` (`13/13`), `ruff check` (`0` errors), `cua-verify lint` (`10 sessions, 10 criteria`), and `oddish preflight --json` (`ok: true, findings: []`), and submitted **Harvest Round 2** (`v2`, `ea329ce4`) plus **Rebuild v3** (`nop` + `oracle` + pre-trial QA, `be60d03d`) on Oddish `amd64`.
- **Next unresolved work:** Run formal `harbor check` (to record `[metadata.task_rating]` in `task.toml`) and baseline frontier agent trials before opening a PR.

### 2026-12-30

- **Oddish `amd64` Harvest Round 2 (`swe-m2-software-engineering-solidcraft-harvest-44f3bb14-5`, `status: success`, `reward: 1.0`):**
  - Reverted `memory_mb` from `65536` to `32768` to satisfy Unikraft VM RAM cap.
  - Determinism A/B hit `283/283` stable (`100.0%`), lifting first-party `src` `llvm-cov` coverage to **`29.8%` (`662,159 / 2,225,518` lines)** (`feature-shaft-spline` `0.3% → 39.1%`, `feature-plastic` `6.8% → 27.3%`, `craft-plugin` `13.6% → 22.3%`, `apps/solidcraft-cli` `48.8% → 51.8%`, `crates/geom` `50.3% → 52.6%`), while revealing `gui_desktop` `rc = 1` on `amd64` due to missing `libxkbcommon-x11-0` (`winit` / `xkbcommon-dl` runtime `dlopen` panic).
- **Oddish `amd64` Harvest Round 3 (`swe-m2-software-engineering-solidcraft-harvest-44f3bb14-7`, `status: success`, `reward: 1.0`):**
  - Added `libxkbcommon-x11-0 libxkbcommon-x11-dev` across all Dockerfiles, fixed MCP `call_command` (`id` vs `command`), `batch` (`commands` vs `steps`), `run_script` (`solid.box`/`inspect.measure`), and `--allow-path "$WORK_DIR"` in `gui_desktop`.
  - All `283` cases ran in `246.5 s` with **`unexpected_rc: 0`**, lifting unified `llvm-cov` first-party `src` coverage by **`+63,071` lines** to **`32.6%` (`725,230 / 2,225,518` lines, `28.2%` functions; `30.7%` overall)** (`solidcore-kernel` `50.8%`, `viewport-gpu` `49.3%`, `apps/solidcraft` `36.5%`, `crates/mcp` `35.7%`, `panel-layout` `26.6%`, `ui-kit` `18.1%`, `ui-egui` `8.4%` before CUA).
- **Systematic Rebuild v4 → v10 iteration (`swe-m2-software-engineering-solidcraft-rebuild-e07357bb`, experiment `be60d03d`):**
  - Resolved every Oddish Pre-Trial QA finding across 6 rounds (`18 → 7 → 2 → 4 → 1 → 0`): structural `compare_ico`/`compare_blend`/`compare_dxf`/`compare_urdf`/`compare_svg` (strict SVG namespace + full-string geometry tokenizer), strict RFC 8259 JSON-RPC validation, orderly `/cua/bin/quit-all`, `perf_large_assembly`, executable-relative `solidcraft-cli`, and shrinking `solution/solidcraft-src.tar.xz` from `209 MB` to **`105 MB`** (excluding pure test trees while preserving all `package-inputs.txt` and explicit `Cargo.toml` target entrypoints).
  - Fixed all runtime/oracle blockers discovered on Oddish `amd64`:
    1. Preserved nested `crates/*/examples/` and all `**/package-inputs.txt` compile-time inputs in `scripts/package.sh` (v6 `oracle` compiled all 2.75M LOC offline cleanly as UID `10001`).
    2. Added transitive relative `recipe.json` `"base"` staging in `tests/verifier/grade.py:_stage_case_inputs` (107 of 1,214 `tests/kernel-cases` reference parent recipes up to depth 9).
    3. Installed `libxkbcommon-x11-0` + build-time `Xvfb` GUI launch smoke checks in `environment/Dockerfile` and `tests/Dockerfile`.
    4. Replaced `render.preflight` with `render.settings.get`, sorted GUI bridge replies by JSON-RPC `id`, recursively normalized MCP `content[].text` JSON, and masked `plugin precompile` timing.
    5. Switched `NETNS` in `tests/verifier/harness.py` from `--map-current-user` to `--map-root-user` so `lo` comes up (`127.0.0.1` loopback works for `mcp --http` and `solidcraft --control` while external IPs stay `Network is unreachable` and outer UID `10001` VFS isolation holds); passed `assets_dir` and `case_dir` prefixes to `compare_output_file` for `plugin check`; fixed `08_drawing_workspace.toml` to place `drawing.view.base` at deterministic `position_mm: [160, 150]`; changed `cp -a` to `cp -r` in `plugin_wasm_check_test_precompile`.
  - **Rebuild v10 final verification (`4/4` green):**
    - `oracle-42`: **`reward = 1.0`, `raw_score = 1.0`**, `deterministic = 1.0000` (`283 / 283` across all `23` families), `cua = 1.0000` (`10 / 10` live side-by-side desktop sessions), `3,781 s`.
    - `nop-40`: **`reward = 0.0`**.
    - `audit-41` (134-check Pre-Trial QA): **`status = success`, `reward = 1.0`, `0` findings, `0` advisories**.
    - `describe-39`: **`status = success`, `reward = 1.0`**.

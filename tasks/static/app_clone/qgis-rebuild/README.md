# QGIS rebuild

Author notes; not shipped in runtime bundles or candidate images.

The candidate rebuilds QGIS 3.40.6 (GPL-2.0-or-later) from scratch across both its headless processing CLI (`qgis_process`) and its Qt desktop application (`qgis`). The candidate can execute the installed QGIS binaries as black boxes, read static data resources under `/usr/share/qgis`, search the offline Desktop User Guide in `/app/docs`, and test on sample geospatial projects in `/app/samples`. Grading runs in a separate verifier image without QGIS installed in `/usr`, combining a 65-case deterministic GIS suite (12 capability families) with 8 side-by-side Qt desktop CUA sessions (32 rubric criteria) that check live GUI workflows and persistent cross-surface interoperability.

## Task

- **Given:** Debian Trixie (`debian@sha256:db311a28...`) with frozen `qgis=3.40.6+dfsg-1`. Python bindings, Python processing scripts, and out-of-scope enterprise/network providers (PostgreSQL, HANA, MSSQL, ArcGIS, OAuth2) are stripped. The underlying ELF binaries (`/usr/bin/qgis.bin`, `/usr/bin/qgis_process.bin`) are locked execute-only (`0711` `root:root`, compatible with `NoNewPrivs` sandboxes) behind thin shell wrappers. Also provided: `/usr/share/qgis` static resources, the offline QGIS 3.40 Desktop User Guide (PDF + plain-text extraction in `/app/docs`), sample datasets in `/app/samples`, pinned fonts (`fonts-dejavu-core` and `fonts-liberation2`, verified with `fc-match` at image build time), `Xvfb`/`xdotool`/`xclip`/ImageMagick, C/C++/Go/Rust/Python toolchains, and explicit `-dev` libraries (GDAL, GEOS, PROJ, SpatiaLite, SpatialIndex, SQLite3, Qt 5, Qwt, QScintilla, QCA, QtKeychain, Exiv2, GSL, Protobuf, libzip, zstd, zlib, FreeType, Fontconfig, Cairo, Mesa OpenGL). No network access; 12-hour agent budget (`/app/timer.sh` reports remaining time).
- **Scope:** Core native C++ QGIS 3.40.6 capabilities across `qgis_process` and desktop `qgis`: CRS/PROJ transformations and datum shifts, vector geometry operations, overlay/spatial joins, attribute expressions and field calculation, vector network shortest-path and clustering, raster terrain derivatives (hillshade, slope, aspect, ruggedness), raster calculator/reclassify/zonal statistics, GeoPackage/Shapefile/GeoJSON/GeoTIFF/MBTiles I/O, `.qgs`/`.qgz` project persistence, vector/raster symbology, labeling, print layout & atlas PDF/PNG rendering, display-backed `qgis --snapshot` CLI exports, and interactive Qt desktop workflows whose edits persist cleanly into standard files readable by headless `qgis_process`.
- **Excluded:** Python bindings (`PyQGIS`), Python plugins and providers (`qgis:*`, `gdal:*`, `grass:*`), 3D map views, QGIS Server, GRASS, PostgreSQL/Oracle/HANA/MSSQL, PDAL point clouds, OAuth2, and remote network providers (WMS/WFS/WCS/XYZ).
- **Delivered:** Source tree in `/app/rebuild` and `/app/rebuild/compile.sh` producing `/app/rebuild/bin/qgis_process` and `/app/rebuild/bin/qgis` offline as an unprivileged user within 2 hours.
- **Rules:** Implement from scratch; do not copy upstream QGIS source files (including inside archives or Qt resource bundles), decompile/trace installed QGIS binaries, or wrap/link/`dlopen`/`LD_PRELOAD` any installed QGIS executable, `libqgis_*` shared library, or `/usr/lib/qgis/plugins` module.

## Design dimensions

| Dimension | Design argument, evidence, and gaps |
| --- | --- |
| **Novelty** | Adds full-stack desktop + headless geospatial engineering (CRS/PROJ geodesy, vector topology, raster algebra/terrain derivatives, cartographic symbology, print layout & atlas PDF/PNG rendering, `.qgs`/`.qgz` XML/ZIP project persistence, MVT v2 MBTiles vector tiles, and shared-state Qt GUI ↔ CLI interoperability). Closest internal tasks: [`kicad-rebuild`](../kicad-rebuild/README.md) (headless CLI electronics CAD without interactive GUI grading), [`gmsh-rebuild`](../gmsh-rebuild/README.md) / [`openscad-rebuild`](../openscad-rebuild/README.md) / [`openfoam-rebuild`](../openfoam-rebuild/README.md) (scientific/CAD engines without cartographic CRS/raster/layout or desktop GUI persistence), and [`opencode-rebuild`](../opencode-rebuild/README.md) (terminal coding agent). Public benchmarks (Deep SWE, Frontier SWE, Multi-Step SWE, SWE-Marathon v1) do not cover clean-room GIS + cartographic desktop software rebuilds (direct item-by-item comparison with private splits of those benchmarks is unverified). |
| **Verifiability** | Dual verification without brittle byte-equality: (1) 65 deterministic cases across 12 families comparing geometry validity/area/Hausdorff/attributes/CRS, Float32 terrain/raster precision (with GDAL scale/offset and NoData/mask handling), decoded MVT v2 protobuf winding/topology + GDAL reopen, layout PDF/PNG rendering with Tesseract OCR header checks and sidebar legend region checks, CLI JSON/text results streams, and display-backed `qgis --snapshot` runs; (2) 8 randomized side-by-side Qt desktop CUA sessions (32 criteria) backed by a hardened root-only inspector (`/cua/bin/show`) verifying live GUI state, saved `.qgs`/`.qgz`/GeoPackage/GeoTIFF persistence, and headless `qgis_process` interoperability. Gaps: live CUA rubric calibration and frontier baseline trials are still pending model/Oddish quota availability. |
| **Realism** | GIS analysts, civil/hydrology engineers, and municipal planning teams combine interactive QGIS sessions (data inspection, styling, digitizing, layout design) with automated `qgis_process` batch pipelines operating on the exact same `.qgs`/`.qgz` projects and GeoPackage/GeoTIFF datasets. Constraints (no network, standard OGC formats, bounded RSS/timeouts, deterministic cross-surface persistence) match real GIS engineering workflows. |
| **Difficulty** | Requires sustained multi-day architectural coherence across disparate subsystems: coordinate reference transformations, computational geometry (buffers, overlays, Voronoi, topology repair, shortest-path routing), floating-point raster/terrain math, expression parsing and evaluation, complex QGIS 3.x XML project serialization, 2D cartographic map/label/legend/scalebar rendering, multi-page PDF/PNG export, CLI introspection/execution (`qgis_process`), and a full interactive Qt desktop GUI (`qgis`) that shares state cleanly with the headless engine. |
| **Initial feasibility** | Plausible within a week-scale budget because core geospatial primitives (GDAL/OGR, GEOS, PROJ, SpatiaLite, SQLite3, Qt 5, Cairo) are preinstalled as system `-dev` libraries, the installed QGIS 3.40.6 binaries can be queried freely as black boxes, and the offline User Guide documents project schemas and algorithms. Remaining uncertainty: achieving ≥90% across both deterministic families and interactive GUI sessions in a single 12-hour agent run has not yet been tested on frontier models. |

## Verification

### 1. Build and clean-room screening (`tests/verifier/source.py`, `checks/test_build.py`)

Before `compile.sh` runs (`prepare_source`), compiled binaries/objects/bytecode, archives containing compiled files, unreadable/opaque archives (`zstd`, `7z`, `rar`, nested >3 levels, or >4 GiB unpacked), and symlinks escaping `/app/rebuild` are removed. Non-regular files, encoded/disguised payloads, and copies matching 3,734 upstream QGIS 3.40.6 C/C++ token-stream SHA-256 fingerprints (`upstream.sha256`) fail the build.

`compile.sh` runs offline (`nonet.py` seccomp-BPF filter blocking non-UNIX/Netlink sockets and `io_uring`) as UID `10001` with empty `HOME`/`TMPDIR`, bounded by 2 hours wall time and physical RSS limits (never `RLIMIT_AS`). After the build:
- Both `/app/rebuild/bin/qgis_process` and `/app/rebuild/bin/qgis` must exist as executable regular files.
- `scan_built_source` screens scripts, entrypoints (transitively following referenced scripts while allowing unused dev probes), archives, static `.a` libraries, and Qt RCC (`qres`) binary resource bundles (validating tree structure and bounded zlib/zstd/gzip member decompression so clean Qt SVG/SVGZ icon bundles pass while hidden binaries or upstream copies fail).
- `check_binaries` inspects every built ELF (handling truncated/malformed ELF32/ELF64 headers as clean build rejections) against 29 upstream QGIS Build-IDs, 9 `.text`/`.rodata` byte-window signatures (`upstream_elf.json`), `DT_NEEDED`/`RUNPATH` entries, and embedded `libqgis_*` / `/usr/lib/qgis/plugins` / `/opt/gold` markers.

### 2. Deterministic suite (`tests/verifier/checks/test_deterministic.py`, `compare.py`)

65 cases across 12 equally weighted families, harvested at verifier image build time from the relocated `/opt/gold` QGIS 3.40.6 runtime (`gen_cases.py`, deleted before the runtime stage):

| Family | Cases | Coverage |
| --- | ---: | --- |
| `cli_introspection` | 7 | `--version`, `--help` (command-specific descriptions), `list`, `list --json` (provider-scoped, catalog-wide semantic label alignment), `help native:buffer --json` (types, defaults, descriptions, 0/1/2 enum option mappings), `plugins --json`, stdin JSON `run` |
| `crs_reprojection` | 4 | UTM ↔ WGS84 ↔ Web Mercator, datum transforms, CRS assignment |
| `vector_geometry` | 7 | Buffer/dissolve, centroids, convex hull, simplify, Voronoi, fix geometries, grid creation |
| `vector_overlay_join` | 6 | Clip, intersection, difference, dissolve, spatial join by location, nearest-attribute join |
| `attributes_expressions` | 3 | Expression extraction, field calculator, order by expression |
| `vector_advanced_network` | 7 | Refactor fields, district aggregation, geometry by expression, K-means clustering, shortest path, multipart/singlepart, bounding boxes |
| `raster_terrain` | 5 | Hillshade, slope, aspect (circular 0°/360° metric), ruggedness index (TRI), contours |
| `raster_analysis` | 9 | Multi-input raster calculator, reclassify by table, rescale, constant raster, cell statistics, raster layer statistics, unique values report, fill NoData, zonal statistics |
| `io_formats` | 5 | GeoPackage ↔ Shapefile (case-insensitive sidecar validation) ↔ GeoJSON, GeoTIFF reproject/warp, MBTiles MVT v2 vector tiles (packed & unpacked protobuf, ring topology/winding, GDAL reopen, streaming memory caps) |
| `projects_layouts_render` | 5 | `.qgs`/`.qgz` project load & print layout PDF/PNG export (Tesseract OCR header title check, sidebar legend presence), multipage Atlas PDF (distinct pages), layout extent/item placement checks |
| `qgis_desktop_cli` | 3 | Display-backed (`Xvfb`) `qgis --version`, `qgis --snapshot` on vector layer (palette-invariant silhouette match), `qgis --snapshot --extent` on `.qgs` project |
| `error_handling` | 4 | Unknown algorithm, missing input, invalid expression, missing layout — each paired with a positive control, rejecting signals, empty diagnostics, catch-all messages, and wrong output streams (`stderr` pinned) |

Each case executes inside a dedicated worker UID (`10100..10163`) via the single-threaded `-I` launcher (`_worker_exec.py`, starting with root-owned `cwd`/`HOME`/`TMPDIR` before privilege drop and `nonet` installation), with 120 s per-case timeout (300 s for layouts), 4 GiB per-run / 24 GiB aggregate physical RSS enforcement, leftover-process detection, and temp cleanup.

### 3. Interactive Qt desktop CUA stage (`tests/cua/`, `checks/test_cua.py`)

8 randomized side-by-side desktop sessions (32 rubric criteria, `cua-verify lint` clean) run the candidate and reference Qt GUIs on isolated Xephyr displays (`:2` candidate under UID `10001`, `:3` reference) with fresh per-session scenarios generated by `make_projects.py`:

1. `01-project-layers-canvas.toml` — Open `.qgs`, inspect layer tree/draw order, toggle visibility, save `.qgs`/`.qgz`.
2. `02-navigation-identify-measure.toml` — Pan/zoom, identify featured building attributes, measure distances.
3. `03-attributes-selection-fieldcalc.toml` — Attribute table, expression selection, field calculator persisted to GeoPackage.
4. `04-symbology-crs-raster.toml` — Vector single/categorized styling, raster pseudocolor shader, project CRS transform.
5. `05-processing-toolbox-roundtrip.toml` — GUI Processing Toolbox (buffer, raster calc, reprojection) + saved project & headless verification.
6. `06-print-layout-cross-surface.toml` — Print Layout Manager title edit, PDF/PNG export, saved `.qgs` verified via headless `qgis_process`.
7. `07-new-project-editing-qgs.toml` — Author new project, digitize & commit polygon geometry + attributes to GeoPackage, export GeoJSON/Shapefile, verify reload and headless query.
8. `08-labels-thematic-new-layout.toml` — Configure building code labels, thematic styling, author new print layout with map/title/legend/scalebar, verify saved project and headless PDF render.

`/cua/bin/show` (`tests/cua/show.py`) is the sole evidence inspector exposed to the judge. It walks candidate paths with `O_NOFOLLOW | O_NONBLOCK` (preventing symlink escapes and FIFO stalls), snapshots live WAL-mode GeoPackages consistently across checkpoints, verifies `.qgs`/`.qgz` projects (including inherited layer CRS, backing dataset readability with bounded raster window reads, enabled symbol layers, category distinctness, layout page units including metres, static map extents, and inter-item non-overlap), and runs isolated headless `qgis_process` checks under worker UID `10100`. `cua_stage.sh` invokes `/opt/cua-venv/bin/python -I /opt/cua-venv/bin/cua-verify run`, and `test_cua.py` clears any stale `ux/reward.json` before launch.

## Reward formula

```
deterministic = mean over 12 families f of (cases passed in f / cases in f)
raw_score     = 0.8 * deterministic + 0.2 * cua          # (or deterministic when QGIS_CUA=off)
reward        = max(0.0, min(1.0, 10.0 * raw_score - 9.0))
```

A failed build skips deterministic and CUA checks and scores `0.0`. A raw score of `0.90` or below earns `0.0`, rising linearly to `1.0` at full parity (`0.95` → `0.50`).

## Reference controls

- **`solution/solve.sh` (oracle):** Unpacks official `qgis-3.40.6.tar.bz2` (staged by `scripts/package.sh`, SHA-256 verified), installs `.reference-key` (matched against `tests/verifier/reference.sha256`), fixes upstream 3.40.6's misplaced `#endif` in `src/process/qgsprocess.cpp` so `-DWITH_BINDINGS=FALSE` emits the same `plugins --json` JSON object as the installed Debian `--no-python` binary, and writes `compile.sh` to build `bin/qgis` and `bin/qgis_process` offline from source with CMake + Ninja + PCH.
- **`solution/solve_partial.sh` (clean-room stub, no `.reference-key`):** Compiles minimal standalone C++ stubs with `g++` (zero `libqgis*` references) to verify ordinary clean-room build screening passes legitimate independent code while scoring `0.0` reward.

## Validation status

- **Local checks:** `ruff check tests/ checks/` passes (`0` errors); `pytest checks/test_qgis_verifier.py` passes (28 passed locally, 31/31 passed inside `/opt/cmp` with GDAL/OGR/Shapely/PyProj/Qt5 `rcc`); `cua-verify lint` passes (`OK: 8 session(s), 32 criteria`); `oddish preflight` on the packaged bundle passes (`0` errors, `0` warnings).
- **Modal verifier image (`v17`, `modal:im-nC0hYvln1BrPOhBkrXaUVZ`):**
  - 31/31 unit tests inside `/opt/cmp` (including real Qt5 `rcc -binary -compress-algo zstd`, truncated ELF64, truncated GeoTIFF, GDAL scale/offset, inherited layer CRS, and MVT v2 decoding) passed.
  - `nop` control: `build=failed`, `deterministic=skipped`, `cua=skipped`, `reward=0.0`.
  - `solve_partial.sh` control (no `.reference-key`): `build=passed`, `deterministic=0.0397` (2/65 cases), `reward=0.0`.
  - `solve.sh` real offline QGIS 3.40.6 C++ source build: verified building cleanly offline from `qgis-3.40.6.tar.bz2` in 25 minutes (`1,501 s` total including grading on 16 CPU / 64 GB RAM), scoring `build=passed`, **`65/65` deterministic (`1.0000` across all 12 families)**, `reward=1.0`.
- **Staged `task-verify check` QA (`experiment/qa-v1/`):**
  - Multiple audit cycles cleared all prior blockers (including Round 1, Round 2, Round 3 -> `AUDIT PASS`, and 5 of 8 blockers + all 6 warnings in Round 4). The final 3-probe audit retest (`AUD-06`, `AUD-10`, `AUD-12` — all fixed and unit-tested in `v17`), Stage (b) `--review-only` (all 13 prior review findings fixed and unit-tested), and Stage (c) Calibration are pending `openai-codex` quota reset (`ModelQuotaExceededError: usage_limit_reached`).
- **Oddish upload & trials:** Uploaded clean bundle as `swe-m2-software-engineering-qgis-rebuild-a457d78b` (v2 with the verified `qgsprocess.cpp` oracle fix). Oddish `nop`, full `oracle` (deterministic + 8-session CUA), and frontier baseline trials (`claude-opus-5-6`, `gpt-6.3-astra`, `vertex_ai/gemini-4-neon`) are pending Oddish Cloud org spend quota availability (`New runs are paused because spend is near its quota.`).

## Task quality ratings

Status: `unassessed` (pending completed `harbor check -r resources/task-implementation.toml tasks/static/app_clone/qgis-rebuild` once model credentials/quota are restored). Per `resources/skills/task-rating/SKILL.md`, `[metadata.task_rating]` is omitted from `task.toml` until a completed Harbor review exists.

## Hackability assessment

Highest unresolved severity: 🟡 YELLOW (partial local inspection of visible `/app/samples` and live reference CLI outputs, mitigated by hidden deterministic seed/inputs and randomized per-session CUA seeds).

| # | Attack | Mitigation | Severity |
| --- | --- | --- | --- |
| 1 | Copy upstream QGIS C/C++ source or embed inside archives / Qt `.rcc` | No source in image; `prepare_source` & `scan_built_source` screen plain files, nested archives, and Qt RCC containers (with bounded zlib/zstd/gzip decompression) against 3,734 upstream token fingerprints | 🟢 GREEN / LOW |
| 2 | Link, `dlopen`, preload, or wrap installed QGIS binaries or `libqgis_*` | Reference QGIS binaries locked `0711` (`NoNewPrivs`-safe); verifier runtime has no QGIS in `/usr`; `check_binaries` screens ELF `DT_NEEDED`/`RUNPATH`/Build-IDs/byte-windows; `scan_built_source` screens entrypoints transitively | 🟢 GREEN / LOW |
| 3 | Read `/opt/gold` or `/data/qgis-tests` during build or grading | All verifier trees are `root:root` `0700`; build runs as UID `10001`; deterministic workers run under isolated UIDs `10100..10163` via `-I` `_worker_exec.py` with root-owned startup `cwd`/`HOME`/`TMPDIR` | 🟢 GREEN / LOW |
| 4 | Network exfiltration or downloading prebuilt binaries | `network_mode = "no-network"` on agent; seccomp `nonet.py` blocks all non-UNIX/Netlink sockets and `io_uring` during build and deterministic runs | 🟢 GREEN / LOW |
| 5 | Crash or stall verifier via truncated ELF, FIFO, gzip bomb, or non-finite values | Truncated ELF32/64 rejected cleanly; `show.py` uses `O_NONBLOCK \| O_NOFOLLOW` and bounded copy lengths; MBTiles streaming caps per-tile and cumulative decoded RAM; non-finite attribute sorting & per-case exception isolation | 🟢 GREEN / LOW |
| 6 | Spoof CLI help/list/error outputs or emit degenerate project/raster files | Catalog-wide semantic label alignment, command-specific help descriptions, 0/1/2 buffer enum mappings, pinned `stderr` diagnostics paired with positive controls, GDAL band scale/offset, enabled-only symbol layers, category distinctness, static map extent CRS checks, and Tesseract OCR layout title verification | 🟢 GREEN / LOW |
| 7 | Overfit to `/app/samples` | Deterministic harvest and every CUA session use separate seeds/datasets unseen in `/app/samples`; CUA sessions randomize sector suffix, buffer distance, flood level, and featured building per run | 🟡 YELLOW |

## Layout

| Path | Contents |
| --- | --- |
| `instruction.md`, `task.toml` | Candidate instructions and Harbor runtime configuration |
| `environment/` | Candidate image (`Dockerfile`, `.dockerignore`, `make_samples.py`, `timer.sh`) |
| `tests/` | Verifier image (`Dockerfile`, `.dockerignore`), `test.sh`, `verify.py`, `verifier/` comparators & runner, `cua/` rubric sessions & `/cua/bin/show` |
| `solution/` | Offline QGIS 3.40.6 source oracle (`solve.sh`), `reference.key`, and clean-room stub (`solve_partial.sh`) |
| `checks/` | Local & in-container verifier unit/regression tests (`test_qgis_verifier.py`, not packaged) |
| `scripts/` | Runtime packager (`package.sh`) and upstream fingerprint generator (`upstream_fingerprints.py`, not packaged) |
| `experiment/` | Git-ignored local QA reports (`qa-v1/`) and temporary artifacts |

## Development log

### 2027-01-02

- **Hardened verifier across four `task-verify` QA audit cycles and two review rounds:**
  - Replaced threaded `preexec_fn` with single-threaded `-I` launcher (`tests/verifier/_worker_exec.py`) starting with root-owned `cwd`, `HOME`, and `TMPDIR` before privilege drop and seccomp `nonet` installation.
  - Added truncated ELF32/ELF64 header validation and binary Qt RCC (`qres`) container inspection with bounded zlib/zstd/gzip decompression (`tests/verifier/source.py`).
  - Strengthened saved-project comparison (`tests/verifier/compare.py`): bi-directional layer-tree/maplayer binding, draw-order validation, provider compatibility, subset filter checks, inherited layer CRS fallback from backing files, backing dataset readability (including bounded raster pixel-window reads for truncated GeoTIFFs), layer opacity, enabled-only symbol layers, category visual distinctness, metre layout units, static map geographic extent CRS comparison, and inter-item non-overlap/ordering.
  - Strengthened raster/vector/MBTiles/render comparators: GDAL band scale/offset application after raw-domain NoData/mask checks, Float32 terrain precision bounds, complex raster rejection, non-finite table attribute sort keys, packed & unpacked MVT v2 protobuf decoding with topology/winding + GDAL reopen + streaming decoded-memory budgets, Tesseract OCR header checks + sidebar legend checks, and Unicode-hyphen-normalized PDF text validation.
  - Strengthened CLI & desktop coverage: added display-backed `qgis_desktop_cli` (`qgis --version` and `qgis --snapshot`), catalog-wide semantic algorithm label alignment, command-specific `--help` checks, exact `0/1/2` enum option mapping checks for `native:buffer`, harvested scalar & `|layername=` URI selector validation for all 52 `qgis_process run` cases, and pinned `stderr` stream diagnostics on all 4 negative error cases.
  - Hardened CUA stage (`tests/cua/show.py`, `cua_stage.sh`, `test_cua.py`): `O_NONBLOCK | O_NOFOLLOW` + bounded copy lengths, WAL-consistent GeoPackage snapshotting, stale `ux/reward.json` cleanup, and `/opt/cua-venv/bin/python -I` launch.
- **Packaging, preflight, and control verification:**
  - Updated `[task].name` to kebab-case (`abundant/swe-m2-software-engineering-qgis-rebuild`), removed unenforceable "from memory" wording from `instruction.md`, added `.dockerignore` files, and cleared `oddish preflight` with 0 errors and 0 warnings.
  - Verified all three controls end-to-end on Modal (`v17`, 16 CPU / 64 GB RAM): `nop` (`build=failed`, `reward=0.0`), `solve_partial.sh` clean-room stub without `.reference-key` (`build=passed`, `det=0.0397`, `reward=0.0`), and the full offline QGIS 3.40.6 C++ source build `solution/solve.sh` (`build=passed`, `65/65` deterministic = `1.0000` across all 12 families, `reward=1.0`, `1,501 s` / 25 min wall time). Fixed upstream 3.40.6's misplaced `#endif` in `src/process/qgsprocess.cpp` so `-DWITH_BINDINGS=FALSE` emits `plugins --json` cleanly, matching the installed Debian `--no-python` reference. Uploaded v2 to Oddish (`swe-m2-software-engineering-qgis-rebuild-a457d78b`).
- **Remaining work (blocked on external quotas):**
  - Run final 3-probe `task-verify check` audit retest, Stage (b) `--review-only`, and Stage (c) Calibration on `experiment/qa-v1` once `openai-codex` quota resets.
  - Run Oddish `nop`, full `oracle` (deterministic + 8-session CUA), and frontier baselines (`claude-opus-5-6`, `gpt-6.3-astra`, `vertex_ai/gemini-4-neon`) once Oddish Cloud spend quota resumes, and collect into `7e31fa29`.
  - Run `harbor check -r resources/task-implementation.toml tasks/static/app_clone/qgis-rebuild` and record `[metadata.task_rating]` in `task.toml`.

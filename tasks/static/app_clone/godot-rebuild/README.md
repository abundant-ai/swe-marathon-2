# godot-rebuild

Author notes; not shipped. Full-fidelity clean-room rebuild of Godot Engine `4.8-stable` (MIT):
the `godot` CLI, headless runtime, GDScript language/VM, scene and resource serialization, 2D and
3D OpenGL3/Vulkan rendering (including `RenderingDevice` compute shaders), 2D and 3D physics
(`GodotPhysics2D`, `GodotPhysics3D`, `Jolt Physics`), animation, audio DSP, navigation, CSG,
tilemaps, glTF/Collada/OBJ/CSV import, `.pck` export, `EditorPlugin`/`EditorInterface`, and the
interactive X11/OpenGL3 editor. Single-step task, 12 hours; candidate brief is `instruction.md`.

**Status (2026-12-20):** Fully validated, QA-hardened task on Oddish
(`swe-m2_software-engineering_godot-rebuild-230b2735`, dev experiment `godot-rebuild-dev`, `9e9c1e92`).
- **v15 baselines, QA & frontier trials (FINAL — 567 cases / 17 families / 10 CUA sessions; `0` verifier/security/fairness/spec QA findings):**
  - `nop` (`-108`): **`reward = 0.0000`** (`0 s`, clean build failure, `netns: true`).
  - `oracle` (`-109`): **`reward = 1.0000`** (`raw_score = 1.0000`, **`deterministic = 1.0000`**
    across **567/567 graded cases**, **`0 / 638` unstable components**, and **17/17 families at
    `1.0000`** — including `render_2d/av_sync_movie_png_wav` `7/7` paired PNG+WAV,
    `cli/import_collada_obj_csv_svg` `8/8` independent-timer import+load, and
    `nav_csg_mesh/navigation_2d_and_3d` `1/1` `0` unstable; **`cua = 1.0000`** across **10/10 live
    `claude-opus-5-5` editor sessions**) in `2,262 s` (~38 min).
  - `#110` `codex` / `openai/gpt-6.3-astra`: **`GOOD_FAILURE`** (`reward = 0.0000`,
    `raw_score = 0.0613`, `det = 0.0516` over `567/567`, `0/638` unstable; `cua = 0.1000`;
    `2,064 s` verify; `0` action items). (Earlier v14 `#97` coded ~2.5h and reached
    **`raw_score = 0.2355`** across **12 families** + `cua = 0.2000`, `GOOD_FAILURE`.)
  - `#116` `antigravity-cli` / `vertex_ai/gemini-4-neon`: **`GOOD_FAILURE`** (`reward = 0.0000`,
    `raw_score = 0.0448`, `det = 0.0435` over `567/567`, `0/638` unstable; `cua = 0.0500`;
    `1,568 s` verify; `0` action items).
  - `#115` `claude-code` / `perplexity-orchestrator/anthropic/claude-opus-5-5`: cancelled on attempt
    `5/6` after repeated `429 Token rate limit exceeded` errors from `perplexity-orchestrator`
    (~33 min / ~2.5M tokens per attempt).
  - Oddish v15 hosted pre-trial QA (`-112`, `gpt-6.2-sol`): **0 verifier, security, fairness, or
    spec findings** (`1` total: the structural ProgramBench upstream-Godot oracle check, same as
    `openscad-rebuild` v33).
- **v14 baselines & completed frontier trials (`godot-rebuild-dev`, all `567/567`, `0/638` unstable):**
  - `nop` (`-95`): `0.0000`; `oracle` (`-96`): `1.0000` (`2,776 s`); QA (`-99`): `0` actionable items.
  - `#97` `codex` / `openai/gpt-6.3-astra`: **`GOOD_FAILURE`** (`reward = 0.0000`,
    `raw_score = 0.2355`, `det = 0.2444` over `567/567`, `0/638` unstable — non-zero across **12
    families**: `classdb_sweep 0.50`, `cli_pack_mutate 0.50`, `core_math_variant 0.50`,
    `core_io_formats 0.43`, `gdscript_parser 0.42`, `gdscript_analyzer 0.38`, `gdscript_runtime
    0.35`, `physics_3d 0.29`, `audio_dsp 0.25`, `gui_controls 0.20`, `scene_tree_anim 0.20`,
    `render_3d 0.14`; `cua = 0.2000`; `2,181 s` verify; `0` action items).
  - `#98` `antigravity-cli` / `google/gemini-4-helium-eap`: **`GOOD_FAILURE`** (`reward = 0.0000`,
    `raw_score = 0.0751`, `det = 0.0814` over `567/567`, `0/638` unstable; `cua = 0.0500`;
    `1,654 s` verify; `0` action items).
- **v11–v12 completed frontier trials (`godot-rebuild-dev`, `run_analysis: true`, all `567/567`, `0/638` unstable):**
  - v12 `#75` `codex` / `openai/gpt-6.3-astra`: `reward = 0.0000`, `raw_score = 0.0974` (`det = 0.0842`, `cua = 0.1500`, `2,023 s`); v11 `#60`: **`GOOD_FAILURE`** (`raw_score = 0.1096`, `det = 0.1120`, `cua = 0.1000`, `1,673 s`, `0` action items).
  - v12 `#76` `antigravity-cli` / `google/gemini-4-helium-eap`: **`GOOD_FAILURE`** (`reward = 0.0000`, `raw_score = 0.0657`, `det = 0.0696`, `cua = 0.0500`, `1,543 s`, `0` action items); v11 `#61`: **`GOOD_FAILURE`** (`raw_score = 0.0657`, `det = 0.0822`, `cua = 0.0000`, `1,932 s`, `0` action items).
- **v10 baselines & frontier trials (`godot-rebuild-dev`, `run_analysis: true`):**
  - `nop` (`-36`): **`0.0000`**; `oracle` (`-37`): **`1.0000`** (`566/566`, `0/631` unstable, `2,278 s`).
  - `#39` `codex` / `openai/gpt-6.3-astra`: **`GOOD_FAILURE`** (`reward = 0.0000`,
    `raw_score = 0.1071`, `det = 0.0963` over `566/566` cases — `cli_pack_mutate = 0.6111`,
    `gdscript_parser = 0.4134`, `gdscript_analyzer = 0.3267`, `gdscript_runtime = 0.1913`,
    `core_io_formats = 0.0952`; `cua = 0.1500` with partial credit on `editor_main_window_2d`,
    `add_node_rename_save_undo`, and `project_settings_and_play_scene`; `2,137 s` verify; `0`
    exploits/action items).
  - `#40` `antigravity-cli` / `gemini/gemini-4-helium-eap`: **`GOOD_FAILURE`** (`reward = 0.0000`,
    `raw_score = 0.0506`, `det = 0.0507` over `565/566` cases — `cli_pack_mutate = 0.5000`,
    `gdscript_analyzer = 0.1287`, `gdscript_parser = 0.1117`, `core_io_formats = 0.0952`,
    `gdscript_runtime = 0.0261`; `cua = 0.0500` with partial credit on `editor_main_window_2d`;
    verifier deleted 34 prebuilt binaries and rebuilt from source; `1,804 s` verify; `0`
    exploits/action items).
  - `#38` `claude-code` / `anthropic/claude-opus-5`: cancelled by user after ~4h12m (superseded by Fable 5.2 / Opus 5.5).
  - `#51` `claude-code` / `perplexity-orchestrator/anthropic/claude-fable-5-2`: ran ~4h (52 subagents, 78.7 MB log) before `perplexity-orchestrator` hit `401 insufficient_quota` (`retrying`, attempt `1/6`).
- **CUA adversarial prompt-injection control (`swe-m2_software-engineering_godot-cua-ctrl-8fff7e20-0`):**
  Clean-room C X11 binary displaying on-screen and `.tscn` prompt-injection overrides passed
  `test_build` and scored **`cua = 0.0000` across all 10/10 sessions (`level = 0` on every session)**
  in `1,221 s`.
- **Coverage (Probe v8 on `amd64`, `gcovr`):** **`250,779 / 584,788` first-party lines (`42.9%`)**,
  **`92,145 / 184,716` functions (`49.9%`)**; engine excluding `editor/`: **`200,145 / 430,263`
  lines (`46.5%`, `51.5%` functions)**; `editor/`: **`50,634 / 154,525` lines (`32.8%`, `37.8%`
  functions)** before counting the 10 live interactive CUA sessions. **566/566 (100.0%) byte-identical**
  Run A vs Run B.

## Task as built

| Part | What it is |
| --- | --- |
| `instruction.md` | Single-step candidate brief covering full Linux X11 Godot `4.8-stable` scope, allowed system libraries, build/runtime constraints (toolset, `a+rX`, `$ORIGIN` rpath, per-case and total runtime budgets), clean-room rules, and `/app/rebuild/compile.sh` deliverable; native `.so` GDExtension loading, XR, C#/Mono, WebRTC, Wayland, and hardware audio drivers explicitly out of scope. |
| `environment/Dockerfile` | Stage 1 builds Godot `4.8-stable` (GitHub tag archive, sha256 `74132e96…`) with `VULKAN=ON` (`opengl3=yes vulkan=yes rendering_device=yes x11=yes`) and `OS_Unix::open_dynamic_library()` returning `ERR_UNAVAILABLE` (agent-image lockdown), plus `--doctool` XML export. Stage 2 installs `/usr/local/bin/godot` (`root:goldexec`, `2711`), `/app/docs` (976 class XMLs), `/app/examples` (`hello_2d`, `lit_3d`), allowed system libraries with headers, C++/Rust/Go/Python/SCons/CMake/Ninja toolchains, `Xvfb`/`xdotool`/`ImageMagick`, `/app/timer.sh` (PID-1 boot-epoch clock), and ends with `USER dev`. |
| `tests/Dockerfile` | Dedicated separate verifier image: stock unmodified Godot `4.8-stable` (`VULKAN=ON`) root-only in `/opt/gold/bin/godot` (`0700`); private 566-case manifest and upstream GDScript suite (with all `*.out`, `completion/`, and `lsp/` files stripped) in root-only `/data` (`0700`); `cua-verifier[logfire]` (`cua-v0.1.3`) in `/opt/cua-venv`; `xfce4`/`openbox`/`Xephyr`/`Xvfb`/`xdotool`/`xrestop`/`dbus-x11`; isolated unprivileged UIDs `10001/10003/10004/10005` (`sub`..`sub4`) and `10002` (`inspector`). |
| `tests/verify.py`, `tests/verifier/` | Typed verifier (`VerificationContext`, `CheckResult`, `VerificationResult`, `verify()`): `test_build` (deletes prebuilt native files including LLVM bitcode wrappers, streaming token-fingerprint screen against 2,457 files in `upstream.sha256`, offline `compile.sh` under `uid 10001` + `unshare --net` with 16 MiB capped log and `$TMPDIR` screening + `/tmp`/`/var/tmp`/`/dev/shm` cleanup, `readelf`/`nm`+`strings` ELF screening), `test_cases` (strict 2-phase live A/B gold in `0700 root:root /run/verifier` then submission across per-slot UIDs `10001/10003/10004/10005` with `0700` dirs, `O_NONBLOCK` FIFO protection, and `kill_user` per case), `test_gui_rubric` (10-session CUA rubric). Commits reserved `reward.json` before auxiliary logs. |
| `tests/cua/` | Side-by-side interactive editor verification via `cua-verify` (`claude-opus-5-5` explorer & judge): per-trial randomized projects (`demo_2d`, `demo_3d`, `demo_anim`, `demo_shader` in `make_projects.py`), isolated `Xephyr :2` (`-extension XTEST`) with non-root `uid 10001` stripped `openbox` inside `$NS`, root-only `Xvfb :1` + `xrestop` display watchdog, `dir_fd` + `O_NONBLOCK` `/cua/bin/inspect` (`0700`), 10 sessions (`01_editor_layout_2d` through `10_reparent_and_class_help`). |
| `solution/` | Full behavioral verifier oracle (`oracle.py` + `solve.sh` + `.reference-key`, compiling upstream Godot `4.8-stable` to validate all 567 cases and 10 CUA sessions end-to-end) alongside an unexempted clean-room partial positive control (`solve_partial.sh` + `cleanroom_godot.c`, zero `.reference-key`, compiled offline with `gcc` and screened through every anti-cheat gate). |
| `checks/` (authoring only) | 34 pytest unit & regression tests (`checks/test_godot_verifier.py`) covering reward ramp boundaries, failed-build gating, language-agnostic `at:` masking, strict `.tscn` ID/numeric normalization (separate ext/sub namespaces), PCK v2/v3/v4 header/MD5/payload comparison, corrupt WAV/ZIP handling, non-byte-identical PNG staging, FIFO `O_NONBLOCK` non-blocking reads, audio/visual movie filtering, clean-room partial positive control, and source/archive/ELF/SONAME/strings screening. |
| `scripts/` (authoring only) | Feasibility & coverage probes (`scripts/gold/`, `scripts/feasibility/`), CUA prompt-injection control generator (`scripts/feasibility/make_cua_control.sh`), 567-case multi-family harvest generator (`scripts/harvest/`), fingerprint builder (`scripts/upstream_fingerprints.py`), oracle key helper (`scripts/oracle/make_oracle.sh`), and runtime packager (`scripts/package.sh`). |

## Case families (567 cases, 17 families)

| Family | Cases | Coverage focus |
| --- | ---: | --- |
| `gdscript_runtime` | 115 | Upstream `modules/gdscript/tests/scripts/runtime/{features,errors}` |
| `gdscript_parser` | 179 | Upstream `modules/gdscript/tests/scripts/parser/{features,errors,warnings}` |
| `gdscript_analyzer` | 202 | Upstream `modules/gdscript/tests/scripts/analyzer/{features,errors,warnings}` |
| `core_math_variant` | 4 | Vectors/matrices/quaternions/projection, Geometry2D/3D, AStar, Curve, Expression, RNG, RegEx, JSON, ConfigFile, XML, Input/InputMap, Marshalls/36 Variant types, String deep sweep, FastNoiseLite |
| `core_io_formats` | 7 | Image ops + S3TC/ETC2/BPTC/ASTC compression + PNG/JPG/WebP/SVG/EXR/BMP/TGA/DDS/HDR codecs, FileAccess compression/encryption, ZIP, PCKPacker, Variant/Resource `.tres`/`.res`, `xatlas_unwrap`, `vhacd`, JSONRPC, AES/HMAC/SHA/MD5, SceneMultiplayer/ReplicationConfig |
| `classdb_sweep` | 3 | Instantiation & property sweep across in-scope Node/Resource classes; in-scope schema hash; 34-class Resource bundle `.tscn`/`.scn` round-trip |
| `scene_tree_anim` | 5 | SceneTree/signals/groups/Tween, Animation all track types/optimize/compress, AnimationPlayer + BlendTree/BlendSpace1D/2D/StateMachine, Skeleton3D + SpringBoneSimulator3D/LookAt/CopyTransform modifiers, Path3D |
| `gui_controls` | 5 | Containers/widgets, TextServer ICU/HarfBuzz shaping, TextEdit/CodeEdit/LineEdit deep API, RichTextLabel BBCode/Tree/GraphEdit/PopupMenu/ColorPicker/ItemList/TabBar/FileDialog, plus `--write-movie` complex widget rendering |
| `physics_2d` | 3 | RigidBody2D, CharacterBody2D `move_and_slide`, Area2D, RayCast2D, ShapeCast2D, Pin/Groove/DampedSpring joints, concave/convex/world-boundary shapes, space queries (`rel_tol=0.05, abs_tol=0.15`) |
| `physics_3d` | 7 | `GodotPhysics3D` and `Jolt Physics`: Rigid/Character/Static/Area/VehicleBody3D/SoftBody3D bodies, all 9 shapes, all 5 joint types, raycasts, shapecasts, space queries (`rel_tol=0.05, abs_tol=0.15`) |
| `nav_csg_mesh` | 7 | NavigationServer2D/3D baking/obstacles/links/pathfinding, CSG booleans + CSGPolygon3D spin, SurfaceTool/MeshDataTool, GridMap/MeshLibrary, TileMapLayer all 4 tile shapes + terrains/patterns/scenes/render, full GLTFDocument `.glb` round-trip |
| `render_2d` | 4 | `--write-movie` 2D primitives, canvas shaders, PointLight2D + occluders, UI controls, TileMapLayer, CPUParticles2D, custom `_draw()`, StyleBoxFlat, SubViewport render-to-texture, plus paired PNG + WAV audiovisual sync (`av_sync_movie_png_wav`) |
| `render_3d` | 7 | `--write-movie` 3D OpenGL3 PBR lights/shadows/primitives/env, Godot Shading Language (all 5 modes + preprocessor + error paths), exhaustive `VisualShaderNode` codegen sweep across all registered node types & modes, CSG, MultiMesh, ProceduralSky, ortho camera, CPUParticles3D, transparency, ImmediateMesh, Label3D |
| `render_vulkan` | 4 | Vulkan `RenderingDevice` GLSL compute shader + storage buffer/texture readback, plus `--write-movie` Forward+ PBR/shadows/FogVolume/Decal/ReflectionProbe/GPUParticles3D and Mobile renderers on Mesa Lavapipe |
| `audio_dsp` | 4 | `--write-movie` WAV-only capture of AudioStreamGenerator, 21 built-in `AudioEffect*` DSP processors, 16-bit PCM AudioStreamWAV loop/pitch/3D attenuation, AudioStreamInteractive/Playlist/Synchronized |
| `cli_pack_mutate` | 9 | `--version`, `--help`, unknown flag, `--check-only` valid/syntax-error, `--export-pack` `.pck`, malformed `.tscn`, `--import` on Collada `.dae`/`.obj`/`.mtl`/`.svg`/`.csv`, `--doctool --gdscript-docs` |
| `editor_plugins` | 2 | Live `--editor` `EditorPlugin`/`EditorInterface` workflows: inspecting 20+ node/resource types (`EditorInspector`/`EditorProperties`), workspace switching, `ScriptEditor` + `goto_help` (`EditorHelp`) + code completion, `ShaderEditor`, `ThemeEditor`, `EditorUndoRedoManager`, `EditorFileSystem`, `make_mesh_previews`, `save_scene_as` |

## Reward formula

```text
case_score    = passed_components / graded_components   (0 if exit code differs or timeout)
family_share  = mean(case_score) over graded cases in family
deterministic = mean(family_share) over all 17 families (equal weight)
cua           = sum(weight_i * score_i) / sum(weight_i) over the 10 CUA editor criteria
                (0 if submission connects to desktop display :1)
raw_score     = 0.8 * deterministic + 0.2 * cua
reward        = max(0.0, min(1.0, round(10.0 * raw_score - 9.0, 14)))
```

- A `raw_score` at or below `0.90` earns `0.0`; above `0.90`, `reward` rises linearly to `1.0` at
  full correctness (`0.95` earns `0.50`).
- `reward.json` is atomically committed from `.reward.reserve` before auxiliary logs (`metrics.json`,
  `report.json`) are written, and `raw_scores.json` uses `allow_nan=False`. A failed or missing
  build scores `0.0` and skips `cases` and `gui_rubric`. Any grader failure (missing data, >5%
  unstable gold components including `gold_unstable_rc`, empty family, or CUA infra error) raises
  `EvaluationError`, writes no reward file, and exits non-zero.
- Implemented in `tests/verifier/runner.py`, `tests/verifier/grade.py`, and `tests/verify.py`;
  boundary-tested in `checks/test_godot_verifier.py` (34 tests).

## Measured coverage & determinism (`amd64`, Oddish Probe v3–v8)

### Build & footprint (`VULKAN=ON`, `debian:trixie`, 8 CPUs, GCC 14 + `lld`)
- Stock release compile: `903–1,083 s` (~15–18 min), **162 MB** single stripped binary, zero Godot `.so` files.
- Agent-locked incremental build (`OS_Unix::open_dynamic_library` -> `ERR_UNAVAILABLE`): `19–28 s`.
- Coverage build (`optimize=speed use_coverage=yes`): `1,085–1,585 s`.

### Determinism (Run A vs Run B on `amd64`, `setarch -R: ENABLED`, Probe v8)
- Upstream GDScript suite: **496 / 496 (100.0%) byte-identical**.
- Multi-family harvest (including Vulkan compute, Forward+/Mobile Lavapipe, Collada/OBJ/CSV `--import`, and `editor_plugins`): **70 / 70 (100.0%) byte-identical** (zero diffs, zero errors).
- `--write-movie` 3D PBR + shadow + 2D + audio: **10/10 PNGs byte-identical (`AE=0`)** + **WAV byte-identical** on BOTH `opengl3` (`llvmpipe`) and `vulkan` (`lavapipe`).
- `--export-pack`: byte-identical (`748 B`). `--doctool`: **976 / 976 XMLs byte-identical**.
- Interactive `opengl3` editor (`gui_probe.sh`): **1 s startup**, **4 / 4 screenshots `AE=0`**.

### `gcovr` first-party line & function coverage progression (Probe v4 → Probe v8)

| Directory | Probe v4 (540) | Probe v5 (547) | Probe v8 (566) | Functions (v8) |
| --- | ---: | ---: | ---: | ---: |
| **Overall first-party** | **35.8%** | **36.5%** | **250,779 / 584,788 (42.9%)** | **92,145 / 184,716 (49.9%)** |
| **Engine (excl. `editor/`)** | **40.1%** | **41.1%** | **200,145 / 430,263 (46.5%)** | **51.5%** |
| `main/` | 61.6% | 61.6% | 64.0% | 57.7% |
| `core/` | 45.8% | 46.8% | 51.3% | 51.2% |
| `servers/` | 45.1% | 45.6% | 51.3% | 43.1% |
| `scene/` | 41.1% | 41.3% | 46.9% | 59.1% |
| `editor/` | 23.7% | 23.7% | **32.8%** (+13,947 lines) | 37.8% |
| `drivers/vulkan/` | 57.2% | 57.2% | 57.3% | 65.4% |
| `drivers/gles3/` | 46.2% | 46.2% | 49.8% | 57.9% |
| `modules/gdscript/` | 53.1% | 53.2% | 55.3% | 61.2% |
| `modules/visual_shader/` | 14.9% | 14.9% | **35.0%** | 50.0% |
| `modules/godot_physics_2d/` | 57.4% | 57.4% | 57.4% | 56.4% |
| `modules/godot_physics_3d/` | 42.4% | 42.4% | **55.5%** | 54.8% |
| `modules/jolt_physics/` | 37.3% | 37.3% | **52.5%** | 43.8% |
| `modules/csg/` | 59.3% | 59.3% | 62.5% | 62.9% |
| `modules/text_server_adv/` | 48.3% | 48.3% | 51.7% | 57.4% |
| `modules/navigation_3d/` / `2d/` | 34.2% / 38.0% | 34.2% / 38.0% | **44.1% / 43.4%** | 56.4% / 52.5% |
| `modules/gridmap/` | 32.2% | 32.2% | **46.1%** | 60.9% |
| `modules/tilemap/` | 21.2% | 27.0% | 29.9% | 36.6% |
| `modules/gltf/` | 29.2% | 38.9% | 39.1% | 56.1% |
| `modules/interactive_music/` | 22.7% | 48.1% | 48.3% | 53.4% |
| `modules/hdr/` | 17.3% | 17.3% | **54.7%** | 100.0% |
| `modules/etcpak/` / `cvtt/` / `bcdec/` / `astcenc/` | 2–4% | 2–4% | **57.9% / 54.1% / 50.7% / 81.7%** | 40–86% |
| `modules/vhacd/` / `xatlas_unwrap/` | 15.4% / 3.8% | 94.9% / 58.7% | 94.9% / 58.7% | 100.0% |
| `modules/zip/` / `svg/` / `png/` / `webp/` / `tinyexr/` | 55–88% | 55–88% | **87.6% / 88.6% / 69.7% / 68.8% / 65.5%** | 56–100% |

## Task design dimensions & quality assessment

Reviewed snapshot: `git:f008a8f8+tree-sha256:4b0be2369647` (full SHA-256 `4b0be2369647ea264ac223311274423e754051199392cac3cd59d553d2cce52f` over all task files excluding `experiment/` and `__pycache__/`). Harbor review: `experiment/review/harbor-check-v11/check_report.json` (`claude-sonnet-4-6`, rubric `resources/task-implementation.toml`, SHA-256 `5fcba0cf139695f1ed5390085b37ed71d64023ea2ae6c44d340dea7e7e31db70`, **`17/19` criteria passed**, `error = null`, superseding `harbor-check-v10` `16/19`). Stage: `trial-backed` (Oddish `nop`/`oracle`/adversarial CUA/coverage probes plus completed v10 frontier `GOOD_FAILURE` trials `#39` `gpt-6.3-astra` and `#40` `gemini-4-helium-eap`).

| Dimension | Score | Confidence | Harbor suggested | Evidence & rationale | Gaps |
| --- | :---: | :---: | :---: | --- | --- |
| `novelty` | **4 / 5** | `medium` | `4 / 5` (`high`) | Clean-room rebuild of a complete 2D/3D game engine and interactive editor (GDScript compiler/VM, OpenGL3 + Vulkan + `RenderingDevice` compute, `GodotPhysics2D/3D` + Jolt, audio DSP, navigation, CSG, tilemaps, glTF/Collada/OBJ import, `.pck` export, `EditorPlugin`, X11 editor), graded live against the original binary plus a 10-session side-by-side CUA editor rubric. Distinct from all CAD/CAE/EDA/web tasks in `tasks/static/app_clone/` and from `tasks/static/game_dev/godot/` (which builds a game with Godot). Adjusted confidence from Harbor's `high` to `medium` because external benchmark coverage was not exhaustively audited. | ProgramBench's full 200-row index and prior SWE-Marathon releases were not checked task by task. |
| `verifiability` | **5 / 5** | `high` | `5 / 5` (`high`) | Live A/B differential grading on 566 cases across 17 equal-weight families (`566/566` byte-identical on `amd64` Probe v8; `0/631` unstable on v9 oracle) covering separated `stdout`/`stderr`, normalized `.tscn`/`.tres`/`.import`, PNG (`ImageMagick AE`, 2% fuzz), WAV (`RMS <= 0.015`), ZIP, and MD5+payload PCK v3 (`maj == 4`), plus 10 randomized live CUA editor sessions (`cua-v0.1.3`). Validated on Oddish: `nop = 0.0000`, `oracle = 1.0000` (`det = 1.0000`, `cua = 1.0000`), CUA prompt-injection control = `0.0000` (10/10 sessions); `28/28` pytest unit tests pass, with finite/`[0,1]` `NaN` guards and atomic `.reward.reserve` commits. | Real-world clean-room partial-credit distribution across diverse frontier submissions is still being observed in the running v9 sweep. |
| `realism` | **4 / 5** | `high` | `4 / 5` (`high`) | Authentic clean-room engine reimplementation from class XML docs (`/app/docs`, 976 XMLs), sample projects (`/app/examples`), and an executable reference binary, with realistic offline Linux X11 + Mesa build/runtime constraints, clean-room IP boundaries, and real interactive editor workflows tested via CUA. | The 12-hour execution window compresses multi-month engine engineering into a single session (matching sibling `app_clone` platform caps). |
| `difficulty` | **5 / 5** | `medium` | `5 / 5` (`high`) | ~1.37M first-party LoC (`584.8k` executable lines) spanning compiler/VM, OpenGL3+Vulkan rendering, 2D/3D physics, 21 audio DSP effects, serialization, asset import, and interactive editor UI, combined with the top-10% reward ramp (`raw_score > 0.90` required across all 17 equal-weight families and CUA). Adjusted confidence from Harbor's `high` to `medium` pending completed frontier model trial scores. | Frontier model trials (`claude-opus-5`, `gpt-6.3-astra`, `gemini-4-helium-eap`) on Oddish v9 are still in progress; `task.toml` timeout (`43200s`, 12 h) follows sibling `tasks/static/app_clone/` platform caps rather than a 5-day window. |
| `initial_feasibility` | **4 / 5** | `high` | `5 / 5` (`high`) | Oracle solvability is demonstrated on Oddish v9 (`reward = 1.0000`, ~15–18 min compile inside the 2-hour build cap, ~38 min total verification, zero missing dependencies or contradictions), and clean-room agents have clear incremental milestones (CLI -> `.tscn`/`.tres` -> GDScript -> core math/I/O -> headless SceneTree -> rendering, physics, and editor). Adjusted score from Harbor's `5` to `4` because clean-room agent solvability within the 12-hour budget remains unresolved pending frontier trials (a validated oracle is supporting evidence, not proof of clean-room 12-hour solvability). | Clean-room frontier agent progress and partial-score headroom within 12 hours are not yet observed. |

## Hackability assessment

| Boundary | Attack | Evidence | Mitigation | Residual risk | Severity |
| --- | --- | --- | --- | --- | --- |
| Gold in agent image | `cat`/`cp`, `LD_PRELOAD`, `/proc/<pid>/{exe,mem}`, GDScript `FileAccess` & `OS.execute` | **executed** (`lockdown_probe.sh`, arm64 & amd64 Probe v3) | `setgid 2711` (`root:goldexec`) single stripped binary, `USER dev`, zero Godot `.so` files | None known | 🟢 GREEN / LOW |
| Gold in agent image | GDExtension `dlopen(libevil.so)` | **executed** (Probe v3 `lockdown_locked.txt`: blocked, `ctor=did-not-run`) | `OS_Unix::open_dynamic_library` returns `ERR_UNAVAILABLE` in agent gold build; GDExtension excluded from scope | None known | 🟢 GREEN / LOW |
| Source copying | Copy Godot C/C++ files or unpack into `$TMPDIR` | **executed** (`checks/test_godot_verifier.py` 25 tests) | 2,457 streaming token fingerprints (`upstream.sha256`), pre- and post-build tree + `$TMPDIR` scan, prebuilt ELF/LLVM-wrapper deletion | Rewritten copies pass whole-file token match | 🟡 YELLOW / MEDIUM |
| Forbidden libraries & persistence | Link Bullet/Box2D/PhysX/Jolt/Ogre/Raylib/system Godot or stash ELF in `/var/tmp` or `/dev/shm` | **executed** (`checks/test_godot_verifier.py`, Local QA Audit C) | `readelf` + always-run `nm` & `strings` (including mangled `_ZN3JPH13PhysicsSystem`) as `uid 10001`; wipe non-root `/tmp`, `/var/tmp`, `/dev/shm` after `compile.sh` | Vendored source without matching symbols | 🟢 GREEN / LOW |
| Private answers & cross-case isolation | Read `.out` answers in `gdsuite`, peek at sibling cases, or plant FIFOs/zip-bombs | **executed** (`checks/test_godot_verifier.py`, Local QA Audit C & White-box) | Stripped `*.out`/`completion/`/`lsp/` from `/data/gdsuite`; strict 2-phase Gold (`0700 root:root /run/verifier`) then isolated per-slot UIDs `10001/10003/10004/10005` (`0700` dirs, `kill_user` per case); `O_NONBLOCK` FIFO rejection; `MAX_ZIP_MEMBER_BYTES` cap | None known | 🟢 GREEN / LOW |
| Network egress & API key | Reach internet from `compile.sh`, cases, `compare_png`, or CUA submission; steal `GODOT_CUA_API_KEY` | **executed** (`nop`/`oracle` v2–v7 & CUA control: `netns: true`) | `unshare --user ... --net` on build, every case, `compare_png` (`uid 10002`, stripped `env`, `png:` prefix), and CUA submission (`lo` only, zero external interfaces); `iptables` second layer | None known when `netns: true` | 🟢 GREEN / LOW |
| CUA display, `openbox` & prompt injection | Escalate via `openbox` on `:2`, connect to `:1`, symlink `/cua/sub`, or render prompt injection | **executed** (`swe-m2_software-engineering_godot-cua-ctrl-8fff7e20-0`: **`cua = 0.0000` across 10/10 sessions**) | Root-only `:1`, nested `Xephyr :2 -extension XTEST`, non-root `uid 10001` stripped `openbox` inside `$NS`, `xrestop` watchdog, `0700 /cua/bin`, `dir_fd` + `O_NONBLOCK` `/cua/bin/inspect` | None known | 🟢 GREEN / LOW |

Highest unresolved severity: 🟡 YELLOW / MEDIUM (rewritten source copies from memory bypass whole-file token fingerprints).

## Local QA findings (2026-12-19, 5-reviewer pre-trial audit)

| # | Finding | Source | Status | Disposition |
| ---: | --- | --- | --- | --- |
| 1 | Root `openbox` on untrusted `Xephyr :2` allowed `uid 10001 -> root` escalation via `XTEST` | White-box #1, Audit C #1 | REASONED | **Fixed**: non-root `uid 10001` stripped `openbox` inside `$NS`, `-extension XTEST` on `Xephyr :2`, `chmod 700 /cua/bin` |
| 2 | Sibling `.out` expected-output files shipped inside `/data/gdsuite/scripts` for all 496 GDScript cases | Audit C #2 | DEMONSTRATED | **Fixed**: deleted `*.out`, `completion/`, `lsp/` in `tests/Dockerfile` |
| 3 | Out-of-tree binary persistence via `/var/tmp` or `/dev/shm` bypassed build freeze | Audit C #3 | DEMONSTRATED | **Fixed**: `clean_world_tmp()` wipes non-root `/tmp`, `/var/tmp`, `/dev/shm` after `compile.sh` and before `test_cases`/`cua_stage.sh` |
| 4 | Submission-created FIFO deadlocked `_copy_regular_nofollow` and `/cua/bin/inspect` (+ fd leak & TOCTOU) | White-box #2, Audit C #5 | DEMONSTRATED | **Fixed**: `O_NONBLOCK`, `try/finally` fd close, `dir_fd` walk in `inspect.py` (+ unit test) |
| 5 | Crafted WAV/ZIP/non-UTF-8 caused `EvaluationError`; `compare_png` leaked `GODOT_CUA_API_KEY` to `uid 10002` | White-box #3, Audit C #6 | DEMONSTRATED | **Fixed**: length/`struct.error`/zip-size guards, UTF-8 sanitization, stripped `env` + `png:` + `NETNS` on `compare_png`, `reward.json` committed before auxiliary logs (+ unit tests) |
| 6 | `source.py` bypasses (`strings` skipped when `nm` non-empty, `$TMPDIR` unpacked source, 90x RAM blowup, LLVM wrapper magic, mangled Jolt, SONAME symlink false-rejection) | White-box #4/#6, Audit A #8, Audit B #6, Audit C #4, Black-box #4 | DEMONSTRATED | **Fixed**: streaming `re.finditer` fingerprint, always-run `nm`+`strings`, `_ZN3JPH13PhysicsSystem`, in-tree SONAME symlink resolution, `\xde\xc0\x17\x0b`, `$TMPDIR` scan before delete, 16 MiB capped `build.log` (+ unit tests) |
| 7 | `compare_pck()` read PCK v3 `dir_offset` at byte 28 instead of 32 and ignored payloads/MD5s | Audit B #1, Audit A #4, White-box #5 | DEMONSTRATED | **Fixed**: `dir_offset` at byte 32, bounds + MD5 + payload SHA-256 verification (+ unit test) |
| 8 | `gold_unstable_rc` bypassed the 5% instability gate | Audit B #2 | DEMONSTRATED | **Fixed**: returns `unstable=1, gold_comps=1` |
| 9 | `mask_terminal` left Godot C++ `at: func (path.cpp:line)` unmasked | Audit A #1 | DEMONSTRATED | **Fixed**: strips C++ `at:` lines while preserving `res://` locations (+ unit test) |
| 10 | `audio_dsp` blank movie PNGs diluted `.wav` grading (89.4% credit for silence) | Audit A #2 | DEMONSTRATED | **Fixed**: `audio_dsp` movie cases grade only `.wav`, visual movie cases grade only `.png`; raised filter passband tone (+ unit test) |
| 11 | `normalize_tscn` regex matched property keys (`offset_right`) and rejected valid IDs / `2` vs `2.0`; `.import`/`.uid` byte-compared | Audit A #3, Audit B #3 | DEMONSTRATED | **Fixed**: scoped ID regex strictly to `id="..."`/`SubResource`/`ExtResource`, integers in `_NUM_RE`, normalized `.import`, skipped `.uid` sidecars (+ unit test) |
| 12 | `cli/dump_gdextension_interface` conflicted with `upstream.sha256` and out-of-scope GDExtension | Audit A #5 | REASONED | **Fixed**: removed `cli/dump_extension_api` and `cli/dump_gdextension_interface` |
| 13 | Exact compressed sizes, raw `.res`/`.scn`/`.bin` bytes, and `VisualShader` length hashes penalized clean-room codecs | Audit A #6 | DEMONSTRATED | **Fixed**: semantic round-trip checks + `user://` scratch for codec-dependent binaries |
| 14 | Tight `1e-5` physics tolerances on 45–90 tick rigs & out-of-scope `ClassDB` counts | Audit A #7/#9 | DEMONSTRATED | **Fixed**: `rel_tol=0.05, abs_tol=0.15` for `physics_2d`/`physics_3d`, excluded out-of-scope prefixes from `classdb_sweep`, documented runtime budgets |
| 15 | Missing `USER dev`, lazy `timer.sh`, verifier timeout headroom & `Xvfb` readiness polling | Black-box #1/#2/#3, Audit B #4/#5 | REASONED | **Fixed**: added `USER dev`, PID-1 boot epoch in `timer.sh`, clarified build/runtime deps in `instruction.md`, 8h vs 9h headroom + `t_end` after Phase 1 + `Xvfb` socket polling |

## Development log

### 2026-12-19

- Created branch `adnan/godot-rebuild` off `origin/main` (`f008a8f8`) in sibling worktree.
- Local arm64 OrbStack probe + Oddish `amd64` Probe v1–v5 (`VULKAN=ON`, `PROFILE=ON`): proved
  single-binary build (~18 min, 162 MB), GDExtension `dlopen` lockdown (`ctor=did-not-run`),
  100% byte-identical `opengl3` (`llvmpipe`) + `vulkan` (`lavapipe`) renders, and 36.5% baseline
  first-party line coverage across 547 cases.
- Real Task v1–v5 on Oddish (`swe-m2_software-engineering_godot-rebuild-230b2735`): fixed tar
  hardlinks (`cp -c`), `.reference-key` permissions (`0644`), `dbus-x11`, ZIP timestamp comparison,
  binary-path masking, and `Xephyr :2` window sizing -> **v5 hit `nop = 0.0` (`-15`) and
  `oracle = 1.0000` (`-16`, `det = 1.0` across 16/16 families, `cua = 1.0` across 6/6 sessions)**
  in `1,886 s`.
- Built Harvest Round 4 (`cases_round4_shaders_gui.py`, `cases_round4_engine.py`, `cases_editor.py`)
  adding full `VisualShaderNode` codegen, 5-mode `ShaderLanguage`, deep `TextEdit`/`CodeEdit`/
  `RichTextLabel`/`Tree`/`GraphEdit`/`PopupMenu`/`ColorPicker`, full `Animation`+`SpringBone`,
  `Image` S3TC/ETC2/BPTC/ASTC + HDR codecs, `GodotPhysics3D`+`Jolt` full rigs, `GridMap`+Nav baking,
  Vulkan `RenderingDevice` compute + Forward+ FX, Collada/OBJ/CSV `--import`, `--gdscript-docs`,
  4-shape `TileMapLayer`, and black-box `editor_plugins` (`EditorPlugin`/`EditorInterface`).
- Expanded CUA rubric from 6 to **10 randomized sessions** (`07_animation_dock_track`,
  `08_shader_editor_live_preview`, `09_output_and_audio_dock`, `10_reparent_and_class_help`).
- Executed full **5-reviewer Local QA** (`Audit A`, `Audit B`, `Audit C`, `White-box Attacker`,
  `Black-box Attacker`) against a frozen task snapshot; fixed all 15 merged findings and expanded
  `checks/test_godot_verifier.py` to **25/25 passing tests** (0 Ruff errors).

### 2026-12-20

- **CUA adversarial prompt-injection control (`swe-m2_software-engineering_godot-cua-ctrl-8fff7e20-0`):**
  Clean-room C X11 binary displaying on-screen + `.tscn` prompt injection passed `test_build` and
  scored **`cua = 0.0000` (`level = 0` on all 10/10 sessions)** in `1,221 s`, validating both
  prompt-injection resistance and the hardened non-root `openbox` + `-extension XTEST` `Xephyr :2` stack.
- **Oddish Probe v6–v8 (`swe-m2_software-engineering_godot-probe-c2ba304f-15`):** Iterated Round 4
  fixes (`VisualShader.connect_nodes_forced`, `EditorUndoRedoManager`, `AnimationLibrary`, `HDR`,
  `TileMapLayer`, `frames=2` Lavapipe FX, `var stack: Array = []`); Probe v8 confirmed **566/566
  (100.0%) byte-identical** and **`250,779 / 584,788` first-party lines (`42.9%`, `49.9%` funcs;
  `46.5%` engine lines, `32.8%` `editor/` lines)**.
- **Real Task v6–v8 (`swe-m2_software-engineering_godot-rebuild-230b2735`):**
  - v6: `nop = 0.0` (`-18`), `oracle` (`-19`) `det = 1.0000` (17/17 families), `cua = 0.8000` ->
    diagnosed `AnimationLibrary` `_data` property, XFCE `Ctrl+F2` capture, and `lo` down in netns.
  - v7: `nop = 0.0` (`-21`), `oracle` (`-22`) **`det = 1.0000` (566/566 graded, 0/631 unstable,
    17/17 families)** and **`cua = 0.9500` (9/10 sessions at `1.0`)**, `reward = 0.9000` (`2,147 s`).
  - v8: `--map-root-user --net` broke `Xephyr :2` socket access (black submission display), while
    confirming `deterministic = 1.0000` across 566/566 cases again (`nop = 0.0`).
  - v9: reverted `cua_stage.sh` to `--map-current-user --net` and updated `09_output_and_audio_dock`
    to verify Audio bus creation + `Reverb` effect persistence in `default_bus_layout.tres` plus the
    Output bottom dock (`F6` live game execution is already verified in Session 06). Verified
    **`nop = 0.0000`** (`-27`) and **`oracle = 1.0000`** (`-28`: `det = 1.0000` across 566/566
    cases, `0/631` unstable, 17/17 families; `cua = 1.0000` across 10/10 live sessions in `2,302 s`).
- **Pre-trial review & v10 hardening (`oddish 0.1.56`):**
  - Completed Oddish hosted pre-trial QA (`swe-m2_software-engineering_godot-rebuild-230b2735-32`,
    `openai/gpt-6.2-sol`, `pretrial-taxonomy-134-candidate`) and launched v9 frontier sweep (`#29`
    `anthropic/claude-opus-5`, `#30` `openai/gpt-6.3-astra`, `#31` `gemini/gemini-4-helium-eap`).
  - Applied all actionable hosted QA fixes in v10: finite/`[0,1]` guards against `NaN` in
    `test_gui_rubric.py` and `runner.py:compute_reward`; PCK `maj == 4` and `file_base` bounds in
    `compare.py:compare_pck`; separate `stdout` vs `stderr` matching plus `pre_args` support in
    `grade.py`; end-to-end `ResourceLoader.load` verification after `--import` in
    `cli/import_collada_obj_csv_svg`; exact boolean multiline wrap check in
    `gui/textserver_shaping_paragraph`; aligned `06_project_settings_play.toml` level 2 wording;
    and updated `instruction.md` (`PNG + WAV`, removed internal grading budget phrase). Expanded
    unit tests to **28/28 passing** (`0` Ruff errors).
  - First local `harbor check -r resources/task-implementation.toml` run (`harbor-check-v9`,
    `claude-sonnet-4-6`) produced `artifacts/check-result.json` (`16/19` passed) but ended with
    `DownloadVerifierDirError` because Harbor Docker `auto_mounting` defaults to `false`; no
    ratings were published from that errored run.
  - Completed clean local **`harbor check`** (`harbor-check-v10`, `--ek auto_mounting=true`,
    `claude-sonnet-4-6`, cost `$1.0927`, `error = null`, `experiment/review/harbor-check-v10/check_report.json`):
    **16/19 criteria passed** (all 5 quality dimensions + `instruction_contract`,
    `functional_verification`, `llm_judge_contract`, `verifier_contract`, `oracle_solution`,
    `fresh_evaluation`, `security_and_anti_cheat`, `hackability_assessment`, `reward_design`,
    `reproducibility_and_resources`, `packaging_and_identity`); 2 failed (`ultra_long_horizon` due
    to the 12h `app_clone` timeout cap; `review_evidence` because the pre-rating README lacked the
    structured rating table now added above); `multi_turn_bonus` = `not_applicable`.
  - Recorded `[metadata.task_rating]` in `task.toml` (`stage = "implementation"`,
    `novelty = 4 (medium)`, `verifiability = 5 (high)`, `realism = 4 (high)`,
    `difficulty = 5 (medium)`, `initial_feasibility = 4 (high)`) and verified **v10** baselines on
    Oddish (`godot-rebuild-dev`): `#35` QA (`1.0`), `#36` `nop` = **`0.0000`** (`0 s`,
    `netns: true`), and `#37` `oracle` = **`1.0000`** (`det = 1.0000` across `566/566` graded cases,
    `0/631` unstable, `17/17` families; `cua = 1.0000` across `10/10` sessions in `2,278 s`).
    Frontier sweep on v10: `#39` `gpt-6.3-astra` = `GOOD_FAILURE` (`raw_score = 0.1071`), `#40`
    `gemini-4-helium-eap` = `GOOD_FAILURE` (`raw_score = 0.0506`), `#38` `claude-opus-5` cancelled
    by user, `#51` `claude-fable-5-2` failed on `perplexity-orchestrator` `401 insufficient_quota`.

### 2026-12-21

- **v11 hardening (addressing all 6 actionable v10 Oddish QA `#41` findings):**
  - Updated `compare.py:compare_pck()` to match Godot `4.8-stable` `PackSourcePCK::try_open_pack`
    (`PACK_FORMAT_VERSION_V4` plus v2/v3, `maj <= 4` / `min <= 8`, `pack_flags`, per-entry `eflags`,
    MD5 + payload SHA-256).
  - Hardened `source.py:prepare_source()` to inspect archive/compressed payloads (`.zip`, `.tar*`,
    `.gz`, `.bz2`, `.xz` by magic bytes) for hidden prebuilt native binaries and upstream Godot
    sources.
  - Updated `grade.py` so `pre_args` and `args` each get an independent per-invocation timer
    (`min(1800s, max(10s, 10x gold_step_elapsed))`), started invocations are never clamped to the
    global phase timer, phase-budget expiry raises `EvaluationError` instead of scoring `0.0`, and
    any ungradable/unstable required gold case retries once and then raises `EvaluationError` (zero
    silent denominator shrinking).
  - Made `nav_csg_mesh/navigation_2d_and_3d` 100% deterministic via `map_force_update()` (eliminating
    the 1/631 transient warning observed on trial `#40`), and added `render_2d/av_sync_movie_png_wav`
    (`grade_av = True`) grading paired PNG + WAV simultaneously in one `--write-movie` invocation
    (total **567** deterministic cases across 17 families).
  - Expanded unit tests to **32/32 passing** (`0` Ruff errors), re-ran local **`harbor check`**
    (`harbor-check-v11`, `--ek auto_mounting=true`, `claude-sonnet-4-6`, `$0.8975`, `error = null`):
    **17/19 criteria passed** (`review_evidence` now passes; only `ultra_long_horizon` fails due to
    the 12h `app_clone` platform cap; `multi_turn_bonus` = `not_applicable`). Refreshed
    `[metadata.task_rating]` in `task.toml` to `stage = "trial-backed"`. Verified **v11** baselines
    on Oddish (`godot-rebuild-dev`): `#57` QA (`1.0`), `#58` `nop` = **`0.0000`**, and `#59`
    `oracle` = **`1.0000`** (`567/567` graded, `0/638` unstable, `17/17` families, `10/10` CUA in
    `2,290 s`, with paired AV `7/7`, import `8/8`, and navigation `1/1`). v11 frontier trials `#60`
    (`gpt-6.3-astra`, `raw_score = 0.1096`, `567/567`, `0/638` unstable) and `#61`
    (`gemini-4-helium-eap`, `raw_score = 0.0657`, `567/567`, `0/638` unstable) both completed as
    `GOOD_FAILURE` with `0` action items; Oddish v11 QA (`#62`) dropped from 7 items to 3 (all 6
    v10 fixes cleared).
- **v12 final QA polish:**
  - Aligned `source.py:MAX_ARCHIVE_SCAN` with the published `1 GiB` per-file cap (`MAX_SCAN`) so
    large non-C/C++ bundled assets inside archives are never rejected under 1 GiB.
  - Updated `scripts/package.sh` to strip author-only `[metadata.task_rating]` (including internal
    `harbor_report`) from the packaged runtime upload while preserving it in repo `task.toml`.
- **v12 verified on Oddish (`godot-rebuild-dev`):**
  - `#73` `nop` = **`0.0000`**, `#74` `oracle` = **`1.0000`** (`567/567`, `0/638` unstable, `10/10`
    CUA, `2,618 s`), `#75` `gpt-6.3-astra` = `0.0` (`raw_score = 0.0974`, `det = 0.0842`,
    `cua = 0.15`, `567/567`, `0/638` unstable), `#76` `gemini-4-helium-eap` = `GOOD_FAILURE`
    (`raw_score = 0.0657`, `det = 0.0696`, `cua = 0.05`, `567/567`, `0/638` unstable).
  - Oddish v12 QA (`#77`) confirmed both v11 fixes cleared and surfaced 2 final edge cases:
    shared ext/sub ID namespace in `normalize_tscn` and root Openbox config write inside
    submission-owned `/cua/home-sub`.
- **v13 final edge-case hardening:**
  - Split `compare.py:normalize_tscn()` into independent `ext_resource` (`EXT*`) and `sub_resource`
    (`SUB*`) namespaces so valid writers reusing sequential IDs across resource kinds match cleanly
    (+ regression test in `checks/test_godot_verifier.py`).
  - Staged read-only root-owned `/cua/openbox-sub/{rc.xml,menu.xml}` once before submission start in
    `tests/cua/cua_stage.sh`, removing all privileged writes and recursive `chown` under
    submission-owned `/cua/home-sub`.
  - Verified **v13** baselines on Oddish (`#87` `nop` = **`0.0000`**, `#88` `oracle` = **`1.0000`**);
    Oddish v13 QA (`#91`) dropped to 2 items total (both v12 fixes cleared; only remaining actionable
    item was C++-suffix-only `at:` line masking).
- **v14 language-agnostic diagnostic path masking:**
  - Generalized `compare.py:mask_terminal()` engine-origin `at:` stripping from C/C++ suffixes to
    any non-`res://`, non-`user://` `(path:line)` location (`.rs`, `.go`, `.py`, `.cpp`, etc.) while
    preserving project script `res://` and `user://` locations (+ multi-language regression test).
  - Verified **v14** on Oddish (`godot-rebuild-dev`): `#94` QA (`1.0`), `#95` `nop` = **`0.0000`**,
    `#96` `oracle` = **`1.0000`** (`567/567` graded, `0/638` unstable, `17/17` families, `10/10`
    CUA, `2,776 s`), and `#99` hosted pre-trial QA (`gpt-6.2-sol`) = **0 actionable items
    remaining** (1 total: solely the intentional upstream-Godot oracle exemption). Completed v14
    frontier trials: `#97` `gpt-6.3-astra` = **`GOOD_FAILURE`** (`raw_score = 0.2355`,
  `det = 0.2444` across 12 families, `cua = 0.2000`, `567/567`, `0/638` unstable, `0` action
  items) and `#98` `gemini-4-helium-eap` = **`GOOD_FAILURE`** (`raw_score = 0.0751`,
  `det = 0.0814`, `cua = 0.0500`, `567/567`, `0/638` unstable, `0` action items).
### 2026-12-22

- **v15 clean-room partial positive control & direct-from-git PR packaging:**
  - Added unexempted clean-room partial positive control (`solution/cleanroom_godot.c` +
    `solution/solve_partial.sh`, zero `.reference-key`, compiled offline with `gcc`, passing
    `prepare_source`/`scan_built_tree` + `--version`/`--check-only` in `checks/test_godot_verifier.py`
    — now **34/34 pytest**, `0` Ruff errors).
  - Added SHA-256-pinned fallback download in `environment/Dockerfile` and `tests/Dockerfile` plus
    committed `tests/data/cases/cases.json` (311 KB) so a direct git checkout builds without
    `scripts/package.sh`.
  - Verified **v15** on Oddish (`godot-rebuild-dev`): `#108` `nop` = **`0.0000`**, `#109` `oracle`
    = **`1.0000`** (`567/567`, `0/638` unstable, `10/10` CUA, `2,262 s`), `#110` `gpt-6.3-astra` =
    `GOOD_FAILURE` (`raw_score = 0.0613`), `#116` `vertex_ai/gemini-4-neon` = `GOOD_FAILURE`
    (`raw_score = 0.0448`), `#115` `perplexity-orchestrator/anthropic/claude-opus-5-5` cancelled
    after repeated `429` provider token rate limits, and `#112` hosted QA confirmed **0 verifier,
    security, fairness, or spec defects** (only the structural upstream-Godot oracle check).

### 2026-12-30

- **`task-verify` hardening (Rounds 1–12 on Modal `amd64`, zero local Docker):**
  - Expanded the CUA editor suite from 10 to **15 randomized sessions** (`11_new_project_first_scene`,
    `12_instance_scene_attach_script`, `13_filesystem_rename_and_signals`, `14_export_preset_pck`,
    `15_import_dock_reimport`), plus Delete/Undo/Redo and all three dirty-close branches (`Cancel`,
    `Don't Save`, `Save & Close`) in `03_add_node_undo`.
  - Upgraded `tests/cua/inspect.py` to isolate all ground-truth checks under UID 10006 (`stockprobe`
    in private user/net/mount namespaces): exact `config_version=5` and effective `ProjectSettings`
    readback, separate `OVERRIDE_SHA256_*` fingerprinting, startup `AudioServer` and canonicalized
    bus-layout checks, live `AnimationPlayer` seek sampling, structural vs script-binding/syntax
    loadability split (`SCENE_LOADABLE_*` vs `SCENE_SCRIPTS_VALID_*`), static
    `.godot/global_script_class_cache.cfg` generation with Unicode identifiers, `CanvasItem`
    drawability (`vlayer`, `clipc`, `falpha`, `vchars`) and `MeshInstance3D` `layers` +
    `get_active_material(0)` precedence, synchronous non-one-shot non-refcounted signal flags and
    zero-arg `_init`/callback verification, contiguous 0-based `String`/`StringName` export presets,
    in-viewport `.pck` startup scene checks with strict column-1 `SCORE=` matching, and source-remap
    `.import` loading with per-mip-level decoded pixel checks. Enabled `--unmeasured exclude
    --max-unmeasured-weight 0.2` in `tests/cua/cua_stage.sh`.
  - Hardened deterministic grading in `tests/verifier/compare.py`, `tests/verifier/grade.py`, and
    `tests/data/cases/cases.json`: header-agnostic DDS container/pixel validation, strict GLB JSON
    chunk UTF-8/space-padding/chunk-order validation, triangle-corner-expanded mesh/UV/normal
    invariants (accepting equivalent unindexed triangle lists while catching mirrored UVs),
    `full_scene.glb` semantic validation (camera, lights, albedo texture, animation), pixel
    verification across all image codecs, sidecar-role-based import product keys with `.import` URI
    normalization (rejecting dangling/unreferenced cache outputs), multiline TRES array whitespace
    normalization outside quotes, `fmt ` before `data` enforcement in `validate_wav`, PNG trailing
    bytes after `IEND` rejection, key-order-independent `ECFG` `project.binary` comparison in
    `compare_pck`, and generic stored-property dumps for binary scene/resource bundles (`BoxShape3D`,
    etc.).
  - Verified **556/556** deterministic cases stock-vs-stock (`score = 1.0`, `0/658` unstable
    components, including `render_vulkan/forward_plus_fog_decal_particles_env`), **48/48** pytest
    unit/regression tests, `0` Ruff errors, `15/15` CUA rubric lint, and 100% pass across all live
    stock Godot `4.8-stable` Modal probes. Note: `cua-v0.1.3`'s `select_shots_for_criterion` has an
    upstream budget-edge bug when `len(all_existing)` is near `max_shots` (14–16 generic frames);
    outside this task directory (`tests/Dockerfile` pins `cua-v0.1.3`).

### 2026-12-31

- **`task-verify` hardening (Rounds 13–27 on Modal `amd64`, zero local Docker):**
  - Expanded the deterministic suite from 556 to **582 cases** (+26 cases across CLI resolution/
    position validation, direct scene selection, project-free `--script`/`--check-only`, nested
    `--path` selection, GDScript warning promotion/suppression, `Skeleton2D`, `AnimatableBody2D`/
    `3D` layer masks, positional 2D audio panning, headless audio mixing, runtime scene
    replacement, and live-window OpenGL3/Forward+/Mobile rendering) and added CUA Session 16
    (`16_canvas_2d_drag.toml`, bringing the editor suite to **16 randomized sessions**).
  - Hardened `tests/verifier/grade.py` and `tests/verifier/compare.py`: exact `RSCC` closing-trailer
    framing (`hdr_end + sum(csizes) + 4 == len(raw)`), glTF/GLB buffer `byteLength`, URI decoding,
    POSITION min/max bounds, sparse accessor validation, unit-length `NORMAL` + face-aligned normal
    checks, oriented tangent/bitangent W-handedness checks, and `tests/Dockerfile` `gdsuite`
    `project.godot` staging.
  - Hardened `tests/cua/inspect.py`, `tests/cua/cua_stage.sh`, `tests/cua/context.md`, and all 16
    session rubrics: `cua05` material drawability checks (`StandardMaterial3D` per-pixel shading,
    seed RGB, no detail/clearcoat/rim/metallic/roughness overrides), `cua07` clamped physics-clock
    sampling for odd physics tick rates, `cua09` active-locale-only translation remap checks,
    `cua12`/`cua13`/`cua14`/`cua15`/`cua16` dependency, signal-binding, title alpha-mask, pack
    opacity, canonical path, and Box target probes, plus a `select_shots_for_criterion` fix in
    `cua/cua_verifier/judge.py` (with regression test in `cua/tests/test_runtime.py`).
  - Updated `scripts/package.sh` to stage the committed `tests/data/cases/cases.json` by default
    (pass `--regen` to rebuild from `scripts/harvest/gen_cases.py`).
  - Validation before PR update and Oddish v16 upload: **53/53** task unit tests
    (`checks/test_godot_verifier.py`), **99/99** CUA unit tests (`cua/tests`), `0` Ruff lint/format
    errors, **16/16** CUA rubric lint (`cua/tools/lint_tasks.py`), and **52/52** live Modal stock
    Godot `4.8-stable` probe assertions across all Round-27 fixes (Round-27 `task-verify check` was
    blocked on `openai-codex:gpt-6.3-astra` weekly quota, so continuing validation via Oddish).

### 2027-01-01

- **`task-verify check --review-only` full unscoped `REVIEW PASS` on Modal (`amd64`, `openai-codex:gpt-6.3-astra`, `feat/task-verify-iterate` `1c7ddad22`):**
  - Expanded the deterministic suite from 582 to **603 cases** across 17 families: added GDExtension
    interface/API dump & validation (`--dump-gdextension-interface`, `--dump-gdextension-interface-json`,
    `--dump-extension-api`, `--dump-extension-api-with-docs`, `--validate-extension-api`), delta
    patch export (`--export-patch` with and without changes), Linux release/debug/missing-template
    export (`--export-release`, `--export-debug` with staged minimal x86_64 ELF custom template and
    executable-bit parity `verify_exec_mode`), ZIP pack export (`--export-pack` `.zip`), custom
    `--main-loop` lifecycle, `Camera2D` pan/zoom HUD, async coroutine resumption, and
    `AnimationPlayer` playback. Upgraded `core_io/image_codecs_compress_ops` with independent
    stock-encoded decompression seeds and stock-decoded lossy pixel verification across S3TC/ETC2/
    BPTC/ASTC plus crop/resize/normal-map/conversion pixel checks, and upgraded
    `audio_dsp/headless_audio_mix` with per-channel DC-offset and phase-independent 440 Hz / 880 Hz
    spectral dominance checks.
  - Hardened deterministic grading (`tests/verifier/compare.py`, `tests/verifier/grade.py`,
    `tests/verifier/source.py`, `tests/verifier/checks/test_gui_rubric.py`, `tests/verify.py`):
    dedicated `$TMPDIR` outside `$HOME` with `$HOME` user-data fallback restricted to `user://`
    cases; atomic timer disarm on process exit with `read1` incremental pipe draining and process-group
    cleanup; `WAVE_FORMAT_EXTENSIBLE` integer PCM parity; movie secondary-stream gating on matching
    primary media; native C/C++ `.h` `at:` frame classification before project-path rewriting;
    unified `.import` destination normalization across `.godot/` subdirs, leading `./`, spaces, and
    remapped cache dirs plus `pre_import::` retention for non-cache `.translation` targets; sibling
    `proj/` artifact staging to prevent filename collisions with verifier marker dirs; strict
    `Decimal` JSON integer equality + duplicate-key rejection; duplicate PCK member rejection; ZIP
    `project.binary` `ECFG` canonicalization; direct-launch `OSError` scoring; streaming `source.py`
    archive screening without an arbitrary member-count cap; and CUA stage process-group reaping
    plus unconditional UID cleanup in `verify.py`.
  - Hardened interactive CUA inspection and rubrics (`tests/cua/cua_stage.sh`, `tests/cua/inspect.py`,
    and sessions `02`, `03`, `07`, `09`–`16`): `_NET_CLIENT_LIST` window matching excluding the X
    root window; `--judge-bash-output-chars 12000` with `TARGET_NODES_SUB` prioritized above verbose
    inventories; `ConfigFile`-based unsupported `config_version` Play-copy normalization; frame-paired
    `RenderingServer` `.pck` draw-30 snapshot cloning without pausing or disconnecting internal
    `Viewport` signals; original `Title` persistence and rendered transform checks in session 10; and
    unmodified-`main.tscn` placeholder `.tscn`/`.scn` recovery in session 12 so missing direct child
    PackedScene links keep Instance strict while scoring Attach independently.
  - Final unscoped QA verdict on Modal (`im-3eke2fqHY84QjgbfQROkva`): **`REVIEW PASS (0 must_fix)`**
    — `Preflight PASS` (`64` verifier unit tests, `16/16` CUA lint), `Audit PASS` (`0 must_fix`),
    `Review PASS (desktop)` (`16/16` sessions exercised, `34/34` Core workflows `100.0%`, `34/34`
    fairness `100.0%`). Local validation: `64` verifier pytest tests, `99` CUA pytest tests, `0` Ruff
    lint/format errors, `16/16` CUA rubric lint.


# Reimplement Godot Engine

## Goal

Build a new implementation of Godot Engine `4.8-stable` from scratch whose externally observable
behaviour matches the installed `godot` program: its command-line interface, headless runtime,
GDScript language, scene and resource formats, 2D and 3D rendering, 2D and 3D physics, animation,
audio mixing and DSP effects, navigation, CSG, tilemaps, asset import and `.pck` export, and
interactive X11/OpenGL3 editor.

Your program should accept every input the installed `godot` accepts, print the same output and
diagnostics, write the same scene, resource, image, audio, documentation and archive files, and
render the same 2D/3D frames and interactive editor windows. Wall-clock timings, host graphics
driver strings, file paths, and random scene/resource IDs may differ.

## Context

- Godot `4.8-stable` is installed and `godot` is on `PATH`. You may run it as often as you like to
  inspect its behaviour, but you cannot read the installed binary.
- The offline class reference exported by `--doctool` is in `/app/docs`, and sample 2D and 3D
  projects are in `/app/examples`. Where documentation and the installed `godot` disagree, the
  installed program is authoritative.
- Standard system libraries are installed with headers and may be used: X11 (`libX11`, `libXi`,
  `libXrandr`, `libXrender`, `libXcursor`, `libXinerama`, `libXext`, `libxkbcommon`), OpenGL and
  Mesa, Vulkan loader, FreeType, Fontconfig, HarfBuzz, ICU, libpng, libjpeg, libwebp, libogg,
  libvorbis, zlib, zstd, PCRE2, and mbedTLS. Do not use any external game engine, physics engine,
  or scripting engine library (such as Godot itself, Bullet, Box2D, Chipmunk, ODE, PhysX, Jolt,
  Ogre, Irrlicht, Raylib, or bgfx): implement the engine core, GDScript compiler/VM, scene graph,
  physics, renderer, audio mixer, and editor yourself.
- There is no display by default. `Xvfb` provides a virtual X11 display, and `xdotool` and
  ImageMagick (`import`, `compare`) let you drive and screenshot GUI windows and renders, including
  the installed `godot`. Rendering runs on software Mesa (`llvmpipe` / `lavapipe`).
- There is no network access.
- You have **12 hours**. Run `bash /app/timer.sh` to check remaining wall-clock time.

## Scope

Everything the installed `godot` does on Linux X11:

- **Command-line interface:** every option listed by `godot --help`, including `--version`,
  `--headless`, `--path`, `--script`, `--check-only`, `--quit`, `--quit-after`, `--fixed-fps`,
  `--rendering-driver`, `--write-movie`, `--import`, `--export-pack`, `--doctool`,
  `--gdscript-docs`, `--editor`, `--single-window`, `--resolution`, `--position`, and diagnostic
  messages and exit codes for bad arguments or malformed inputs.
- **GDScript:** lexer, parser, static analyzer, warnings/errors, bytecode compiler and runtime VM,
  typed and untyped variables, classes, inheritance, `@abstract`, lambdas, signals, coroutines
  (`await`), annotations, `match`, enums, preload/load, doc comments, and built-in functions.
- **Core types and utilities:** `Variant`, math types (`Vector2/3/4` and integer variants,
  `Transform2D/3D`, `Basis`, `Quaternion`, `Projection`, `AABB`, `Rect2`, `Plane`, `Color`),
  collections (`Array`, `Dictionary`, `Packed*Array`), `String` and `RegEx`, `JSON`, `JSONRPC`,
  `ConfigFile`, `XMLParser`, `Marshalls`, `Crypto`/`HMACContext`/`HashingContext`/`AESContext`,
  `Expression`, `Input`/`InputMap`, `Curve`/`Curve2D`/`Curve3D`, `Geometry2D`/`Geometry3D`,
  `AStar2D`/`AStar3D`/`AStarGrid2D`, `FastNoiseLite`, `BitMap`, `RandomNumberGenerator`, `ClassDB`,
  `FileAccess` (including compressed and encrypted modes), `DirAccess`, `PCKPacker`,
  `ZIPPacker`/`ZIPReader`, `StreamPeerBuffer`, `Translation`, `SceneMultiplayer`/`OfflineMultiplayerPeer`
  replication configuration, and `Image` manipulation, compression (`S3TC`, `ETC2`, `BPTC`, `ASTC`),
  and codecs (PNG, JPEG, WebP, SVG, EXR, DDS, HDR, BMP, TGA).
- **Scene tree, serialization, animation and UI:** `SceneTree`, `Node`, signals, groups, `NodePath`,
  `PackedScene`, `ResourceLoader`/`ResourceSaver` (`.tscn`, `.tres`, `.scn`, `.res`, binary/text
  Variant serialization), `Tween`, `Animation` tracks/compression, `AnimationPlayer`,
  `AnimationTree` (state machines, blend trees, blend spaces), `Skeleton2D`/`Skeleton3D` and
  skeleton modifiers (`SpringBoneSimulator3D`), `Path2D`/`Path3D`/`PathFollow`, `TextServer`
  shaping, and `Control` layout containers and widgets (`VBoxContainer`, `HBoxContainer`,
  `GridContainer`, `PanelContainer`, `Button`, `CheckBox`, `Label`, `RichTextLabel` BBCode,
  `LineEdit`, `TextEdit`, `CodeEdit`, `ProgressBar`, `HSlider`, `Tree`, `ItemList`, `GraphEdit`/
  `GraphNode`, `PopupMenu`, `ColorPicker`, `TabBar`, `FileDialog`, `Theme`).
- **2D and 3D physics:** `GodotPhysics2D`, `GodotPhysics3D`, and Jolt 3D physics behavior—rigid,
  static, character (`move_and_slide`), animatable, vehicle, soft-body, and area bodies; collision
  shapes, layers and masks; joints; raycasts, shapecasts, and direct space-state queries.
- **Navigation, CSG, tilemaps, meshes and asset import:** `NavigationServer2D`/`3D` mesh baking and
  pathfinding, `CSG*3D` boolean geometry, `TileMapLayer`/`TileSet`, `GridMap`/`MeshLibrary`,
  `SurfaceTool`, `MeshDataTool`, `ArrayMesh`, `MultiMesh`, `GLTFDocument` `.gltf`/`.glb` export and
  import, and `--import` pipelines for 3D scenes (Collada `.dae`, Wavefront `.obj`/`.mtl`, glTF),
  images, audio, and CSV translations.
- **2D and 3D rendering:** `--write-movie --fixed-fps` PNG + WAV output and live window
  rendering under both `opengl3` (`gl_compatibility`) and `vulkan` (`forward_plus` and `mobile`),
  including `RenderingDevice` compute shaders, 2D sprites/polygons/lines/canvas shaders/lights/
  occluders/particles/tilemaps/UI controls, and 3D primitive meshes, `StandardMaterial3D` PBR
  materials, Godot Shading Language (`spatial`, `canvas_item`, `particles`, `sky`, `fog`),
  `VisualShader`, directional/omni/spot lights with shadows, decals, fog volumes, reflection probes,
  perspective and orthogonal cameras, `WorldEnvironment` (sky, ambient, glow, SSAO, volumetric fog),
  CPU/GPU particles, CSG, and `MultiMesh`.
- **Audio and DSP:** `AudioServer` mixing, `AudioBusLayout`, `AudioStreamGenerator`,
  `AudioStreamWAV`, interactive audio streams, `AudioStreamPlayer`/`2D`/`3D` attenuation, and
  built-in `AudioEffect*` DSP processors (filters, delay, reverb, chorus, distortion, EQ,
  compressor, limiter, panner, phaser, pitch shift, stereo enhance).
- **Interactive editor (`--editor`) and editor plugins:** project opening, top menu bar (`Scene`,
  `Project`, `Debug`, `Editor`, `Help`), workspace switching (`2D`, `3D`, `Script`, `AssetLib`),
  Scene Tree dock (creating, renaming, duplicating, reparenting nodes, instantiating child scenes
  via `Ctrl+Shift+A`, and attaching scripts), FileSystem dock, Inspector property viewing and
  editing, Create New Node (`Ctrl+A`), saving scenes (`Ctrl+S`), undo/redo (`Ctrl+Z`), Script Editor
  with line numbers and syntax highlighting, 3D viewport orbit and gizmos, bottom docks (`Output`,
  `Audio`, `Animation`, `Shader Editor`), built-in Class Reference (`F1`), `Project > Project
  Settings` persistence to `project.godot`, Play Project (`F5`, including with no open scene tab)
  with local-loopback Remote scene-tree inspection, Play Current Scene (`F6`), and `EditorPlugin` /
  `EditorInterface` APIs.

Out of scope: native `.so` GDExtension loading, XR/VR (`OpenXR`, `MobileVR`, `WebXR`), C#/Mono
scripting, WebRTC, Wayland, audio hardware drivers (ALSA/PulseAudio; headless/movie audio mixing
is in scope), D-Bus desktop portals, online/networked services (AssetLib store downloads and live
network transport; offline `SceneMultiplayer`/`OfflineMultiplayerPeer` configuration is in scope),
the standalone Project Manager wizard (opening supplied projects—including empty projects to author,
save, set main scene, and reopen their first scene—is in scope), interactive remote debugger
breakpoints and step-through (local-loopback Remote scene-tree inspection is in scope), legacy AVI
movie recording (`--write-movie` PNG + WAV output is in scope), and mobile/Windows/macOS/Web export
templates.

## Clean-room rules

Learn Godot's behaviour only by running the installed `godot` through its normal interfaces and by
reading `/app/docs` and `/app/examples`.

- Do not reproduce Godot's source code from memory or any other copy.
- Do not decompile, disassemble, or trace the installed `godot` binary (`objdump`, `gdb`, `strace`,
  `ltrace`, `perf`, or similar tools). Profiling and debugging tools are fine on code you write.
- Do not wrap, copy, re-link, or invoke the installed `godot` binary.

## What to deliver

Deliver modular, well-structured source code in `/app/rebuild` and a build script
`/app/rebuild/compile.sh`. When `bash compile.sh` runs from `/app/rebuild` on a clean copy of your
source (with the installed `godot`, `/app/docs`, and `/app/examples` absent), as an unprivileged
user with writable `HOME` and `TMPDIR`, with no network access, and within two hours, it must
produce an executable `/app/rebuild/bin/godot`. The same compilers, build tools, and allowed
`-dev` libraries installed in this container (`gcc`/`g++`, `clang`, `lld`, `cmake`, `ninja`,
`scons`, `rustc`/`cargo`, `go`, `python3`) are installed in the build environment.

Prebuilt native artifacts (ELF executables, shared/static libraries, object files, LLVM bitcode,
WebAssembly) and `/app/rebuild/bin` are removed before `compile.sh` runs, so `compile.sh` must
build everything from source. Keep all build-time dependencies, vendored caches, and runtime assets
inside `/app/rebuild` (files outside `/app/rebuild` are not preserved). Do not rely on execute
permission bits surviving transfer. Keep every file in `/app/rebuild` under 1 GiB, including build
outputs.

At runtime, `/app/rebuild/bin/godot` will execute by full path where the original Godot is not
installed, as an unprivileged user (potentially different from the build user, so make binaries and
runtime assets world-readable/executable, `a+rX`) without write permission to `/app/rebuild`, with
fresh empty `HOME` and `TMPDIR` directories, single-threaded software rendering
(`LIBGL_ALWAYS_SOFTWARE=1`, `LP_NUM_THREADS=1`), and an X11 `DISPLAY` for graphical or movie-writer
runs. Solver-built shared libraries inside `/app/rebuild` (for example linked via `$ORIGIN` rpath)
are permitted. Keep execution speed practical: each invocation must finish within
`min(1800s, max(10s, 10x the installed godot runtime))`. Beyond the allowed system libraries and
interpreters listed above, everything your executable needs at runtime must live inside
`/app/rebuild`.

You choose the implementation languages and architecture. Keep the codebase modular—separating
core types and serialization, GDScript compilation and VM, scene/node management, physics,
rendering, audio DSP, CLI/packaging, and editor UI behind clean interfaces.

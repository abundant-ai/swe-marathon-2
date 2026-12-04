# Lorne: build the whole game from scratch in Unreal Engine 5.8

Build the complete game **Lorne**, a stylized third-person open-world action RPG, in Unreal Engine 5.8 (Linux, Vulkan), **from scratch**, following the design
brief in `/workspace/inputs/assets/brief/`. Start by reading `/workspace/inputs/assets/brief/00_overview.md` and the contracts in
`/workspace/inputs/assets/brief/contract/`; the reference screenshots of the original game are in
`/workspace/inputs/assets/brief/reference/keyframes/`.

## Starting project and working path
- **Initial state:** `/workspace/inputs/assets/UEGame/` is an empty UE 5.8 project (`UEGame.uproject`): blank-template config,
  it boots into the engine's empty `Entry` map, no maps, no content, no game mode, no input mappings, no C++ modules. Its only
  project plugin is `GameObserve` (`Plugins/GameObserve`, C++ source), the read-only state-reporting and input-playback contract
  described in `contract/observe.md`.
- **How to use it:** copy the whole folder to `/workspace/exports/project/` (so the project file is
  `/workspace/exports/project/UEGame.uproject`) and do all your work there. Open it with the installed Unreal Engine 5.8 editor (`/opt/unreal`)
  or drive the engine from the command line.
- **Deliverable:** your final editable project at `/workspace/exports/project/UEGame.uproject`, with its `Content/`, `Config/`,
  `Demos/`, and, if you use C++ or your own plugins, `Source/` (module and targets named after `UEGame`, e.g. `Source/UEGame/`,
  `UEGame.Target.cs`, `UEGameEditor.Target.cs`) and `Plugins/`. Only this folder is your deliverable. A packaged/standalone build is **not**
  required.

**No asset library is provided.** Build or approximate all content yourself (maps, world, meshes, materials, characters and
animation, UI, VFX, audio) from engine-shipped content (`/opt/unreal/Engine/Content` incl. `StarterContent`, `/opt/unreal/Templates` incl.
the template mannequin, engine plugins) and your own work. Create the maps at the exact paths given in the brief and put every site
of `contract/locations.md` at its coordinates.

**Deliver everything in the brief at once:** read every page listed in `/workspace/inputs/assets/brief/index.md`, including its system pages, contracts and original reference images. The milestone order in `00_overview.md` is a suggested build order; all required behavior across those pages belongs in your final project.

## Rules
- Work only inside `/workspace/exports/project/` (Content, Config, Source, Plugins, Demos, the .uproject). `Plugins/GameObserve` is read-only: do not modify it.
- C++ and Blueprints are both allowed; report the game's state through GameObserve as `contract/observe.md` specifies.
- Provide the demo trace(s) listed in `contract/demos.md` in `/workspace/exports/project/Demos/`.
- Development tools in `/workspace/inputs/assets/tools/` (also on `PATH`):
  - `ue-playtest` runs your game rendered with an input trace and writes screenshots, an observation log and a summary
    (`ue-playtest --help`).
  - `build-and-smoke.sh` builds your project and runs the smoke trace (`brief/smoke/smoke_trace.json`), printing PASS/FAIL per step.
  Unreal sessions are heavy: run at most one at a time, and close your editor before you finish.

## Reference fidelity and feel
The game is a rebuild of an existing game, and the reference screenshots in `/workspace/inputs/assets/brief/reference/keyframes/`
(listed in its `index.md`) show the original. The brief pages give the details; in short:
- **Matches the reference screenshots:** the game's screens and scenes are expected to match the reference screenshots in content and
  presentation quality (the same elements and layout, comparable detail, materials, lighting and readability). Exact art assets,
  fonts and colours may differ; placeholder shapes, default mannequins, flat untextured materials or empty scenes do not match.
- **Main character:** the heroine looks like the original's from any side (model, proportions, outfit, equipment, finish) and uses
  distinct animated poses for her actions, including a real walk cycle; her weapon sits in her hands when drawn and her spear and bow
  sit on her back otherwise, as in the reference keyframes.
- **Enemies react when hit and killed:** a struck enemy visibly flinches, and a killed enemy's body reacts physically (a death animation
  or ragdoll; in the original it is knocked back, tumbles and lands) before it disappears; it never just vanishes or freezes in place.
- **Pausing stops the game:** while the pause menu is open the game is stopped: the wave countdown does not advance, characters (enemies, NPCs, animals) freeze
  and the heroine does not move even with movement keys held; after resuming the countdown continues.
- **Solid characters:** the heroine cannot walk through characters (Valyrion, the Guard, other NPCs, enemies); walking straight at one
  stops her against him.

## Delivery requirements
Your delivered project must meet all of these:
- **Builds:** `/workspace/exports/project/UEGame.uproject` builds from source without errors with
  `/opt/unreal/Engine/Build/BatchFiles/Linux/Build.sh <target> Linux Development -Project=/workspace/exports/project/UEGame.uproject`
  (`<target>` is your `UEGameEditor` target, or `UnrealEditor` for a project without C++ modules). Prebuilt binaries are not used.
- **Playable:** launched rendered at 1280x720 with a fixed 30 fps simulation, from the boot map and directly on the maps named in the
  brief, it is playable with real keyboard and mouse input through the keys of `contract/controls.md`, and honors the start values
  of `contract/scenario.md`.
- **Follows the brief:** every rule, number, map path, location and on-screen text of the brief holds in play.
- **True in the engine:** the heroine's speeds, jump height, roll/glide/swim motion, camera direction (lock-on) and positions
  (fast travel, Continue), the actors spawned and removed with their tags, damage events, pausing and the save files written are
  real engine state of the running game; the numbers of the brief hold for that real state.
- **Engine conventions:** every enemy actor carries the actor tag `Enemy`, the Soul Dust drop the tag `SoulDust`; all damage to
  characters goes through Unreal's standard damage (`ApplyDamage` / `AActor::TakeDamage`, so `OnTakeAnyDamage` fires with the amount),
  and damage applied that way lowers health by that amount; saving writes a file under `Saved/SaveGames/` (see `00_overview.md`).
- **Reported state is true:** every value reported through GameObserve (`contract/observe.md`) equals what is shown on screen and
  what happens in the world; a value that is only reported, without being shown or enacted, is not implemented.
- **Looks like a game:** the screens and scenes named in the brief are real rendered scenes that match the reference keyframes in content and presentation quality.
- **Stable:** no crash, hang or engine error spam in any play session.
- **Performance:** at 1280x720 the 95th-percentile frame time of a whole session (world streaming included) stays below 350 ms, and during play after the world has loaded (e.g. walking after Continue) the frame time of every half second stays below 250 ms at the 95th percentile.
- The demo trace(s) listed in `contract/demos.md` are present in `/workspace/exports/project/Demos/` and, replayed on a fresh launch, show what the contract says.

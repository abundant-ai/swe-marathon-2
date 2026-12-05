# incident-x-from-scratch — Incident X: build the whole game from scratch in Unreal Engine 5.8

Build the complete game **Incident X**, a sci-fi / cyberpunk third-person shooter campaign, in Unreal Engine 5.8 (Linux, Vulkan), **from scratch**, following the design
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

**Deliver everything in the brief at once:** `01_foundation.md`, `02_combat.md`, `03_missions_a.md`, `04_missions_b.md`, `05_integration.md` and `06_visual_systems.md` (the milestone order in `00_overview.md` is a suggested build order; all of it is required in your final project).

## Rules
- Work only inside `/workspace/exports/project/` (Content, Config, Source, Plugins, Demos, the .uproject). `Plugins/GameObserve` is read-only: do not modify it.
- C++ and Blueprints are both allowed; report the game's state through GameObserve as `contract/observe.md` specifies.
- Provide the demo trace(s) listed in `contract/demos.md` in `/workspace/exports/project/Demos/`.
- Try your game with the tools in `/workspace/inputs/assets/tools/`:
  - `ue-playtest` runs your game rendered with an input trace and writes screenshots, an observation log and a summary
    (`ue-playtest --help`).
  - `build-and-run.sh` builds your project, plays the quick-start trace (`brief/traces/quick_start.json`: boot → NEW GAME → Map_01)
    and lists what the run showed.
  Unreal sessions are heavy: run at most one at a time, and close your editor before you finish.

## Reference fidelity and feel
See `06_visual_systems.md` and `reference/systems/` in the brief for original mission and subsystem examples, and `reference/scenes/` (listed in its `index.md`) for further original screenshots grouped by scene.
The game is a rebuild of an existing game, and the reference screenshots in `/workspace/inputs/assets/brief/reference/keyframes/`
(listed in its `index.md`) show the original. The brief pages give the details; in short:
- **Matches the reference screenshots:** the game's screens and scenes are expected to match the reference screenshots in content and
  presentation quality (the same elements and layout, comparable detail, materials, lighting and readability). Exact art assets,
  fonts and colours may differ; placeholder shapes, default mannequins, flat untextured materials or empty scenes do not match.
- **Main character:** the player character looks like the original's from any side (model, proportions, clothing, finish) and uses
  distinct animated poses for its actions (idle, aiming, firing, a visible stride when walking and sprinting); the rifle is held in
  both hands and points where the character aims, as in the reference.
- **Hits and deaths look physical:** a shot combatant shows a hit reaction; a killed enemy or ally reacts physically (a death
  animation or ragdoll), then falls and disappears or stays down as in the original, never just vanishing or freezing in place; the
  player's own death shows the same kind of collapse before the GAME OVER screen.
- **Pausing stops the game:** while the pause menu is open the simulation is stopped: the mission timer does not advance and no
  character moves (enemies, allies, civilians, turrets, the kaiju and the player).

## Delivery requirements
Your delivered project must meet all of these:
- **Builds:** `/workspace/exports/project/UEGame.uproject` builds from source without errors with
  `/opt/unreal/Engine/Build/BatchFiles/Linux/Build.sh <target> Linux Development -Project=/workspace/exports/project/UEGame.uproject`
  (`<target>` is your `UEGameEditor` target, or `UnrealEditor` for a project without C++ modules). Prebuilt binaries are not used.
- **Playable:** launched rendered at 1280x720 with a fixed 30 fps simulation, from the boot map and directly on the maps named in the
  brief, it is playable with real keyboard and mouse input through the keys of `contract/controls.md`, and honors the start values
  of `contract/scenario.md`.
- **Follows the brief:** every rule, number, map path, location and on-screen text of the brief holds in play.
- **Reported state is true:** every value reported through GameObserve (`contract/observe.md`) equals what is shown on screen and
  what happens in the world; values that are only reported do not count as implemented.
- **Engine conventions:** the actor tags (`Enemy`, `Ally`, `Kaiju`, `Base`) and Unreal's standard damage events are used as
  `contract/observe.md` requires, so counts, kills, health and damage can be measured in the running world.
- **Looks like a game:** the screens and scenes named in the brief are real rendered scenes that match the reference keyframes in content and presentation quality.
- **Stable:** no crash, hang or engine error spam in any play session.
- **Performance:** at 1280x720 the 95th-percentile real frame time of a whole play session is at most 350 ms while waves are active.
- The demo trace(s) listed in `contract/demos.md` are present in `/workspace/exports/project/Demos/` and, replayed on a fresh launch, show what the contract says.

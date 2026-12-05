# Lorne: Game Design Brief

You are building **Lorne**, a stylized third-person open-world action RPG, in Unreal Engine 5.8, **from scratch** in the empty
project `/workspace/exports/project/` (project `UEGame.uproject`).

> **No asset library is provided:** the project starts empty (no maps, meshes, materials, animations, UI art,
> sounds or Blueprints of the original game). Build or approximate **all** content yourself — the island, the cave, characters,
> meshes, materials, UI, VFX and audio — from engine-shipped content (e.g. `/opt/unreal/Engine/Content` incl. its `StarterContent`
> folder, the template resources and mannequin in `/opt/unreal/Templates`, engine plugins) and your own work (modeling, procedural
> geometry, Blueprints/C++, generated textures and sounds). The reference keyframes show the original's look; match its content and
> layout and presentation quality: comparable styling, materials, lighting, detail and readability; exact art assets may differ. **No gameplay exists yet** either: you build every
> system described here.

> **Derived data cache:** the Unreal Zen DDC store at `/opt/zen-data` starts empty and is shared by every editor and `ue-playtest` run of the project in this environment: shaders and derived data compiled once are reused, so playtesting your final build once (e.g. with `/workspace/inputs/assets/tools/build-and-smoke.sh`) avoids first-run shader-compile hitches.

## What you are given
- An **empty UE 5.8 project** `UEGame.uproject` with only the read-only `GameObserve` plugin (the state contract) enabled.
  You may enable engine plugins (Water, Enhanced Input, Landscape tools, ...), add C++ modules and add your own content.
- This design brief, the contracts in `contract/` and the original's screenshots in `reference/keyframes/` (described one by one in
  `reference/keyframes/index.md`). Your game's screens and scenes are expected to match these reference screenshots in content and
  presentation quality: the same screens, scene elements and feedback, with comparable styling, materials, lighting, detail and
  readability (exact art assets, fonts and wording may differ).
- **Maps you must create:** the boot map `/Game/Systems/StartScreen/StartScreenLevel` (set as `GameDefaultMap`) and the open world
  `/Game/Maps/PersistentLevel`. These exact paths are opened directly. The original world is a ~4.7 km x 5.2 km island
  (World Partition); you decide how to build yours (landscape, streaming or not), but every gameplay site and location in
  `contract/locations.md` must exist at its coordinates, with walkable ground at the listed heights (see that file).
- No GameMode/GameInstance/input mappings are set up; create your own (`contract/controls.md` lists the keys).

## Milestones
The whole game is delivered at once: the milestones below are a suggested build order (each brief file covers one), and all of them are required in your final project.

| # | Milestone | Brief |
|---|---|---|
| 1 | Foundation: boot, menus, the heroine, starting cave, HUD, pause | `01_foundation.md` |
| 2 | Traversal and the open world: glide, roll, swim, world map, signposts, saving | `02_traversal_world.md` |
| 3 | Combat: weapons, the tutorial fight, enemies, loot | `03_combat.md` |
| 4 | Progression: harvesting, experience and levels, inventory, talents | `04_progression.md` |
| 5 | Integration: continue/load, invasion timer, building menu, quests journal, polish and performance | `05_integration.md` |

## Contracts (apply to every milestone)
- `contract/controls.md`: exact key bindings (used through real key presses and mouse clicks).
- `contract/observe.md`: state your game must report through `GameObserve` (must agree with what is on screen and in the world).
- `contract/scenario.md`: start overrides your game must honor on a new game (start position, level, experience, invasion timer).
- `contract/locations.md`: world coordinates of gameplay sites (spawn, Valyrion, Water Crystal, signposts, water, shrines, ...).
- **Engine conventions** (apply to every milestone): every enemy actor carries the actor tag **`Enemy`**; the Soul Dust drop is an actor
  tagged **`SoulDust`**; all damage to characters goes through **Unreal's standard damage** (`UGameplayStatics::ApplyDamage` /
  `AActor::TakeDamage`, reaching the engine's base implementation so the victim's `OnTakeAnyDamage` fires with the amount), and
  damage applied that way to the heroine or an enemy by anyone lowers its health by exactly that amount (an enemy at 0 health dies);
  saving writes a save file under the project's `Saved/SaveGames/` (e.g. `UGameplayStatics::SaveGameToSlot`); the non-player characters
  (Valyrion, the Guard, the vendors) carry the tag **`NPC`** and the farm animals the tag **`Animal`**.
- **Living, solid world** (applies to every milestone): every character - the heroine, NPCs, animals and enemies - is an animated
  skeletal mesh that plays an idle animation while standing and locomotion while moving; terrain, buildings, rocks, trees, signposts
  and the cave walls are solid, and characters block the heroine. The island's shape follows the original: `reference/world/` gives the
  original's surface on a 25 m grid (see contract/locations.md, Ground).
- `contract/demos.md`: demo traces you may provide for UI flows.
- `reference/keyframes/`: screenshots of the original (art direction and UI layout; your game should match them).

## Play environment
Your project is built from source and runs rendered at 1280x720 with a fixed 30 fps simulation. It is played with real
input (keys, mouse clicks on visible text, and the `ue-playtest` navmesh autopilot, which only aims the camera and holds W). The game's
real engine state follows this brief: the heroine's position, speed, jump height and camera direction every frame, actors spawned and
removed with their tags, damage events, pausing, and save files written all hold the numbers of this brief. The
reported state must agree with what the game shows and does (pawn class/location/speed/animation, on-screen text, audio, frame time); the exact rules
and numbers in this brief apply; keyframes should match the reference look; the game must stay stable (no crashes, no error spam).
Start overrides (`contract/scenario.md`) can take any valid value. Use `ue-playtest` (see `/workspace/inputs/assets/tools/ue-playtest --help`) and `/workspace/inputs/assets/tools/build-and-smoke.sh` to try out your build.

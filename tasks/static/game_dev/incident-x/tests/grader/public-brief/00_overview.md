# Incident X: Game Design Brief

You are building **Incident X**, a sci-fi / cyberpunk third-person shooter campaign, in Unreal Engine 5.8, **from scratch** in the
empty project `/workspace/exports/project/` (`UEGame.uproject`, only the read-only `GameObserve` plugin enabled).

> **No asset library is provided:** there are no maps, meshes, materials, characters, animations, weapons, VFX,
> UI art or sounds of the original game. Build or approximate **all** content yourself — the intro and menu levels, the eight
> rain-soaked city maps, the soldier, allies, enemies, arachnids, robots, turrets and the kaiju, weapons, UI and audio — from
> engine-shipped content (`/opt/unreal/Engine/Content` incl. its `StarterContent` folder, the template resources and mannequin in
> `/opt/unreal/Templates`, engine plugins) and your own work (modeling, procedural geometry, Blueprints/C++, generated textures and
> sounds). The reference screenshots in `reference/keyframes/` (listed in `reference/keyframes/index.md`) show the original game's
> screens and scenes: the main menu, quit dialog, chapter list, pause menu, mission HUD and quest panels, GAME OVER and mission
> outcome screens, the eight mission maps, combat with allies, enemies and the kaiju, and the weapon actions. Your game's screens
> and scenes are expected to match these reference screenshots in content and presentation quality: the same elements, laid out
> comparably, with comparable styling, lighting, atmosphere, character and environment detail and legibility. The exact art
> assets, fonts and colours may differ. **No gameplay exists** either: you build every system described here, with your own classes.
> Create every map at the exact path named in this brief (`/Game/Maps/Intro`, `/Game/ProMainMenuV3_Blue/Levels/LVL_MainMenu`,
> `/Game/Maps/Map_01`, `/Game/Maps/Map2` … `/Game/Maps/Map8`): these exact paths are opened directly.

> **Derived data cache:** the Unreal Zen DDC store at `/opt/zen-data` starts empty and is shared by every editor and `ue-playtest` run of the project in this environment: shaders and derived data compiled once are reused, so playtesting your final build once (e.g. with `/workspace/inputs/assets/tools/build-and-run.sh`) avoids first-run shader-compile hitches.

A kaiju attacks a rain-soaked megacity. Over eight missions the player, an armored soldier fighting next to squads of allied
soldiers, survives waves of enemy shotgunners, robots and arachnid swarms, escapes bombardments, rescues captives and defends the
line until extraction.

| # | Milestone | File |
|---|---|---|
| 1 | Foundation: boot flow, menus, player, camera, mission HUD, pause | 01_foundation.md |
| 2 | Combat: waves, enemies, allies, damage, death, kaiju | 02_combat.md |
| 3 | Missions Map_01–Map4 and mission completion / level transitions | 03_missions_a.md |
| 4 | Missions Map5–Map8 (captives, base defence, final stand) | 04_missions_b.md |
| 5 | Integration and polish: full campaign, save/continue, chapter select, performance | 05_integration.md |

The whole game is delivered at once: the milestones below are a suggested build order (each brief file covers one), and all of them are required in your final project.

Contracts (apply to every milestone):
- `contract/controls.md`: key bindings (used through real key presses)
- `contract/observe.md`: state keys your game reports through **GameObserve**, and the engine conventions every build must follow
  (actor tags `Enemy` / `Ally` / `Kaiju` / `Base`, all damage through Unreal's standard damage events)
- `contract/scenario.md`: start-value overrides your game must honor (`mission_seconds`, `start_health`, `start_kills`, `start_clock`) and direct map starts
- `contract/locations.md`: player starts and mission sites per map (world coordinates of the original maps; your maps must put them there)
- `contract/demos.md`: demo traces you provide for UI-driven features
- `reference/keyframes/`: screenshots of the original game (see `index.md`); screens and scenes are expected to match them in
  content and presentation quality

Exact on-screen strings in this brief (menu labels, mission titles, objectives, timer format) must appear
verbatim (case-insensitive). Movies are not available on the target platform (Linux): cutscenes show a black screen with a skip
prompt, exactly like the original does there.

- `06_visual_systems.md`: original visual examples of playable missions, weapons, grenades, rescue, base defence, kaiju, allies, enemy families and living streets.

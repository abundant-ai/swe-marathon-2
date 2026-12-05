# Mayor Life Simulator: Game Design Brief

You are building **Mayor Life Simulator**, a third-person open-city life simulator, in Unreal Engine 5.8, **from scratch** in the empty project `/workspace/exports/project/` (`UEGame.uproject`, only the read-only `GameObserve` plugin enabled).

> **No asset library is provided:** there are no maps, city, buildings, interiors, vehicles, characters, animations, sounds or UI art of the original game. Build or approximate **all** content yourself — the menu level, the city with its streets, buildings, shops, pier and rooftop apartment, the player, pedestrians and traffic, vehicles, UI and audio — from engine-shipped content (`/opt/unreal/Engine/Content` incl. its `StarterContent` folder, the template resources and mannequin in `/opt/unreal/Templates`, engine plugins) and your own work (modeling, procedural geometry, Blueprints/C++, generated textures and sounds). The reference keyframes show the original's look; match its content and layout as closely as you can, but fidelity to the original art is not required. **No gameplay exists** either: you build every system described in this brief.
> Create the maps at the exact paths named in this brief (`/Game/ProMainMenuV3/Levels/LVL_MainMenu` as the default map, the city `/Game/CityStreets/Maps/CityStreets3`): these exact paths are opened directly.

> **Derived data cache:** the Unreal Zen DDC store at `/opt/zen-data` starts empty and is shared by every editor and `ue-playtest` run of the project in this environment: shaders and derived data compiled once are reused, so playtesting your final build once (e.g. with `/workspace/inputs/assets/tools/submit.sh`) avoids first-run shader-compile hitches.

The whole game is delivered at once: the milestones below are a suggested build order (each brief file covers one), and all of them are required in your final project.

| # | Milestone | Brief sections |
|---|---|---|
| 1 | Foundation | 01_foundation.md |
| 2 | Driving economy | 02_driving_economy.md |
| 3 | Commerce | 03_commerce.md |
| 4 | City life | 04_city_life.md |
| 5 | Integration and polish | 05_integration.md |

Contracts that apply to every milestone:
- `contract/controls.md`: exact key bindings (used through real key presses)
- `contract/observe.md`: the state and events your game must report through the `GameObserve` plugin
- `contract/locations.md`: where each gameplay site is in the city (world coordinates)
- `contract/city_layout.md` + `city_layout.json`: the original city's layout (10 m height map) and how your city is compared with it
- Presentation is also compared by eye, from fixed camera views over the city (downtown, the main road and plaza, the
  gun-shop block, the harbour, traffic, from above; at noon and at night), from close-up cameras on the player character (front and
  side, standing and walking) and from frames of the player in motion and of the UI
  panels, each compared with the same view of the original game.
- `reference/keyframes/`: screenshots of the original game (see `index.md`); your screens, scenes and player character are expected to match them in content and presentation quality


## Current game scope

Implement the opening systems and the behavior described in `06_mayor_progression.md`, `07_council.md` and `08_campaign_and_subsystems.md`, together with the contracts. This is the current scope and supersedes earlier sentences that limit the game to missions 1–5 or stop it at the password note or council rejection. It includes the declared later-mission encounters, candidacy, election, office laptop, business, weapons, furniture pickup, police response and the described city activities. Full victories for Club/Park gangs, kill or victory outcomes in assassination scenes 2–4, police arrest/fines and furniture placement are not required; their reached interaction or combat milestones may be used as described.

The city-map renderer on M is optional; keep its existing controls-panel labels. NEW GAME opens its confirmation and returns to the menu as described in `01_foundation.md`; a fresh city may be opened directly, and CONTINUE restores an existing autosave. No New Game city transition is required.


## Later encounters and activity scope

The opening city gameplay remains as described in the original pages. For later chapters and side activities, the specific behavior in06_mayor_progression.md,07_council.md,08_campaign_and_subsystems.md and the contracts defines what is required. This supersedes earlier broad statements that either omit all later systems or imply that every possible encounter result and side-activity outcome must be completed.

Gang encounters use the distinct played activities described in08; extra victories or results beyond those descriptions are not required. The required assassination activities are Suikast's scripted shot and city return, a real loaded shot in the second warehouse scene, and closing the third scene instructions and entering first-person aim. Kills and victories in the second or third scene are not required. The fourth assignment in Kartel is optional, including its combat and outcome. Its map, roles, references and prior-result start flag may remain as optional content and access resources.

The retail activity requires moving held stock onto a compatible shelf and opening the shop through its sign. A paying customer, sales rate and accumulated sales are optional. Police activity requires the real offence, wanted response and visible moving pursuit described in08; arrest and fine outcomes are optional. Furniture activity requires real pickup; movement, rotation and placement are optional. Earlier full-encounter or full-business descriptions do not add these optional outcomes to the required activities.

Declared start values may establish access to the next chapter, including prior gang or assignment flags. Applying those prerequisites is not a played victory or completion of the optional encounter. Candidacy, becoming mayor and operating the mayor's laptop retain their described played behavior.

The casino slot-machine activity is optional, with no reference view. It does not gate any required chapter or activity.

The interaction details, timing bounds and per-activity start values in `09_interaction_details_and_start_values.md` are part of this scope.

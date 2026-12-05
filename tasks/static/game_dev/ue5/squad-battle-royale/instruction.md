# Build Holdout, a squad battle royale, in Unreal Engine 5

Build a 3D multiplayer game that a group of friends can play on a local network from the room to the result screen. Up to 40 people enter a round in squads of four. Everyone starts empty-handed at the edge of one rural map. Players search for guns and armour, drive or run as a blue wall closes around the safe area, pick up squadmates who have been knocked down, and try to be the last squad with someone alive.

## Starting project and delivery

`/workspace/inputs/assets/UEGame/` is an empty Unreal Engine 5.8 project: no maps, no content, no game mode and no C++ module. Its one plugin, GameObserve, is our telemetry and input-playback hook. Copy the whole folder to `/workspace/exports/project/` and work there, so the project file is `/workspace/exports/project/UEGame.uproject`. Use C++, Blueprints or both, and organize the project however you like; name any C++ module and targets after `UEGame`. Leave `Plugins/GameObserve` as it is.

The delivery is that folder: the editable project with its `Content/`, `Config/`, `Source/` and `Plugins/`, a `Demos/` folder, and a `README.md`. Generated binaries, intermediate files and caches are not part of it.

`/workspace/inputs/assets/kit/` is an art drop: the survivor's body with a skeleton, an assault rifle, two helmets, trees and surface textures, none of it imported yet. Its README says what is missing. Beyond the kit, use what ships with the engine in `/opt/unreal` (engine content, the templates and their mannequin animations, engine plugins) and your own work. Credit every asset you use in the project README.

## What to build

The [design brief](/workspace/inputs/assets/brief/index.md) describes the game in nine chapters, with contracts for the controls, hosting and joining, starting conditions, map locations, items and state reporting. Start with [the overview](/workspace/inputs/assets/brief/00_overview.md). Deliver all nine chapters together as one game. A sensible order is the room and squads first, then the map and the character, loot, guns, vehicles, the zone, and the end of the round.

The item list is fixed: an assault rifle, a bolt-action sniper rifle and a shotgun; a 4x scope for the two rifles; helmets and vests in two levels; first-aid kits; a four-seat car and a two-seat motorbike. Use the numbers in [`contract/items.md`](/workspace/inputs/assets/brief/contract/items.md) and put things where [`contract/locations.md`](/workspace/inputs/assets/brief/contract/locations.md) says. Every rule, number, map path, location and on-screen text in the brief should hold in play.

Report the game's state through GameObserve as [`contract/observe.md`](/workspace/inputs/assets/brief/contract/observe.md) sets out. What the game reports has to be what is on screen and what happens in the world.

## How it should look and feel

[`brief/reference/pubg/`](/workspace/inputs/assets/brief/reference/pubg/keyframes/index.md) has stills and item art from PUBG: BATTLEGROUNDS and notes on how its characters move. Use them for scale, for how information sits on the screen and for the level of finish. The game is ours: give it its own map, characters and interface, and do not reproduce PUBG's name, logos, map or character designs. Placeholder shapes, the engine's default mannequin, flat untextured materials and empty scenes are not that level of finish.

The survivor matters most. Build every player from the kit's body. I want to watch one from both sides as they stand, run, crouch, aim, fire and reload, and see feet that stay planted, both hands on the gun with the stock at the shoulder, and the gun pointing where the player is looking. A shot should leave from the muzzle. A squadmate standing nearby should see the same thing I see.

## Trying it

Two tools are on the path and in `/workspace/inputs/assets/tools/`. `ue-playtest` runs one copy of the game with an input trace and saves screenshots, an observation log and a summary. `ue-match` does the same for several copies in one room, each with its own trace, some rendered and some not. Both explain themselves with `--help`. Unreal is heavy: close the editor before you finish, and do not leave copies of the game running.

## When it is ready

- The project builds from source without errors using `/opt/unreal/Engine/Build/BatchFiles/Linux/Build.sh <target> Linux Development -Project=/workspace/exports/project/UEGame.uproject`, where `<target>` is your `UEGameEditor` target, or `UnrealEditor` if the project has no C++ module.
- Started with no arguments it opens the main menu. Started with the arguments in [`contract/network.md`](/workspace/inputs/assets/brief/contract/network.md) it hosts or joins a room. It plays with real keyboard and mouse input at 1280 × 720, and it plays the same game with rendering turned off.
- Friends can join, finish a round and play another without restarting their clients. A small round works with two full squads, a full one with ten. Each person has their own controls and their own view of the same world.
- It honours the starting values in [`contract/scenario.md`](/workspace/inputs/assets/brief/contract/scenario.md).
- No crash, hang or stream of engine errors in any session.
- The two input traces described in [`contract/demos.md`](/workspace/inputs/assets/brief/contract/demos.md) are in `Demos/`.
- The project README gives the exact commands for hosting a room, joining it, and running several clients on one machine, and lists the assets used with their sources.

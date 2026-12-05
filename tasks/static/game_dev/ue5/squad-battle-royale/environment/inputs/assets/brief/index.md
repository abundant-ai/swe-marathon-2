# Holdout design brief

Holdout is a squad battle royale for a local network. Start with the [overview](00_overview.md). The chapters follow a player from joining friends in a room to the result screen.

| Chapter | What the player can do |
| --- | --- |
| [1. Rooms and squads](01_rooms_and_squads.md) | Host or join a room, sit with friends, ready up and start together. |
| [2. Map and spawn](02_map_and_spawn.md) | Find named places on one rural map and start beside the squad. |
| [3. Character and movement](03_character_and_movement.md) | Run, crouch, jump and aim as a survivor who looks and moves like a person. |
| [4. Loot and equipment](04_loot_and_equipment.md) | Pick up weapons, ammunition, armour and first-aid kits, and swap them. |
| [5. Weapons and combat](05_weapons_and_combat.md) | Fire three kinds of gun whose shots travel, drop and hit in the shared world. |
| [6. Vehicles](06_vehicles.md) | Drive a car or a motorbike with squadmates aboard. |
| [7. The zone](07_zone.md) | Watch the blue wall close in and stay inside it. |
| [8. Knock-down, elimination and result](08_knockdown_elimination_result.md) | Revive a squadmate, loot the fallen, watch from a teammate's view, win or lose. |
| [9. HUD and map](09_hud_and_map.md) | Read health, ammunition, the squad, the compass and the zone at a glance. |

These contracts apply across chapters:

- [Controls](contract/controls.md): keys and mouse.
- [Network](contract/network.md): how a room is hosted and joined from the command line.
- [Scenario](contract/scenario.md): starting conditions and the values a match reads at its start.
- [Locations](contract/locations.md) and [`locations.json`](contract/locations.json): where things are on the map.
- [Items](contract/items.md) and [`items.json`](contract/items.json): every item with its numbers.
- [State reporting](contract/observe.md): what the game reports through GameObserve.
- [Demo traces](contract/demos.md): the input traces to deliver with the project.

Reference material from PUBG: BATTLEGROUNDS is in [`reference/pubg/`](reference/pubg/keyframes/index.md): [frames](reference/pubg/keyframes/index.md), [item pictures](reference/pubg/items/index.md) and [notes on movement and handling](reference/pubg/animation_notes.md).
